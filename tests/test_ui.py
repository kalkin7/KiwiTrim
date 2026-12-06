"""UI·워커 회귀 테스트."""

from __future__ import annotations

import queue
import sys
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont
from tkinter import ttk

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kiwitrim.core.cleaner import CleanOptions, CleanResult, CleanStats, JobResult
from kiwitrim.core.glue import GlueEngine, GlueMode
from kiwitrim.core.runtime import RuntimeInfo, RuntimeSource
from kiwitrim.core.segment import Mode
from kiwitrim.core.settings import AppSettings
from kiwitrim.ui.app import KiwiTrimApp, app_icon_path
from kiwitrim.ui.filelist import _COLUMN_SAMPLES, _TREE_STYLE, FileList
from kiwitrim.ui.info import InfoDialog
from kiwitrim.ui.options import OptionsPanel
from kiwitrim.ui.preview import PreviewWindow
from kiwitrim.ui.worker import CleanWorker, WorkerEvent


def _make_root() -> tk.Tk:
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk 초기화 불가: {exc}")
    root.withdraw()
    return root


def test_clean_worker_stops_after_fatal_warmup(tmp_path: Path) -> None:
    src = tmp_path / "01.txt"
    src.write_text("가\n", encoding="utf-8")
    events: queue.Queue[WorkerEvent] = queue.Queue()
    worker = CleanWorker(GlueEngine(), CleanOptions(), [src], events, write=False)
    worker._warmup = lambda: (_ for _ in ()).throw(RuntimeError("boom"))  # type: ignore[method-assign]

    worker.run()

    emitted: list[WorkerEvent] = []
    while not events.empty():
        emitted.append(events.get_nowait())
    assert [ev.kind for ev in emitted] == ["fatal"]


def test_info_dialog_only_warns_decode_lossy() -> None:
    changed_only = JobResult(
        src=Path("a.txt"),
        encoding_in="CP949",
        encoding_out="utf-8",
        lossy=True,
        decode_lossy=False,
    )
    rows = InfoDialog._build_lines(changed_only)
    assert not any(label == "주의" for label, _value in rows)

    actual_lossy = JobResult(
        src=Path("a.txt"),
        encoding_in="UTF-8",
        encoding_out="utf-8",
        lossy=True,
        decode_lossy=True,
    )
    rows_lossy = InfoDialog._build_lines(actual_lossy)
    assert any(label == "주의" for label, _value in rows_lossy)


def test_options_load_from_syncs_glue_combo_and_mode_hint() -> None:
    root = _make_root()
    try:
        panel = OptionsPanel(root)
        settings = AppSettings(mode=Mode.PUNCT.value, glue_mode=GlueMode.NOSPACE.value)
        panel.load_from(settings)

        assert panel._glue_combo.get() == "항상 붙이기"
        assert "문장부호" in panel.mode_hint.cget("text")
    finally:
        root.destroy()


def test_preview_window_stays_open_when_on_save_returns_false() -> None:
    root = _make_root()
    try:
        clean = CleanResult(
            text="가\n",
            stats=CleanStats(),
            mode_used=Mode.LAYOUT.value,
            mode_reason="",
        )
        win = PreviewWindow(
            root,
            path=Path("a.txt"),
            before="가\n",
            clean=clean,
            in_size=3,
            out_size=3,
            on_save=lambda: False,
        )
        win._save()
        assert win.winfo_exists()
        win.destroy()
    finally:
        root.destroy()


def test_app_startup_preserves_kiwi_status_label(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("KIWITRIM_HOME", str(tmp_path))
    fake_rt = RuntimeInfo(source=RuntimeSource.SYSTEM, path=tmp_path, version="0.23.1")
    monkeypatch.setattr("kiwitrim.ui.app.resolve", lambda *_a, **_k: fake_rt)
    monkeypatch.setattr("kiwitrim.ui.app.activate", lambda info: info)

    app = KiwiTrimApp()
    app.withdraw()
    try:
        app.update_idletasks()
        assert app.kiwi_var.get() != "Kiwi 대기 중"
        assert "0.23.1" in app.kiwi_var.get()
    finally:
        app.destroy()


def test_filelist_scales_rowheight_and_columns_for_font() -> None:
    root = _make_root()
    try:
        fl = FileList(root)
        font = tkfont.nametofont("TkDefaultFont")
        linespace = int(font.metrics("linespace"))
        rowheight = int(ttk.Style(root).lookup(_TREE_STYLE, "rowheight"))
        assert rowheight >= linespace + 6
        for col in ("enc", "size", "lines", "mode", "status"):
            assert int(fl.tree.column(col, "width")) > font.measure(_COLUMN_SAMPLES[col])
    finally:
        root.destroy()


def test_app_icon_resolves_and_applies(tmp_path: Path, monkeypatch) -> None:
    icon = app_icon_path()
    assert icon is not None
    assert icon.is_file()
    assert icon.stat().st_size > 10_000

    monkeypatch.setenv("KIWITRIM_HOME", str(tmp_path))
    monkeypatch.setattr("kiwitrim.ui.app.resolve", lambda *_a, **_k: None)
    app = KiwiTrimApp()
    app.withdraw()
    try:
        app._apply_icon()
    finally:
        app.destroy()
