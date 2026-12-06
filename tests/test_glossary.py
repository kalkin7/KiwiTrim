"""용어집(누적 사용자 사전) 테스트."""

from __future__ import annotations

import inspect
import sys
import tempfile
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kiwitrim.core.corpus import CorpusIndex
from kiwitrim.core.glossary import (
    HEADER,
    import_series_glossary,
    merge_glossary,
    prune_glossary,
    read_glossary,
    write_glossary,
)
from kiwitrim.core.glue import GlueEngine, GlueMode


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

    assert by_file.name.startswith("01권-") and by_file.suffix == ".txt"
    assert by_folder.name.startswith("어둠의검-김작가-")
    assert by_file.parent == tmp_path / "home" / glossary.SERIES_DIR_NAME


def test_series_keys_separate_same_named_folders(tmp_path: Path, monkeypatch) -> None:
    """이름이 같은 다른 폴더·파일이 같은 용어집을 공유하면 안 된다."""
    from kiwitrim.core import glossary

    monkeypatch.setenv("KIWITRIM_HOME", str(tmp_path / "home"))
    first = tmp_path / "A" / "1권"
    second = tmp_path / "B" / "1권"
    for folder in (first, second):
        folder.mkdir(parents=True)
    one = first / "01권.txt"
    two = second / "01권.txt"
    one.write_text("가\n", encoding="utf-8")
    two.write_text("나\n", encoding="utf-8")

    assert glossary.series_path(one, "file") != glossary.series_path(two, "file")
    assert glossary.series_path(one, "folder") != glossary.series_path(two, "folder")


def test_series_scope_changes_key(tmp_path: Path, monkeypatch) -> None:
    """범위가 다르면 근거 범위가 다르므로 용어집도 따로 둔다."""
    from kiwitrim.core import glossary

    monkeypatch.setenv("KIWITRIM_HOME", str(tmp_path / "home"))
    src = tmp_path / "book" / "01권.txt"
    src.parent.mkdir(parents=True)
    src.write_text("가\n", encoding="utf-8")

    keys = {
        glossary.series_path(src, scope).name
        for scope in ("file", "folder", "recursive")
    }
    assert len(keys) == 3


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


def test_default_path_stays_in_program_dir(tmp_path: Path, monkeypatch) -> None:
    """쓸 수 없는 폴더라도 %APPDATA%로 **조용히** 옮기지 않는다(사용자 계약)."""
    from kiwitrim.core import glossary

    program = tmp_path / "readonly"
    program.mkdir()
    monkeypatch.delenv("KIWITRIM_HOME", raising=False)
    monkeypatch.setattr(glossary, "program_dir", lambda: program)

    assert glossary.default_path() == program / glossary.GLOSSARY_NAME
    assert glossary.series_dir() == program / glossary.SERIES_DIR_NAME


def test_write_glossary_reports_failure(tmp_path: Path, monkeypatch) -> None:
    """저장 실패를 조용히 삼키지 않는다(사용자에게 알려야 한다)."""
    from kiwitrim.core import glossary

    def boom(_path, _text, *, replace: bool = True, verify=None) -> None:
        raise OSError("액세스 거부")

    monkeypatch.setattr(glossary, "atomic_write_text", boom)

    with pytest.raises(glossary.GlossaryError):
        glossary.write_glossary({"마공": "NNG"}, tmp_path / "glossary.txt")


def test_merge_keeps_both_when_two_threads_write(tmp_path: Path) -> None:
    """동시 갱신에서 한쪽 단어가 사라지지 않는다(읽기-수정-쓰기 직렬화)."""
    from concurrent.futures import ThreadPoolExecutor

    path = tmp_path / "glossary.txt"
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(merge_glossary, [word], path)
            for word in ("천마신교", "암흑마교")
        ]
        for future in futures:
            future.result()

    assert set(read_glossary(path)) == {"천마신교", "암흑마교"}


def test_file_scope_separates_whitespace_name_variants(
    tmp_path: Path, monkeypatch
) -> None:
    """같은 폴더의 `Vol  1.txt`·`Vol 1.txt`도 다른 시리즈로 본다."""
    from kiwitrim.core import glossary

    monkeypatch.setenv("KIWITRIM_HOME", str(tmp_path / "home"))
    folder = tmp_path / "book"
    folder.mkdir()
    wide = folder / "Vol  1.txt"
    narrow = folder / "Vol 1.txt"
    wide.write_text("가\n", encoding="utf-8")
    narrow.write_text("나\n", encoding="utf-8")

    assert glossary.series_path(wide, "file") != glossary.series_path(narrow, "file")


def test_engine_clear_glossary_allows_reload(tmp_path: Path) -> None:
    """학습을 껐다 켜도(근거를 비우면) 같은 시리즈를 다시 읽는다."""
    path = tmp_path / "series.txt"
    write_glossary({"천마신교": "NNG"}, path)
    engine = GlueEngine()

    assert engine.load_glossary(path) == 1
    engine.clear_glossary()
    assert engine.glossary_words == 0
    assert engine.load_glossary(path) == 1


def test_import_series_glossary_merges_without_touching_source(tmp_path: Path) -> None:
    source = tmp_path / "old.txt"
    target = tmp_path / "new.txt"
    write_glossary({"천마신교": "NNP"}, source)
    write_glossary({"암흑마교": "NNG"}, target)
    before = source.read_bytes()

    added, total = import_series_glossary(source, target)

    assert (added, total) == (1, 2)
    assert read_glossary(target) == {"암흑마교": "NNG", "천마신교": "NNP"}
    assert source.read_bytes() == before


