"""사용자 설정 저장/복원 (%APPDATA%\\KiwiTrim\\settings.json)."""

from __future__ import annotations

import contextlib
import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from .cleaner import CleanOptions

APP_NAME = "KiwiTrim"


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
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> AppSettings:
        """알 수 없는 키는 버리고, 타입은 기본값 기준으로 맞춘다."""
        settings = cls()
        for item in fields(cls):
            if item.name not in raw:
                continue
            default = getattr(settings, item.name)
            value = raw[item.name]
            if isinstance(default, bool):
                setattr(settings, item.name, bool(value))
            elif isinstance(default, int):
                with contextlib.suppress(TypeError, ValueError):
                    setattr(settings, item.name, int(value))  # type: ignore[arg-type]
            else:
                setattr(settings, item.name, "" if value is None else str(value))
        return settings

    @classmethod
    def load(cls) -> AppSettings:
        """설정 파일을 읽는다. 실패하면 기본값을 쓴다."""
        path = settings_path()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(raw, dict):
            return cls()
        return cls.from_dict(raw)

    def save(self) -> None:
        """설정을 저장한다. 실패해도 앱 동작은 계속되어야 하므로 예외를 삼킨다."""
        path = settings_path()
        tmp = path.with_name(path.name + ".tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(
                json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(tmp, path)
        except OSError:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)
