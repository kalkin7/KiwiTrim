"""core 모듈 테스트.

pytest가 있으면 `python -m pytest tests` 로, 없으면
`python tests/test_core.py` 로 실행한다.
"""

from __future__ import annotations

import hashlib
import os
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
    DestinationError,
    clean_text,
    destination_key,
    existing_destinations,
    plan_destinations,
    process_file,
    resolve_out_path,
    save_payload,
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
from kiwitrim.core.storage import (
    FileLock,
    StorageError,
    list_backups,
    make_backup,
    restore_backup,
)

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


def test_can_join_inline_brackets_and_quotes() -> None:
    opts = SegmentOptions()
    # 문장 안 괄호: 뒤따르는 조사·일반 어절과 모두 자연스럽게 이어진다
    assert can_join("마교의 비전(秘傳)", "을 이용하여", 0, opts) is True
    assert can_join("마교의 비전(秘傳)", "이 펼쳐졌다.", 0, opts) is True
    assert can_join("마교의 비전(秘傳)", "하나로 천하를", 0, opts) is True
    assert can_join("그때(삼 년 전)", "그는 아직 어렸다.", 0, opts) is True
    assert can_join("스킬 [파이어볼]", "을 시전했다.", 0, opts) is True
    assert can_join('"천마신공"(天魔神功)', "을 익혔다.", 0, opts) is True
    assert can_join("(1) 마교의 비전(秘傳)", "을 이용하여", 0, opts) is True

    # 문장 안 괄호라도 새 블록 시작이나 2칸 이상 들여쓰기에서는 끊는다
    assert can_join("마교의 비전(秘傳)", "“무서운 무공이다.”", 0, opts) is False
    assert can_join("마교의 비전(秘傳)", "을 이용하여", 2, opts) is False

    # 단독·문장 종결 괄호: 확실한 후속 어절일 때만 잇는다
    assert can_join("(3년 후)", "그는 돌아왔다.", 0, opts) is False
    assert can_join("(역주: 비전은 비밀 전수다.)", "그는 돌아왔다.", 0, opts) is False
    assert can_join("그는 웃었다. (물론 거짓이었다)", "그리고 떠났다.", 0, opts) is False
    assert can_join("그는 웃었다(사실 울고 싶었다.)", "그리고 떠났다.", 0, opts) is False
    assert can_join("[상태창]", "이름: 홍길동", 0, opts) is False
    assert can_join("<제1장 마교의 비전>", "어느 날 밤이었다.", 0, opts) is False
    assert can_join("((중첩 주석))", "그가 말했다.", 0, opts) is False
    assert can_join("[파이어볼]", "을 시전했다.", 0, opts) is True
    assert can_join("傳)", "을 이용하여", 0, opts) is True
    assert can_join("(역주: 설명이다.)", "은 열 냥을 꺼냈다.", 0, opts) is False

    # 닫는 인용부호: 확실한 후속 어절(종결부호 뒤는 인용/쉼표만)일 때만 잇는다
    assert can_join("「천마신공」", "을 익혔다.", 0, opts) is True
    assert can_join("『혈마전』", "에는 이렇게 적혀 있었다.", 0, opts) is True
    assert can_join('그가 말한 "비전"', "을 이용하여", 0, opts) is True
    assert can_join("그는 “정말이야?”", "라고 물었다.", 0, opts) is True
    assert can_join("‘설마 그럴 리가…’", "라고 생각했다.", 0, opts) is True
    assert can_join('"잠깐만"', "그가 손을 들었다.", 0, opts) is False
    assert can_join('"잠깐만"', "이 사람은 누구인가.", 0, opts) is False
    assert can_join('사람이야"', "철수가 고개를 끄덕였다.", 0, opts) is False
    assert can_join('"여기 있소."', "은 열 냥을 꺼냈다.", 0, opts) is False
    assert can_join("「천마신공」", "그가 검을 뽑았다.", 0, opts) is False


def test_punct_mode_multiline_brackets() -> None:
    opts = SegmentOptions()
    inline = segment(["마교의 비전(秘", "傳)", "을 이용하여"], Mode.PUNCT.value, opts)
    assert len(inline.paragraphs) == 1
    assert inline.paragraphs[0].lines == ["마교의 비전(秘", "傳)", "을 이용하여"]

    block = segment(["(역주: 긴 설명이", "여기서 끝난다)", "그는 돌아왔다."], Mode.PUNCT.value, opts)
    assert len(block.paragraphs) == 2
    assert block.paragraphs[0].lines == ["(역주: 긴 설명이", "여기서 끝난다)"]
    assert block.paragraphs[1].lines == ["그는 돌아왔다."]

    after_sentence = segment(
        ["그는 웃었다. (물론", "거짓이었다)", "그리고 떠났다."], Mode.PUNCT.value, opts
    )
    assert len(after_sentence.paragraphs) == 2
    assert after_sentence.paragraphs[0].lines == ["그는 웃었다. (물론", "거짓이었다)"]
    assert after_sentence.paragraphs[1].lines == ["그리고 떠났다."]


def test_clean_text_joins_hanja_paren_before_particle() -> None:
    opts = CleanOptions(mode=Mode.AUTO.value, glue_mode=GlueMode.KIWI.value)
    result = clean_text("마교의 비전(秘傳)\n을 이용하여\n", opts, _engine(GlueMode.KIWI.value))
    assert result.text == "마교의 비전(秘傳)을 이용하여\n"
    assert result.stats.paragraphs == 1
    assert result.stats.no_space_joins == 1


