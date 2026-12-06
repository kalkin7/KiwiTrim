"""일반어 사전(우리말샘 내려받기) 지원.

우리말샘 전체 내려받기 ZIP(XML)에서 **명사 표제어**만 뽑아 한 줄 한 단어 목록으로 저장하고,
그 목록을 접합 판정의 보조 근거로 쓴다.

설계 원칙
- 사전을 Kiwi 전역 사전에 **주입하지 않는다.** 주입하면 다른 접합점 판정이 흔들린다(실측).
- 사전 단어는 "책에 한 번이라도 등장 + 사전에 명사로 등재"일 때만 코퍼스 2회 근거와 동등하게 취급한다.
- 라이선스: 우리말샘 데이터는 CC BY-SA 2.0 KR(`NOTICE_urimalsaem.txt` 참고). slim은 첫 실행에 GitHub 릴리스에서 받아 설치하고, full·개발 실행은 포함된 자산을 쓴다.
"""

from __future__ import annotations

import gzip
import json
import os
import re
import sys
import zipfile
import zlib
from collections.abc import Callable, Iterable
from pathlib import Path

from .download import DownloadError, download_file
from .storage import atomic_write_text

LEXICON_NAME = "urimalsaem_nouns.txt"
BUNDLE_NAME = "urimalsaem_nouns.txt.gz"
BUNDLE_META = "urimalsaem_nouns.json"

# 첫 실행에 내려받는 배포 위치: GitHub 릴리스 자산(항상 최신을 가리키는 고정 URL)
GITHUB_REPO = "kalkin7/KiwiTrim"
DEFAULT_ASSET_URL = (
    f"https://github.com/{GITHUB_REPO}/releases/latest/download/{BUNDLE_NAME}"
)
# 릴리스 자산의 고정 sha256. 자산을 새로 올리면 이 값도 함께 갱신한다.
DEFAULT_ASSET_SHA256 = (
    "1dcf56fc797c1aa89527a4366b860077c1d9ba1264caf8e810c6b452c49278b7"
)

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
    (`build.ps1 -Variant full`의 `--add-data "$lexicon;kiwitrim/assets"` 결과).
    slim 빌드에는 이 파일이 없고, 대신 첫 실행에 내려받아 `program_asset_path()`에 둔다.
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        frozen = Path(meipass) / "kiwitrim" / "assets" / BUNDLE_NAME
        if frozen.is_file():
            return frozen
        legacy = Path(meipass) / "assets" / BUNDLE_NAME
        if legacy.is_file():
            return legacy
        if frozen.parent.is_dir():
            return frozen
        return legacy
    return Path(__file__).resolve().parent.parent / "assets" / BUNDLE_NAME


def asset_url() -> str:
    """사전을 내려받을 URL. `KIWITRIM_LEXICON_URL`로 바꿀 수 있다(테스트·미러용)."""
    override = os.environ.get("KIWITRIM_LEXICON_URL", "").strip()
    return override or DEFAULT_ASSET_URL


def asset_sha256() -> str:
    """기대하는 사전 자산의 sha256. `KIWITRIM_LEXICON_SHA256`로 바꿀 수 있다."""
    override = os.environ.get("KIWITRIM_LEXICON_SHA256", "").strip().lower()
    return override or DEFAULT_ASSET_SHA256


def program_asset_path() -> Path:
    """프로그램(exe) 옆에 설치되는 사전 경로 — 첫 실행 다운로드의 기본 위치."""
    from .glossary import program_dir

    return program_dir() / BUNDLE_NAME


def user_asset_path() -> Path:
    """프로그램 폴더에 쓸 수 없을 때의 사전 경로(설정 폴더)."""
    from .glossary import config_dir

    return config_dir() / BUNDLE_NAME


def installed_asset_path() -> Path | None:
    """이미 설치된 사전 파일(프로그램 폴더 우선, 다음 사용자 폴더)."""
    for candidate in (program_asset_path(), user_asset_path()):
        if candidate.is_file():
            return candidate
    return None


def install_dir() -> Path:
    """사전을 설치할 폴더. 프로그램 폴더 우선, 쓸 수 없으면 설정 폴더."""
    from .glossary import config_dir, program_dir
    from .storage import is_writable_dir

    program = program_dir()
    return program if is_writable_dir(program) else config_dir()


