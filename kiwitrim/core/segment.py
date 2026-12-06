"""줄 목록을 '이어붙일 단위(문단)'로 분해한다.

두 가지 규칙을 지원한다.
  * LAYOUT  : 들여쓰기로 문단을 판별한다(원본 사이트 서식 유지 파일용).
  * PUNCT   : 줄 끝 문장부호로 판별한다(일반적인 하드랩 파일용).
  * AUTO    : 문서 통계를 보고 둘 중 하나를 고른다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

# 줄 끝이 이 문자면 문장이 끝난 것으로 본다.
_STOP_END = frozenset(
    {".", "!", "?", "…", "⋯", '"', "”", "’", ")", "」", "』", "】", ">", "]", "}"}
)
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
        if stripped[-1] in _STOP_END:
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


def can_join(prev: str, nxt: str, next_indent: int, opts: SegmentOptions) -> bool:
    """문장부호 기반 모드에서 두 줄을 이어도 되는지 판단한다."""
    if not prev:
        return False
    if next_indent > opts.punct_max_cont_indent:
        return False
    if prev[-1] in _OPEN_END:
        return True
    if prev[-1] in _STOP_END:
        return False
    return not _BLOCK_START.match(nxt)


def _segment_punct(lines: list[str], opts: SegmentOptions) -> list[Para]:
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

        if can_join(cur.lines[-1], stripped, lead_spaces(raw), opts):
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
