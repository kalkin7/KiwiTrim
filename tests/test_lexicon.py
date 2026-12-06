"""일반어 사전(우리말샘) 파서·캐시·판정 근거 테스트."""

from __future__ import annotations

import gzip
import sys
import zipfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kiwitrim.core import lexicon
from kiwitrim.core.cleaner import CleanOptions, process_file
from kiwitrim.core.corpus import CorpusIndex
from kiwitrim.core.glue import GlueEngine

SAMPLE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<channel>
<item>
  <wordInfo>
    <word><![CDATA[협정-서]]></word>
    <word_unit>어휘</word_unit>
  </wordInfo>
  <senseInfo><pos>명사</pos></senseInfo>
</item>
<item>
  <wordInfo>
    <word><![CDATA[후생^사부]]></word>
    <word_unit>구</word_unit>
  </wordInfo>
  <senseInfo><pos>명사</pos></senseInfo>
</item>
<item>
  <wordInfo>
    <word><![CDATA[가다]]></word>
    <word_unit>어휘</word_unit>
  </wordInfo>
  <senseInfo><pos>동사</pos></senseInfo>
</item>
<item>
  <wordInfo>
    <word><![CDATA[마공]]></word>
    <word_unit>어휘</word_unit>
  </wordInfo>
  <senseInfo><pos>명사</pos></senseInfo>
