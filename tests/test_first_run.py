"""첫 실행 준비 — 사전 내려받기(ensure_asset)·엔진 자동 설치(ensure_engine)."""

from __future__ import annotations

import gzip
import hashlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kiwitrim.core import lexicon, runtime
from kiwitrim.core.download import DownloadError


def _archive(tmp_path: Path) -> tuple[Path, str]:
    source = tmp_path / "source.txt.gz"
    with gzip.open(source, "wt", encoding="utf-8") as handle:
        handle.write("협정서\n천마신교\n")
    return source, hashlib.sha256(source.read_bytes()).hexdigest()


def _point_lexicon_at(tmp_path: Path, monkeypatch, source: Path, digest: str) -> None:
    program = tmp_path / "program"
    program.mkdir(exist_ok=True)
    monkeypatch.setattr(lexicon, "program_asset_path", lambda: program / lexicon.BUNDLE_NAME)
    monkeypatch.setattr(lexicon, "user_asset_path", lambda: tmp_path / "user" / lexicon.BUNDLE_NAME)
    monkeypatch.setattr(lexicon, "install_dir", lambda: program)
    monkeypatch.setattr(lexicon, "asset_url", lambda: source.as_uri())
    monkeypatch.setattr(lexicon, "asset_sha256", lambda: digest)
    lexicon.clear_cache()


def test_ensure_asset_downloads_into_program_folder(tmp_path: Path, monkeypatch) -> None:
    source, digest = _archive(tmp_path)
    _point_lexicon_at(tmp_path, monkeypatch, source, digest)

    installed = lexicon.ensure_asset()

    assert installed.is_file()
    assert installed == lexicon.program_asset_path()
    words, label = lexicon.load_available()
    assert words == frozenset({"협정서", "천마신교"})
    assert label.startswith("설치된 사전")


def test_ensure_asset_is_noop_when_present(tmp_path: Path, monkeypatch) -> None:
    source, digest = _archive(tmp_path)
    _point_lexicon_at(tmp_path, monkeypatch, source, digest)
    lexicon.ensure_asset()

    monkeypatch.setattr(lexicon, "asset_url", lambda: (tmp_path / "none.bin").as_uri())
    assert lexicon.ensure_asset().is_file()


def test_ensure_asset_rejects_wrong_checksum(tmp_path: Path, monkeypatch) -> None:
    source, _digest = _archive(tmp_path)
    _point_lexicon_at(tmp_path, monkeypatch, source, "0" * 64)

    with pytest.raises(DownloadError):
        lexicon.ensure_asset()

    assert not lexicon.program_asset_path().exists()


def test_ensure_engine_installs_into_program_folder(tmp_path: Path, monkeypatch) -> None:
    portable = tmp_path / "kiwi_runtime"
    monkeypatch.setattr(runtime, "resolve", lambda *_a, **_k: None)
    monkeypatch.setattr(runtime, "is_writable_dir", lambda _path: True)
    monkeypatch.setattr(runtime, "portable_dir", lambda: portable)
    calls: list[Path] = []

    def fake_install(
        target,
        *,
        version=None,
        source=runtime.RuntimeSource.PORTABLE,
        progress=None,
    ):
        calls.append(Path(target))
        return runtime.RuntimeInfo(source=source, path=Path(target), version=version or "")

    monkeypatch.setattr(runtime, "install", fake_install)

    info, error = runtime.ensure_engine()

    assert error == ""
    assert info is not None and info.path == portable
    assert calls == [portable]


def test_ensure_engine_skips_when_runtime_exists(monkeypatch) -> None:
    existing = runtime.RuntimeInfo(source=runtime.RuntimeSource.SYSTEM, path=None)
    monkeypatch.setattr(runtime, "resolve", lambda *_a, **_k: existing)

    def boom(*_args, **_kwargs):
        raise AssertionError("설치하면 안 됩니다")

    monkeypatch.setattr(runtime, "install", boom)

    info, error = runtime.ensure_engine()

    assert info is existing and error == ""


def test_ensure_engine_reports_failure(monkeypatch) -> None:
    monkeypatch.setattr(runtime, "resolve", lambda *_a, **_k: None)
    monkeypatch.setattr(runtime, "is_writable_dir", lambda _path: True)

    def boom(*_args, **_kwargs):
        raise runtime.RuntimeError_("휠을 받지 못했습니다")

    monkeypatch.setattr(runtime, "install", boom)

    info, error = runtime.ensure_engine()

    assert info is None
    assert "휠을 받지 못했습니다" in error


def test_ensure_asset_force_redownloads_existing(tmp_path: Path, monkeypatch) -> None:
    source1 = tmp_path / "source1.txt.gz"
    with gzip.open(source1, "wt", encoding="utf-8") as handle:
        handle.write("협정서\n")
    digest1 = hashlib.sha256(source1.read_bytes()).hexdigest()
    _point_lexicon_at(tmp_path, monkeypatch, source1, digest1)
    lexicon.ensure_asset()

    source2 = tmp_path / "source2.txt.gz"
    with gzip.open(source2, "wt", encoding="utf-8") as handle:
        handle.write("천마신교\n대설산\n")
    digest2 = hashlib.sha256(source2.read_bytes()).hexdigest()
    monkeypatch.setattr(lexicon, "asset_url", lambda: source2.as_uri())
    monkeypatch.setattr(lexicon, "asset_sha256", lambda: digest2)

    # force=False면 기존 유지, force=True면 다시 내려받는다
    lexicon.ensure_asset(force=False)
    words_keep, _ = lexicon.load_available()
    assert words_keep == frozenset({"협정서"})

    lexicon.ensure_asset(force=True)
    words_new, _ = lexicon.load_available()
    assert words_new == frozenset({"천마신교", "대설산"})


def test_ensure_engine_raises_on_cancel(monkeypatch) -> None:
    from kiwitrim.core.download import DownloadCancelled

    monkeypatch.setattr(runtime, "resolve", lambda *_a, **_k: None)
    with pytest.raises(DownloadCancelled):
        runtime.ensure_engine(cancelled=lambda: True)
