"""일반어 사전(우리말샘 내려받기) 지원.

우리말샘 전체 내려받기 ZIP(XML)에서 **명사 표제어**만 뽑아 한 줄 한 단어 목록으로 저장하고,
그 목록을 접합 판정의 보조 근거로 쓴다.

설계 원칙
- 사전을 Kiwi 전역 사전에 **주입하지 않는다.** 주입하면 다른 접합점 판정이 흔들린다(실측).
- 사전 단어는 "책에 한 번이라도 등장 + 사전에 명사로 등재"일 때만 코퍼스 2회 근거와 동등하게 취급한다.
- 라이선스: 우리말샘 데이터는 CC BY-SA 2.0 KR. 파일은 사용자가 로컬에서 생성해 쓰는 것을 전제로 한다.
"""

from __future__ import annotations

import gzip
import re
import sys
import zipfile
from collections.abc import Callable, Iterable
from pathlib import Path

LEXICON_NAME = "urimalsaem_nouns.txt"
BUNDLE_NAME = "urimalsaem_nouns.txt.gz"

_ITEM = re.compile(r"<item>(.*?)</item>", re.DOTALL)
_WORDINFO = re.compile(r"<wordInfo>(.*?)</wordInfo>", re.DOTALL)
_SENSEINFO = re.compile(r"<senseInfo>(.*?)</senseInfo>", re.DOTALL)
_WORD = re.compile(r"<word><!\[CDATA\[(.*?)\]\]></word>", re.DOTALL)
_UNIT = re.compile(r"<word_unit>(.*?)</word_unit>", re.DOTALL)
_POS = re.compile(r"<pos>(.*?)</pos>", re.DOTALL)
_HANGUL = re.compile(r"^[가-힣]{2,}$")


def default_path(directory: Path | None = None) -> Path:
    """사용자가 만든 목록의 기본 저장 위치."""
    if directory is not None:
        return directory / LEXICON_NAME
    from .glossary import config_dir

    return config_dir() / LEXICON_NAME


def bundled_path() -> Path:
    """앱에 **포함된** 기본 명사 사전(gzip) 경로.

    개발 실행: `kiwitrim/assets/`, exe 실행: `_MEIPASS/kiwitrim/assets/`
    (`build.ps1`의 `--add-data "$assets;kiwitrim/assets"` 결과).
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        frozen = Path(meipass) / "kiwitrim" / "assets" / BUNDLE_NAME
        if frozen.is_file():
            return frozen
        return Path(meipass) / "assets" / BUNDLE_NAME
    return Path(__file__).resolve().parent.parent / "assets" / BUNDLE_NAME


def _read_archive(path: Path) -> frozenset[str]:
    try:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            return frozenset(handle.read().split())
    except (OSError, EOFError, UnicodeDecodeError):
        return frozenset()


def load_available(
    explicit: str = "",
    bundled: Path | None = None,
) -> tuple[frozenset[str], str]:
    """쓸 수 있는 사전을 고른다: 사용자 지정 → 사용자 변환본 → **포함된 사전**.

    돌려주는 값은 (단어 집합, 설명). 어느 것도 없으면 (빈 집합, "없음").
    """
    target = explicit.strip()
    if target:
        words = load(Path(target))
        if words:
            return words, f"사용자 지정 · {Path(target).name}"
    converted = default_path()
    if converted.is_file():
        words = load(converted)
        if words:
            return words, f"내려받기 변환 · {converted.name}"
    archive = bundled if bundled is not None else bundled_path()
    words = _read_archive(archive)
    if words:
        return words, "포함된 사전"
    return frozenset(), "없음"


def parse_entry(text: str) -> tuple[str, str] | None:
    """XML 한 덩어리에서 (정규화된 표제어, 품사) 를 뽑는다. 명사가 아니면 None."""
    item = _ITEM.search(text)
    if item is None:
        return None
    block = item.group(1)
    winfo = _WORDINFO.search(block)
    if winfo is None:
        return None
    body = winfo.group(1)
    word = _WORD.search(body)
    if word is None:
        return None
    unit = _UNIT.search(body)
    if unit is not None and unit.group(1).strip() != "어휘":
        return None
    sinfo = _SENSEINFO.search(block)
    if sinfo is None:
        return None
    pos = _POS.search(sinfo.group(1))
    if pos is None or "명사" not in pos.group(1):
        return None
    form = word.group(1).replace("-", "").replace("^", "").strip()
    if not _HANGUL.match(form):
        return None
    return form, pos.group(1).strip()


def extract_nouns(
    zip_path: Path,
    progress: Callable[[float], None] | None = None,
) -> set[str]:
    """우리말샘 내려받기 ZIP에서 명사 표제어 집합을 만든다."""
    words: set[str] = set()
    with zipfile.ZipFile(zip_path) as archive:
        names = sorted(name for name in archive.namelist() if name.lower().endswith(".xml"))
        total = len(names) or 1
        for index, name in enumerate(names, start=1):
            with archive.open(name) as raw:
                text = raw.read().decode("utf-8", errors="replace")
            for block in _ITEM.findall(text):
                parsed = parse_entry(f"<item>{block}</item>")
                if parsed is not None:
                    words.add(parsed[0])
            if progress is not None:
                progress(index / total)
    return words


def write_nouns(words: Iterable[str], path: Path) -> int:
    """명사 목록을 정렬해 저장하고 개수를 돌려준다."""
    ordered = sorted(set(words))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(ordered) + "\n", encoding="utf-8")
    tmp.replace(path)
    return len(ordered)


def build_from_zip(
    zip_path: Path,
    out_path: Path | None = None,
    progress: Callable[[float], None] | None = None,
) -> int:
    """ZIP → 명사 목록 파일. 만들어진 단어 개수를 돌려준다."""
    target = out_path or default_path()
    return write_nouns(extract_nouns(zip_path, progress), target)


_CACHE: dict[Path, tuple[float, frozenset[str]]] = {}


def load(path: Path | None = None) -> frozenset[str]:
    """명사 목록을 읽는다(수정 시각 기준 캐시). 없으면 빈 집합."""
    target = path or default_path()
    try:
        stamp = target.stat().st_mtime
    except OSError:
        return frozenset()
    cached = _CACHE.get(target)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    try:
        words = frozenset(target.read_text(encoding="utf-8").split())
    except (OSError, UnicodeDecodeError):
        return frozenset()
    _CACHE[target] = (stamp, words)
    return words


def clear_cache() -> None:
    _CACHE.clear()
