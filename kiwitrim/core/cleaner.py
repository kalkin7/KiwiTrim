"""정리 파이프라인: 줄 분해 → 줄 잇기 → 후처리 → 저장."""

from __future__ import annotations

import contextlib
import re
from collections.abc import Callable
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
from .glossary import legacy_path, merge_glossary, prune_glossary, series_path
from .glue import GlueEngine, GlueMode
from .segment import Mode, SegmentOptions, segment
from .storage import (
    StorageError,
    make_backup,
    read_bytes,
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
        return max(0, min(3, int(self.paragraph_blank)))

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
    text_before: str = ""
    result: CleanResult | None = None
    payload: bytes | None = None


def _prepare_line(line: str, opts: CleanOptions, stats: CleanStats) -> str:
    prepared = line.strip() if opts.trim_lines else line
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
    if opts.trim_lines:
        result = result.strip()
    return result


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

    for index, para in enumerate(segmentation.paragraphs):
        parts = [_prepare_line(line, opts, stats) for line in para.lines]
        joined, insertions = engine.glue(parts)
        stats.junctions += len(insertions)
        stats.space_joins += sum(1 for flag in insertions if flag)
        stats.no_space_joins += sum(1 for flag in insertions if not flag)

        line = _post_process(joined, opts, stats)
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


def save_payload(src: Path, payload: bytes, opts: CleanOptions) -> Path:
    """미리보기에서 계산해 둔 바이트를 실제 파일로 저장한다."""
    out_path = resolve_out_path(src, opts)
    if out_path == src and opts.backup:
        make_backup(src)
    write_bytes_atomic(out_path, payload)
    return out_path


def _series_glossary(src: Path, opts: CleanOptions) -> Path:
    """이 작업의 시리즈 용어집 경로(범위 옵션에 따라 폴더명·파일명)."""
    return series_path(src, opts.series_scope)


def _apply_style_corpus(src: Path, opts: CleanOptions, engine: GlueEngine) -> None:
    """learn_style 옵션이면 시리즈 텍스트로 작가 표기를 학습시킨다.

    순서가 중요하다: 일반어 사전을 먼저 연결해야, 고유어 수집에서 **일반어를 걸러낼** 수 있다.
    (용어집 = 시리즈별 고유어 전담, 사전 = 일반어 전담)
    """
    if not opts.learn_style:
        engine.set_corpus(None)
        engine.set_lexicon(())
        engine.set_glossary(())
        return
    path = opts.lexicon_path.strip()
    words, source = lexicon.load_available(path)
    engine.set_lexicon(words, source)
    series = _series_glossary(src, opts)
    sources = [series, legacy_path()]
    if engine.lexicon_words and prune_glossary(engine.lexicon_words, series):
        engine.load_glossary(sources, force=True)  # 시리즈 용어집에서 일반어를 덜어낸다
    engine.load_glossary(sources)
    suffixes = ("-cleaned", opts.normalized_suffix())
    with contextlib.suppress(OSError):
        index = corpus_for_scope(
            src,
            opts.series_scope,
            skip_suffixes=suffixes,
        )
        engine.set_corpus(index)
        if not index.terms_harvested:
            index.terms_harvested = True
            _harvest_terms(index, engine, series)


def _harvest_terms(index, engine: GlueEngine, series: Path) -> int:
    """책에서 굳어진 **고유어**만 시리즈 용어집에 등재한다(일반어는 사전이 담당)."""
    backend = engine.backend
    if backend is None:
        return 0
    terms = harvest_terms(index, backend, general_words=engine.lexicon_words)
    if not terms:
        return 0
    added, _total = merge_glossary(terms, series)
    if added:
        engine.load_glossary([series, legacy_path()], force=True)
    return added


def _record_glossary(engine: GlueEngine, series: Path) -> list[str]:
    """이번 파일에서 확인된 **고유어**를 시리즈 용어집에 누적한다."""
    learned = [word for word in engine.take_learned_words() if word not in engine.lexicon_words]
    if learned:
        merge_glossary(learned, series)
    return learned


def process_file(
    src: Path,
    opts: CleanOptions,
    engine: GlueEngine,
    *,
    write: bool = True,
    keep_text: bool = False,
    progress: ProgressFn | None = None,
) -> JobResult:
    """파일 하나를 읽어 정리하고(옵션에 따라) 저장한다."""
    try:
        data = read_bytes(src)
    except StorageError as exc:
        return JobResult(src=src, status="error", message=str(exc))

    decoded: DecodedText = decode_bytes(data)
    showed_warning = decoded.lossy

    _apply_style_corpus(src, opts, engine)
    clean = clean_text(decoded.text, opts, engine, progress)
    if opts.learn_style:
        _record_glossary(engine, _series_glossary(src, opts))

    encoding = resolve_encoding(opts.out_encoding, decoded)
    newline = resolve_newline(opts.out_newline, decoded)
    note = ""
    try:
        payload = encode_text(clean.text, encoding, newline)
    except EncodingError as exc:
        encoding = ENCODING_UTF8
        payload = encode_text(clean.text, encoding, newline)
        note = f"{exc} UTF-8로 저장했습니다."
        showed_warning = True

    out_path = resolve_out_path(src, opts)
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
        lossy=showed_warning,
        message=note,
        text_before=decoded.text if keep_text else "",
        result=clean if keep_text else None,
        payload=payload if keep_text else None,
    )

    if not write:
        result.status = "skipped"
        result.message = note or "미리보기만 계산했습니다."
        return result

    try:
        if out_path == src and opts.backup:
            result.backup_path = make_backup(src)
        write_bytes_atomic(out_path, payload)
    except StorageError as exc:
        result.status = "error"
        result.message = str(exc)
        return result

    result.status = "ok"
    if clean.stats.junctions == 0:
        result.message = note or "이어붙일 줄이 없었습니다."
    return result
