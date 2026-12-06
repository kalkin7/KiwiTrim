"""시리즈 표기 학습(corpus) 테스트.

Kiwi 없이 돌도록 분석기 대역(fake)을 써서 판정 규칙만 검증한다.
"""

from __future__ import annotations

import inspect
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kiwitrim.core.cleaner import CleanOptions, process_file
from kiwitrim.core.corpus import (
    CorpusIndex,
    clear_cache,
    corpus_for,
    index_texts,
    sibling_texts,
)
from kiwitrim.core.glue import GlueEngine, join_parts


class _Token:
    __slots__ = ("form", "tag")

    def __init__(self, form: str, tag: str) -> None:
        self.form = form
        self.tag = tag


class FakeKiwi:
    """문단 전체를 공백 단위로 나눠 토큰을 돌려주는 분석기 대역."""

    def __init__(self, tokens: dict[str, list[tuple[str, str]]]) -> None:
        self.tokens = tokens

    def tokenize(self, text: str) -> list[_Token]:
        result: list[_Token] = []
        for piece in text.split(" "):
            if not piece:
                continue
            forms = self.tokens.get(piece)
            if forms is None:
                forms = [(piece, "NNG")]
            result.extend(_Token(form, tag) for form, tag in forms)
        return result

    def glue(self, lines: list[str], return_space_insertions: bool = False):
        joined = " ".join(lines)
        flags = [True] * (len(lines) - 1)
        if return_space_insertions:
            return joined, flags
        return joined


def _engine(
    tokens: dict[str, list[tuple[str, str]]],
    words: dict[str, int],
    exact: dict[str, int] | None = None,
) -> GlueEngine:
    engine = GlueEngine()
    engine._kiwi = FakeKiwi(tokens)  # 테스트용 주입
    index = CorpusIndex(words=Counter(words), files=1)
    if exact:
        index.exact.update(exact)
    engine.set_corpus(index)
    return engine


# ------------------------------------------------------------------ 인덱스
def test_index_counts_prefix_forms() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "a.txt").write_text("머리 시작 마공을 꼬리\n둘째줄 마공을 끝\n", encoding="utf-8")
        (folder / "a-cleaned.txt").write_text("정리본 마공들 정리본\n", encoding="utf-8")

        index = index_texts(sibling_texts(folder))

        assert index.files == 1
        assert index.count("시작") == 1
        assert index.count("마공을") == 2
        assert index.count("마공") == 2  # 조사가 붙은 표기도 접두로 집계
        assert index.count("정리본") == 0  # 정리본 파일은 코퍼스에서 제외


def test_sibling_texts_skips_outputs_and_other_extensions() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "01권.txt").write_text("가 나 다\n", encoding="utf-8")
        (folder / "02권.txt").write_text("가 나 다\n", encoding="utf-8")
        (folder / "01권-cleaned.txt").write_text("가 나 다\n", encoding="utf-8")
        (folder / "메모.md").write_text("가 나 다\n", encoding="utf-8")

        names = [path.name for path in sibling_texts(folder)]

        assert names == ["01권.txt", "02권.txt"]


def test_sibling_texts_recursive_option(tmp_path: Path) -> None:
    folder = tmp_path / "series"
    (folder / "sub").mkdir(parents=True)
    (folder / "01권.txt").write_text("가 나 다\n", encoding="utf-8")
    (folder / "sub" / "02권.txt").write_text("가 나 다\n", encoding="utf-8")
    (folder / "sub" / "02권-cleaned.txt").write_text("가 나 다\n", encoding="utf-8")

    flat = [path.name for path in sibling_texts(folder)]
    deep = [path.name for path in sibling_texts(folder, recursive=True)]

    assert flat == ["01권.txt"]
    assert sorted(deep) == ["01권.txt", "02권.txt"]