def test_punct_mode_preserves_short_bracket_lines_like_poems() -> None:
    opts = SegmentOptions()
    assert (
        can_join(
            "청산은은수초초(靑山隱隱水  )",
            "추진강남초목조(秋盡江南草木凋)",
            0,
            opts,
            wrap_width=73,
        )
        is False
    )
    assert can_join("마교의 비전(秘傳)", "을 이용하여", 0, opts, wrap_width=73) is True

    filler_a = "하지만 마교의 경우 깨달음을 얻고자 노력할 필요도 없이 막강한 내공만으로도"
    filler_b = "상대 고수들을 공격할 수 있고, 또 내공이 모자를 경우에도 문제 없이 사용한다."
    lines: list[str] = []
    for _ in range(13):
        lines.extend([filler_a, filler_b])
    lines.extend(
        [
            "",
            "청산은은수초초(靑山隱隱水  )",
            "추진강남초목조(秋盡江南草木凋)",
            "이십사교명월야(二十四橋明月夜)",
            "옥인하처교취소(玉人何處敎吹蕭)",
            "",
            "도 상대 고수들을 공격할 수 있고, 또 내공이 모자를 경우 마교의 비전(秘傳)",
            "을 이용하여 순간적으로 자신의 공력을 증폭하여 사용할 수 있었다.",
            "",
            "에 맞춰 그것을 기반으로 성장한 무공으로 대부분이 불가(佛家)나 도가(道家)",
            "계통의 무술들이 주종을 이뤘다.",
        ]
    )

    seg = segment(lines, Mode.PUNCT.value, opts)
    poem_paras = [p.lines for p in seg.paragraphs[-6:-2]]
    assert poem_paras == [
        ["청산은은수초초(靑山隱隱水  )"],
        ["추진강남초목조(秋盡江南草木凋)"],
        ["이십사교명월야(二十四橋明月夜)"],
        ["옥인하처교취소(玉人何處敎吹蕭)"],
    ]
    assert seg.paragraphs[-2].lines == [
        "도 상대 고수들을 공격할 수 있고, 또 내공이 모자를 경우 마교의 비전(秘傳)",
        "을 이용하여 순간적으로 자신의 공력을 증폭하여 사용할 수 있었다.",
    ]
    assert seg.paragraphs[-1].lines == [
        "에 맞춰 그것을 기반으로 성장한 무공으로 대부분이 불가(佛家)나 도가(道家)",
        "계통의 무술들이 주종을 이뤘다.",
    ]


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


# ------------------------------------------------------- 저장 경로 안전(사고 방지)
def _error_of(exc_type, func) -> str:
    """pytest 없이도 돌도록 예외 메시지를 꺼내는 도우미."""
    try:
        func()
    except exc_type as exc:
        return str(exc)
    raise AssertionError(f"{exc_type.__name__}가 발생하지 않았습니다")


def test_plan_destinations_rejects_output_that_is_another_input(
    tmp_path: Path,
) -> None:
    """A.txt의 정리본 이름이 B.txt(다른 입력)면 실행 전에 막는다."""
    first = tmp_path / "01권.txt"
    second = tmp_path / "01권-cleaned.txt"
    first.write_text("가\n", encoding="utf-8")
    second.write_text("나\n", encoding="utf-8")

    message = _error_of(
        DestinationError, lambda: plan_destinations([first, second], CleanOptions())
    )
    assert "다른 입력 파일" in message


def test_plan_destinations_rejects_duplicate_destinations(tmp_path: Path) -> None:
    """서로 다른 폴더의 같은 이름 파일이 한 저장 폴더로 몰리면 막는다."""
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    one = tmp_path / "A" / "01권.txt"
    two = tmp_path / "B" / "01권.txt"
    for path in (one, two):
        path.parent.mkdir(parents=True)
        path.write_text("가\n", encoding="utf-8")
    opts = CleanOptions(output_mode="custom_dir", out_dir=str(out_dir))

    message = _error_of(
        DestinationError, lambda: plan_destinations([one, two], opts)
    )
    assert "저장 경로가 같습니다" in message


def test_plan_destinations_rejects_empty_suffix(tmp_path: Path) -> None:
    """접미사가 비면 원본을 덮어쓰게 되므로 막는다."""
    src = tmp_path / "01권.txt"
    src.write_text("가\n", encoding="utf-8")

    message = _error_of(
        DestinationError,
        lambda: plan_destinations([src], CleanOptions(suffix="")),
    )
    assert "원본과 같습니다" in message


def test_plan_destinations_existing_needs_permission(tmp_path: Path) -> None:
    """이미 있는 정리본은 명시적 허용(allow_existing)이 있어야 진행한다."""
    src = tmp_path / "01권.txt"
    src.write_text("가\n", encoding="utf-8")
    (tmp_path / "01권-cleaned.txt").write_text("예전 결과\n", encoding="utf-8")

    _error_of(DestinationError, lambda: plan_destinations([src], CleanOptions()))
    assert existing_destinations([src], CleanOptions()) == [tmp_path / "01권-cleaned.txt"]
    planned = plan_destinations([src], CleanOptions(), allow_existing=True)
    assert planned[0].out_path.name == "01권-cleaned.txt"


def test_save_payload_rejects_stale_preview(tmp_path: Path) -> None:
    """미리보기 이후 원본이 바뀌었으면 저장하지 않는다."""
    src = tmp_path / "01권.txt"
    src.write_text("가\n", encoding="utf-8")
    opts = CleanOptions(output_mode=OUTPUT_OVERWRITE)
    stamp = (src.stat().st_size, src.stat().st_mtime_ns)
    src.write_text("가나\n", encoding="utf-8")

    message = _error_of(
        StorageError,
        lambda: save_payload(src, b"new", opts, stamp=stamp),
    )
    assert "바뀌었" in message
    assert src.read_text(encoding="utf-8") == "가나\n"


def test_save_payload_does_not_overwrite_existing_by_default(tmp_path: Path) -> None:
    src = tmp_path / "01권.txt"
    src.write_text("가\n", encoding="utf-8")
    target = tmp_path / "01권-cleaned.txt"
    target.write_text("예전\n", encoding="utf-8")

    _error_of(StorageError, lambda: save_payload(src, b"new", CleanOptions()))
    assert target.read_text(encoding="utf-8") == "예전\n"


def test_lossy_source_is_not_overwritten_in_place(tmp_path: Path) -> None:
    """손실 있는 디코드(깨진 바이트)는 원본 덮어쓰기를 거부한다."""
    src = tmp_path / "broken.txt"
    src.write_bytes(b"\xff\xfe\n")
    opts = CleanOptions(output_mode=OUTPUT_OVERWRITE)

    result = process_file(src, opts, _engine())

    assert result.status == "error"
    assert src.read_bytes() == b"\xff\xfe\n"  # 원본 그대로


def test_lossy_source_still_writes_a_new_file(tmp_path: Path) -> None:
    """원본을 건드리지 않는 출력이면 손실 경고만 달고 진행한다."""
    src = tmp_path / "broken.txt"
    src.write_bytes(b"\xff\xfe\n")

    result = process_file(src, CleanOptions(), _engine())

    assert result.status == "ok"
    assert result.lossy is True
    assert (tmp_path / "broken-cleaned.txt").exists()