</item>
</channel>
"""


class _Token:
    __slots__ = ("form", "tag")

    def __init__(self, form: str, tag: str) -> None:
        self.form = form
        self.tag = tag


class FakeKiwi:
    def __init__(self, tokens: dict[str, list[tuple[str, str]]]) -> None:
        self.tokens = tokens

    def tokenize(self, text: str) -> list[_Token]:
        out: list[_Token] = []
        for piece in text.split(" "):
            if not piece:
                continue
            forms = self.tokens.get(piece, [(piece, "NNG")])
            out.extend(_Token(form, tag) for form, tag in forms)
        return out

    def glue(self, lines: list[str], return_space_insertions: bool = False):
        joined = " ".join(lines)
        flags = [True] * (len(lines) - 1)
        return (joined, flags) if return_space_insertions else joined


# ------------------------------------------------------------------ 파서
def test_parse_entry_normalizes_and_filters() -> None:
    noun = lexicon.parse_entry(
        "<item><wordInfo><word><![CDATA[협정-서]]></word><word_unit>어휘</word_unit>"
        "</wordInfo><senseInfo><pos>명사</pos></senseInfo></item>"
    )
    phrase = lexicon.parse_entry(
        "<item><wordInfo><word><![CDATA[후생^사부]]></word><word_unit>구</word_unit>"
        "</wordInfo><senseInfo><pos>명사</pos></senseInfo></item>"
    )
    verb = lexicon.parse_entry(
        "<item><wordInfo><word><![CDATA[가다]]></word><word_unit>어휘</word_unit>"
        "</wordInfo><senseInfo><pos>동사</pos></senseInfo></item>"
    )

    assert noun == ("협정서", "명사")
    assert phrase is None  # '구'는 제외
    assert verb is None  # 명사가 아님


def test_build_from_zip_writes_sorted_words(tmp_path: Path) -> None:
    zip_path = tmp_path / "urimalsaem.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("part1.xml", SAMPLE_XML)
    out = tmp_path / "nouns.txt"

    count = lexicon.build_from_zip(zip_path, out)

    assert count == 2
    assert out.read_text(encoding="utf-8").split() == ["마공", "협정서"]


def test_load_is_cached_and_missing_returns_empty(tmp_path: Path) -> None:
    lexicon.clear_cache()
    path = tmp_path / "nouns.txt"
    path.write_text("마공\n협정서\n", encoding="utf-8")

    first = lexicon.load(path)
    second = lexicon.load(path)

    assert first == frozenset({"마공", "협정서"})
    assert first is second  # 캐시 재사용
    assert lexicon.load(tmp_path / "없음.txt") == frozenset()


# ------------------------------------------------------------------ 판정 근거
def _engine(words: dict[str, int]) -> GlueEngine:
    tokens = {
        "몸에서": [("몸", "NNG"), ("에서", "JKB")],
        "일주": [("일주", "NNG")],
        "천": [("천", "NNG")],
        "시키는": [("시키", "XSV"), ("는", "ETM")],
    }
    engine = GlueEngine()
    engine._kiwi = FakeKiwi(tokens)
    engine.set_corpus(CorpusIndex(words=Counter(words), files=1))
    return engine


def test_lexicon_promotes_single_occurrence() -> None:
    engine = _engine({"일주천": 1})

    _, without = engine.glue(["몸에서 일주", "천 시키는"])
    engine.set_lexicon({"일주천"})
    _, with_lexicon = engine.glue(["몸에서 일주", "천 시키는"])

    assert without == (True,)
    assert with_lexicon == (False,)


def test_lexicon_needs_book_occurrence() -> None:
    engine = _engine({})  # 책에 한 번도 없음
    engine.set_lexicon({"일주천"})

    _, flags = engine.glue(["몸에서 일주", "천 시키는"])

    assert flags == (True,)


def test_set_lexicon_clears_cache() -> None:
    engine = _engine({"일주천": 1})
    first = engine.glue(["몸에서 일주", "천 시키는"])
    engine.set_lexicon({"일주천"})
    second = engine.glue(["몸에서 일주", "천 시키는"])

    assert first[1] == (True,)
    assert second[1] == (False,)


def test_load_available_uses_bundled_archive(tmp_path: Path, monkeypatch) -> None:
    """사용자 파일이 없으면 앱에 포함된 사전을 쓴다."""
    monkeypatch.setenv("KIWITRIM_HOME", str(tmp_path / "empty"))
    lexicon.clear_cache()
    archive = tmp_path / "nouns.txt.gz"
    with gzip.open(archive, "wt", encoding="utf-8") as handle:
        handle.write("협정서\n천마신교\n")

    words, source = lexicon.load_available("", bundled=archive)

    assert words == frozenset({"협정서", "천마신교"})
    assert source == "포함된 사전"


def test_load_available_prefers_user_file(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("KIWITRIM_HOME", str(tmp_path / "empty"))
    lexicon.clear_cache()
    user_file = tmp_path / "my_nouns.txt"
    user_file.write_text("일주천\n", encoding="utf-8")

    words, source = lexicon.load_available(str(user_file), bundled=tmp_path / "none.gz")

    assert words == frozenset({"일주천"})
    assert source.startswith("사용자 지정")


def test_parse_words_skips_comments_and_malformed_rows() -> None:
    """한 줄 한 단어 계약: 주석과 여러 조각이 섞인 줄은 받지 않는다."""
    text = "# 주석\n천마신교\n가나 다라\n\n협정서\n"

    assert lexicon.parse_words(text) == frozenset({"천마신교", "협정서"})


def test_load_uses_strict_row_parsing(tmp_path: Path) -> None:
    lexicon.clear_cache()
    path = tmp_path / "nouns.txt"
    path.write_text("# 천마신교\n마공\n가나 다라\n", encoding="utf-8")

    assert lexicon.load(path) == frozenset({"마공"})


def test_bundled_asset_ships_with_app() -> None:
    """저장소에 포함된 사전 자산이 실제로 존재하고 충분한 크기인지 확인한다."""
    path = lexicon.bundled_path()
    assert path.is_file(), f"포함된 사전이 없습니다: {path}"
    words, source = lexicon.load_available("", bundled=path)
    assert source == "포함된 사전"
    assert len(words) > 100_000


def test_corrupt_archive_reports_damage(tmp_path: Path) -> None:
    """깨진 gzip은 예외를 내지 않고 '손상'으로 보고한다(기동 중단 금지)."""
    lexicon.clear_cache()
    archive = tmp_path / "nouns.txt.gz"
    archive.write_bytes(b"\x1f\x8b\x08\x00broken-not-really-gzip")

    words, source = lexicon.load_available("", bundled=archive)

    assert words == frozenset()
    assert source == "포함된 사전 손상"


def test_bundled_count_uses_metadata_without_decoding(tmp_path: Path) -> None:
    """UI 상태 표시는 사전을 펼치지 않고 개수만 읽는다."""
    import json

    archive = tmp_path / "nouns.txt.gz"
    archive.write_bytes(b"")
    (tmp_path / lexicon.BUNDLE_META).write_text(
        json.dumps({"words": 442436, "sha256": "0" * 64}), encoding="utf-8"
    )

    assert lexicon.bundled_count(archive) == 442436
    assert lexicon.describe_available("", bundled=archive) == ("포함된 사전", 442436)


def test_archive_words_are_cached(tmp_path: Path) -> None:
    lexicon.clear_cache()
    archive = tmp_path / "nouns.txt.gz"
    with gzip.open(archive, "wt", encoding="utf-8") as handle:
        handle.write("협정서\n천마신교\n")

    first, _ = lexicon.load_available("", bundled=archive)
    second, _ = lexicon.load_available("", bundled=archive)

    assert first == frozenset({"협정서", "천마신교"})
    assert first is second


def test_process_file_auto_detects_default_noun_list(tmp_path: Path, monkeypatch) -> None:
    """설정 경로가 비어 있어도 기본 위치에 명사 목록이 있으면 자동으로 쓴다."""
    from kiwitrim.core import lexicon as lexicon_mod

    home = tmp_path / "home"
    home.mkdir()
    (home / lexicon_mod.LEXICON_NAME).write_text("일주천\n", encoding="utf-8")
    monkeypatch.setenv("KIWITRIM_HOME", str(home))
    lexicon_mod.clear_cache()

    folder = tmp_path / "book"
    folder.mkdir()
    target = folder / "01권.txt"
    target.write_text("머리 일주천 꼬리\n", encoding="utf-8")
    engine = GlueEngine()

    process_file(target, CleanOptions(learn_style=True), engine, write=False)

    assert engine._lexicon == frozenset({"일주천"})


def test_process_file_loads_lexicon_from_option(tmp_path: Path) -> None:
    lexicon.clear_cache()
    folder = tmp_path / "book"
    folder.mkdir()
    target = folder / "01권.txt"
    target.write_text("머리 일주천 꼬리\n", encoding="utf-8")
    noun_list = tmp_path / "nouns.txt"
    noun_list.write_text("일주천\n", encoding="utf-8")
    engine = GlueEngine()  # Kiwi 없이 배선만 확인

    process_file(target, CleanOptions(learn_style=True, lexicon_path=str(noun_list)), engine, write=False)
    assert engine._lexicon == frozenset({"일주천"})

    process_file(target, CleanOptions(learn_style=False), engine, write=False)
    assert engine._lexicon == frozenset()


def test_harvest_skips_general_words() -> None:
    """일반어(우리말샘 등재)는 고유어 용어집에 넣지 않는다."""
    from kiwitrim.core import corpus as corpus_mod

    index = corpus_mod.CorpusIndex()
    index.final.update({"협정서": 5, "천마신교": 5})
    fake = FakeKiwi(
        {
            "협정서": [("협정", "NNG"), ("서", "NNG")],
            "천마신교": [("천마", "NNG"), ("신교", "NNG")],
        }
    )

    everything = corpus_mod.harvest_terms(index, fake)
    filtered = corpus_mod.harvest_terms(index, fake, general_words={"협정서"})

    assert set(everything) == {"협정서", "천마신교"}
    assert set(filtered) == {"천마신교"}


def test_record_glossary_filters_general_words(tmp_path: Path) -> None:
    """보정으로 학습된 단어도 일반어면 용어집에 쓰지 않고, 저장 전에는 디스크를 건드리지 않는다."""
    from kiwitrim.core import cleaner

    engine = GlueEngine()
    engine.set_lexicon({"협정서"})
    engine._learned.update({"협정서", "천마신교"})
    series = tmp_path / "series.txt"
    staged = cleaner.GlossaryStaging()

    learned = cleaner._record_glossary(engine, series, staged)

    assert learned == ["천마신교"]
    assert staged.words_for(series) == {"천마신교"}
    assert not series.exists()  # 미리보기 단계에서는 저장하지 않는다


def test_bundled_path_keeps_kiwitrim_assets_dir_in_slim_frozen(
    tmp_path: Path, monkeypatch
) -> None:
    """slim exe(_MEIPASS/kiwitrim/assets만 있고 사전은 없을 때)에서도 고지문 폴더를 유지한다."""
    assets_dir = tmp_path / "kiwitrim" / "assets"
    assets_dir.mkdir(parents=True)
    (assets_dir / "NOTICE_urimalsaem.txt").write_text("우리말샘", encoding="utf-8")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)

    path = lexicon.bundled_path()

    assert path == assets_dir / lexicon.BUNDLE_NAME
    assert not path.is_file()
    assert (path.parent / "NOTICE_urimalsaem.txt").is_file()

    legacy = tmp_path / "assets" / lexicon.BUNDLE_NAME
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"")
    assert lexicon.bundled_path() == legacy
