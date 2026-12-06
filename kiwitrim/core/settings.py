"""사용자 설정 저장/복원 (settings.json).

- 기본은 `%APPDATA%\\KiwiTrim\\settings.json`(또는 `KIWITRIM_HOME`).
- JSON이 없으면 이전 LuxuryTrim INI(`LuxuryTrim.ini`)를 **읽기만** 해서
  뜻이 분명한 항목만 가져온다(이전 사용자의 선택을 버리지 않는다).
- 모르는 키는 저장 시에도 보존한다(다른 버전이 쓴 설정을 지우지 않는다).
"""

from __future__ import annotations

import configparser
import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from .cleaner import CleanOptions
from .glossary import program_dir
from .storage import StorageError, atomic_write_text

APP_NAME = "KiwiTrim"
LEGACY_INI_NAME = "LuxuryTrim.ini"

# 이전 LuxuryTrim INI에서 뜻이 분명한 키만 옮긴다.
# (line/conv/Dialog/coolpc는 의미를 확정할 수 없어 가져오지 않는다.)
LEGACY_BOOL_MAP: dict[str, str] = {
    "trim": "trim_lines",
    "slash": "slash_section",
    "back": "backup",
}

_TRUTHY = frozenset({"1", "true", "yes", "on", "y", "t"})
_FALSY = frozenset({"0", "false", "no", "off", "n", "f", ""})


def config_dir() -> Path:
    """설정 폴더. `KIWITRIM_HOME` > Windows `%APPDATA%` > `~/.config` 순서."""
    override = os.environ.get("KIWITRIM_HOME")
    if override:
        return Path(override)
    base = os.environ.get("APPDATA") or os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    return root / APP_NAME


def settings_path() -> Path:
    return config_dir() / "settings.json"


def legacy_ini_path() -> Path:
    """이전 LuxuryTrim INI 위치(프로그램 폴더, 또는 `KIWITRIM_LEGACY_INI`)."""
    override = os.environ.get("KIWITRIM_LEGACY_INI")
    return Path(override) if override else program_dir() / LEGACY_INI_NAME


def _as_bool(value: object, default: bool) -> bool:
    """문자열 불리언을 제대로 해석한다(`bool("false") == True` 함정 제거)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in _TRUTHY:
            return True
        if text in _FALSY:
            return False
    return default


def _as_int(value: object, default: int) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def read_legacy_ini(path: Path | None = None) -> dict[str, str]:
    """이전 LuxuryTrim INI를 읽기 전용으로 읽는다(없거나 깨지면 빈 dict)."""
    target = path or legacy_ini_path()
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    try:
        with target.open("r", encoding="utf-8", errors="replace") as handle:
            parser.read_file(handle)
    except (OSError, configparser.Error):
        return {}
    if parser.has_section("config"):
        section: dict[str, str] = dict(parser.items("config"))
    else:
        section = dict(parser.defaults())
    return {key.strip().lower(): str(value).strip() for key, value in section.items()}


@dataclass
class AppSettings:
    """정리 옵션 + UI 상태."""

    # 정리 규칙
    mode: str = "auto"
    preserve_titles: bool = True
    slash_section: bool = True
    collapse_spaces: bool = True
    trim_lines: bool = True
    period_fix: bool = True
    paragraph_blank: int = 1
    glue_mode: str = "kiwi"
    learn_style: bool = False
    series_scope: str = "folder"
    lexicon_path: str = ""

    # 저장 규칙
    out_encoding: str = "same"
    out_newline: str = "same"
    output_mode: str = "same_dir"
    suffix: str = "-cleaned"
    out_dir: str = ""
    backup: bool = True
    include_subdirs: bool = True

    # Kiwi 엔진(런타임)
    runtime_source: str = "auto"
    runtime_path: str = ""
    kiwi_version: str = "0.23.1"

    # UI
    highlight_junctions: bool = True
    window_geometry: str = ""
    last_dir: str = ""
    # 첫 실행 다운로드(사전·엔진)를 한 번 물어본 뒤 다시 묻지 않는다
    first_run_done: bool = False

    def __post_init__(self) -> None:
        # 모르는 키(다른 버전이 쓴 값)를 보존하기 위한 자리. dataclass 필드가 아니다.
        self._unknown: dict[str, object] = {}

    def to_clean_options(self) -> CleanOptions:
        return CleanOptions(
            mode=self.mode,
            preserve_titles=self.preserve_titles,
            slash_section=self.slash_section,
            collapse_spaces=self.collapse_spaces,
            trim_lines=self.trim_lines,
            period_fix=self.period_fix,
            paragraph_blank=self.paragraph_blank,
            glue_mode=self.glue_mode,
            learn_style=self.learn_style,
            series_scope=self.series_scope,
            lexicon_path=self.lexicon_path,
            out_encoding=self.out_encoding,
            out_newline=self.out_newline,
            output_mode=self.output_mode,
            suffix=self.suffix,
            out_dir=self.out_dir,
            backup=self.backup,
        )

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        for key, value in self._unknown.items():
            data.setdefault(key, value)
        return data

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> AppSettings:
        """알 수 없는 키는 보존하고, 타입은 기본값 기준으로 검증한다."""
        settings = cls()
        known = {item.name for item in fields(cls)}
        settings._unknown = {key: value for key, value in raw.items() if key not in known}
        for item in fields(cls):
            if item.name not in raw:
                continue
            default = getattr(settings, item.name)
            value = raw[item.name]
            if isinstance(default, bool):
                setattr(settings, item.name, _as_bool(value, default))
            elif isinstance(default, int):
                setattr(settings, item.name, _as_int(value, default))
            else:
                setattr(settings, item.name, "" if value is None else str(value))
        return settings

    @classmethod
    def from_legacy(cls, raw: dict[str, str]) -> AppSettings:
        """이전 INI 값으로 기본 설정을 덮어쓴다(알려진 키만)."""
        settings = cls()
        for legacy_key, field_name in LEGACY_BOOL_MAP.items():
            if legacy_key in raw:
                default = getattr(settings, field_name)
                setattr(settings, field_name, _as_bool(raw[legacy_key], default))
        return settings

    @classmethod
    def load(cls) -> AppSettings:
        """설정 파일을 읽는다. 없으면 이전 INI를, 그것도 없으면 기본값을 쓴다."""
        path = settings_path()
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return cls.from_legacy(read_legacy_ini())
        except (OSError, ValueError):
            # UnicodeDecodeError는 ValueError다 — 깨진 설정 파일로 앱이 멈추면 안 된다.
            return cls()
        try:
            raw = json.loads(text)
        except ValueError:
            return cls()
        if not isinstance(raw, dict):
            return cls()
        return cls.from_dict(raw)

    def save(self) -> None:
        """설정을 저장한다. 실패해도 앱 동작은 계속되어야 하므로 예외를 삼킨다."""
        payload = json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
        try:
            atomic_write_text(settings_path(), payload)
        except StorageError:
            pass