def test_blank_zero_keeps_paragraph_boundary(tmp_path: Path) -> None:
    """빈 줄 0으로 두 번 돌려도 문단이 합쳐지지 않는다(멱등성)."""
    text = "  첫 문단입니다.\n  둘째 문단입니다.\n"
    opts = CleanOptions(
        mode=Mode.LAYOUT.value,
        glue_mode=GlueMode.SPACE.value,
        paragraph_blank=0,
    )
    engine = _engine()

    first = clean_text(text, opts, engine).text
    second = clean_text(first, opts, engine).text

    assert first == second
    assert first.count("\n") == 2


# ------------------------------------------------------------------- storage
def test_plan_destinations_rejects_path_like_suffix(tmp_path: Path) -> None:
    """접미사로 저장 폴더를 벗어나는 경로를 만들 수 없다."""
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    src = tmp_path / "01권.txt"
    src.write_text("가\n", encoding="utf-8")
    opts = CleanOptions(
        output_mode="custom_dir", out_dir=str(out_dir), suffix="/../../Other"
    )

    message = _error_of(DestinationError, lambda: plan_destinations([src], opts))
    assert "접미사" in message


def test_save_payload_requires_in_place_confirmation(tmp_path: Path) -> None:
    """원본과 같은 경로에 쓰려면 확인(경로 키)과 원본 지문이 모두 필요하다."""
    src = tmp_path / "01권.txt"
    src.write_text("가\n", encoding="utf-8")
    digest = hashlib.sha256(src.read_bytes()).hexdigest()
    opts = CleanOptions(output_mode=OUTPUT_OVERWRITE, backup=False)

    _error_of(StorageError, lambda: save_payload(src, b"new", opts))
    _error_of(
        StorageError,
        lambda: save_payload(
            src, b"new", opts, approved=destination_key(src), source_digest=None
        ),
    )
    saved = save_payload(
        src,
        b"new",
        opts,
        approved=destination_key(src),
        source_digest=digest,
    )

    assert saved == src
    assert src.read_bytes() == b"new"


def test_save_payload_detects_same_size_content_change(tmp_path: Path) -> None:
    """크기·수정시각이 같아도 내용이 바뀌면 저장하지 않는다(sha256 지문)."""
    src = tmp_path / "01권.txt"
    src.write_text("가나", encoding="utf-8")
    digest = hashlib.sha256(src.read_bytes()).hexdigest()
    stamp = (src.stat().st_size, src.stat().st_mtime_ns)
    src.write_text("다라", encoding="utf-8")
    os.utime(src, ns=(stamp[1], stamp[1]))  # mtime까지 되돌려 지문만 남긴다

    message = _error_of(
        StorageError,
        lambda: save_payload(
            src,
            b"new",
            CleanOptions(output_mode=OUTPUT_OVERWRITE),
            stamp=stamp,
            source_digest=digest,
            approved=destination_key(src),
        ),
    )
    assert "바뀌었" in message
    assert src.read_text(encoding="utf-8") == "다라"


def test_process_file_does_not_overwrite_existing_without_permission(
    tmp_path: Path,
) -> None:
    """저장 시점에도 기존 파일을 사용자 확인 없이 덮어쓰지 않는다."""
    src = tmp_path / "01권.txt"
    src.write_text("가\n", encoding="utf-8")
    target = tmp_path / "01권-cleaned.txt"
    target.write_text("예전\n", encoding="utf-8")

    result = process_file(src, CleanOptions(), _engine())

    assert result.status == "error"
    assert target.read_text(encoding="utf-8") == "예전\n"

    allowed = process_file(
        src, CleanOptions(), _engine(), approved=[destination_key(target)]
    )
    assert allowed.status == "ok"
    assert target.read_text(encoding="utf-8") != "예전\n"


def test_glossary_failure_does_not_lose_saved_text(
    tmp_path: Path, monkeypatch
) -> None:
    """용어집 저장이 실패해도 이미 저장한 텍스트를 실패로 되돌리지 않는다."""
    from kiwitrim.core import cleaner
    from kiwitrim.core.glossary import GlossaryError

    src = tmp_path / "01권.txt"
    src.write_text("가나\n", encoding="utf-8")

    def fake_record(engine, series, staged):
        staged.merge(series, {"천마신교"})
        return ["천마신교"]

    def boom(*_args, **_kwargs):
        raise GlossaryError("용어집을 잠그지 못했습니다")

    monkeypatch.setattr(cleaner, "_record_glossary", fake_record)
    monkeypatch.setattr(cleaner, "merge_glossary", boom)

    result = process_file(src, CleanOptions(learn_style=True), _engine())

    assert result.status == "ok"
    assert (tmp_path / "01권-cleaned.txt").exists()
    assert "잠그지" in result.message


def test_preview_does_not_mark_terms_harvested(tmp_path: Path) -> None:
    """미리보기는 수집 완료 표시를 남기지 않는다(나중 저장에서 다시 등재되게)."""
    from kiwitrim.core import cleaner
    from kiwitrim.core.corpus import clear_cache, corpus_for_scope

    clear_cache()
    folder = tmp_path / "book"
    folder.mkdir()
    src = folder / "01권.txt"
    src.write_text("머리 천마 꼬리\n", encoding="utf-8")
    engine = _engine()
    engine.set_corpus(None)

    cleaner._apply_style_corpus(
        src, CleanOptions(learn_style=True), engine, cleaner.GlossaryStaging(), persist=False
    )

    assert corpus_for_scope(src).terms_harvested is False


def test_set_mode_clears_cached_joins() -> None:
    """판정 방식을 바꾸면 캐시된 접합 결과를 쓰지 않는다."""
    engine = _engine()
    assert engine.glue(["가", "나"])[0] == "가 나"

    engine.set_mode(GlueMode.NOSPACE.value)

    assert engine.glue(["가", "나"])[0] == "가나"


def test_blank_zero_without_indent_keeps_boundary() -> None:
    """들여쓰기가 없는 원문이라도 빈 줄 0이면 문단 표시를 남긴다(2패스 동일)."""
    text = "첫 문단\n\n새 문단\n"
    opts = CleanOptions(
        mode=Mode.LAYOUT.value,
        glue_mode=GlueMode.SPACE.value,
        paragraph_blank=0,
    )
    engine = _engine()

    first = clean_text(text, opts, engine).text
    second = clean_text(first, opts, engine).text

    assert first == second
    assert first.startswith("  첫 문단")


def test_process_file_rejects_path_like_suffix(tmp_path: Path) -> None:
    """라이브러리 직접 호출도 경로를 벗어나는 접미사를 쓰지 못한다."""
    src = tmp_path / "01권.txt"
    src.write_text("가\n", encoding="utf-8")
    opts = CleanOptions(suffix="/../../Other")

    result = process_file(src, opts, _engine())

    assert result.status == "error"
    assert not (tmp_path / "Other.txt").exists()  # 폴더 밖으로 쓰지 않았다


