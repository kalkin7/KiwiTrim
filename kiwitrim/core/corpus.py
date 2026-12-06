"""시리즈 표기 학습 — 같은 폴더 텍스트에서 작가의 붙여쓰기 관례를 학습한다.

문제: Kiwi 사전에 없는 고유어(무협 용어·인명·지명)는 하드랩 접합점에서
`마 공들이`, `일주 천 시키는`처럼 잘못 띄워진다.

해결: 정리 대상과 **같은 폴더에 있는 텍스트**(= 한 시리즈)를 코퍼스로 삼아,
그 안에서 한 단어로 굳어 쓰인 표기를 근거로 Kiwi의 '띄움' 판정만 뒤집는다.

설계 원칙
- Kiwi가 '붙인다'고 한 것은 건드리지 않는다(한 방향 보정).
- 코퍼스 어휘는 **줄 내부 토큰만** 센다. 줄 끝/줄 머리 토큰은 하드랩 조각일 수 있어 제외한다.
- 두 조각이 각각 독립적으로 자주 쓰이는 단어면(진짜 단어 경계) 절대 붙이지 않는다.
- 조사·어미·용언으로 끝나거나 시작하면 이미 단어가 완결된 경계이므로 붙이지 않는다.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

from .encoding import decode_bytes
from .storage import StorageError, read_bytes

# 코퍼스 후보: 줄 내부에서 공백으로 양쪽이 확정된 한글 단어
HANGUL_WORD = re.compile(r"^[가-힣]{2,}$")
PAREN = re.compile(r"\([^)]*\)")

# 붙이면 안 되는 왼쪽 끝: 어미 / 조사 / 수사·관형사·용언
ENDING_TAGS = frozenset({"ETM", "EF", "EC", "EP", "SF", "SE", "SS", "SO", "SW"})
LEFT_BLOCK_TAGS = frozenset({"VCP", "VCN", "MM", "NR", "VV", "VA", "VX", "SL", "SN"})
# 붙이면 안 되는 오른쪽 시작: 용언
RIGHT_BLOCK_TAGS = frozenset({"VV", "VA", "VX", "VCP", "VCN"})

# 단어가 실제로 끝났다고 볼 수 있는 줄 끝(하드랩 조각과 구분한다)
CONFIRMED_ENDS = frozenset(
    {
        ".", "!", "?", "…", "⋯", '"', "”", "’", ")", "」", "』", "】", ">", "]", "}",
        ":", ";", "—", "–",
    }
)

MIN_WORD_COUNT = 2  # 코퍼스 어휘로 인정할 최소 등장 횟수
VETO_HALF_COUNT = 5  # 양쪽 조각이 각각 이만큼 독립이면 경계로 인정
MAX_GROUP_TOKENS = 2  # 접합점 한쪽에서 묶어 볼 최대 토큰 수
MIN_EVIDENCE_LEN = 2  # 접두 인덱스에 넣을 최소 길이
MAX_EVIDENCE_LEN = 6  # 접두 인덱스에 넣을 최대 길이
DEFAULT_SKIP_SUFFIX = "-cleaned"

# 시리즈 범위 (고유어·표기 학습의 근거 범위)
SCOPE_FILE = "file"  # 정리 중인 파일 하나만
SCOPE_FOLDER = "folder"  # 같은 폴더(직계) — 기본
SCOPE_RECURSIVE = "recursive"  # 폴더 + 하위 폴더
SCOPE_CHOICES: tuple[tuple[str, str], ...] = (
    (SCOPE_FILE, "이 파일만"),
    (SCOPE_FOLDER, "이 폴더만"),
    (SCOPE_RECURSIVE, "이 폴더 + 하위 폴더"),
)
SCOPE_LABELS: dict[str, str] = dict(SCOPE_CHOICES)
# 고유어 수집 시 인정하는 품사(명사·접미사·관형사·수사)
TERM_TAGS = frozenset({"NNG", "NNP", "XSN", "MAG", "NNB", "XR"})
# 단어 끝에 붙는 조사·어미(고유어의 '단어-끝 등장'을 세기 위한 근사).
# '로/으로/으'는 '곧바로'·'일방적으로'처럼 어간을 잘라 가짜 단어를 만들므로 제외한다.
PARTICLE_TAILS = (
    "이었다", "에서는", "이라는", "이라고", "에게서", "으로서",
    "에서", "에게", "부터", "까지", "처럼", "보다", "이라", "라고", "라는",
    "이나", "께서", "을", "를", "은", "는", "이", "가", "의", "에",
    "도", "만", "과", "와", "께",
)


@dataclass
class CorpusIndex:
    """시리즈 전체에서 관찰된 어휘 → 등장 횟수."""

    words: Counter[str] = field(default_factory=Counter)
    exact: Counter[str] = field(default_factory=Counter)
    final: Counter[str] = field(default_factory=Counter)
    files: int = 0
    terms_harvested: bool = False

    @property
    def ready(self) -> bool:
        return bool(self.words)

    def __len__(self) -> int:
        return len(self.words)

    def count(self, word: str) -> int:
        return self.words.get(word, 0)

    def evidence(self, word: str, extra_words: Collection[str] = ()) -> int:
        """단어의 근거 강도.

        인덱스는 **접두 형태**로 세므로('암흑마교가'도 '암흑마교'로 집계),
        조사가 붙은 표기도 자연스럽게 같은 근거로 인정된다.
        용어집·일반어 사전에 있으면 책 1회 등장만으로도 2회 근거로 본다.
        """
        count = self.count(word)
        if count >= MIN_WORD_COUNT:
            return count
        if count >= 1 and word in extra_words:
            return MIN_WORD_COUNT
        return count

    def describe(self) -> str:
        return f"시리즈 어휘 {len(self.words):,}개 · {self.files}권"

    def adjust(
        self,
        kiwi: object,
        lines: list[str],
        flags: tuple[bool, ...],
        found: set[str] | None = None,
        extra_words: Collection[str] = (),
    ) -> tuple[bool, ...]:
        """Kiwi가 띄운 접합점만 시리즈 표기 근거로 다시 판단한다.

        접합점을 공백으로 둔 **문단 전체**를 한 번만 분석한다. 줄 조각을 따로
        분석하면 품사가 망가지므로(예: '공들이'가 동사로 읽힘) 문맥을 유지한다.
        `found`를 주면 붙인 단어를 모아 준다(용어집 누적용).
        """
        tokenize = getattr(kiwi, "tokenize", None)
        if not self.ready or not flags or tokenize is None:
            return flags
        joined = " ".join(lines)
        spans = token_spans(joined, list(tokenize(joined)))
        if spans is None:
            return flags
        positions = junction_positions(lines)
        updated: list[bool] | None = None
        for index, flag in enumerate(flags):
            if not flag or index >= len(positions):
                continue
            word = self._join_word(spans, positions[index], extra_words)
            if word is None:
                continue
            if updated is None:
                updated = list(flags)
            updated[index] = False
            if found is not None:
                found.add(word)
        return flags if updated is None else tuple(updated)

    def _join_word(
        self,
        spans: list[TokenSpan],
        position: int,
        extra_words: Collection[str] = (),
    ) -> str | None:
        """공백 위치 `position`에서 붙일 단어를 찾는다. 붙이지 않으면 None."""
        left = [span for span in spans if span.end <= position]
        right = [span for span in spans if span.start > position]
        if not left or not right:
            return None
        last, first = left[-1], right[0]
        # 접합점 양쪽 토큰이 **실제로 붙어 있을 때만** 후보로 본다.
        # (줄 안쪽에 이미 공백이 있으면 우리 편집으로 그 공백이 사라지지 않으므로
        #  코퍼스 근거와 실제 결과 단어가 서로 다른 단어가 되어 버린다.)
        if last.end != position or first.start != position + 1:
            return None
        if last.token.tag in ENDING_TAGS or last.token.tag in LEFT_BLOCK_TAGS:
            return None
        if last.token.tag.startswith("J"):
            return None
        if first.token.tag in RIGHT_BLOCK_TAGS:
            return None
        for k in range(min(MAX_GROUP_TOKENS, len(left)), 0, -1):
            head = self._span_text(left[-k:])
            if head is None:
                continue
            for j in range(min(MAX_GROUP_TOKENS, len(right)), 0, -1):
                tail = self._span_text(right[:j])
                if tail is None:
                    continue
                candidate = head + tail
                if len(candidate) < 2 or self.evidence(candidate, extra_words) < MIN_WORD_COUNT:
                    continue
                # 두 조각이 각각 **확인된 독립 단어**로 자주 쓰이면 진짜 단어 경계다.
                # (접두 카운트는 하드랩 조각도 세므로 판단 근거로 쓰지 않는다.)
                both_independent = (
                    self.exact.get(head, 0) >= VETO_HALF_COUNT
                    and self.exact.get(tail, 0) >= VETO_HALF_COUNT
                )
                if both_independent and candidate not in extra_words:
                    return None
                # 용어집에는 조사를 떼어낸 표제형으로 기록한다
                return self._record_form(head, right[:j], candidate)
        return None

    @staticmethod
    def _span_text(spans: list[TokenSpan]) -> str | None:
        """토큰 구간이 빈틈없이 이어지면 문자열, 사이에 공백이 있으면 None."""
        for before, after in pairwise(spans):
            if before.end != after.start:
                return None
        return "".join(span.token.form for span in spans)

    @staticmethod
    def _record_form(head: str, tail_tokens: list[TokenSpan], candidate: str) -> str:
        """용어집에 쌓을 표제형. 마지막 토큰이 조사면 떼어낸다."""
        if len(tail_tokens) > 1 and tail_tokens[-1].token.tag.startswith("J"):
            bare = "".join(span.token.form for span in tail_tokens[:-1])
            return head + bare or candidate
        return candidate

    def prefers_join(self, kiwi: object, left: str, right: str) -> bool:
        """조각 두 개만으로 판단하는 간편 버전(진단용)."""
        return self.adjust(kiwi, [left, right], (True,)) == (False,)


@dataclass(frozen=True)
class TokenSpan:
    """토큰이 차지하는 문자 구간."""

    start: int
    end: int
    token: object


def token_spans(text: str, tokens: list[object]) -> list[TokenSpan] | None:
    """토큰 목록을 문자 구간으로 바꾼다. 형태가 맞지 않으면 None.

    Kiwi는 어미를 'ᆫ'처럼 정규화해 원문과 다른 형태로 돌려주기도 하므로
    토큰이 제공하는 위치(`start`/`len`)를 우선 쓰고, 없을 때만 문자열 탐색한다.
    """
    spans: list[TokenSpan] = []
    cursor = 0
    for token in tokens:
        form = getattr(token, "form", None)
        if not form:
            return None
        start = getattr(token, "start", None)
        length = getattr(token, "len", None)
        if isinstance(start, int) and isinstance(length, int) and start >= 0:
            spans.append(TokenSpan(start, start + length, token))
            cursor = start + length
            continue
        found = text.find(form, cursor)
        if found < 0:
            found = cursor  # 정규화된 형태는 위치를 신뢰할 수 없다
        spans.append(TokenSpan(found, found + len(form), token))
        cursor = found + len(form)
    return spans


def junction_positions(lines: list[str]) -> list[int]:
    """공백으로 이어붙인 문단에서 각 접합점의 문자 위치."""
    positions: list[int] = []
    cursor = 0
    for line in lines[:-1]:
        cursor += len(line)
        positions.append(cursor)
        cursor += 1  # 접합점 공백
    return positions


def breaks_word(line: str) -> bool:
    """이 줄 끝에서 단어가 실제로 끝났다고 볼 수 있는지(하드랩 조각과 구분)."""
    stripped = line.rstrip()
    return bool(stripped) and stripped[-1] in CONFIRMED_ENDS


def ends_with_particle(token: str) -> bool:
    """조사로 끝난 토큰은 줄이 끊겨도 단어가 완결됐다고 본다."""
    return any(len(token) > len(tail) and token.endswith(tail) for tail in PARTICLE_TAILS)


def index_texts(paths: list[Path], progress=None) -> CorpusIndex:
    """텍스트 묶음에서 어휘 인덱스를 만든다. 읽기 실패 파일은 건너뛴다.

    인덱스는 **접두 형태** 기준이다('암흑마교가'를 만나면 '암흑마교'도 1회로 센다).
    한국어는 조사가 붙어 표면형이 달라지므로, 정확 일치로만 세면 고유어 근거가
    거의 잡히지 않는다(실측: 원문 25회 '암흑마교' → 정확 일치 0회).
    """
    index = CorpusIndex()
    total = len(paths) or 1
    for position, path in enumerate(paths, start=1):
        try:
            text = decode_bytes(read_bytes(path)).text
        except (StorageError, OSError, UnicodeError):
            if progress is not None:
                progress(position / total)
            continue
        lines = text.splitlines()
        for line_index, line in enumerate(lines):
            # 하드랩 경계(줄 끝이 문장부호가 아니고 다음 줄이 이어짐)의 조각은
            # 독립 단어(exact)·단어 끝(final) 근거로 쓰지 않는다.
            previous = lines[line_index - 1] if line_index else ""
            following = lines[line_index + 1] if line_index + 1 < len(lines) else ""
            left_wrapped = bool(previous.strip()) and not breaks_word(previous)
            right_wrapped = bool(following.strip()) and not breaks_word(line)
            pieces = line.split()
            last_index = len(pieces) - 1
            for offset, token in enumerate(pieces):
                # '청월검법(靑月劍法)'처럼 한자 병기가 붙은 표기는 괄호를 떼고 센다
                token = PAREN.sub("", token)
                if not HANGUL_WORD.match(token):
                    continue
                starts_here = offset > 0 or not left_wrapped
                ends_here = (
                    offset < last_index or not right_wrapped or ends_with_particle(token)
                )
                for end in range(MIN_EVIDENCE_LEN, min(MAX_EVIDENCE_LEN, len(token)) + 1):
                    index.words[token[:end]] += 1
                if not (starts_here and ends_here):
                    # 하드랩 조각: 접두 근거(words)만 남기고 독립 단어·단어끝 근거로는 안 쓴다.
                    continue
                index.exact[token] += 1
                index.final[token] += 1
                for tail in PARTICLE_TAILS:
                    if len(token) > len(tail) and token.endswith(tail):
                        index.final[token[: -len(tail)]] += 1
        index.files += 1
        if progress is not None:
            progress(position / total)
    return index


def harvest_terms(
    index: CorpusIndex,
    kiwi: object,
    min_count: int = 3,
    general_words: Collection[str] = (),
) -> dict[str, int]:
    """책에서 굳어 쓰인 **고유어** 후보(미등재 명사)를 모은다.

    조건: 책에서 **단어 끝으로** `min_count`회 이상 등장(조사 결합 포함), 길이 2~6,
    Kiwi가 명사류 여러 개로 쪼개는 단어. 이미 한 단어로 아는 것은 제외.
    `general_words`(우리말샘 명사 목록)에 있는 단어는 **일반어**이므로 제외한다.
    일반어는 사전이 담당하고, 용어집은 고유어만 담당한다.
    """
    tokenize = getattr(kiwi, "tokenize", None)
    if tokenize is None:
        return {}
    terms: dict[str, int] = {}
    for word, final_count in index.final.items():
        if final_count < min_count or not HANGUL_WORD.match(word):
            continue
        if len(word) > MAX_EVIDENCE_LEN:
            continue
        if word in general_words:
            continue  # 일반어는 사전 담당
        tokens = list(tokenize(word))
        if len(tokens) < 2:
            continue
        if not {token.tag for token in tokens} <= TERM_TAGS:
            continue
        terms[word] = final_count
    return terms


def sibling_texts(
    folder: Path,
    skip_suffixes: tuple[str, ...] = (DEFAULT_SKIP_SUFFIX,),
    recursive: bool = False,
) -> list[Path]:
    """시리즈 텍스트 목록(정리본 제외). `recursive`면 하위 폴더도 포함한다."""
    try:
        entries = sorted(folder.rglob("*.txt")) if recursive else sorted(folder.iterdir())
    except OSError:
        return []
    paths: list[Path] = []
    for path in entries:
        if not path.is_file() or path.suffix.lower() != ".txt":
            continue
        if any(suffix and path.stem.endswith(suffix) for suffix in skip_suffixes):
            continue
        paths.append(path)
    return paths


def _index_sources(paths: list[Path], skip_suffixes: tuple[str, ...]) -> list[Path]:
    """인덱싱에 쓸 파일 목록. 같은 이름의 정리본이 있으면 그것을 쓴다.

    정리본은 줄이 이어져 있어 단어 경계가 정확하다(원문은 하드랩 조각이 섞인다).
    """
    suffixes = tuple(suffix for suffix in skip_suffixes if suffix)
    chosen: list[Path] = []
    for path in paths:
        cleaned = None
        for suffix in suffixes:
            candidate = path.with_name(f"{path.stem}{suffix}{path.suffix}")
            if candidate.is_file():
                cleaned = candidate
                break
        chosen.append(cleaned or path)
    return chosen


_CACHE: dict[tuple[Path, bool], tuple[tuple[tuple[str, int], ...], CorpusIndex]] = {}
_FILE_CACHE: dict[Path, tuple[tuple[int, int], CorpusIndex]] = {}


def corpus_for(
    folder: Path,
    *,
    skip_suffixes: tuple[str, ...] = (DEFAULT_SKIP_SUFFIX,),
    recursive: bool = False,
    progress=None,
) -> CorpusIndex:
    """폴더 단위 코퍼스를 돌려준다. 파일 목록·수정시각이 같으면 재사용한다."""
    try:
        key = folder.resolve()
    except OSError:
        return CorpusIndex()
    cache_key = (key, recursive)
    paths = sibling_texts(key, skip_suffixes, recursive)
    sources = _index_sources(paths, skip_suffixes)
    signature: list[tuple[str, int]] = []
    for path in sources:
        try:
            signature.append((str(path), path.stat().st_mtime_ns))
        except OSError:
            continue
    stamp = tuple(signature)
    cached = _CACHE.get(cache_key)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    index = index_texts(sources, progress)
    _CACHE[cache_key] = (stamp, index)
    return index


def clear_cache() -> None:
    """코퍼스 캐시를 비운다(테스트·엔진 재설정용)."""
    _CACHE.clear()
    _FILE_CACHE.clear()


def corpus_for_file(path: Path) -> CorpusIndex:
    """**그 파일 하나만** 근거로 쓰는 인덱스(폴더에 무관한 책이 섞일 때 안전)."""
    try:
        stat = path.stat()
        key = path.resolve()
    except OSError:
        return CorpusIndex()
    stamp = (stat.st_size, stat.st_mtime_ns)
    cached = _FILE_CACHE.get(key)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    index = index_texts([key])
    _FILE_CACHE[key] = (stamp, index)
    return index


def corpus_for_scope(
    src: Path,
    scope: str = SCOPE_FOLDER,
    *,
    skip_suffixes: tuple[str, ...] = (DEFAULT_SKIP_SUFFIX,),
) -> CorpusIndex:
    """범위 옵션에 따라 코퍼스를 고른다(파일 / 폴더 / 폴더+하위)."""
    if scope == SCOPE_FILE:
        return corpus_for_file(src)
    return corpus_for(
        src.parent,
        skip_suffixes=skip_suffixes,
        recursive=scope == SCOPE_RECURSIVE,
    )
