"""용어집(누적 사용자 사전) 테스트."""

from __future__ import annotations

import inspect
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kiwitrim.core.corpus import CorpusIndex
from kiwitrim.core.glossary import (
    HEADER,
    merge_glossary,
    prune_glossary,
    read_glossary,
    write_glossary,
)
from kiwitrim.core.glue import GlueEngine


class _Token:
    __slots__ = ("form", "tag")

    def __init__(self, form: str, tag: str) -> None:
        self.form = form
        self.tag = tag


class FakeKiwi:
    """분석 + 사용자 사전 등록만 흉내 내는 대역."""

    def __init__(self, tokens: dict[str, list[tuple[str, str]]] | None = None) -> None:
        self.tokens = tokens or {}
        self.added: list[tuple[str, str]] = []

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

    def add_user_word(self, word: str, tag: str = "NNG", score: float = 0.0, **_: object) -> bool:
        self.added.append((word, tag))
        return True


# ------------------------------------------------------------------ 파일 입출력
def test_sanitize_key_keeps_titles_and_author(tmp_path: Path) -> None:
    from kiwitrim.core import glossary

    assert glossary.sanitize_key("묵향 01권") == "묵향 01권"
    assert glossary.sanitize_key("어둠의검-김작가") == "어둠의검-김작가"
    assert glossary.sanitize_key("a/b:c*d") == "a_b_c_d"
    assert glossary.sanitize_key("   ") == "default"


def test_series_path_uses_scope_key(tmp_path: Path, monkeypatch) -> None:
    from kiwitrim.core import glossary

    monkeypatch.setenv("KIWITRIM_HOME", str(tmp_path / "home"))
    file = tmp_path / "books" / "어둠의검-김작가" / "01권.txt"
    file.parent.mkdir(parents=True)
    file.write_text("가 나\n", encoding="utf-8")

    by_file = glossary.series_path(file, "file")
    by_folder = glossary.series_path(file, "folder")

    assert by_file.name == "01권.txt"
    assert by_folder.name == "어둠의검-김작가.txt"
    assert by_file.parent == tmp_path / "home" / glossary.SERIES_DIR_NAME


def test_merge_and_read_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "glossary.txt"

    added, total = merge_glossary(["일주천", "마공", "일주천"], path)
    assert (added, total) == (2, 2)

    words = read_glossary(path)
    assert words == {"일주천": "NNG", "마공": "NNG"}
    assert path.read_text(encoding="utf-8").startswith(HEADER)


def test_merge_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "glossary.txt"
    merge_glossary(["일주천"], path)
    added, total = merge_glossary(["일주천"], path)
    assert (added, total) == (0, 1)


def test_read_ignores_comments_and_blank_lines(tmp_path: Path) -> None:
    path = tmp_path / "glossary.txt"
    path.write_text("# 주석\n\n일주천\tNNG\n마공\n", encoding="utf-8")

    words = read_glossary(path)

    assert words == {"일주천": "NNG", "마공": "NNG"}


def test_read_missing_file_returns_empty(tmp_path: Path) -> None:
    assert read_glossary(tmp_path / "없음.txt") == {}


def test_default_path_prefers_program_dir(tmp_path: Path, monkeypatch) -> None:
    """KIWITRIM_HOME이 없으면 프로그램 폴더에 저장한다."""
    from kiwitrim.core import glossary

    program = tmp_path / "program"
    program.mkdir()
    monkeypatch.delenv("KIWITRIM_HOME", raising=False)
    monkeypatch.setattr(glossary, "program_dir", lambda: program)

    assert glossary.default_path() == program / glossary.GLOSSARY_NAME


def test_default_path_falls_back_when_read_only(tmp_path: Path, monkeypatch) -> None:
    """프로그램 폴더에 쓸 수 없으면 설정 폴더를 쓴다."""
    from kiwitrim.core import glossary

    readonly = tmp_path / "readonly"
    readonly.mkdir()
    home = tmp_path / "home"
    monkeypatch.delenv("KIWITRIM_HOME", raising=False)
    monkeypatch.setattr(glossary, "program_dir", lambda: readonly)
    monkeypatch.setattr(glossary, "_is_writable", lambda _folder: False)
    monkeypatch.setattr(glossary, "config_dir", lambda: home)

    assert glossary.default_path() == home / glossary.GLOSSARY_NAME


def test_migrate_legacy_copies_old_glossary(tmp_path: Path, monkeypatch) -> None:
    from kiwitrim.core import glossary

    home = tmp_path / "home"
    home.mkdir()
    write_glossary({"천마신교": "NNG"}, home / glossary.GLOSSARY_NAME)
    program = tmp_path / "program"
    program.mkdir()
    monkeypatch.setattr(glossary, "config_dir", lambda: home)

    moved = glossary.migrate_legacy(program / glossary.GLOSSARY_NAME)

    assert moved is True
    assert read_glossary(program / glossary.GLOSSARY_NAME) == {"천마신교": "NNG"}


def test_prune_glossary_removes_general_words(tmp_path: Path) -> None:
    path = tmp_path / "glossary.txt"
    write_glossary({"협정서": "NNG", "천마신교": "NNG"}, path)

    removed = prune_glossary({"협정서", "없는단어"}, path)

    assert removed == 1
    assert read_glossary(path) == {"천마신교": "NNG"}


def test_write_creates_parent_directory(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "glossary.txt"
    write_glossary({"마공": "NNG"}, path)
    assert read_glossary(path) == {"마공": "NNG"}


# ------------------------------------------------------------------ 엔진 연결
def _engine(tokens: dict[str, list[tuple[str, str]]], words: dict[str, int]) -> GlueEngine:
    engine = GlueEngine()
    engine._kiwi = FakeKiwi(tokens)
    engine.set_corpus(CorpusIndex(words=Counter(words), files=1))
    return engine


def test_engine_collects_learned_words() -> None:
    tokens = {
        "몸에서": [("몸", "NNG"), ("에서", "JKB")],
        "일주": [("일주", "NNG")],
        "천": [("천", "NNG")],
        "시키는": [("시키", "XSV"), ("는", "ETM")],
    }
    engine = _engine(tokens, {"일주천": 2})

    _, flags = engine.glue(["몸에서 일주", "천 시키는"])

    assert flags == (False,)
    assert engine.take_learned_words() == ["일주천"]
    assert engine.take_learned_words() == []  # 꺼내면 비워진다


def test_load_glossary_registers_evidence(tmp_path: Path) -> None:
    path = tmp_path / "glossary.txt"
    write_glossary({"일주천": "NNG", "마공": "NNG"}, path)
    engine = GlueEngine()
    engine._kiwi = FakeKiwi()

    first = engine.load_glossary(path)
    second = engine.load_glossary(path)

    assert first == 2
    assert second == 2  # 이미 읽었으면 다시 세지 않는다
    # 용어집은 Kiwi 사전에 주입하지 않고 '근거'로만 쓴다
    assert engine._kiwi.added == []
    assert engine._evidence == frozenset({"일주천", "마공"})


def test_load_glossary_handles_missing_file(tmp_path: Path) -> None:
    engine = GlueEngine()
    assert engine.load_glossary(tmp_path / "없음.txt") == 0
    assert engine.glossary_words == 0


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