def test_process_file_rejects_blank_suffix_in_place(tmp_path: Path) -> None:
    """접미사가 비어 원본을 덮어쓰게 되는 설정은 라이브러리에서도 거부한다."""
    src = tmp_path / "01권.txt"
    src.write_text("가나\n", encoding="utf-8")

    result = process_file(src, CleanOptions(suffix=""), _engine())

    assert result.status == "error"
    assert src.read_text(encoding="utf-8") == "가나\n"


def test_approval_is_per_destination(tmp_path: Path) -> None:
    """사용자가 확인한 경로만 덮어쓴다(나중에 생긴 다른 파일은 보호)."""
    first = tmp_path / "a.txt"
    second = tmp_path / "b.txt"
    first.write_text("가\n", encoding="utf-8")
    second.write_text("나\n", encoding="utf-8")
    approved = tmp_path / "a-cleaned.txt"
    approved.write_text("예전A\n", encoding="utf-8")

    ok = process_file(
        first,
        CleanOptions(),
        _engine(),
        approved=[destination_key(approved)],
    )
    assert ok.status == "ok"

    # 승인 목록에 없던 b-cleaned.txt가 나중에 생겨도 덮어쓰지 않는다.
    late = tmp_path / "b-cleaned.txt"
    late.write_text("예전B\n", encoding="utf-8")
    blocked = process_file(
        second, CleanOptions(), _engine(), approved=[destination_key(approved)]
    )

    assert blocked.status == "error"
    assert late.read_text(encoding="utf-8") == "예전B\n"


def test_commit_staged_applies_once_after_success(tmp_path: Path) -> None:
    """스테이징은 성공한 결과에서 한 번만 반영된다(중복 적용 없음)."""
    from kiwitrim.core.cleaner import GlossaryStaging, JobResult, commit_staged
    from kiwitrim.core.glossary import read_glossary

    series = tmp_path / "series.txt"
    staged = GlossaryStaging()
    staged.merge(series, {"천마신교"})
    result = JobResult(src=tmp_path / "x.txt", status="ok", staged=staged)

    assert commit_staged(result) == []
    assert read_glossary(series) == {"천마신교": "NNG"}
    assert commit_staged(result) == []  # 두 번째 호출은 아무것도 하지 않는다
    assert len(read_glossary(series)) == 1


def test_commit_staged_requires_success(tmp_path: Path) -> None:
    """실패한 결과의 스테이징은 반영하지 않는다."""
    from kiwitrim.core.cleaner import GlossaryStaging, JobResult, commit_staged

    series = tmp_path / "series.txt"
    staged = GlossaryStaging()
    staged.merge(series, {"천마신교"})
    failed = JobResult(src=tmp_path / "x.txt", status="error", staged=staged)

    assert commit_staged(failed) == []
    assert not series.exists()


def test_harvest_marked_only_after_persistence(tmp_path: Path) -> None:
    """'수집 완료' 표시는 용어집 저장이 끝난 뒤에만 남는다(분석기가 있을 때만)."""
    from kiwitrim.core import cleaner
    from kiwitrim.core.corpus import clear_cache, corpus_for_scope

    class _NoTerms:
        def tokenize(self, _text: str) -> list[object]:
            return []

    clear_cache()
    folder = tmp_path / "book"
    folder.mkdir()
    src = folder / "01권.txt"
    src.write_text("머리 천마 꼬리\n", encoding="utf-8")
    engine = _engine()
    engine.set_corpus(None)
    engine._kiwi = _NoTerms()
    staged = cleaner.GlossaryStaging()

    cleaner._apply_style_corpus(
        src, CleanOptions(learn_style=True), engine, staged, persist=True
    )
    assert corpus_for_scope(src).terms_harvested is False  # 저장 전

    staged.mark_persisted()
    assert corpus_for_scope(src).terms_harvested is True


def test_harvest_not_scheduled_without_analyzer(tmp_path: Path) -> None:
    """분석기가 없으면 수집을 '마쳤다'고 표시하지 않는다(다음 실행에서 재시도)."""
    from kiwitrim.core import cleaner
    from kiwitrim.core.corpus import clear_cache, corpus_for_scope

    clear_cache()
    folder = tmp_path / "book"
    folder.mkdir()
    src = folder / "01권.txt"
    src.write_text("머리 천마 꼬리\n", encoding="utf-8")
    engine = _engine()
    engine.set_corpus(None)
    staged = cleaner.GlossaryStaging()

    cleaner._apply_style_corpus(
        src, CleanOptions(learn_style=True), engine, staged, persist=True
    )
    staged.mark_persisted()

    assert corpus_for_scope(src).terms_harvested is False


def test_inside_accepts_folder_itself(tmp_path: Path) -> None:
    from kiwitrim.core.cleaner import _inside

    assert _inside(tmp_path, tmp_path / "a.txt")
    assert _inside(tmp_path, tmp_path)
    assert not _inside(tmp_path / "sub", tmp_path / "a.txt")


def test_atomic_write_no_clobber(tmp_path: Path) -> None:
    """replace=False면 이미 있는 파일을 건드리지 않는다(경쟁 방지)."""
    from kiwitrim.core.storage import atomic_write_bytes

    target = tmp_path / "a.txt"
    target.write_text("예전", encoding="utf-8")
    _error_of(
        StorageError, lambda: atomic_write_bytes(target, b"new", replace=False)
    )
    assert target.read_text(encoding="utf-8") == "예전"

    fresh = tmp_path / "b.txt"
    atomic_write_bytes(fresh, b"new", replace=False)
    assert fresh.read_bytes() == b"new"


def test_approval_does_not_bypass_input_protection(tmp_path: Path) -> None:
    """승인이 있어도 목록의 다른 입력은 저장 경로로 쓰지 않는다."""
    from kiwitrim.core.cleaner import GlossaryStaging, JobResult, _write_and_commit

    first = tmp_path / "a.txt"
    second = tmp_path / "b.txt"
    first.write_text("가", encoding="utf-8")
    second.write_text("나", encoding="utf-8")
    result = JobResult(src=first, out_path=second)

    _write_and_commit(
        result,
        b"new",
        GlossaryStaging(),
        CleanOptions(),
        "",
        approved=[destination_key(second)],
        protected=[destination_key(second)],
    )

    assert result.status == "error"
    assert second.read_text(encoding="utf-8") == "나"


