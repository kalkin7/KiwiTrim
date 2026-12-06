"""core 모듈 테스트.

pytest가 있으면 `python -m pytest tests` 로, 없으면
`python tests/test_core.py` 로 실행한다.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kiwitrim.core.cleaner import (
    OUTPUT_OVERWRITE,
    CleanOptions,
    clean_text,
    process_file,
    resolve_out_path,
)
from kiwitrim.core.encoding import (
    CRLF,
    ENCODING_CP949,
    ENCODING_UTF8,
    decode_bytes,
    encode_text,
    resolve_newline,
)
from kiwitrim.core.glue import GlueEngine, GlueMode
from kiwitrim.core.segment import Mode, SegmentOptions, can_join, detect_mode, segment
from kiwitrim.core.storage import list_backups, make_backup, restore_backup

SAMPLE = ROOT / "00_구출대_변환전.txt"
LEGACY_SCRIPT = ROOT / "kiwi_txt_cleaner.py"


def _engine(mode: str = GlueMode.SPACE.value) -> GlueEngine:
    engine = GlueEngine(mode)
    engine.warmup()
    return engine


# ------------------------------------------------------------------ encoding
def test_decode_detects_cp949_and_utf8() -> None:
    cp949 = "가나다".encode("cp949")
    utf8 = "가나다".encode()
    assert decode_bytes(cp949).encoding == ENCODING_CP949
    assert decode_bytes(utf8).encoding == "utf-8"
    assert decode_bytes(b"").text == ""


def test_decode_keeps_bom_flag() -> None:
    decoded = decode_bytes(b"\xef\xbb\xbf\xea\xb0\x80")
    assert decoded.encoding == "utf-8-sig"
    assert decoded.had_bom is True
    assert decoded.text == "가"


def test_encode_crlf_and_bom() -> None:
    assert encode_text("가\n나\n", "utf-8", CRLF) == "가\r\n나\r\n".encode()
    assert encode_text("가", "utf-8-sig", "lf").startswith(b"\xef\xbb\xbf")


def test_resolve_newline_same_keeps_source() -> None:
    decoded = decode_bytes("가\r\n나\r\n".encode())
    assert resolve_newline("same", decoded) == CRLF


# ------------------------------------------------------------------- segment
def test_detect_mode_prefers_layout_for_indented_file() -> None:
    lines = [
        "  첫 문단의 시작",
        " 이어지는 줄",
        " 또 이어지는 줄",
        "",
        "  둘째 문단",
        " 이어짐",
    ]
    mode, reason, stats = detect_mode(lines, SegmentOptions())
    assert mode is Mode.LAYOUT
    assert "서식" in reason
    assert stats.non_empty == 5


def test_layout_segments_join_continuation_lines() -> None:
    lines = ["  남", "자가 왔다.", "", "     시 한 줄"]
    seg = segment(lines, Mode.LAYOUT.value, SegmentOptions())
    assert len(seg.paragraphs) == 2
    assert seg.paragraphs[0].lines == ["남", "자가 왔다."]
    assert seg.paragraphs[1].kind == "title"


def test_punct_mode_joins_unfinished_lines() -> None:
    lines = ["그는 천천히 고개를", "들어 하늘을 보았다.", "그리고 웃었다."]
    seg = segment(lines, Mode.PUNCT.value, SegmentOptions())
    assert len(seg.paragraphs) == 2
    assert seg.paragraphs[0].lines == ["그는 천천히 고개를", "들어 하늘을 보았다."]
    assert seg.paragraphs[1].lines == ["그리고 웃었다."]


def test_can_join_respects_stop_end_and_indent() -> None:
    opts = SegmentOptions()
    assert can_join("문장이", "이어진다.", 0, opts) is True
    assert can_join("문장이 끝났다.", "다음 문장", 0, opts) is False
    assert can_join("계속", "들여쓰기", 3, opts) is False
    assert can_join("그가 말했다. “", "그래서", 0, opts) is True
    assert can_join('그가 말했다. "', "그래서", 0, opts) is False


# ------------------------------------------------------------------- cleaner
def test_clean_text_glues_with_space_mode() -> None:
    text = "  남\n자가 다가왔다.\n\n  다음 문단.\n"
    opts = CleanOptions(mode=Mode.LAYOUT.value, glue_mode=GlueMode.SPACE.value)
    result = clean_text(text, opts, _engine())
    assert result.text == "남 자가 다가왔다.\n\n다음 문단.\n"
    assert result.stats.space_joins == 1
    assert result.highlights


def test_clean_text_kiwi_mode_restores_spacing() -> None:
    text = "  그보다 더 적합한 곳에 남\n자가 다가온 것은 새벽녘이\n었다.\n"
    opts = CleanOptions(mode=Mode.LAYOUT.value, glue_mode=GlueMode.KIWI.value)
    result = clean_text(text, opts, _engine(GlueMode.KIWI.value))
    assert "남자가" in result.text
    assert "새벽녘이었다" in result.text
    assert result.stats.no_space_joins >= 1


def test_period_fix_inserts_space() -> None:
    opts = CleanOptions(mode=Mode.LAYOUT.value, glue_mode=GlueMode.SPACE.value)
    result = clean_text("  끝났다.그리고 다음.\n", opts, _engine())
    assert "끝났다. 그리고" in result.text
    assert result.stats.period_fixes >= 1


def test_resolve_out_path_modes() -> None:
    src = Path("C:/novels/책.txt")
    same = CleanOptions()
    assert resolve_out_path(src, same).name == "책-cleaned.txt"
    custom = CleanOptions(output_mode="custom_dir", out_dir="C:/out", suffix="_정리")
    resolved = resolve_out_path(src, custom)
    assert resolved.name == "책_정리.txt"
    assert resolved.parent.as_posix().endswith("/out")
    assert resolve_out_path(src, CleanOptions(output_mode=OUTPUT_OVERWRITE)) == src


# ------------------------------------------------------------------- storage
def test_backup_rotation_and_restore() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "a.txt"
        target.write_text("v1", encoding="utf-8")
        first = make_backup(target)
        assert first.name == "a.txt.bak"
        target.write_text("v2", encoding="utf-8")
        second = make_backup(target)
        assert second.name == "a.txt.bak.1"
        assert len(list_backups(target)) == 2
        restore_backup(first, target)
        assert target.read_text(encoding="utf-8") == "v1"
        assert (Path(tmp) / "a.txt.before-restore").exists()


# -------------------------------------------------------------------- golden
def test_golden_matches_legacy_script() -> None:
    """모드 A + 동일 옵션이면 기존 CLI 스크립트와 바이트 단위로 같아야 한다."""
    if not SAMPLE.exists() or not LEGACY_SCRIPT.exists():
        print("  (건너뜀: 샘플 또는 기존 스크립트 없음)")
        return

    with tempfile.TemporaryDirectory() as tmp:
        legacy_dir = Path(tmp) / "legacy"
        legacy_dir.mkdir()
        completed = subprocess.run(
            [
                sys.executable,
                str(LEGACY_SCRIPT),
                str(SAMPLE),
                "--out-dir",
                str(legacy_dir),
                "--no-backup",
            ],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        assert completed.returncode == 0, completed.stderr
        legacy_bytes = (legacy_dir / f"{SAMPLE.stem}-cleaned.txt").read_bytes()

        ours_dir = Path(tmp) / "ours"
        ours_dir.mkdir()
        opts = CleanOptions(
            mode=Mode.LAYOUT.value,
            glue_mode=GlueMode.KIWI.value,
            out_encoding=ENCODING_UTF8,
            out_newline="same",
            output_mode="custom_dir",
            out_dir=str(ours_dir),
            backup=False,
        )
        result = process_file(SAMPLE, opts, _engine(GlueMode.KIWI.value), write=True)
        assert result.status == "ok", result.message
        assert result.out_path is not None
        ours_bytes = Path(result.out_path).read_bytes()

        if ours_bytes != legacy_bytes:
            raise AssertionError(
                f"기존 스크립트와 결과가 다릅니다 "
                f"(legacy {len(legacy_bytes)}B / ours {len(ours_bytes)}B)\n"
                f"legacy head: {legacy_bytes[:120]!r}\n"
                f"ours head:   {ours_bytes[:120]!r}"
            )


def test_sample_auto_mode_is_layout() -> None:
    if not SAMPLE.exists():
        print("  (건너뜀: 샘플 없음)")
        return
    decoded = decode_bytes(SAMPLE.read_bytes())
    mode, _reason, _stats = detect_mode(decoded.text.splitlines(), SegmentOptions())
    assert mode is Mode.LAYOUT


def test_missing_model_falls_back_without_crashing() -> None:
    """모델이 없으면 프로세스 크래시(0xC0000374) 대신 공백 모드로 물러나야 한다."""
    fake = types.ModuleType("kiwipiepy_model")
    empty = tempfile.mkdtemp(prefix="kt_nomodel_")
    fake.get_model_path = lambda: empty  # type: ignore[attr-defined]
    original = sys.modules.get("kiwipiepy_model")
    sys.modules["kiwipiepy_model"] = fake
    try:
        engine = GlueEngine(GlueMode.KIWI.value)
        assert engine.warmup() is False
        assert engine.mode is GlueMode.SPACE
        assert "모델" in (engine.warmup_error or "")
        joined, flags = engine.glue(["남", "자가"])
        assert joined == "남 자가"
        assert flags == (True,)
    finally:
        if original is not None:
            sys.modules["kiwipiepy_model"] = original
        else:
            sys.modules.pop("kiwipiepy_model", None)


def run_all() -> int:
    tests = [(name, obj) for name, obj in sorted(globals().items()) if name.startswith("test_")]
    failures = 0
    for name, func in tests:
        try:
            func()
        except AssertionError as exc:
            failures += 1
            print(f"FAIL {name}: {exc}")
        except Exception as exc:  # noqa: BLE001 - 테스트 러너
            failures += 1
            print(f"ERROR {name}: {type(exc).__name__}: {exc}")
        else:
            print(f"ok   {name}")
    print(f"\n{len(tests) - failures}/{len(tests)} 통과")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(run_all())
