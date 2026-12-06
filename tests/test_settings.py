"""설정 저장/복원 — 이전 INI 이관, 타입 검증, 모르는 키 보존."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kiwitrim.core.settings import AppSettings, read_legacy_ini, settings_path


def test_bool_strings_are_parsed_correctly() -> None:
    """`bool("false") == True` 함정을 피한다."""
    settings = AppSettings.from_dict(
        {"slash_section": "false", "backup": "0", "trim_lines": "true"}
    )

    assert settings.slash_section is False
    assert settings.backup is False
    assert settings.trim_lines is True


def test_invalid_int_falls_back_to_default() -> None:
    settings = AppSettings.from_dict({"paragraph_blank": "많이"})

    assert settings.paragraph_blank == 1


def test_unknown_keys_are_preserved(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("KIWITRIM_HOME", str(tmp_path))
    settings_path().parent.mkdir(parents=True, exist_ok=True)
    settings_path().write_text(
        json.dumps({"mode": "layout", "future_option": {"a": 1}}), encoding="utf-8"
    )

    settings = AppSettings.load()
    assert settings.mode == "layout"
    settings.save()

    saved = json.loads(settings_path().read_text(encoding="utf-8"))
    assert saved["future_option"] == {"a": 1}
    assert saved["mode"] == "layout"


def test_legacy_ini_is_imported_when_json_is_missing(
    tmp_path: Path, monkeypatch
) -> None:
    """JSON이 없으면 이전 LuxuryTrim INI의 뜻이 분명한 값만 가져온다."""
    monkeypatch.setenv("KIWITRIM_HOME", str(tmp_path / "home"))
    ini = tmp_path / "LuxuryTrim.ini"
    ini.write_text(
        "[config]\nline=1\nback=1\ntrim=1\nslash=0\nDialog=1\nconv=0\ncoolpc=\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("KIWITRIM_LEGACY_INI", str(ini))

    settings = AppSettings.load()

    assert settings.trim_lines is True
    assert settings.slash_section is False  # slash=0
    assert settings.backup is True


def test_legacy_ini_is_read_only(tmp_path: Path) -> None:
    """이전 INI는 읽기만 한다(이전 설치 폴더를 건드리지 않는다)."""
    ini = tmp_path / "LuxuryTrim.ini"
    ini.write_text("[config]\nslash=1\n", encoding="utf-8")
    before = ini.read_bytes()

    assert read_legacy_ini(ini)["slash"] == "1"
    assert ini.read_bytes() == before


def test_broken_json_falls_back_to_defaults(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("KIWITRIM_HOME", str(tmp_path))
    settings_path().parent.mkdir(parents=True, exist_ok=True)
    settings_path().write_text("{not json", encoding="utf-8")

    assert AppSettings.load().mode == "auto"


def test_invalid_utf8_settings_do_not_abort_startup(
    tmp_path: Path, monkeypatch
) -> None:
    """읽을 수 없는 설정 파일(깨진 바이트)도 기본값으로 대체한다."""
    monkeypatch.setenv("KIWITRIM_HOME", str(tmp_path))
    settings_path().parent.mkdir(parents=True, exist_ok=True)
    settings_path().write_bytes(b"\xff\xfe\x00bad")

    assert AppSettings.load().mode == "auto"