def test_fork_isolates_engine_evidence() -> None:
    """fork()한 엔진은 근거·캐시가 독립이다(미리보기가 배치를 오염시키지 않는다)."""
    engine = GlueEngine()
    preview = engine.fork()

    preview.set_glossary(["천마신교"])

    assert preview._glossary == frozenset({"천마신교"})
    assert engine._glossary == frozenset()


def test_writer_does_not_infer_permission_from_same_path(tmp_path: Path) -> None:
    """경로가 같아졌다는 사실만으로 원본을 덮어쓰지 않는다(승인·모드가 필요)."""
    from kiwitrim.core.cleaner import GlossaryStaging, JobResult, _write_and_commit

    src = tmp_path / "a.txt"
    src.write_text("가", encoding="utf-8")
    result = JobResult(src=src, out_path=src)

    _write_and_commit(result, b"new", GlossaryStaging(), CleanOptions(), "")

    assert result.status == "error"
    assert src.read_text(encoding="utf-8") == "가"


def test_writer_protects_other_inputs(tmp_path: Path) -> None:
    """저장 경로가 목록의 다른 입력이면 승인이 없으면 쓰지 않는다."""
    from kiwitrim.core.cleaner import GlossaryStaging, JobResult, _write_and_commit

    first = tmp_path / "a.txt"
    second = tmp_path / "b.txt"
    first.write_text("가", encoding="utf-8")
    second.write_text("나", encoding="utf-8")
    result = JobResult(src=first, out_path=second)

    _write_and_commit(
        result,
        b"new",
        GlossaryStaging(),
        CleanOptions(),
        "",
        protected=[destination_key(second)],
    )

    assert result.status == "error"
    assert second.read_text(encoding="utf-8") == "나"


def test_preview_does_not_publish_learned_terms(
    tmp_path: Path, monkeypatch
) -> None:
    """미리보기는 공유 엔진에 학습 단어를 넣지 않는다."""
    from kiwitrim.core import cleaner

    src = tmp_path / "01권.txt"
    src.write_text("가나\n", encoding="utf-8")
    engine = _engine()
    engine.set_glossary(())

    def fake_record(_engine, series, staged):
        staged.merge(series, {"천마신교"})
        return ["천마신교"]

    monkeypatch.setattr(cleaner, "_record_glossary", fake_record)

    result = process_file(src, CleanOptions(learn_style=True), engine, write=False)

    assert result.status == "skipped"
    assert "천마신교" not in engine._glossary


def test_process_file_rejects_blank_suffix_in_custom_dir(tmp_path: Path) -> None:
    """저장 폴더가 원본 폴더이고 접미사가 비면 원본 덮어쓰기가 되므로 거부한다."""
    src = tmp_path / "01권.txt"
    src.write_text("가나\n", encoding="utf-8")
    opts = CleanOptions(output_mode="custom_dir", out_dir=str(tmp_path), suffix="")

    result = process_file(src, opts, _engine())

    assert result.status == "error"
    assert src.read_text(encoding="utf-8") == "가나\n"


def test_writer_binds_source_identity_before_read(tmp_path: Path) -> None:
    """읽기 전에 고정한 원본 신원과 달라지면(정셀 재지정) 원본으로 권한을 얻지 못한다."""
    from kiwitrim.core.cleaner import GlossaryStaging, JobResult, _write_and_commit

    first = tmp_path / "a.txt"
    second = tmp_path / "b.txt"
    first.write_text("가", encoding="utf-8")
    second.write_text("나", encoding="utf-8")
    result = JobResult(src=first, out_path=first)

    _write_and_commit(
        result,
        b"new",
        GlossaryStaging(),
        CleanOptions(output_mode=OUTPUT_OVERWRITE),
        "",
        protected=[destination_key(second)],
        source_key=destination_key(second),  # 읽기 전 신원이 달라졌다
    )

    assert result.status == "error"
    assert first.read_text(encoding="utf-8") == "가"


def test_backup_keeps_existing_bak(tmp_path: Path) -> None:
    """백업 이름 확보가 원자적이라 기존 .bak을 덮어쓰지 않는다."""
    from kiwitrim.core.storage import make_backup

    target = tmp_path / "a.txt"
    target.write_text("v2", encoding="utf-8")
    first = tmp_path / "a.txt.bak"
    first.write_text("예전 백업", encoding="utf-8")

    made = make_backup(target)

    assert made.name == "a.txt.bak.1"
    assert first.read_text(encoding="utf-8") == "예전 백업"
    assert made.read_text(encoding="utf-8") == "v2"


def test_backup_missing_source_leaves_no_backup(tmp_path: Path) -> None:
    """원본을 읽지 못하면 반쯤 쓴 백업을 남기지 않는다."""
    from kiwitrim.core.storage import make_backup

    missing = tmp_path / "없음.txt"
    _error_of(StorageError, lambda: make_backup(missing))

    assert list(tmp_path.iterdir()) == []


def test_sha256_stable_detects_change_during_read(tmp_path: Path, monkeypatch) -> None:
    """해시하는 동안 바뀐 파일은 거부한다(읽기 전후 지문 비교)."""
    import os as os_module

    from kiwitrim.core import storage

    target = tmp_path / "a.txt"
    target.write_bytes(b"A" * 10)
    real_read = os_module.read
    calls = {"n": 0}

    def fake_read(fd: int, size: int) -> bytes:
        chunk = real_read(fd, size)
        calls["n"] += 1
        if calls["n"] == 1:
            target.write_bytes(b"B" * 20)  # 첫 청크를 읽은 뒤 다른 편집기가 저장
        return chunk

    monkeypatch.setattr(os_module, "read", fake_read)

    _error_of(storage.StorageError, lambda: storage.sha256_stable(target))
    assert target.read_bytes() == b"B" * 20


def test_sha256_stable_detects_path_replaced_during_read(
    tmp_path: Path, monkeypatch
) -> None:
    """해시 중 경로가 다른 파일로 교체되어도 거부한다."""
    import os as os_module

    from kiwitrim.core import storage

    target = tmp_path / "a.txt"
    target.write_bytes(b"A" * 10)
    replacement = tmp_path / "new.txt"
    replacement.write_bytes(b"B" * 10)
    real_read = os_module.read
    calls = {"n": 0}

    def fake_read(fd: int, size: int) -> bytes:
        chunk = real_read(fd, size)
        calls["n"] += 1
        if calls["n"] == 1:
            os_module.replace(replacement, target)  # 경로가 다른 파일을 가리키게 된다
        return chunk

    monkeypatch.setattr(os_module, "read", fake_read)

    # 교체가 성공했다면 해시 중 교체로 거부되고, OS가 교체를 막았다면 읽기 오류로 끝난다.
    _error_of(storage.StorageError, lambda: storage.sha256_stable(target))
    assert target.exists()


