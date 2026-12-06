"""정리 파이프라인: 줄 분해 → 줄 잇기 → 후처리 → 저장."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from . import lexicon
from .corpus import SCOPE_FOLDER, corpus_for_scope, harvest_terms
from .encoding import (
    ENCODING_SAME,
    ENCODING_UTF8,
    NEWLINE_SAME,
    DecodedText,
    EncodingError,
    decode_bytes,
    encode_text,
    resolve_encoding,
    resolve_newline,
)
from .glossary import (
    GlossaryError,
    legacy_path,
    merge_glossary,
    prune_glossary,
    series_path,
)
from .glue import GlueEngine, GlueMode
from .segment import Mode, SegmentOptions, lead_spaces, segment
from .storage import (
    StorageError,
    file_identity,
    file_sha256,
    file_stamp,
    make_backup,
    read_bytes_with_identity,
    sha256_stable,
    write_bytes_atomic,
)

# 옛날 자간 맞추기 흔적(이중 공백)
_MULTI_SPACE = re.compile(r" {2,}")
# 마침표 뒤에 한글이 바로 붙은 경우 (Kiwi가 놓치는 유형)
_PERIOD_NO_SPACE = re.compile(r"([.?!])([가-힣])")

OUTPUT_SAME_DIR = "same_dir"
OUTPUT_CUSTOM_DIR = "custom_dir"
OUTPUT_OVERWRITE = "overwrite"

OUTPUT_MODE_CHOICES: tuple[tuple[str, str], ...] = (
    (OUTPUT_SAME_DIR, "원본과 같은 폴더"),
    (OUTPUT_CUSTOM_DIR, "지정한 폴더"),
    (OUTPUT_OVERWRITE, "원본 덮어쓰기"),
)

ProgressFn = Callable[[float], None]


@dataclass
class CleanOptions:
    """정리 규칙 + 저장 규칙."""

    mode: str = Mode.AUTO.value
    preserve_titles: bool = True
    slash_section: bool = True
    collapse_spaces: bool = True
    trim_lines: bool = True
    period_fix: bool = True
    paragraph_blank: int = 1
    glue_mode: str = GlueMode.KIWI.value
    learn_style: bool = False
    series_scope: str = SCOPE_FOLDER
    lexicon_path: str = ""

    out_encoding: str = ENCODING_SAME
    out_newline: str = NEWLINE_SAME
    output_mode: str = OUTPUT_SAME_DIR
    suffix: str = "-cleaned"
    out_dir: str = ""
    backup: bool = True

    def segment_options(self) -> SegmentOptions:
        return SegmentOptions(
            preserve_titles=self.preserve_titles,
            slash_section=self.slash_section,
        )

    def normalized_blank(self) -> int:
        try:
            value = int(self.paragraph_blank)
        except (TypeError, ValueError):
            value = 1
        return max(0, min(3, value))

    def normalized_suffix(self) -> str:
        return self.suffix.strip()


@dataclass
class CleanStats:
    """파일 하나의 정리 통계."""

    in_lines: int = 0
    out_lines: int = 0
    in_chars: int = 0
    out_chars: int = 0
    paragraphs: int = 0
    junctions: int = 0
    space_joins: int = 0
    no_space_joins: int = 0
    period_fixes: int = 0
    space_collapses: int = 0


@dataclass
class CleanResult:
    """정리된 텍스트와 부가 정보."""

    text: str
    stats: CleanStats
    mode_used: str
    mode_reason: str
    highlights: dict[int, list[int]] = field(default_factory=dict)


@dataclass
class JobResult:
    """파일 하나 처리 결과."""

    src: Path
    status: str = "ok"  # ok | skipped | error
    message: str = ""
    out_path: Path | None = None
    backup_path: Path | None = None
    encoding_in: str = ""
    encoding_out: str = ""
    in_size: int = 0
    out_size: int = 0
    stats: CleanStats | None = None
    mode_used: str = ""
    mode_reason: str = ""
    lossy: bool = False
    decode_lossy: bool = False
    text_before: str = ""
    result: CleanResult | None = None
    payload: bytes | None = None
    # 미리보기 저장 시 사용한 원본 지문과 옵션(오래된 결과·다른 옵션으로 저장하는 것을 막는다)
    stamp: tuple[int, int] | None = None
    options: CleanOptions | None = None
    source_digest: str | None = None
    staged: GlossaryStaging | None = None
    read_path: Path | None = None
    source_bytes: bytes | None = None
    source_identity: tuple[int, int] | None = None


def _prepare_line(line: str, opts: CleanOptions, stats: CleanStats) -> str:
    prepared = line.strip()
    if opts.collapse_spaces:
        prepared, count = _MULTI_SPACE.subn(" ", prepared)
        stats.space_collapses += count
    return prepared


def _post_process(text: str, opts: CleanOptions, stats: CleanStats) -> str:
    result = text
    if opts.collapse_spaces:
        result, count = _MULTI_SPACE.subn(" ", result)
        stats.space_collapses += count
    if opts.period_fix:
        result, count = _PERIOD_NO_SPACE.subn(r"\1 \2", result)
        stats.period_fixes += count
    return result.strip()


@dataclass
class GlossaryStaging:
    """용어집 변경을 메모리에 모아 두었다가 **텍스트 저장이 끝난 뒤** 반영한다.

    미리보기(write=False)나 저장 실패가 디스크의 용어집을 바꾸지 않게 한다.
    """

    merges: dict[Path, set[str]] = field(default_factory=dict)
    prunes: dict[Path, set[str]] = field(default_factory=dict)
    # 용어집이 실제로 저장된 뒤에만 '수집 완료'로 표시할 코퍼스 인덱스들
    pending_harvest: list[object] = field(default_factory=list)

    def merge(self, path: Path, words: Iterable[str]) -> None:
        bucket = self.merges.setdefault(path, set())
        bucket.update(word for word in words if word)

    def prune(self, path: Path, words: Iterable[str]) -> None:
        bucket = self.prunes.setdefault(path, set())
        bucket.update(word for word in words if word)

    def words_for(self, path: Path) -> set[str]:
        return set(self.merges.get(path, set()))

    def harvest_later(self, index: object) -> None:
        """이번 실행에서 고유어 수집을 마쳤다고 **저장 성공 후에** 표시한다."""
        self.pending_harvest.append(index)

    def mark_persisted(self) -> None:
        for index in self.pending_harvest:
            index.terms_harvested = True  # type: ignore[attr-defined]
        self.pending_harvest.clear()

    def commit(self) -> list[str]:
        """디스크에 반영하고, 실패한 항목의 안내문을 돌려준다.

        잠금 실패·권한 오류·디스크 문제로 용어집만 저장되지 않은 경우에도
        텍스트 저장 결과를 실패로 되돌리지 않는다(안내문으로 알린다).
        """
        notes: list[str] = []
        for path, drop in self.prunes.items():
            keep = self.merges.get(path, set())
            try:
                prune_glossary({word for word in drop if word not in keep}, path)
            except (GlossaryError, StorageError, OSError) as exc:
                notes.append(str(exc))
        for path, words in self.merges.items():
            try:
                merge_glossary(sorted(words), path)
            except (GlossaryError, StorageError, OSError) as exc:
                notes.append(str(exc))
        return notes


def _junction_columns(text: str, parts: list[str]) -> list[int]:
    """접합점 위치를 찾는다. 원문 조각이 그대로 남아 있을 때만 계산된다."""
    columns: list[int] = []
    cursor = 0
    for part in parts[:-1]:
        index = text.find(part, cursor)
        if index < 0:
            return []
        cursor = index + len(part)
        columns.append(cursor)
    return columns


def _render_paragraph(
    para,
    lines: list[str],
    opts: CleanOptions,
    engine: GlueEngine,
    stats: CleanStats,
    keep_indent: bool,
) -> tuple[str, list[str]]:
    """문단 하나를 이어붙이고 후처리한다(들여쓰기 보존 포함).

    `keep_indent`는 빈 줄 0 + 좌우 여백 삭제 조합에서만 켜진다. 문단 경계를
    알려 줄 표시가 사라지면 두 번째 실행이 문단을 합쳐 버리기 때문이다.
    """
    parts = [_prepare_line(line, opts, stats) for line in para.lines]
    joined, insertions = engine.glue(parts)
    stats.junctions += len(insertions)
    stats.space_joins += sum(1 for flag in insertions if flag)
    stats.no_space_joins += sum(1 for flag in insertions if not flag)

    line = _post_process(joined, opts, stats)
    if not opts.trim_lines and para.src_lines and line:
        first_raw = lines[para.src_lines[0] - 1]
        last_raw = lines[para.src_lines[-1] - 1]
        leading = first_raw[: len(first_raw) - len(first_raw.lstrip())]
        trailing = last_raw[len(last_raw.rstrip()) :]
        line = leading + line + trailing
    if keep_indent and para.src_lines and line:
        # 세그먼터가 줄은 이미 strip해 두므로 원문 줄에서 들여쓰기를 직접 읽는다.
        # 원문에 들여쓰기가 없어도 최소 2칸을 둔다(다음 실행이 문단 경계를 알아보게).
        target_lead = max(lead_spaces(lines[para.src_lines[0] - 1]), 2)
        existing_lead = lead_spaces(line)
        if existing_lead < target_lead:
            line = (" " * (target_lead - existing_lead)) + line
    return line, parts


def clean_text(
    raw_text: str,
    opts: CleanOptions,
    engine: GlueEngine,
    progress: ProgressFn | None = None,
) -> CleanResult:
    """텍스트 전체를 정리한다."""
    lines = raw_text.splitlines()
    segmentation = segment(lines, opts.mode, opts.segment_options())
    stats = CleanStats(
        in_lines=len(lines),
        in_chars=len(raw_text),
        paragraphs=len(segmentation.paragraphs),
    )

    out_lines: list[str] = []
    highlights: dict[int, list[int]] = {}
    blank = opts.normalized_blank()
    total = len(segmentation.paragraphs) or 1
    # 빈 줄 0이면 문단 경계를 알려 줄 표시가 "들여쓰기"뿐이다. 그것마저 지우면
    # 두 번째 실행이 문단을 이어 붙인다(멱등성 깨짐) → 문단 첫 줄에 표시를 남긴다.
    keep_indent = blank == 0

    for index, para in enumerate(segmentation.paragraphs):
        line, parts = _render_paragraph(para, lines, opts, engine, stats, keep_indent)
        if len(parts) > 1:
            columns = _junction_columns(line, parts)
            if columns:
                highlights[len(out_lines) + (blank if out_lines else 0)] = columns

        if out_lines and blank:
            out_lines.extend([""] * blank)
        out_lines.append(line)

        if progress is not None and (index % 25 == 0 or index + 1 == total):
            progress((index + 1) / total)

    final = "\n".join(out_lines)
    if final:
        final += "\n"
    stats.out_lines = final.count("\n")
    stats.out_chars = len(final)

    return CleanResult(
        text=final,
        stats=stats,
        mode_used=segmentation.mode_used.value,
        mode_reason=segmentation.reason,
        highlights=highlights,
    )


def resolve_out_path(src: Path, opts: CleanOptions) -> Path:
    """저장 경로를 정한다."""
    if opts.output_mode == OUTPUT_OVERWRITE:
        return src

    suffix = str(src.suffix)
    name = f"{src.stem}{opts.normalized_suffix()}{suffix}"
    if opts.output_mode == OUTPUT_CUSTOM_DIR and opts.out_dir.strip():
        return Path(opts.out_dir.strip()) / name
    return src.with_name(name)


@dataclass(frozen=True)
class Destination:
    """입력 하나의 정규화된 저장 경로."""

    src: Path
    out_path: Path


class DestinationError(RuntimeError):
    """저장 경로가 다른 입력이나 서로 충돌할 때(실행 전에 막는다)."""


def _path_key(path: Path) -> str:
    """경로 비교용 키(Windows는 대소문자를 구분하지 않는다).

    `realpath`를 써서 정션·심볼릭 링크·`..`를 실제 경로로 풀어 준다.
    """
    return os.path.normcase(os.path.realpath(os.path.abspath(str(path))))


def _approved_keys(paths: Collection[Path]) -> set[str]:
    """사용자가 덮어쓰기를 확인한 저장 경로 키 집합."""
    return {_path_key(path) for path in paths}


def destination_key(path: Path) -> str:
    """저장 경로의 정규 키. 승인은 **이 키**로만 비교한다.

    승인 시점의 경로(정션 포함)가 쓰기 시점에 다른 곳을 가리키면 키가 달라지므로,
    확인한 대상과 실제 쓰기 대상이 어긋날 수 없다.
    """
    return _path_key(path)


_INVALID_SUFFIX = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def _check_suffix(suffix: str) -> None:
    """접미사는 **파일명 일부**여야 한다(경로를 벗어나는 값 금지)."""
    if _INVALID_SUFFIX.search(suffix) or ".." in suffix:
        raise DestinationError(
            f"파일명 접미사에 쓸 수 없는 문자나 '..'이 있습니다: {suffix!r}"
        )


def _inside(folder: Path, path: Path) -> bool:
    """`path`가 `folder` 안(또는 자기 자신)인지 비교한다."""
    base = _path_key(folder).rstrip(os.sep)
    target = _path_key(path)
    return target == base or target.startswith(base + os.sep)


def plan_destinations(
    sources: list[Path],
    opts: CleanOptions,
    *,
    allow_existing: bool = False,
) -> list[Destination]:
    """저장 경로를 미리 계산하고 **덮어쓰기 사고**를 막는다.

    - 서로 다른 입력이 같은 저장 경로를 쓰면 실행하지 않는다
    - 저장 경로가 이번 목록의 다른 입력과 같으면 실행하지 않는다
    - 접미사가 비어 원본과 같은 경로가 되면(덮어쓰기 모드 제외) 실행하지 않는다
    - 이미 있는 파일은 allow_existing=False면 실행하지 않는다
    """
    inputs = {_path_key(path): path for path in sources}
    planned: dict[str, Path] = {}
    result: list[Destination] = []
    _check_suffix(opts.normalized_suffix())
    for src in sources:
        out_path = resolve_out_path(src, opts)
        out_key = _path_key(out_path)
        src_key = _path_key(src)
        if (
            opts.output_mode == OUTPUT_CUSTOM_DIR
            and opts.out_dir.strip()
            and not _inside(Path(opts.out_dir.strip()), out_path)
        ):
            raise DestinationError(
                f"'{src.name}'의 저장 경로가 지정한 폴더 밖입니다: {out_path}"
            )
        other_input = inputs.get(out_key)
        if out_key != src_key and other_input is not None:
            raise DestinationError(
                f"'{src.name}'의 저장 경로가 목록의 다른 입력 파일과 같습니다: {out_path}"
            )
        if out_key == src_key and opts.output_mode != OUTPUT_OVERWRITE:
            raise DestinationError(
                f"'{src.name}'의 저장 경로가 원본과 같습니다. "
                "파일명 접미사나 저장 폴더를 확인해 주세요."
            )
        previous = planned.get(out_key)
        if previous is not None and _path_key(previous) != src_key:
            raise DestinationError(
                f"'{src.name}'와 '{previous.name}'의 저장 경로가 같습니다: {out_path}"
            )
        planned[out_key] = src
        if (
            not allow_existing
            and out_key != src_key
            and opts.output_mode != OUTPUT_OVERWRITE
            and out_path.exists()
        ):
            raise DestinationError(f"'{out_path.name}'이(가) 이미 있습니다: {out_path}")
        result.append(Destination(src=src, out_path=out_path))
    return result


def existing_destinations(sources: list[Path], opts: CleanOptions) -> list[Path]:
    """이미 존재하는 저장 경로 목록(실행 전 확인 대화상자용)."""
    found: list[Path] = []
    for src in sources:
        out_path = resolve_out_path(src, opts)
        if _path_key(out_path) == _path_key(src):
            continue
        if out_path.exists():
            found.append(out_path)
    return found


def save_payload(
    src: Path,
    payload: bytes,
    opts: CleanOptions,
    *,
    stamp: tuple[int, int] | None = None,
    source_digest: str | None = None,
    lossy: bool = False,
    approved: str | None = None,
    protected: Collection[str] = (),
    source_identity: tuple[int, int] | None = None,
    source_bytes: bytes | None = None,
) -> Path:
    """미리보기에서 계산해 둔 바이트를 실제 파일로 저장한다.

    - 원본을 덮어쓸 때는 `source_digest`(원본 sha256)가 **필수**다. 교체 직전에 다시 확인한다.
    - 덮어쓰기는 `approved`(사용자가 확인한 **저장 경로 키**)가 현재 대상과 같을 때만 한다.
    - `protected`(목록의 다른 입력)는 승인과 무관하게 쓰지 않는다.
    """
    _check_suffix(opts.normalized_suffix())
    out_path = resolve_out_path(src, opts)
    expected = _path_key(out_path)
    same = expected == _path_key(src)
    approved_ok = approved is not None and approved == expected
    if not same and expected in set(protected):
        raise StorageError("목록의 다른 입력 파일과 같은 경로입니다. 저장하지 않았습니다.")
    if source_digest is not None and file_sha256(src) != source_digest:
        raise StorageError("원본이 미리보기 이후에 바뀌었습니다. 미리보기를 다시 만들어 주세요.")
    if stamp is not None and file_stamp(src) != stamp:
        raise StorageError("원본이 미리보기 이후에 바뀌었습니다. 미리보기를 다시 만들어 주세요.")
    if same and source_identity is not None and file_identity(src) != source_identity:
        raise StorageError(
            "원본 파일이 확인 이후에 바뀌었습니다. 미리보기를 다시 만들어 주세요."
        )
    if lossy and same:
        raise StorageError("원본을 손실 없이 읽지 못해 덮어쓰지 않았습니다.")
    if same and not approved_ok:
        raise StorageError("원본을 덮어쓰려면 확인이 필요합니다.")
    if same and source_digest is None:
        raise StorageError(
            "원본을 덮어쓰려면 원본 지문(sha256)이 필요합니다. 미리보기를 다시 만들어 주세요."
        )
    if not same and out_path.exists() and not approved_ok:
        raise StorageError(f"{out_path.name}이(가) 이미 있습니다. 덮어쓰지 않았습니다.")

    def _verify() -> None:
        # 발행 직전 확인: 대상이 바뀌지 않았는가 + 원본이 바뀌지 않았는가
        if _path_key(out_path) != expected:
            raise StorageError("저장 경로가 확인 이후에 바뀌었습니다. 저장하지 않았습니다.")
        if same and source_identity is not None and file_identity(src) != source_identity:
            raise StorageError(
                "원본 파일이 확인 이후에 바뀌었습니다. 미리보기를 다시 만들어 주세요."
            )
        if same and source_digest is not None and sha256_stable(src, source_identity) != source_digest:
            raise StorageError(
                "원본이 저장 직전에 바뀌었습니다. 미리보기를 다시 만들어 주세요(백업은 남겨 두었습니다)."
            )

    if same and opts.backup:
        make_backup(src, data=source_bytes)
    write_bytes_atomic(
        out_path, payload, replace=same or approved_ok, verify=_verify
    )
    return out_path


def _series_glossary(src: Path, opts: CleanOptions) -> Path:
    """이 작업의 시리즈 용어집 경로(범위 옵션에 따라 폴더명·파일명)."""
    return series_path(src, opts.series_scope)


def commit_staged(result: JobResult) -> list[str]:
    """미리보기 저장이 **성공한 뒤**, 모아 둔 용어집 변경을 반영한다."""
    staged = result.staged
    if staged is None or result.status != "ok":
        return []
    result.staged = None
    notes = staged.commit()
    if not notes:
        staged.mark_persisted()
    return notes


def _apply_style_corpus(
    src: Path,
    opts: CleanOptions,
    engine: GlueEngine,
    staged: GlossaryStaging,
    *,
    persist: bool = True,
) -> None:
    """learn_style 옵션이면 시리즈 텍스트로 작가 표기를 학습시킨다.

    순서가 중요하다: 일반어 사전을 먼저 연결해야, 고유어 수집에서 **일반어를 걸러낼** 수 있다.
    (용어집 = 시리즈별 고유어 전담, 사전 = 일반어 전담)
    디스크의 용어집은 건드리지 않는다(변경은 `staged`에만 쌓인다).
    """
    if not opts.learn_style:
        engine.set_corpus(None)
        engine.set_lexicon(())
        engine.clear_glossary()
        return
    words, source = lexicon.load_available(opts.lexicon_path.strip())
    engine.set_lexicon(words, source)
    series = _series_glossary(src, opts)
    if engine.lexicon_words:
        # 일반어는 사전이 담당하므로 용어집에서 덜어낸다(실제 삭제는 저장 성공 후).
        staged.prune(series, engine.lexicon_words)
    engine.load_glossary([series, legacy_path()])
    suffixes = ("-cleaned", opts.normalized_suffix())
    with contextlib.suppress(OSError):
        index = corpus_for_scope(
            src,
            opts.series_scope,
            skip_suffixes=suffixes,
        )
        engine.set_corpus(index)
        # 분석기가 없으면 '수집을 마쳤다'고 표시하지 않는다(다음 실행에서 다시 시도하게).
        if index.terms_harvested or engine.backend is None:
            return
        terms = _harvest_terms(index, engine)
        if terms:
            staged.merge(series, terms)
            if persist:
                # 미리보기는 공유 엔진 상태를 바꾸지 않는다(배치 판정과 분리).
                engine.extend_glossary(terms)
        if persist:
            # 용어집이 **저장된 뒤에** 수집 완료로 표시한다(저장 실패 시 다시 시도).
            staged.harvest_later(index)


def _harvest_terms(index, engine: GlueEngine) -> list[str]:
    """책에서 굳어진 **고유어**만 시리즈 용어집에 등재한다(일반어는 사전이 담당)."""
    backend = engine.backend
    if backend is None:
        return []
    terms = harvest_terms(index, backend, general_words=engine.lexicon_words)
    return sorted(terms)


def _record_glossary(engine: GlueEngine, series: Path, staged: GlossaryStaging) -> list[str]:
    """이번 파일에서 확인된 **고유어**를 시리즈 용어집에 누적한다(메모리에만)."""
    learned = [word for word in engine.take_learned_words() if word not in engine.lexicon_words]
    if learned:
        staged.merge(series, learned)
    return learned


def _encode_clean(
    clean: CleanResult,
    opts: CleanOptions,
    decoded: DecodedText,
) -> tuple[bytes, str, str, bool]:
    """(payload, encoding, 안내문, 저장 인코딩 변경 여부)를 만든다."""
    encoding = resolve_encoding(opts.out_encoding, decoded)
    newline = resolve_newline(opts.out_newline, decoded)
    try:
        return encode_text(clean.text, encoding, newline), encoding, "", False
    except EncodingError as exc:
        payload = encode_text(clean.text, ENCODING_UTF8, newline)
        return payload, ENCODING_UTF8, f"{exc} UTF-8로 저장했습니다.", True


def _write_and_commit(
    result: JobResult,
    payload: bytes,
    staged: GlossaryStaging,
    opts: CleanOptions,
    note: str,
    *,
    approved: Collection[str] = (),
    protected: Collection[str] = (),
    source_key: str | None = None,
    source_identity: tuple[int, int] | None = None,
) -> None:
    """손실 방지 확인 → 백업 → 원자 저장 → 용어집 반영.

    덮어쓰기 권한은 **경로 동일성으로 추론하지 않는다**: `덮어쓰기 모드`이거나
    사용자가 **그 저장 경로 키**를 승인(`approved`)한 경우에만 교체한다.
    다른 입력(`protected`)은 승인이 있어도 쓰지 않는다.
    """
    src = result.src
    out_path = result.out_path or src
    # 원본 신원은 **읽기 전에** 고정한 키를 쓴다(그 사이 정션이 바뀌어도 권한이 생기지 않는다).
    src_key = source_key or _path_key(src)
    expected = _path_key(out_path)
    in_place = expected == src_key
    overwrite_mode = opts.output_mode == OUTPUT_OVERWRITE
    approved_keys = set(approved)
    approved_ok = expected in approved_keys

    if result.decode_lossy and in_place:
        result.status = "error"
        result.message = (
            "원본을 손실 없이 읽지 못했습니다(인코딩 판정 실패). 원본을 덮어쓰지 않았습니다. "
            "'원본과 동일' 대신 저장 인코딩을 직접 지정해 다시 시도해 주세요."
        )
        return
    if not in_place and expected in set(protected):
        result.status = "error"
        result.message = "목록의 다른 입력 파일과 같은 경로입니다. 저장하지 않았습니다."
        return
    if in_place and not (overwrite_mode or approved_ok):
        result.status = "error"
        result.message = (
            "저장 경로가 원본과 같아졌습니다(접미사·저장 폴더 확인). 원본을 덮어쓰지 않았습니다."
        )
        return
    if overwrite_mode and not in_place:
        # 확인받은 원본 자리가 아니면 덮어쓰기 모드도 권한이 아니다.
        result.status = "error"
        result.message = (
            "원본 경로가 확인 이후에 바뀌었습니다. 원본을 덮어쓰지 않았습니다."
        )
        return
    if not in_place and out_path.exists() and not approved_ok:
        result.status = "error"
        result.message = (
            f"'{out_path.name}'이(가) 이미 있습니다. 덮어쓰지 않았습니다"
            "(사용자 확인을 받은 경우에만 덮어씁니다)."
        )
        return

    def _verify() -> None:
        # 발행 직전 확인: 확인했던 대상이 그대로인가(정션 재지정 대비)
        if _path_key(out_path) != expected:
            raise StorageError("저장 경로가 확인 이후에 바뀌었습니다. 저장하지 않았습니다.")
        if (
            in_place
            and source_identity is not None
            and file_identity(out_path) != source_identity
        ):
            raise StorageError(
                "저장 대상 파일이 확인 이후에 바뀌었습니다. 저장하지 않았습니다."
            )
        if (
            in_place
            and result.source_digest is not None
            and sha256_stable(out_path, source_identity) != result.source_digest
        ):
            # 같은 파일이라도 내용이 바뀌었으면(에디터 자동 저장 등) 이전 바이트로 덮어쓰지 않는다.
            raise StorageError(
                "저장 대상 내용이 처리 중에 바뀌었습니다. 저장하지 않았습니다."
            )
        if not overwrite_mode and _path_key(out_path) not in approved_keys:
            raise StorageError("덮어쓰기 승인이 확인되지 않았습니다. 저장하지 않았습니다.")

    try:
        if in_place and opts.backup:
            result.backup_path = make_backup(
                result.read_path or src, data=result.source_bytes
            )
        # 승인·덮어쓰기 모드에서만 교체, 아니면 원자적 no-clobber 발행.
        write_bytes_atomic(
            out_path,
            payload,
            replace=((in_place and overwrite_mode) or approved_ok),
            verify=_verify if (approved_ok or overwrite_mode) else None,
        )
    except StorageError as exc:
        result.status = "error"
        result.message = str(exc)
        return

    notes = staged.commit()
    if not notes:
        staged.mark_persisted()  # 이제야 '수집 완료'로 표시한다
    result.staged = None  # 텍스트 저장이 끝났으면 스테이징은 소비된다
    result.status = "ok"
    if notes:
        result.message = " ".join([note, *notes]) if note else " ".join(notes)


def process_file(
    src: Path,
    opts: CleanOptions,
    engine: GlueEngine,
    *,
    write: bool = True,
    keep_text: bool = False,
    progress: ProgressFn | None = None,
    approved: Collection[str] = (),
    protected: Collection[str] = (),
    source_key: str | None = None,
    source_path: Path | None = None,
    source_identity: tuple[int, int] | None = None,
) -> JobResult:
    """파일 하나를 읽어 정리하고(옵션에 따라) 저장한다.

    - 손실 있는 디코드(원본 인코딩 판정 실패)는 **원본 덮어쓰기를 거부**한다.
    - 용어집 변경은 메모리에 모아 두었다가 텍스트 저장이 성공한 뒤에 반영한다.
    - 이미 있는 정리본은 사용자가 **그 경로 키**를 확인해 `approved`에 넘긴 경우에만 덮어쓴다.
    - 저장 경로가 원본과 같아지거나 폴더를 벗어나면 실행하지 않는다(라이브러리 직접 호출 포함).
    """
    try:
        planned = plan_destinations([src], opts, allow_existing=True)[0]
    except DestinationError as exc:
        return JobResult(src=src, status="error", message=str(exc), options=opts)

    # 원본 신원: 호출자가 **확인 시점에 고정한 경로·키**를 주면 그것을 쓴다.
    # (읽기 후 경로를 다시 해석하면 다른 파일의 바이트로 원본을 덮어쓸 수 있다.)
    read_path = Path(source_path) if source_path is not None else src
    if source_key is not None and _path_key(read_path) != source_key:
        # 키와 읽기 경로가 서로 다른 파일을 가리킨다 → 아무것도 하지 않는다.
        return JobResult(
            src=src,
            status="error",
            message="원본 경로가 확인 이후에 바뀌었습니다. 원본을 읽거나 덮어쓰지 않았습니다.",
            options=opts,
        )
    stamp = file_stamp(read_path)
    bound_source = source_key or _path_key(read_path)
    try:
        # 신원을 고정해 두었으면 **연 핸들**에서 확인하고 같은 핸들로 읽는다.
        data, resolved_identity = read_bytes_with_identity(read_path, source_identity)
    except StorageError as exc:
        return JobResult(src=src, status="error", message=str(exc))

    # 미리보기 지문은 **실제로 디코드한 바이트**에서 만든다(별도 재읽기 사이의 변경 방지).
    digest = hashlib.sha256(data).hexdigest()
    decoded: DecodedText = decode_bytes(data)
    out_path = planned.out_path
    staged = GlossaryStaging()

    _apply_style_corpus(src, opts, engine, staged, persist=write)
    clean = clean_text(decoded.text, opts, engine, progress)
    if opts.learn_style:
        series = _series_glossary(src, opts)
        _record_glossary(engine, series, staged)
        if write:
            # 미리보기는 공유 엔진 상태를 바꾸지 않는다(저장된 실행만 반영).
            engine.extend_glossary(staged.words_for(series))

    payload, encoding, note, encoding_changed = _encode_clean(clean, opts, decoded)
    result = JobResult(
        src=src,
        out_path=out_path,
        encoding_in=decoded.label,
        encoding_out=encoding,
        in_size=len(data),
        out_size=len(payload),
        stats=clean.stats,
        mode_used=clean.mode_used,
        mode_reason=clean.mode_reason,
        lossy=decoded.lossy or encoding_changed,
        decode_lossy=decoded.lossy,
        message=note,
        text_before=decoded.text if keep_text else "",
        result=clean if keep_text else None,
        payload=payload if keep_text else None,
        stamp=stamp,
        options=opts,
        source_digest=digest,
        staged=staged,
        read_path=read_path,
        source_bytes=data if (write or keep_text) and opts.backup else None,
        source_identity=resolved_identity,
    )

    if not write:
        result.status = "skipped"
        result.message = note or "미리보기만 계산했습니다(용어집은 저장하지 않았습니다)."
        return result

    _write_and_commit(
        result,
        payload,
        staged,
        opts,
        note,
        approved=approved,
        protected=protected,
        source_key=bound_source,
        source_identity=source_identity,
    )
    if result.status == "ok" and not result.message and clean.stats.junctions == 0:
        result.message = "이어붙일 줄이 없었습니다."
    return result
