"""용어집(시리즈별 고유어 누적 사전).

시리즈 표기 학습이 근거를 확보한 **고유어**를 `<프로그램 폴더>\\glossary\\<시리즈키>.txt`에
쌓고, 다음 실행(같은 시리즈)에서 접합 판정 근거로 다시 쓴다.

- 사람이 직접 편집해도 된다(한 줄에 `단어<TAB>품사`).
- `#`으로 시작하는 줄과 빈 줄은 무시한다.
- 저장 위치는 **프로그램 옆**이다(포터블). 쓸 수 없는 폴더면 조용히 다른 곳으로
  옮기지 않고 오류로 알린다 — 사용자가 어디에 쌓이는지 모르는 상태를 만들지 않는다.
- 시리즈 키는 이름 + 범위 + 실제 폴더 경로 해시다. 이름이 같은 다른 폴더
  (`A\\1권`, `B\\1권`)가 같은 파일을 공유하지 않는다.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import sys
from collections.abc import Callable, Iterable
from pathlib import Path

from .storage import FileLock, StorageError, atomic_write_text, file_sha256, file_stamp

GLOSSARY_NAME = "glossary.txt"
SERIES_DIR_NAME = "glossary"
DEFAULT_TAG = "NNG"
SCOPE_FILE_KEY = "file"
_INVALID_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_WHITESPACE = re.compile(r"\s+")
HEADER = (
    "# KiwiTrim 용어집 — 시리즈 표기 학습으로 확인된 단어\n"
    "# 형식: 단어<TAB>품사   (직접 편집해도 됩니다. '#'으로 시작하는 줄은 무시)\n"
)


class GlossaryError(RuntimeError):
    """용어집을 읽거나 저장하지 못했을 때(사용자에게 알려야 하는 실패)."""


def config_dir() -> Path:
    """설정 폴더. `KIWITRIM_HOME` > Windows `%APPDATA%` > `~/.config`.

    프로그램 폴더에 쓸 수 없을 때의 대체 위치가 아니라, **설정 파일**의 자리다.
    """
    override = os.environ.get("KIWITRIM_HOME")
    if override:
        return Path(override)
    base = os.environ.get("APPDATA") or os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    return root / "KiwiTrim"


def program_dir() -> Path:
    """프로그램 폴더. exe면 exe가 있는 폴더, 개발 실행이면 프로젝트 루트."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def _base_dir() -> Path:
    """용어집 기준 폴더. 테스트·이식 설치를 위해 `KIWITRIM_HOME`을 우선한다."""
    override = os.environ.get("KIWITRIM_HOME")
    return Path(override) if override else program_dir()


def default_path() -> Path:
    """이전 버전의 전역 용어집 경로(= 프로그램 폴더의 `glossary.txt`)."""
    return _base_dir() / GLOSSARY_NAME


def migrate_legacy(target: Path | None = None) -> bool:
    """이전 설정 폴더(`%APPDATA%`)의 용어집을 프로그램 폴더로 한 번 복사한다.

    **전역 용어집에만** 쓴다. 시리즈별 용어집으로 복사하면 다른 책의 고유어가
    섞이므로 `load_glossary`는 이 함수를 호출하지 않는다.
    """
    dest = target or default_path()
    if dest.is_file():
        return False
    legacy = config_dir() / GLOSSARY_NAME
    if legacy == dest or not legacy.is_file():
        return False
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(legacy, dest)
    except OSError:
        return False
    return True


def series_dir() -> Path:
    """시리즈별 용어집 폴더(`<프로그램 폴더>\\glossary`)."""
    return _base_dir() / SERIES_DIR_NAME


def sanitize_key(name: str) -> str:
    """폴더·파일 이름을 시리즈 키로 쓸 수 있게 정리한다.

    `책이름-작가이름` 같은 이름도 그대로 살리고, 파일시스템에 못 쓰는 문자만 바꾼다.
    """
    key = _INVALID_CHARS.sub("_", name or "").strip().strip(".")
    key = _WHITESPACE.sub(" ", key).strip()
    return key[:80] or "default"