def test_state_covers_size_and_mtime(tmp_path: Path) -> None:
    """상태 비교 튜플이 신원뿐 아니라 크기·수정시각도 포함한다."""
    from kiwitrim.core.storage import _state

    target = tmp_path / "a.txt"
    target.write_bytes(b"A")
    first = _state(target.stat())
    target.write_bytes(b"AB")

    assert _state(target.stat()) != first


def test_sha256_stable_double_pass_detects_same_size_edit(
    tmp_path: Path, monkeypatch
) -> None:
    """같은 크기·같은 mtime으로 되돌린 편집도 두 번 해시로 잡는다."""
    import os as os_module

    from kiwitrim.core import storage

    target = tmp_path / "a.txt"
    target.write_bytes(b"A" * 10)
    real_read = os_module.read
    calls = {"n": 0}

    def fake_read(fd: int, size: int) -> bytes:
        chunk = real_read(fd, size)
        calls["n"] += 1
        if calls["n"] == 1:
            # 첫 패스 직후 같은 크기로 한 바이트 교체(수정시각까지 되돌린 상황)
            with target.open("r+b") as handle:
                handle.seek(0)
                handle.write(b"B")
                handle.flush()
        return chunk

    monkeypatch.setattr(os_module, "read", fake_read)

    _error_of(storage.StorageError, lambda: storage.sha256_stable(target))


def test_sha256_stable_detects_edit_in_second_pass(
    tmp_path: Path, monkeypatch
) -> None:
    """두 번째 해시 패스 중 편집(크기·mtime 복원)도 변경 시각으로 잡는다."""
    import os as os_module

    from kiwitrim.core import storage

    target = tmp_path / "a.txt"
    target.write_bytes(b"A" * 10)
    real_read = os_module.read
    calls = {"n": 0}

    def fake_read(fd: int, size: int) -> bytes:
        chunk = real_read(fd, size)
        calls["n"] += 1
        if calls["n"] == 3:  # 두 번째 패스 첫 청크 뒤
            info = target.stat()
            with target.open("r+b") as handle:
                handle.seek(0)
                handle.write(b"B")
                handle.flush()
            os_module.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
        return chunk

    monkeypatch.setattr(os_module, "read", fake_read)

    _error_of(storage.StorageError, lambda: storage.sha256_stable(target))


def test_sha256_stable_fails_closed_when_change_time_unavailable(
    tmp_path: Path, monkeypatch
) -> None:
    """변경 시각 응답이 일관되지 않으면(일부만 지원) 실패로 처리한다."""
    from kiwitrim.core import storage

    target = tmp_path / "a.txt"
    target.write_bytes(b"A" * 10)
    calls = {"n": 0}

    def flaky(_handle: int) -> object:
        calls["n"] += 1
        return 123 if calls["n"] == 1 else storage.CHANGE_TIME_UNSUPPORTED

    monkeypatch.setattr(storage, "_change_time", flaky)

    _error_of(storage.StorageError, lambda: storage.sha256_stable(target))


def test_sha256_stable_allows_unsupported_filesystem(
    tmp_path: Path, monkeypatch
) -> None:
    """변경 시각을 전혀 못 주는 파일시스템은 다른 확인에 맡긴다(문서화된 예외)."""
    import hashlib

    from kiwitrim.core import storage

    target = tmp_path / "a.txt"
    target.write_bytes(b"A" * 10)
    monkeypatch.setattr(
        storage, "_change_time", lambda _handle: storage.CHANGE_TIME_UNSUPPORTED
    )

    assert storage.sha256_stable(target) == hashlib.sha256(target.read_bytes()).hexdigest()


def test_sha256_stable_propagates_change_time_error(
    tmp_path: Path, monkeypatch
) -> None:
    """변경 시각 질의가 오류를 내면 그대로 실패한다."""
    from kiwitrim.core import storage

    target = tmp_path / "a.txt"
    target.write_bytes(b"A" * 10)

    def boom(_handle: int) -> object:
        raise storage.StorageError("변경 시각 질의 실패")

    monkeypatch.setattr(storage, "_change_time", boom)

    _error_of(storage.StorageError, lambda: storage.sha256_stable(target))


def test_change_time_reports_error_for_invalid_handle(tmp_path: Path) -> None:
    """잘못된 핸들은 '지원 안 함'이 아니라 오류다."""
    import os as os_module

    from kiwitrim.core import storage

    target = tmp_path / "a.txt"
    target.write_bytes(b"A")
    handle = os_module.open(target, os_module.O_RDONLY)
    os_module.close(handle)  # 닫힌 핸들

    _error_of(storage.StorageError, lambda: storage._change_time(handle))


def test_change_time_posix_fstat_error_is_not_unsupported(
    monkeypatch,
) -> None:
    """POSIX fstat 오류도 '지원 안 함'으로 둔갑하지 않는다."""
    from kiwitrim.core import storage

    def boom(_handle: int) -> object:
        raise OSError("EIO")

    monkeypatch.setattr(storage.os, "name", "posix")
    monkeypatch.setattr(storage.os, "fstat", boom)

    _error_of(storage.StorageError, lambda: storage._change_time(1))


def test_sha256_stable_returns_digest_for_stable_file(tmp_path: Path) -> None:
    import hashlib

    from kiwitrim.core.storage import sha256_stable

    target = tmp_path / "a.txt"
    target.write_text("가나다", encoding="utf-8")

    assert sha256_stable(target) == hashlib.sha256(target.read_bytes()).hexdigest()


def test_in_place_save_aborts_when_content_changed(tmp_path: Path) -> None:
    """처리 중 같은 파일 내용이 바뀌었으면(에디터 저장) 이전 바이트로 덮어쓰지 않는다."""
    from kiwitrim.core.cleaner import GlossaryStaging, JobResult, _write_and_commit
    from kiwitrim.core.storage import file_identity

    src = tmp_path / "a.txt"
    src.write_text("OLD", encoding="utf-8")
    digest = hashlib.sha256(src.read_bytes()).hexdigest()
    identity = file_identity(src)
    result = JobResult(src=src, out_path=src, source_digest=digest)
    src.write_text("NEW-EDITOR-SAVE", encoding="utf-8")  # 처리 중 외부 저장

    _write_and_commit(
        result,
        b"cleaned",
        GlossaryStaging(),
        CleanOptions(output_mode=OUTPUT_OVERWRITE),
        "",
        source_key=destination_key(src),
        source_identity=identity,
    )

    assert result.status == "error"
    assert src.read_text(encoding="utf-8") == "NEW-EDITOR-SAVE"


