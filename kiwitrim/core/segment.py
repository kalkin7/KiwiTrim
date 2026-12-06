"""줄 목록을 '이어붙일 단위(문단)'로 분해한다.

두 가지 규칙을 지원한다.
  * LAYOUT  : 들여쓰기로 문단을 판별한다(원본 사이트 서식 유지 파일용).
  * PUNCT   : 줄 끝 문장부호로 판별한다(일반적인 하드랩 파일용).
  * AUTO    : 문서 통계를 보고 둘 중 하나를 고른다.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from enum import Enum

# 줄 끝이 이 문자면 문장이 끝난 것으로 본다.
_SENTENCE_END = frozenset({".", "!", "?", "…", "⋯"})
_QUOTE_CLOSERS = frozenset({'"', "”", "’", "」", "』"})
_BRACKET_OPENERS: dict[str, str] = {")": "(", "]": "[", "}": "{", ">": "<", "】": "【"}
_STOP_END = _SENTENCE_END | _QUOTE_CLOSERS | frozenset(_BRACKET_OPENERS)

# 닫는 인용부호·마침 괄호 뒤에서도 문장이 이어짐을 확실히 드러내는 첫 어절
_QUOTATIVE_HEADS = frozenset(
    {
        "라고", "라는", "라며", "라면서", "라도", "라서", "란",
        "이라고", "이라는", "이라며", "이라면서", "이라면", "이라도", "이라서", "이란",
    }
)
_CONTINUATION_HEADS = _QUOTATIVE_HEADS | frozenset(
    {
        "을", "를", "은", "는", "의", "과",
        "에서", "에게", "에게서", "에는", "에도", "에만", "에야", "에다", "에다가",
        "에서부터", "에서도", "에서는", "에서만", "에게는", "에게도", "에게만",
        "께", "께서", "께서는", "한테", "한테서",
        "으로", "으로는", "으로도", "으로만", "으로써", "으로서", "로써", "로서",
        "로부터", "으로부터",
        "까지", "까지는", "까지도", "부터", "부터는", "부터도",
        "처럼", "만큼", "마저", "마저도", "조차", "조차도", "밖에", "밖에는",
        "이나", "이나마", "이랑", "이야말로", "야말로", "뿐이다", "뿐이었다",
        "와는", "와도", "과는", "과도",
        "이다", "이며", "이고", "이지만", "이니", "이므로", "이어서", "이어야",
        "이기에", "이건", "이거나", "이든", "이든지", "이냐", "이네", "이군",
        "이구나", "이오", "이요", "입니다", "입니까", "이옵니다", "이외다",
        "이었다", "이었고", "이었으며", "이었지만", "이었으나", "이었다가",
        "이었다면", "이었다고", "이었다는", "이었기에", "이었으니", "이었는지",
        "이었던", "이었습니다", "이었을", "이었을까", "이었으리라",
        "인지는", "인지라", "일까", "일지", "일지도", "일뿐", "일세",
    }
)
_HEAD_TRAIL = ".,!?…⋯\"”’')」』】>]}"
_WRAP_MIN_LINES = 20
_WRAP_MIN_WIDTH = 40
_WRAP_MARGIN_RATIO = 0.78
# 줄 끝이 이 문자면 다음 줄과 반드시 이어진다.
_OPEN_END = frozenset({"“", "‘", "「", "『", "(", "[", "{", "<"})
# 다음 줄이 이 패턴으로 시작하면 새 블록으로 본다.
_BLOCK_START = re.compile(
    r"""^\s*(?:"""
    r"""["“'‘「『]"""
    r"""|[-*·•※◇◆▷▶◁◀○●□■+=#]"""
    r"""|/{2,}"""
    r"""|\d+[.)]"""
    r"""|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]"""
    r"""|제\s*\d+\s*[장화절편부]"""
    r""")"""
)


class Mode(str, Enum):
    """문단 분해 규칙."""

    AUTO = "auto"
    LAYOUT = "layout"
    PUNCT = "punct"


MODE_CHOICES: tuple[tuple[str, str], ...] = (
    (Mode.AUTO.value, "자동 감지"),
    (Mode.LAYOUT.value, "서식 기반 (들여쓰기)"),
    (Mode.PUNCT.value, "문장부호 기반 (범용)"),
)
MODE_LABELS: dict[str, str] = dict(MODE_CHOICES)


@dataclass(frozen=True)
class SegmentOptions:
    """문단 분해 세부 규칙."""

    layout_para_indent: int = 2
    layout_title_indent: int = 4
    preserve_titles: bool = True
    slash_section: bool = True
    punct_max_cont_indent: int = 1


@dataclass
class Para:
    """한 문단 = 이어붙일 원본 줄 묶음."""

    lines: list[str] = field(default_factory=list)
    src_lines: list[int] = field(default_factory=list)
    kind: str = "body"  # body | title | section


@dataclass(frozen=True)
class LineStats:
    """모드 자동 감지에 쓰는 문서 통계."""

    total: int = 0
    non_empty: int = 0
    blank: int = 0
    lead_0_1: int = 0
    lead_2: int = 0
    lead_ge_4: int = 0
    terminator_ends: int = 0

    @staticmethod
    def ratio(part: int, whole: int) -> float:
        return part / whole if whole else 0.0

    @property
    def lead2_ratio(self) -> float:
        return self.ratio(self.lead_2, self.non_empty)

    @property
    def lead1_ratio(self) -> float:
        return self.ratio(self.lead_0_1, self.non_empty)

    @property
    def terminator_ratio(self) -> float:
        return self.ratio(self.terminator_ends, self.non_empty)

    @property
    def blank_ratio(self) -> float:
        return self.ratio(self.blank, self.total)


@dataclass
class Segmentation:
    """분해 결과와 그 근거."""

    paragraphs: list[Para] = field(default_factory=list)
    mode_used: Mode = Mode.LAYOUT
    reason: str = ""
    stats: LineStats = field(default_factory=LineStats)


def lead_spaces(raw: str) -> int:
    """줄 앞 공백(스페이스) 개수."""
    return len(raw) - len(raw.lstrip(" "))


def analyze_lines(lines: list[str], opts: SegmentOptions) -> LineStats:
    """들여쓰기·종결부호 분포를 센다."""
    total = len(lines)
    non_empty = blank = lead_0_1 = lead_2 = lead_ge_4 = terminator = 0
    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            blank += 1
            continue
        non_empty += 1
        lead = lead_spaces(raw)
        if lead >= opts.layout_title_indent:
            lead_ge_4 += 1
        elif lead >= opts.layout_para_indent:
            lead_2 += 1
        else:
            lead_0_1 += 1
        if _ends_block(stripped):
            terminator += 1
    return LineStats(
        total=total,
        non_empty=non_empty,
        blank=blank,
        lead_0_1=lead_0_1,
        lead_2=lead_2,
        lead_ge_4=lead_ge_4,
        terminator_ends=terminator,
    )


def detect_mode(lines: list[str], opts: SegmentOptions) -> tuple[Mode, str, LineStats]:
    """문서 통계로 분해 규칙을 고른다."""
    stats = analyze_lines(lines, opts)
    if stats.non_empty == 0:
        return Mode.LAYOUT, "내용이 없습니다.", stats

    if stats.lead2_ratio >= 0.15 and stats.lead1_ratio >= 0.10:
        reason = (
            f"들여쓰기 2칸 문단 {stats.lead2_ratio:.0%} · "
            f"1칸 이어짐 {stats.lead1_ratio:.0%} → 서식 기반"
        )
        return Mode.LAYOUT, reason, stats

    reason = (
        f"줄 끝 문장부호 {stats.terminator_ratio:.0%} · "
        f"들여쓰기 신호 약함(2칸 {stats.lead2_ratio:.0%}) → 문장부호 기반"
    )
    return Mode.PUNCT, reason, stats


def _segment_layout(lines: list[str], opts: SegmentOptions) -> list[Para]:
    paras: list[Para] = []
    cur: Para | None = None

    def flush() -> None:
        nonlocal cur
        if cur is not None and cur.lines:
            paras.append(cur)
        cur = None

    for idx, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        if not stripped:
            flush()
            continue
        lead = lead_spaces(raw)
        is_section = opts.slash_section and stripped.startswith("///")
        is_title = opts.preserve_titles and lead >= opts.layout_title_indent

        if is_section or is_title:
            flush()
            kind = "section" if is_section else "title"
            paras.append(Para([stripped], [idx], kind))
        elif lead >= opts.layout_para_indent:
            flush()
            cur = Para([stripped], [idx])
        elif cur is None:
            cur = Para([stripped], [idx])
        else:
            cur.lines.append(stripped)
            cur.src_lines.append(idx)

    flush()
    return paras


def _find_matching_opener(text: str, opener: str, closer: str) -> int | None:
    """`text` 끝의 닫는 괄호에 대응하는 여는 괄호 위치를 뒤에서부터 찾는다."""
    depth = 0
    for idx in range(len(text) - 1, -1, -1):
        ch = text[idx]
        if ch == closer:
            depth += 1
        elif ch == opener:
            depth -= 1
            if depth == 0:
                return idx
    return None


def _ends_with_sentence_punct(text: str) -> bool:
    """문장 종결부호(또는 종결부호 + 닫는 인용부호)로 끝나는지 확인한다."""
    stripped = text.rstrip()
    if not stripped:
        return False
    if stripped[-1] in _SENTENCE_END:
        return True
    if stripped[-1] in _QUOTE_CLOSERS:
        inner = stripped[:-1].rstrip()
        return bool(inner) and inner[-1] in _SENTENCE_END
    return False


def _bracket_end_kind(text: str) -> str:
    """닫는 괄호로 끝난 줄을 `inline` / `block` / `sentence`로 분류한다."""
    closer = text[-1]
    opener = _BRACKET_OPENERS[closer]
    open_idx = _find_matching_opener(text, opener, closer)
    if open_idx is None:
        inner = text[:-1].rstrip()
        return "sentence" if _ends_with_sentence_punct(inner) else "block"
    inside = text[open_idx + 1 : -1].rstrip()
    if inside and _ends_with_sentence_punct(inside):
        return "sentence"
    before = text[:open_idx].rstrip()
    if not before:
        return "block"
    if _ends_with_sentence_punct(before):
        return "sentence"
    return "inline"


def _starts_with_continuation(nxt: str, *, allow_general: bool) -> bool:
    """다음 줄 첫머리가 쉼표나 확실한 조사·서술격·인용 어절인지 확인한다."""
    stripped = nxt.lstrip()
    if not stripped:
        return False
    if stripped.startswith(","):
        return True
    head = stripped.split(maxsplit=1)[0].rstrip(_HEAD_TRAIL)
    heads = _CONTINUATION_HEADS if allow_general else _QUOTATIVE_HEADS
    return head in heads


def _ends_block(stripped: str) -> bool:
    """통계 집계에서 문단/블록 끝 후보로 셀 만한 줄 끝인지 판단한다."""
    last = stripped[-1]
    if last in _SENTENCE_END or last in _QUOTE_CLOSERS:
        return True
    return last in _BRACKET_OPENERS and _bracket_end_kind(stripped) != "inline"


def _bracket_context(cur_lines: list[str]) -> str:
    """여러 줄에 걸쳐 열린 괄호가 닫혔을 때만 앞선 줄들을 최대 8줄까지 이어 맥락을 만든다."""
    last = cur_lines[-1]
    if len(cur_lines) <= 1 or not last or last[-1] not in _BRACKET_OPENERS:
        return last
    closer = last[-1]
    opener = _BRACKET_OPENERS[closer]
    if _find_matching_opener(last, opener, closer) is not None:
        return last
    parts = [last]
    for prev_line in reversed(cur_lines[:-1]):
        parts.append(prev_line)
        candidate = " ".join(reversed(parts))
        if _find_matching_opener(candidate, opener, closer) is not None:
            return candidate
        if len(parts) >= 8:
            break
    return last


def _display_width(text: str) -> int:
    """전각 문자를 2칸으로 계산한 줄 표시 폭."""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _estimate_wrap_width(lines: list[str]) -> int:
    """문서의 하드랩 기준 폭을 추정한다. 표본이 부족하면 0(미적용)."""
    all_w: list[int] = []
    cont_w: list[int] = []
    count = len(lines)
    for idx, raw in enumerate(lines):
        stripped = raw.strip()
        if not stripped:
            continue
        width = _display_width(stripped)
        all_w.append(width)
        nxt = lines[idx + 1].strip() if idx + 1 < count else ""
        if nxt and stripped[-1] not in _STOP_END:
            cont_w.append(width)
    if len(all_w) < _WRAP_MIN_LINES:
        return 0
    if len(cont_w) >= _WRAP_MIN_LINES:
        cont_w.sort()
        med = cont_w[len(cont_w) // 2]
        if med >= _WRAP_MIN_WIDTH:
            return med
    all_w.sort()
    p75 = all_w[int(len(all_w) * 0.75)]
    return p75 if p75 >= _WRAP_MIN_WIDTH else 0


def can_join(
    prev: str,
    nxt: str,
    next_indent: int,
    opts: SegmentOptions,
    *,
    wrap_width: int = 0,
    prev_width: int | None = None,
) -> bool:
    """문장부호 기반 모드에서 두 줄을 이어도 되는지 판단한다."""
    prev = prev.rstrip()
    if not prev:
        return False
    if next_indent > opts.punct_max_cont_indent:
        return False
    last = prev[-1]
    if last in _OPEN_END:
        return True
    if last in _SENTENCE_END:
        return False
    if _BLOCK_START.match(nxt):
        return False
    if last in _BRACKET_OPENERS:
        kind = _bracket_end_kind(prev)
        if kind == "inline":
            if _starts_with_continuation(nxt, allow_general=True):
                return True
            if wrap_width > 0:
                width = _display_width(prev) if prev_width is None else prev_width
                return width >= wrap_width * _WRAP_MARGIN_RATIO
            return True
        return _starts_with_continuation(nxt, allow_general=(kind == "block"))
    if last in _QUOTE_CLOSERS:
        return _starts_with_continuation(
            nxt, allow_general=not _ends_with_sentence_punct(prev)
        )
    return True


def _segment_punct(lines: list[str], opts: SegmentOptions) -> list[Para]:
    paras: list[Para] = []
    cur: Para | None = None
    wrap_width = _estimate_wrap_width(lines)

    def flush() -> None:
        nonlocal cur
        if cur is not None and cur.lines:
            paras.append(cur)
        cur = None

    for idx, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        if not stripped:
            flush()
            continue
        if opts.slash_section and stripped.startswith("///"):
            flush()
            paras.append(Para([stripped], [idx], "section"))
            continue
        if opts.preserve_titles and lead_spaces(raw) >= opts.layout_title_indent:
            flush()
            paras.append(Para([stripped], [idx], "title"))
            continue

        if cur is None:
            cur = Para([stripped], [idx])
            continue

        if can_join(
            _bracket_context(cur.lines),
            stripped,
            lead_spaces(raw),
            opts,
            wrap_width=wrap_width,
            prev_width=_display_width(cur.lines[-1]),
        ):
            cur.lines.append(stripped)
            cur.src_lines.append(idx)
        else:
            flush()
            cur = Para([stripped], [idx])

    flush()
    return paras


def segment(lines: list[str], mode: str, opts: SegmentOptions) -> Segmentation:
    """지정한 모드(또는 자동)로 줄을 문단으로 묶는다."""
    requested = Mode(mode)
    if requested is Mode.AUTO:
        mode_used, reason, stats = detect_mode(lines, opts)
    else:
        mode_used, stats = requested, analyze_lines(lines, opts)
        reason = f"{MODE_LABELS[mode_used.value]} 규칙을 직접 지정했습니다."

    if mode_used is Mode.LAYOUT:
        paras = _segment_layout(lines, opts)
    else:
        paras = _segment_punct(lines, opts)
    return Segmentation(paras, mode_used, reason, stats)
