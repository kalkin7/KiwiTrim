"""용어집(누적 사용자 사전).

시리즈 표기 학습이 근거를 확보한 단어를 `%APPDATA%\\KiwiTrim\\glossary.txt`에 쌓고,
다음 실행(다른 책 포함)에서 Kiwi 사용자 사전으로 먼저 등록한다.

- 사람이 직접 편집해도 된다(한 줄에 `단어<TAB>품사`).
- `#`으로 시작하는 줄과 빈 줄은 무시한다.
- 같은 폴더의 다른 책에도 적용되므로, 한 번 확인된 표기는 반복해서 고치지 않는다.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import sys
from collections.abc import Iterable
from pathlib import Path

GLOSSARY_NAME = "glossary.txt"
SERIES_DIR_NAME = "glossary"
DEFAULT_TAG = "NNG"
_INVALID_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_WHITESPACE = re.compile(r"\s+")
HEADER = (
    "# KiwiTrim 용어집 — 시리즈 표기 학습으로 확인된 단어\n"
    "# 형식: 단어<TAB>품사   (직접 편집해도 됩니다. '#'으로 시작하는 줄은 무시)\n"
)


def config_dir() -> Path:
    """이전 버전의 설정 폴더(마이그레이션용)."""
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


def _is_writable(folder: Path) -> bool:
    """폴더에 파일을 만들 수 있는지 확인한다(Program Files 같은 읽기 전용 대비)."""
    probe = folder / ".kiwitrim_write_test"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe.write_text("", encoding="utf-8")
    except OSError:
        return False
    finally:
        with contextlib.suppress(OSError):
            probe.unlink(missing_ok=True)
    return True


def default_path() -> Path:
    """용어집 경로. **프로그램 폴더 우선**(포터블), 쓸 수 없을 때만 설정 폴더."""
    override = os.environ.get("KIWITRIM_HOME")
    if override:
        return Path(override) / GLOSSARY_NAME
    program = program_dir()
    if _is_writable(program):
        return program / GLOSSARY_NAME
    return config_dir() / GLOSSARY_NAME


def migrate_legacy(target: Path | None = None) -> bool:
    """이전 버전의 설정 폴더 용어집을 프로그램 폴더로 한 번 옮긴다."""
    dest = target or default_path()
    if dest.is_file():
        return False
    legacy = config_dir() / GLOSSARY_NAME
    if legacy == dest or not legacy.is_file():
        return False
    try:
        shutil.copy2(legacy, dest)
    except OSError:
        return False
    return True


def series_dir() -> Path:
    """시리즈별 용어집을 담을 폴더(`<프로그램 폴더>\\glossary`)."""
    override = os.environ.get("KIWITRIM_HOME")
    if override:
        return Path(override) / SERIES_DIR_NAME
    program = program_dir()
    base = program if _is_writable(program) else config_dir()
    return base / SERIES_DIR_NAME


def sanitize_key(name: str) -> str:
    """폴더·파일 이름을 시리즈 키로 쓸 수 있게 정리한다.

    `책이름-작가이름` 같은 이름도 그대로 살리고, 파일시스템에 못 쓰는 문자만 바꾼다.
    """
    key = _INVALID_CHARS.sub("_", name or "").strip().strip(".")
    key = _WHITESPACE.sub(" ", key).strip()
    return key[:80] or "default"


def series_path(src: Path, scope: str = "folder") -> Path:
    """범위 옵션에 따른 시리즈 용어집 경로.

    - `file` → 파일명(확장자 제외)
    - 그 외(폴더·하위 포함) → 폴더명
    """
    key = src.stem if scope == "file" else src.parent.name
    return series_dir() / f"{sanitize_key(key)}.txt"


def legacy_path() -> Path:
    """이전 버전의 전역 용어집 — 읽기 전용 공통 근거로만 사용한다."""
    return default_path()


def read_glossary(path: Path | None = None) -> dict[str, str]:
    """용어집을 읽어 {단어: 품사} 로 돌려준다. 없거나 깨져도 예외를 내지 않는다."""
    target = path or default_path()
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return {}
    words: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        word, _, tag = line.partition("\t")
        word = word.strip()
        if not word:
            continue
        words[word] = (tag.strip() or DEFAULT_TAG)
    return words


def write_glossary(words: dict[str, str], path: Path | None = None) -> None:
    """용어집을 정렬해 원자적으로 저장한다(실패는 조용히 무시)."""
    target = path or default_path()
    body = "".join(f"{word}\t{tag}\n" for word, tag in sorted(words.items()) if word)
    tmp = target.with_name(target.name + ".tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(HEADER + body, encoding="utf-8")
        os.replace(tmp, target)
    except OSError:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)


def merge_glossary(
    new_words: Iterable[str],
    path: Path | None = None,
    tag: str = DEFAULT_TAG,
) -> tuple[int, int]:
    """새 단어를 기존 용어집에 합친다. (추가된 수, 전체 수)를 돌려준다."""
    current = read_glossary(path)
    before = len(current)
    for word in new_words:
        word = word.strip()
        if word:
            current.setdefault(word, tag)
    added = len(current) - before
    if added:
        write_glossary(current, path)
    return added, len(current)


def prune_glossary(
    drop: Iterable[str],
    path: Path | None = None,
) -> int:
    """일반어 사전으로 옮겨간 단어를 용어집에서 뺀다(제거한 수).

    용어집은 고유어 전담, 일반어는 사전 전담으로 역할을 분리한다.
    """
    targets = {word for word in drop if word}
    current = read_glossary(path)
    kept = {word: tag for word, tag in current.items() if word not in targets}
    removed = len(current) - len(kept)
    if removed:
        write_glossary(kept, path)
    return removed