def test_overwrite_checks_destination_identity(tmp_path: Path) -> None:
    """발행 직전에 저장 대상의 파일 신원도 대조한다."""
    from kiwitrim.core.cleaner import GlossaryStaging, JobResult, _write_and_commit
    from kiwitrim.core.storage import file_identity

    src = tmp_path / "a.txt"
    other = tmp_path / "b.txt"
    src.write_text("AAA", encoding="utf-8")
    other.write_text("BBB", encoding="utf-8")
    wrong = file_identity(other)
    assert wrong is not None
    result = JobResult(src=src, out_path=src)

    _write_and_commit(
        result,
        b"new",
        GlossaryStaging(),
        CleanOptions(output_mode=OUTPUT_OVERWRITE),
        "",
        source_key=destination_key(src),
        source_identity=wrong,
    )

    assert result.status == "error"
    assert src.read_text(encoding="utf-8") == "AAA"


def test_file_identity_fails_closed_on_missing_file(tmp_path: Path) -> None:
    """신원을 읽지 못하면 None이 아니라 오류다(경로 검사로 조용히 물러나지 않는다)."""
    from kiwitrim.core.storage import file_identity

    _error_of(StorageError, lambda: file_identity(tmp_path / "없음.txt"))


def test_read_verified_rejects_identity_mismatch(tmp_path: Path) -> None:
    """연 핸들의 신원이 확인 시점과 다르면 읽지 않는다."""
    from kiwitrim.core.storage import file_identity, read_bytes_verified

    first = tmp_path / "a.txt"
    second = tmp_path / "b.txt"
    first.write_text("AAA", encoding="utf-8")
    second.write_text("BBB", encoding="utf-8")
    identity = file_identity(first)
    assert identity is not None

    assert read_bytes_verified(first, identity) == b"AAA"
    _error_of(StorageError, lambda: read_bytes_verified(second, identity))


def test_process_file_rejects_identity_mismatch(tmp_path: Path) -> None:
    """신원이 바뀐 원본은 처리 자체를 시작하지 않는다."""
    from kiwitrim.core.storage import file_identity

    listed = tmp_path / "a.txt"
    other = tmp_path / "b.txt"
    listed.write_text("AAA\n", encoding="utf-8")
    other.write_text("BBB\n", encoding="utf-8")
    identity = file_identity(other)
    assert identity is not None

    result = process_file(
        listed,
        CleanOptions(output_mode=OUTPUT_OVERWRITE),
        _engine(),
        source_key=destination_key(other),
        source_path=other,
        source_identity=identity,
    )

    assert result.status == "error"
    assert listed.read_text(encoding="utf-8") == "AAA\n"


def test_mismatched_bound_pair_is_rejected(tmp_path: Path) -> None:
    """키와 읽기 경로가 다른 파일을 가리키면 아무것도 하지 않는다."""
    listed = tmp_path / "a.txt"
    other = tmp_path / "b.txt"
    listed.write_text("AAA\n", encoding="utf-8")
    other.write_text("BBB\n", encoding="utf-8")

    result = process_file(
        listed,
        CleanOptions(output_mode=OUTPUT_OVERWRITE),
        _engine(),
        source_key=destination_key(listed),  # A의 키
        source_path=other,  # B의 경로
    )

    assert result.status == "error"
    assert listed.read_text(encoding="utf-8") == "AAA\n"
    assert not list(tmp_path.glob("*.bak"))


def test_read_uses_bound_source_path(tmp_path: Path) -> None:
    """확인 시점에 고정한 실제 경로에서 읽는다(경로 재해석으로 다른 파일을 읽지 않는다)."""
    listed = tmp_path / "a.txt"
    bound = tmp_path / "b.txt"
    listed.write_text("AAA\n", encoding="utf-8")
    bound.write_text("BBB\n", encoding="utf-8")

    result = process_file(
        listed,
        CleanOptions(),
        _engine(),
        source_key=destination_key(bound),
        source_path=bound,
    )

    assert result.status == "ok"
    assert result.in_size == len(bound.read_bytes())
    assert (tmp_path / "a-cleaned.txt").read_text(encoding="utf-8").strip() == "BBB"


def test_overwrite_with_mismatched_bound_source_aborts(tmp_path: Path) -> None:
    """확인한 원본과 실제로 읽은 파일이 다르면 덮어쓰지 않는다."""
    listed = tmp_path / "a.txt"
    bound = tmp_path / "b.txt"
    listed.write_text("AAA\n", encoding="utf-8")
    bound.write_text("BBB\n", encoding="utf-8")

    result = process_file(
        listed,
        CleanOptions(output_mode=OUTPUT_OVERWRITE),
        _engine(),
        source_key=destination_key(bound),
        source_path=bound,
    )

    assert result.status == "error"
    assert listed.read_text(encoding="utf-8") == "AAA\n"


def test_overwrite_mode_does_not_authorize_a_different_destination(
    tmp_path: Path,
) -> None:
    """덮어쓰기 모드도 **확인한 원본 자리**에서만 교체한다."""
    from kiwitrim.core.cleaner import GlossaryStaging, JobResult, _write_and_commit

    src = tmp_path / "a.txt"
    other = tmp_path / "c.txt"
    src.write_text("가", encoding="utf-8")
    other.write_text("다", encoding="utf-8")
    result = JobResult(src=src, out_path=other)

    _write_and_commit(
        result,
        b"new",
        GlossaryStaging(),
        CleanOptions(output_mode=OUTPUT_OVERWRITE),
        "",
        source_key=destination_key(src),
    )

    assert result.status == "error"
    assert other.read_text(encoding="utf-8") == "다"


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


def test_atomic_write_leaves_no_temporaries(tmp_path: Path) -> None:
    """고유한 임시 파일을 쓰고, 남기지 않는다(동시 실행 간섭 방지)."""
    from kiwitrim.core.storage import atomic_write_text

    target = tmp_path / "glossary.txt"
    atomic_write_text(target, "가\n")

    assert target.read_text(encoding="utf-8") == "가\n"
    assert [path.name for path in tmp_path.iterdir()] == ["glossary.txt"]