def ensure_asset(
    progress: Callable[[str, float], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    *,
    force: bool = False,
) -> Path:
    """사전이 없으면 GitHub 릴리스에서 받아 설치한다(`force=True`면 다시 내려받는다).

    실패하면 `DownloadError` — 호출자(첫 실행 UI)가 안내하고 앱은 사전 없이 계속 동작한다.
    """
    if not force:
        existing = installed_asset_path()
        if existing is not None and _read_archive(existing):
            return existing
    target = install_dir() / BUNDLE_NAME
    download_file(
        asset_url(),
        target,
        sha256=asset_sha256(),
        progress=progress,
        cancelled=cancelled,
        label="일반어 사전",
    )
    _ARCHIVE_CACHE.pop(target, None)
    if not _read_archive(target):
        raise DownloadError("내려받은 일반어 사전을 읽을 수 없습니다(형식 오류).")
    return target


def _read_archive(path: Path) -> frozenset[str]:
    """gzip 사전을 읽는다(파일 서명 기준 캐시). 손상된 파일은 빈 집합."""
    try:
        info = path.stat()
    except OSError:
        return frozenset()
    stamp = (info.st_size, info.st_mtime_ns)
    cached = _ARCHIVE_CACHE.get(path)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    try:
        with gzip.open(path, "rb") as handle:
            data = handle.read()
        words = parse_words(data.decode("utf-8", errors="replace"))
    except (OSError, EOFError, zlib.error):
        return frozenset()
    _ARCHIVE_CACHE[path] = (stamp, words)
    return words


def parse_words(text: str) -> frozenset[str]:
    """한 줄 한 단어 목록을 집합으로 바꾼다.

    - `#`으로 시작하는 줄은 주석으로 건너뛴다.
    - 한 줄에 여러 조각이 있으면 형식이 깨진 줄로 보고 건너뛴다(한 줄 = 한 단어 계약).
    - 한글 2자 이상만 받는다.
    """
    words: set[str] = set()
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if len(stripped.split()) != 1:
            continue
        if _HANGUL.match(stripped):
            words.add(stripped)
    return frozenset(words)


def load_bundled(bundled: Path | None = None) -> frozenset[str]:
    """**포함된** 사전만 직접 읽는다(사용자 목록·변환본을 거치지 않는다).

    자체 점검·재현성 확인용이다. 실제 실행은 `load_available`을 쓴다.
    """
    return _read_archive(bundled or bundled_path())


def bundled_meta_path(bundled: Path | None = None) -> Path:
    """포함된 사전의 요약 정보 파일(개수·해시·출처)."""
    return (bundled or bundled_path()).with_name(BUNDLE_META)


def bundled_info(bundled: Path | None = None) -> dict[str, object]:
    """포함된 사전의 요약 정보. 없거나 깨지면 빈 dict."""
    try:
        raw = json.loads(bundled_meta_path(bundled).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def bundled_count(bundled: Path | None = None) -> int | None:
    """사전을 펼치지 않고 개수를 얻는다(UI 상태 표시용)."""
    value = bundled_info(bundled).get("words")
    return value if isinstance(value, int) and value >= 0 else None


def describe_available(
    explicit: str = "",
    bundled: Path | None = None,
) -> tuple[str, int | None]:
    """어떤 사전을 쓸지 **읽지 않고** 알려준다(시작 시 비용 없음).

    실제 단어 집합은 학습을 실행할 때 `load_available`이 읽는다.
    """
    target = explicit.strip()
    if target and Path(target).is_file():
        cached = _CACHE.get(Path(target))
        return f"사용자 지정 · {Path(target).name}", len(cached[1]) if cached else None
    converted = default_path()
    if converted.is_file():
        cached = _CACHE.get(converted)
        return f"내려받기 변환 · {converted.name}", len(cached[1]) if cached else None
    installed = installed_asset_path()
    if installed is not None and installed != bundled:
        cached = _ARCHIVE_CACHE.get(installed)
        where = "프로그램 폴더" if installed == program_asset_path() else "사용자 폴더"
        return f"설치된 사전 · {where}", len(cached[1]) if cached else None
    archive = bundled if bundled is not None else bundled_path()
    if archive.is_file():
        return "포함된 사전", bundled_count(bundled)
    return "없음", 0


def load_available(
    explicit: str = "",
    bundled: Path | None = None,
) -> tuple[frozenset[str], str]:
    """쓸 수 있는 사전을 고른다.

    순서: 사용자 지정 → 사용자 변환본 → **설치된 사전**(프로그램/사용자 폴더)
    → 포함된 사전(개발·full 빌드). 네트워크는 쓰지 않는다(다운로드는 `ensure_asset`).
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
    installed = installed_asset_path()
    if installed is not None and installed != bundled:
        words = _read_archive(installed)
        if words:
            where = "프로그램 폴더" if installed == program_asset_path() else "사용자 폴더"
            return words, f"설치된 사전 · {where}"
    archive = bundled if bundled is not None else bundled_path()
    words = _read_archive(archive)
    if words:
        return words, "포함된 사전"
    if archive.is_file():
        return frozenset(), "포함된 사전 손상"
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
    """명사 목록을 정렬해 저장하고 개수를 돌려준다(개행은 항상 LF)."""
    ordered = sorted(set(words))
    atomic_write_text(path, "\n".join(ordered) + "\n")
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
_ARCHIVE_CACHE: dict[Path, tuple[tuple[int, int], frozenset[str]]] = {}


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
        words = parse_words(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return frozenset()
    _CACHE[target] = (stamp, words)
    return words


def clear_cache() -> None:
    _CACHE.clear()
    _ARCHIVE_CACHE.clear()