def test_corpus_for_recursive_includes_subfolders(tmp_path: Path) -> None:
    clear_cache()
    folder = tmp_path / "series"
    (folder / "sub").mkdir(parents=True)
    (folder / "01권.txt").write_text("머리 일주천 꼬리\n", encoding="utf-8")
    (folder / "sub" / "02권.txt").write_text("머리 마공들 꼬리\n", encoding="utf-8")

    flat = corpus_for(folder)
    deep = corpus_for(folder, recursive=True)

    assert flat.count("마공들") == 0  # 하위 폴더는 제외
    assert deep.count("마공들") == 1  # 하위 폴더 포함
    assert deep is not flat  # 캐시 키가 분리됨


def test_corpus_for_reuses_cache_until_files_change() -> None:
    clear_cache()
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        target = folder / "a.txt"
        target.write_text("머리 일주천 꼬리\n", encoding="utf-8")

        first = corpus_for(folder)
        second = corpus_for(folder)
        assert first is second
        assert first.ready

        target.write_text("머리 일주천 꼬리\n추가 마공들 줄\n", encoding="utf-8")
        third = corpus_for(folder)
        assert third is not first
        assert third.count("마공들") == 1


# ------------------------------------------------------------------ 판정
def test_corpus_join_beats_kiwi_space() -> None:
    tokens = {
        "몸에서": [("몸", "NNG"), ("에서", "JKB")],
        "일주": [("일주", "NNG")],
        "천": [("천", "NNG")],
        "시키는": [("시키", "XSV"), ("는", "ETM")],
    }
    engine = _engine(tokens, {"일주천": 2})

    joined, flags = engine.glue(["몸에서 일주", "천 시키는"])

    assert flags == (False,)
    assert joined == "몸에서 일주천 시키는"
    assert engine.corpus_joins == 1


def test_compound_uses_whole_paragraph_context() -> None:
    """줄 조각을 따로 분석하면 '공들이'가 동사로 읽혀 보정이 막힌다(v5 버그)."""
    tokens = {
        "패도적인": [("패도적인", "NNG")],
        "많은": [("많", "VA"), ("은", "ETM")],
        "마": [("마", "IC")],  # 조각만 보면 감탄사로 읽힌다
        "공들이": [("공", "NNG"), ("들", "XSN"), ("이", "JKS")],
        "개발되어": [("개발", "NNG"), ("되", "XSV"), ("어", "EC")],
    }
    engine = _engine(tokens, {"마공들": 2, "마공": 4})

    joined, flags = engine.glue(["패도적인 많은 마", "공들이 개발되어"])

    assert flags == (False,)
    assert joined == "패도적인 많은 마공들이 개발되어"


def test_unknown_compound_keeps_kiwi_space() -> None:
    tokens = {
        "하늘을": [("하늘", "NNG"), ("을", "JKO")],
        "가르며": [("가르", "VV"), ("며", "EC")],
    }
    engine = _engine(tokens, {})

    _, flags = engine.glue(["하늘을", "가르며"])

    assert flags == (True,)


def test_veto_when_both_halves_are_frequent_words() -> None:
    """독립 단어로 확인된 횟수가 많으면 붙이지 않는다(접두 조각 카운트가 아니라)."""
    tokens = {
        "필요": [("필요", "NNG")],
        "없는": [("없는", "NNG")],
    }
    engine = _engine(
        tokens,
        {"필요": 9, "없는": 7, "필요없는": 2},
        exact={"필요": 9, "없는": 7},
    )

    _, flags = engine.glue(["필요", "없는"])

    assert flags == (True,)


def test_particle_ending_blocks_join() -> None:
    tokens = {
        "그가": [("그", "NP"), ("가", "JKS")],
        "죽은": [("죽은", "NNG")],
    }
    engine = _engine(tokens, {"가죽": 18})

    _, flags = engine.glue(["그가", "죽은"])

    assert flags == (True,)


def test_verb_start_blocks_join() -> None:
    tokens = {
        "알": [("알", "NNG")],
        "수": [("수", "NNG")],
        "있었다": [("있", "VV"), ("었", "EP"), ("다", "EF")],
    }
    engine = _engine(tokens, {"수있": 5})

    _, flags = engine.glue(["알 수", "있었다"])

    assert flags == (True,)