def test_import_refuses_unreadable_target(tmp_path: Path) -> None:
    """읽을 수 없는 용어집을 빈 것으로 보고 덮어쓰지 않는다."""
    from kiwitrim.core.glossary import GlossaryError

    source = tmp_path / "old.txt"
    write_glossary({"천마신교": "NNG"}, source)
    target = tmp_path / "new.txt"
    broken = b"\xff\xfe broken glossary"
    target.write_bytes(broken)

    with pytest.raises(GlossaryError):
        import_series_glossary(source, target)

    assert target.read_bytes() == broken


def test_write_checked_refuses_file_that_appeared(tmp_path: Path) -> None:
    """읽을 때 없던 용어집이 그 사이 생겼으면 덮어쓰지 않는다."""
    from kiwitrim.core import glossary
    from kiwitrim.core.glossary import GlossaryError
    from kiwitrim.core.storage import file_stamp

    target = tmp_path / "g.txt"
    assert file_stamp(target) is None
    target.write_text("# 다른 프로그램\n천마신교\tNNG\n", encoding="utf-8")

    with pytest.raises(GlossaryError):
        glossary._write_checked({"마공": "NNG"}, target, None)

    assert "천마신교" in target.read_text(encoding="utf-8")


def test_write_checked_refuses_changed_stamp(tmp_path: Path) -> None:
    """읽은 뒤에 다른 편집기가 바꿨으면 쓰지 않는다."""
    from kiwitrim.core import glossary
    from kiwitrim.core.glossary import GlossaryError
    from kiwitrim.core.storage import file_stamp

    target = tmp_path / "g.txt"
    target.write_text("# 처음\n", encoding="utf-8")
    stamp = file_stamp(target)
    target.write_text("# 바뀜 그리고 더 길어진 내용\n", encoding="utf-8")

    with pytest.raises(GlossaryError):
        glossary._write_checked({}, target, stamp)

    assert "바뀜" in target.read_text(encoding="utf-8")


def test_glossary_write_checks_content_digest(tmp_path: Path) -> None:
    """크기·수정시각이 같아도 내용이 다르면(해시 지문) 쓰지 않는다."""
    import os

    from kiwitrim.core import glossary
    from kiwitrim.core.glossary import GlossaryError
    from kiwitrim.core.storage import file_sha256, file_stamp

    target = tmp_path / "g.txt"
    target.write_text("# A\n천마신교\tNNG\n", encoding="utf-8")
    stamp = file_stamp(target)
    assert stamp is not None
    digest = file_sha256(target)
    before_len = len(target.read_bytes())
    replaced = "# A\n암흑마교\tNNG\n"  # 같은 바이트 길이(개행 변환 포함)
    target.write_text(replaced, encoding="utf-8")
    assert len(target.read_bytes()) == before_len
    os.utime(target, ns=(stamp[1], stamp[1]))  # mtime까지 되돌린다

    with pytest.raises(GlossaryError):
        glossary._write_checked({"마공": "NNG"}, target, stamp, digest)

    assert target.read_text(encoding="utf-8") == replaced


def test_engine_reloads_when_series_changes(tmp_path: Path) -> None:
    """다른 시리즈로 넘어가면 이전 용어집이 남지 않는다."""
    first = tmp_path / "a.txt"
    second = tmp_path / "b.txt"
    write_glossary({"천마신교": "NNG"}, first)
    write_glossary({"암흑마교": "NNG"}, second)
    engine = GlueEngine()

    assert engine.load_glossary(first) == 1
    assert engine._evidence == frozenset({"천마신교"})

    assert engine.load_glossary(second) == 1
    assert engine._evidence == frozenset({"암흑마교"})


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


def test_engine_reloads_glossary_when_disk_file_changes(tmp_path: Path) -> None:
    """같은 경로라도 디스크 용어집이 바뀌면(가져오기·미리보기 저장 등) 다시 읽는다."""
    path = tmp_path / "series.txt"
    write_glossary({"천마신교": "NNG"}, path)
    engine = GlueEngine()

    assert engine.load_glossary(path) == 1
    assert engine._evidence == frozenset({"천마신교"})

    merge_glossary(["암흑마교", "청월검법"], path)
    assert engine.load_glossary(path) == 3
    assert engine._evidence == frozenset({"천마신교", "암흑마교", "청월검법"})


def test_engine_adopt_backend_shares_kiwi_without_mutating_cache(tmp_path: Path) -> None:
    """fork된 미리보기 엔진에서 Kiwi 인스턴스만 이어받고 근거·캐시는 격리한다."""
    parent = GlueEngine()
    forked = parent.fork()
    forked._kiwi = FakeKiwi()
    forked.model_note = "모델 복사"
    forked.set_lexicon({"협정서"})

    parent.adopt_backend(forked)

    assert parent.backend is forked.backend
    assert parent.model_note == "모델 복사"
    assert parent.lexicon_words == frozenset()
    assert parent._cache == {}


def test_set_mode_clears_stale_warmup_error_and_adopt_respects_mode() -> None:
    """KIWI 외 모드로 바꾸면 이전 warmup_error가 비워지고, 비-KIWI 상태에서는 오류를 이어받지 않는다."""
    parent = GlueEngine(GlueMode.KIWI.value)
    parent.warmup_error = "이전 오류"
    parent.set_mode(GlueMode.SPACE.value)
    assert parent.warmup_error is None

    forked = parent.fork()
    forked.warmup_error = "실패"
    parent.adopt_backend(forked)
    assert parent.warmup_error is None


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
