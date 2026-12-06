"""다운로드 진행률 대화상자(첫 실행·수동 내려받기).

작업은 백그라운드 스레드에서 돌고, UI는 queue로만 갱신한다(tkinter 규칙).
작업 함수는 `(progress, cancelled) -> (ok, message)` 형태다.
"""

from __future__ import annotations

import contextlib
import queue
import threading
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from ..core.download import DownloadCancelled, DownloadError

TaskFn = Callable[[Callable[[str, float], None], Callable[[], bool]], tuple[bool, str]]


class DownloadDialog(tk.Toplevel):
    """진행률·취소가 있는 모달 대화상자."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        title: str,
        message: str,
        task: TaskFn,
        on_done: Callable[[bool], None] | None = None,
    ) -> None:
        super().__init__(master)
        self.title(title)
        self.transient(master.winfo_toplevel())
        self.resizable(False, False)
        with contextlib.suppress(tk.TclError):
            self.grab_set()
        self._task = task
        self._on_done = on_done
        self._events: queue.Queue[tuple[str, object, object]] = queue.Queue()
        self._cancelled = threading.Event()
        self._finished = False

        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=message, wraplength=440, justify="left").pack(anchor="w")
        self.status = tk.StringVar(value="준비 중…")
        ttk.Label(body, textvariable=self.status, foreground="#0b5cad").pack(
            anchor="w", pady=(10, 4)
        )
        self.progress = ttk.Progressbar(body, mode="determinate", length=460, maximum=1.0)
        self.progress.pack(fill="x")
        row = ttk.Frame(body)
        row.pack(fill="x", pady=(12, 0))
        self.close_btn = ttk.Button(row, text="닫기", command=self._close, state="disabled")
        self.close_btn.pack(side="right")
        self.cancel_btn = ttk.Button(row, text="취소", command=self._cancel)
        self.cancel_btn.pack(side="right", padx=(0, 6))

        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.after(80, self._poll)
        threading.Thread(target=self._run, daemon=True, name="KiwiTrimDownload").start()

    # ------------------------------------------------------------------ 실행
    def _report(self, text: str, fraction: float) -> None:
        self._events.put(("progress", text, fraction))

    def _run(self) -> None:
        try:
            ok, message = self._task(self._report, self._cancelled.is_set)
        except DownloadCancelled as exc:
            ok, message = False, str(exc)
        except DownloadError as exc:
            ok, message = False, str(exc)
        except Exception as exc:  # noqa: BLE001 - 어떤 예외도 UI로 전달
            ok, message = False, f"예상하지 못한 오류: {exc}"
        self._events.put(("done", ok, message))

    def _poll(self) -> None:
        try:
            while True:
                kind, first, second = self._events.get_nowait()
                if kind == "progress":
                    self.status.set(str(first))
                    self.progress.configure(value=max(0.0, min(1.0, float(second))))  # type: ignore[arg-type]
                else:
                    self._finish(bool(first), str(second))
                    return
        except queue.Empty:
            pass
        if not self._finished:
            self.after(120, self._poll)

    def _finish(self, ok: bool, message: str) -> None:
        self._finished = True
        self.cancel_btn.configure(state="disabled")
        self.close_btn.configure(state="normal")
        if ok:
            self.progress.configure(value=1.0)
            self.status.set(message or "완료했습니다.")
            if self._on_done is not None:
                self._on_done(True)
            self.after(600, self._close)
            return
        self.status.set(message or "실패했습니다.")
        if self._on_done is not None:
            self._on_done(False)

    def _cancel(self) -> None:
        if self._finished:
            self._close()
            return
        self._cancelled.set()
        self.status.set("취소 중…")

    def _close(self) -> None:
        if not self._finished:
            self._cancelled.set()
        with contextlib.suppress(tk.TclError):
            self.destroy()