def _canonical(folder: Path) -> str:
    """폴더의 정규 경로(대소문자 무시). 심볼릭 링크·상대경로 차이를 흡수한다."""
    try:
        resolved = folder.resolve()
    except OSError:
        resolved = folder.absolute()
    return os.path.normcase(str(resolved))


def series_key(src: Path, scope: str = "folder") -> str:
    """시리즈 키 = 읽기 좋은 이름 + (범위, 실제 폴더) 해시.

    이름만 쓰면 `A\\1권`과 `B\\1권`, 같은 폴더의 `Vol  1.txt`와 `Vol 1.txt`가
    같은 파일을 공유한다. 해시를 붙여 서로 다른 시리즈를 분리한다.
    """
    if scope == SCOPE_FILE_KEY:
        base = sanitize_key(src.stem)
        seed = f"{scope}|{_canonical(src.parent)}|{src.name.casefold()}"
    else:
        base = sanitize_key(src.parent.name)
        seed = f"{scope}|{_canonical(src.parent)}"
    digest = hashlib.sha1(seed.encode("utf-8", "surrogatepass")).hexdigest()[:8]
    return f"{base}-{digest}"


def series_path(src: Path, scope: str = "folder") -> Path:
    """범위 옵션에 따른 시리즈 용어집 경로.

    - `file` → 파일명(확장자 제외) + 해시
    - 그 외(폴더·하위 포함) → 폴더명 + 해시
    """
    return series_dir() / f"{series_key(src, scope)}.txt"


def legacy_path() -> Path:
    """이전 버전의 전역 용어집 — 읽기 전용 공통 근거로만 사용한다."""
    return default_path()


def _parse(text: str) -> dict[str, str]:
    """용어집 텍스트를 {단어: 품사}로 읽는다."""
    words: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        word, _, tag = line.partition("\t")
        word = word.strip()
        if not word:
            continue
        words[word] = tag.strip() or DEFAULT_TAG
    return words