def test_record_form_strips_trailing_particle() -> None:
    tokens = {
        "경공": [("경공", "NNG")],
        "술이": [("술", "NNG"), ("이", "JKS")],
    }
    engine = _engine(tokens, {"경공술이": 2})

    joined, flags = engine.glue(["경공", "술이"])

    assert flags == (False,)
    assert joined == "경공술이"  # 본문은 그대로 붙인다
    assert engine.take_learned_words() == ["경공술"]  # 용어집에는 표제형으로


def test_candidate_requires_contiguous_junction() -> None:
    """줄 안쪽 공백을 건너뛰어 만든 후보로는 붙이지 않는다(근거와 결과 불일치 방지)."""
    tokens = {
        "겨울": [("겨울", "NNG")],
        "바": [("바", "NNG")],
        "람": [("람", "NNG")],
    }
    engine = _engine(tokens, {"겨울바람": 5})

    joined, flags = engine.glue(["겨울 바", "람"])

    assert flags == (True,)
    assert joined == "겨울 바 람"


def test_hardwrap_edges_are_not_independent_word_evidence(tmp_path: Path) -> None:
    """하드랩으로 끊긴 줄 끝/줄 머리 조각은 독립 단어·단어끝 근거로 세지 않는다."""
    folder = tmp_path / "book"
    folder.mkdir()
    (folder / "01권.txt").write_text(
        "머리 천마\n신교 무공을 익혔다.\n끝 문장이다\n", encoding="utf-8"
    )

    index = index_texts(sibling_texts(folder))

    assert index.exact["천마"] == 0  # 줄 끝 조각을 독립 단어로 세지 않는다
    assert index.final["천마"] == 0  # 단어 끝도 확인되지 않았다
    assert index.exact["신교"] == 0  # 앞 줄에서 이어진 조각
    assert index.final["신교"] == 0  # 시작이 확인되지 않았으므로 수집 근거로도 쓰지 않는다
    assert index.final["무공을"] == 1  # 양쪽이 확인된 단어는 그대로 센다
    assert index.count("천마") == 1  # 접두 근거는 그대로 유지한다


def test_join_parts_rebuilds_with_flags() -> None:
    assert join_parts(["가", "나", "다"], (True, False)) == "가 나다"
    assert join_parts(["가", "나"], (False,)) == "가나"
    assert join_parts(["가"], ()) == "가"


def test_set_corpus_clears_cache() -> None:
    pieces = {
        "몸에서": [("몸", "NNG"), ("에서", "JKB")],
        "일주": [("일주", "NNG")],
        "천": [("천", "NNG")],
    }
    engine = _engine(pieces, {})
    first = engine.glue(["몸에서 일주", "천"])
    assert first[1] == (True,)

    engine.set_corpus(CorpusIndex(words=Counter({"일주천": 3}), files=1))
    second = engine.glue(["몸에서 일주", "천"])

    assert second[1] == (False,)


# ------------------------------------------------------------------ 배선
def test_process_file_sets_and_clears_corpus() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        target = folder / "01권.txt"
        target.write_text("머리 일주천 꼬리\n중간 마공들 줄\n", encoding="utf-8")
        engine = GlueEngine()  # Kiwi 없이 배선만 확인

        process_file(
            target,
            CleanOptions(learn_style=True),
            engine,
            write=False,
        )
        assert engine.corpus is not None
        assert engine.corpus.ready

        process_file(
            target,
            CleanOptions(learn_style=False),
            engine,
            write=False,
        )
        assert engine.corpus is None


def run_all() -> int:
    tests = [(name, obj) for name, obj in sorted(globals().items()) if name.startswith("test_")]
    failures = 0
    for name, func in tests:
        needs_dir = "tmp_path" in inspect.signature(func).parameters
        kwargs = {"tmp_path": Path(tempfile.mkdtemp(prefix="kiwitrim_test_"))} if needs_dir else {}
        try:
            func(**kwargs)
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