def test_file_lock_times_out(tmp_path: Path) -> None:
    """잠금을 못 잡으면 무한 대기 대신 오류로 끝난다(시간 제한)."""
    import threading

    target = tmp_path / "glossary.txt"
    target.write_text("가\n", encoding="utf-8")
    held = threading.Event()
    release = threading.Event()

    def hold() -> None:
        with FileLock(target, timeout=2.0):
            held.set()
            release.wait(5.0)

    worker = threading.Thread(target=hold, daemon=True)
    worker.start()
    try:
        assert held.wait(5.0)
        _error_of(StorageError, lambda: FileLock(target, timeout=0.2).__enter__())
    finally:
        release.set()
        worker.join(5.0)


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


def test_preserve_titles_false_allows_continuation_join() -> None:
    """preserve_titles=False면 4칸 이상 들여쓴 줄도 일반 문단처럼 다음 줄과 잇는다."""
    lines = ["    제목처럼 보이는 첫 줄", " 이어지는 줄"]
    opts = CleanOptions(
        mode=Mode.LAYOUT.value,
        glue_mode=GlueMode.SPACE.value,
        preserve_titles=False,
    )
    res = clean_text("\n".join(lines), opts, _engine())
    assert res.text == "제목처럼 보이는 첫 줄 이어지는 줄\n"

    punct_res = clean_text(
        "    문장이 끝나지 않\n은 줄",
        CleanOptions(mode=Mode.PUNCT.value, glue_mode=GlueMode.SPACE.value, preserve_titles=False),
        _engine(),
    )
    assert punct_res.text == "문장이 끝나지 않 은 줄\n"


def test_trim_lines_false_preserves_whitespace() -> None:
    """trim_lines=False면 모든 판정 모드에서 문단 바깥 여백을 유지하고 하이라이트를 보존한다."""
    opts = CleanOptions(
        mode=Mode.LAYOUT.value,
        glue_mode=GlueMode.SPACE.value,
        trim_lines=False,
        collapse_spaces=False,
        period_fix=False,
        paragraph_blank=0,
    )
    res = clean_text("  첫 줄  \n 이어짐  \n\n  둘째 문단  \n", opts, _engine())
    assert res.text == "  첫 줄 이어짐  \n  둘째 문단  \n"

    kiwi_opts = CleanOptions(
        mode=Mode.LAYOUT.value,
        glue_mode=GlueMode.KIWI.value,
        trim_lines=False,
    )
    kiwi_res = clean_text("  남  \n 자가 다가왔다.  \n", kiwi_opts, _engine(GlueMode.KIWI.value))
    assert kiwi_res.text == "  남자가 다가왔다.  \n"
    assert kiwi_res.highlights


def test_list_backups_handles_brackets_and_numeric_order(tmp_path: Path) -> None:
    """파일명에 `[` `]`가 있어도 백업을 찾고, 숫자 역순(.bak.10 > .bak.9 > .bak)으로 정렬한다."""
    target = tmp_path / "[완결] 소설.txt"
    target.write_text("v0", encoding="utf-8")
    for idx in range(11):
        target.write_text(f"v{idx}", encoding="utf-8")
        make_backup(target)

    backups = list_backups(target)
    assert [p.name for p in backups] == [
        "[완결] 소설.txt.bak.10",
        *[f"[완결] 소설.txt.bak.{i}" for i in range(9, 0, -1)],
        "[완결] 소설.txt.bak",
    ]


def test_restore_backup_is_atomic_and_creates_safety(tmp_path: Path, monkeypatch) -> None:
    """복원 중 쓰기가 실패해도 대상 파일이 반쯤 덮어써지지 않는다."""
    from kiwitrim.core import storage

    target = tmp_path / "novel.txt"
    target.write_text("current", encoding="utf-8")
    bak = tmp_path / "novel.txt.bak"
    bak.write_text("backup", encoding="utf-8")

    real_write = storage.atomic_write_bytes
    calls = 0

    def fail_second(path: Path, data: bytes, **kwargs: object) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise StorageError("disk full")
        real_write(path, data, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(storage, "atomic_write_bytes", fail_second)
    _error_of(StorageError, lambda: restore_backup(bak, target))
    assert target.read_text(encoding="utf-8") == "current"
    assert (tmp_path / "novel.txt.before-restore").read_text(encoding="utf-8") == "current"


def test_save_payload_verifies_source_identity_and_backs_up_source_bytes(tmp_path: Path) -> None:
    """미리보기 저장은 source_identity·source_bytes를 받아 신원 불일치를 막고 확인 본을 백업한다."""
    from kiwitrim.core.storage import file_identity

    src = tmp_path / "novel.txt"
    src.write_text("원본 내용", encoding="utf-8")
    ident = file_identity(src)
    digest = hashlib.sha256("원본 내용".encode()).hexdigest()
    opts = CleanOptions(output_mode=OUTPUT_OVERWRITE, backup=True)

    # 파일이 삭제 후 재생성되어 inode가 달라지면(내용이 같아도) 거부한다(inode 지원 OS)
    if ident is not None:
        src.unlink()
        src.write_text("원본 내용", encoding="utf-8")
        new_ident = file_identity(src)
        if new_ident != ident:
            _error_of(
                StorageError,
                lambda: save_payload(
                    src,
                    b"cleaned",
                    opts,
                    source_digest=digest,
                    approved=destination_key(src),
                    source_identity=ident,
                    source_bytes="원본 내용".encode(),
                ),
            )
            assert not (tmp_path / "novel.txt.bak").exists()
            ident = new_ident

    saved = save_payload(
        src,
        b"cleaned",
        opts,
        source_digest=digest,
        approved=destination_key(src),
        source_identity=ident,
        source_bytes="원본 내용".encode(),
    )
    assert saved == src
    assert src.read_bytes() == b"cleaned"
    assert (tmp_path / "novel.txt.bak").read_bytes() == "원본 내용".encode()


def test_list_backups_matches_case_insensitively_on_windows(tmp_path: Path) -> None:
    """Windows 경로 대소문자가 달라도 기존 백업 파일을 찾는다."""
    target = tmp_path / "Novel.txt"
    target.write_text("v1", encoding="utf-8")
    make_backup(target)

    if os.name == "nt":
        alt_case = tmp_path / "novel.txt"
        assert [p.name for p in list_backups(alt_case)] == ["Novel.txt.bak"]
    else:
        assert [p.name for p in list_backups(target)] == ["Novel.txt.bak"]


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