def read_glossary(path: Path | None = None) -> dict[str, str]:
    """용어집을 읽어 {단어: 품사} 로 돌려준다. 없거나 깨져도 예외를 내지 않는다(근거용)."""
    target = path or default_path()
    try:
        return _parse(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return {}


def _read_for_update(target: Path) -> tuple[dict[str, str], str | None]:
    """갱신용 읽기. (단어, 읽은 내용의 sha256).

    없는 파일은 빈 사전, **읽을 수 없는 파일은 오류**다.
    """
    if not target.exists():
        return {}, None
    try:
        data = target.read_bytes()
        text = data.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise GlossaryError(
            f"용어집을 읽지 못했습니다({target}): {exc}. "
            "파일을 고치거나 백업한 뒤 다시 시도해 주세요."
        ) from exc
    return _parse(text), hashlib.sha256(data).hexdigest()


def _write_unlocked(
    words: dict[str, str],
    target: Path,
    *,
    replace: bool = True,
    verify: Callable[[], None] | None = None,
) -> None:
    """잠금을 이미 잡은 상태에서 용어집을 원자적으로 저장한다."""
    body = "".join(f"{word}\t{tag}\n" for word, tag in sorted(words.items()) if word)
    try:
        atomic_write_text(target, HEADER + body, replace=replace, verify=verify)
    except (StorageError, OSError) as exc:
        raise GlossaryError(
            f"용어집을 저장하지 못했습니다({target}): {exc}. "
            "프로그램 폴더에 쓸 수 있는지 확인해 주세요."
        ) from exc


def _write_checked(
    current: dict[str, str],
    target: Path,
    stamp: tuple[int, int] | None,
    digest: str | None = None,
) -> None:
    """읽은 뒤에 파일이 바뀌었으면 쓰지 않는다.

    다른 편집기·동기화 클라이언트가 만든/바꿔 놓은 용어집을 모르는 사이에
    덮어쓰지 않도록, 읽을 때의 지문(크기·시각)과 **내용 해시**를 모두 본다.
    파일이 없었다면 `replace=False`(원자적 발행)로 경쟁에서도 덮어쓰지 않는다.
    """
    if file_stamp(target) != stamp:
        raise GlossaryError(
            f"용어집이 그 사이에 바뀌었습니다({target}). 잠시 뒤 다시 시도해 주세요."
        )
    if stamp is None or digest is None:
        _write_unlocked(current, target, replace=stamp is not None)
        return

    def _verify() -> None:
        # 임시 파일을 다 쓴 뒤, 교체 **직전**에 다시 확인한다(같은 크기·시각 변경 포함).
        if file_sha256(target) != digest:
            raise GlossaryError(
                f"용어집이 저장 직전에 바뀌었습니다({target}). 잠시 뒤 다시 시도해 주세요."
            )

    _write_unlocked(current, target, replace=True, verify=_verify)


@contextlib.contextmanager
def _locked(target: Path):
    """파일 잠금을 잡고, 잡지 못하면 사용자에게 보여 줄 오류로 바꿔 준다."""
    try:
        with FileLock(target):
            yield
    except StorageError as exc:
        raise GlossaryError(f"용어집을 잠그지 못했습니다({target}): {exc}") from exc


def write_glossary(words: dict[str, str], path: Path | None = None) -> None:
    """용어집 전체를 원자적으로 저장한다. 실패하면 `GlossaryError`.

    덮어쓰기 전에 **읽은 시점의 지문과 내용 해시**를 확인한다(다른 편집기·동기화 대비).
    """
    target = path or default_path()
    with _locked(target):
        stamp = file_stamp(target)
        _current, digest = _read_for_update(target)
        _write_checked(words, target, stamp, digest)


def merge_glossary(
    new_words: Iterable[str],
    path: Path | None = None,
    tag: str = DEFAULT_TAG,
) -> tuple[int, int]:
    """새 단어를 기존 용어집에 합친다. (추가된 수, 전체 수)를 돌려준다.

    읽기-수정-쓰기 구간을 파일 잠금으로 직렬화해, 두 인스턴스가 동시에
    갱신해도 한쪽이 사라지지 않게 한다.
    """
    target = path or default_path()
    with _locked(target):
        stamp = file_stamp(target)
        current, digest = _read_for_update(target)
        before = len(current)
        for word in new_words:
            word = word.strip()
            if word:
                current.setdefault(word, tag)
        added = len(current) - before
        if added:
            _write_checked(current, target, stamp, digest)
        return added, len(current)


def import_series_glossary(source: Path, target: Path) -> tuple[int, int]:
    """이전 이름의 시리즈 용어집을 **비파괴적으로** 현재 시리즈 용어집에 합친다.

    원본 파일은 건드리지 않는다(사용자가 직접 만든 편집을 보존한다).
    읽을 수 없는 파일은 빈 것으로 보지 않고 오류로 알린다.
    """
    if not source.is_file():
        raise GlossaryError(f"가져올 용어집이 없습니다: {source}")
    incoming, _source_digest = _read_for_update(source)
    with _locked(target):
        stamp = file_stamp(target)
        current, digest = _read_for_update(target)
        before = len(current)
        for word, tag in incoming.items():
            current.setdefault(word, tag)
        added = len(current) - before
        if added:
            _write_checked(current, target, stamp, digest)
        return added, len(current)


def prune_glossary(
    drop: Iterable[str],
    path: Path | None = None,
) -> int:
    """일반어 사전으로 옮겨간 단어를 용어집에서 뺀다(제거한 수).

    용어집은 고유어 전담, 일반어는 사전 전담으로 역할을 분리한다.
    """
    targets = {word for word in drop if word}
    target = path or default_path()
    with _locked(target):
        stamp = file_stamp(target)
        current, digest = _read_for_update(target)
        kept = {word: tag for word, tag in current.items() if word not in targets}
        removed = len(current) - len(kept)
        if removed:
            _write_checked(kept, target, stamp, digest)
        return removed
