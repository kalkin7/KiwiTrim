"""Kiwi 엔진(런타임) 관리 대화상자.

얇은 exe에서 엔진을 처음 확보하거나, 위치를 바꾸거나, 다시 내려받을 때 쓴다.
"""

from __future__ import annotations

import contextlib
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from ..core.runtime import (
    DEFAULT_VERSION,
    RUNTIME_SOURCE_CHOICES,
    RuntimeInfo,
    RuntimeSource,
    diagnose,
    install,
    portable_dir,
    resolve,
    user_dir,
    validate_dir,
)


class RuntimeDialog(tk.Toplevel):
    """엔진 상태 확인 + 설치/변경."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        source: str = "auto",
        custom_path: str = "",
        version: str = DEFAULT_VERSION,
        current: RuntimeInfo | None = None,
    ) -> None:
        super().__init__(master)
        self.title("Kiwi 엔진 관리")
        self.transient(master.winfo_toplevel())
        self.resizable(True, False)
        with contextlib.suppress(tk.TclError):
            self.grab_set()
        self._events: queue.Queue[tuple[str, str, float]] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._result: RuntimeInfo | None = None

        self.var_source = tk.StringVar(value=source)
        self.var_custom = tk.StringVar(value=custom_path)
        self.var_version = tk.StringVar(value=version or DEFAULT_VERSION)
        self.var_target = tk.StringVar(value=str(portable_dir()))
        self.var_status = tk.StringVar(value="")
        self.var_detail = tk.StringVar(value="")

        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)

        ttk.Label(body, text="현재 상태", foreground="#555555").grid(row=0, column=0, sticky="nw")
        ttk.Label(body, textvariable=self.var_status, wraplength=520, justify="left").grid(
            row=0, column=1, columnspan=2, sticky="w"
        )

        ttk.Label(body, text="사용할 엔진", foreground="#555555").grid(
            row=1, column=0, sticky="nw", pady=(10, 0)
        )
        combo = ttk.Combobox(
            body,
            state="readonly",
            width=28,
            values=[label for _value, label in RUNTIME_SOURCE_CHOICES],
        )
        combo.grid(row=1, column=1, sticky="w", pady=(10, 0))
        combo.bind("<<ComboboxSelected>>", lambda _e: self._source_selected(combo))
        self._source_combo = combo

        self.btn_pick = ttk.Button(body, text="폴더 지정", command=self._pick_custom)
        self.btn_pick.grid(row=2, column=2, sticky="e", pady=(6, 0))
        ttk.Entry(body, textvariable=self.var_custom).grid(
            row=2, column=1, sticky="ew", pady=(6, 0)
        )

        ttk.Label(body, text="설치 위치", foreground="#555555").grid(
            row=3, column=0, sticky="nw", pady=(10, 0)
        )
        ttk.Entry(body, textvariable=self.var_target).grid(
            row=3, column=1, sticky="ew", pady=(10, 0)
        )
        ttk.Button(body, text="찾아보기", command=self._pick_target).grid(
            row=3, column=2, sticky="e", pady=(10, 0)
        )

        ttk.Label(body, text="버전", foreground="#555555").grid(
            row=4, column=0, sticky="w", pady=(6, 0)
        )
        version_row = ttk.Frame(body)
        version_row.grid(row=4, column=1, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Entry(version_row, textvariable=self.var_version, width=12).pack(side="left")
        ttk.Label(version_row, text="  (비우면 최신)", foreground="#777777").pack(side="left")
        ttk.Button(version_row, text="기본값", command=self._reset_version).pack(
            side="left", padx=(10, 0)
        )

        self.progress = ttk.Progressbar(body, mode="determinate", maximum=1.0, length=300)
        self.progress.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(12, 0))
        ttk.Label(body, textvariable=self.var_detail, foreground="#555555", wraplength=520).grid(
            row=6, column=0, columnspan=3, sticky="w", pady=(4, 0)
        )

        buttons = ttk.Frame(self, padding=(14, 0, 14, 12))
        buttons.pack(fill="x")
        self.btn_close = ttk.Button(buttons, text="닫기", command=self._request_close)
        self.btn_close.pack(side="right")
        self.btn_install = ttk.Button(buttons, text="내려받아 설치", command=self._install)
        self.btn_install.pack(side="right", padx=(0, 6))
        self.btn_scan = ttk.Button(buttons, text="다시 검색", command=self._refresh)
        self.btn_scan.pack(side="left")

        self._sync_combo(self.var_source.get())
        self._sync_controls()
        self._refresh(current)
        self.protocol("WM_DELETE_WINDOW", self._request_close)
        self.bind("<Escape>", lambda _e: self._request_close())

    def _request_close(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            self.var_detail.set("설치가 끝난 뒤에 닫을 수 있습니다.")
            return
        self.destroy()

    # ------------------------------------------------------------------ 상태
    def _sync_combo(self, value: str) -> None:
        values = [item for item, _label in RUNTIME_SOURCE_CHOICES]
        if value in values:
            self._source_combo.current(values.index(value))

    def _source_selected(self, combo: ttk.Combobox) -> None:
        index = combo.current()
        if 0 <= index < len(RUNTIME_SOURCE_CHOICES):
            self.var_source.set(RUNTIME_SOURCE_CHOICES[index][0])
        self._sync_controls()
        self._refresh()

    def _sync_controls(self) -> None:
        custom = self.var_source.get() == RuntimeSource.CUSTOM.value
        self.btn_pick.configure(state="normal" if custom else "disabled")

    def _reset_version(self) -> None:
        self.var_version.set(DEFAULT_VERSION)

    def _refresh(self, current: RuntimeInfo | None = None) -> None:
        info = current or resolve(self.var_source.get(), self.var_custom.get())
        if info is not None:
            self.var_status.set(info.describe())
            self._result = info
            return
        self._result = None
        rows = diagnose(self.var_source.get(), self.var_custom.get())
        lines = [f"· {label}: {detail}" for _source, label, detail in rows]
        self.var_status.set("사용할 수 있는 Kiwi 엔진을 찾지 못했습니다.\n" + "\n".join(lines))

    # ------------------------------------------------------------------ 선택
    def _pick_custom(self) -> None:
        selected = filedialog.askdirectory(parent=self, title="Kiwi 런타임 폴더 선택")
        if selected:
            self.var_custom.set(selected)
            self.var_source.set(RuntimeSource.CUSTOM.value)
            self._sync_combo(RuntimeSource.CUSTOM.value)
            self._sync_controls()
            self._refresh()

    def _pick_target(self) -> None:
        selected = filedialog.askdirectory(parent=self, title="설치할 폴더 선택")
        if selected:
            self.var_target.set(selected)

    # ------------------------------------------------------------------ 설치
    def _install(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        target = Path(self.var_target.get().strip() or str(portable_dir()))
        if not target.parent.exists():
            messagebox.showerror("설치", f"상위 폴더가 없습니다.\n{target.parent}", parent=self)
            return
        version = self.var_version.get().strip() or None
        source = (
            RuntimeSource.USER
            if target.resolve() == user_dir().resolve()
            else RuntimeSource.PORTABLE
        )
        if not messagebox.askyesno(
            "Kiwi 엔진 내려받기",
            f"인터넷에서 kiwipiepy를 내려받아 아래 폴더에 설치합니다.\n\n{target}\n\n"
            "약 100MB를 내려받습니다. 계속할까요?",
            parent=self,
        ):
            return

        self.btn_install.configure(state="disabled")
        self.btn_close.configure(state="disabled")
        self.progress.configure(value=0.0)
        self.var_detail.set("준비 중…")

        self._worker = threading.Thread(
            target=self._install_worker,
            args=(target, version, source),
            daemon=True,
            name="KiwiRuntimeInstall",
        )
        self._worker.start()
        self.after(100, self._poll)

    def _install_worker(self, target: Path, version: str | None, source: RuntimeSource) -> None:
        try:
            result = install(
                target,
                version=version,
                source=source,
                progress=lambda message, fraction: self._events.put(
                    ("progress", message, fraction)
                ),
            )
        except Exception as exc:  # noqa: BLE001 - 사용자에게 그대로 보여준다
            self._events.put(("error", str(exc), 0.0))
        else:
            self._events.put(("done", result.describe(), 1.0))

    def _poll(self) -> None:
        if not self.winfo_exists():
            return
        finished = False
        try:
            while True:
                kind, message, fraction = self._events.get_nowait()
                if kind == "progress":
                    self.var_detail.set(message)
                    self.progress.configure(value=fraction)
                elif kind == "error":
                    finished = True
                    self.var_detail.set("")
                    self.progress.configure(value=0.0)
                    messagebox.showerror("설치 실패", message, parent=self)
                else:
                    finished = True
                    self.progress.configure(value=1.0)
                    self.var_detail.set(message)
                    messagebox.showinfo(
                        "설치 완료",
                        f"Kiwi 엔진을 설치했습니다.\n\n{message}",
                        parent=self,
                    )
                    self._refresh()
        except queue.Empty:
            pass

        if finished:
            self.btn_install.configure(state="normal")
            self.btn_close.configure(state="normal")
            return
        self.after(100, self._poll)

    # ------------------------------------------------------------------ 결과
    @property
    def selected(self) -> RuntimeInfo | None:
        """현재 선택으로 확인된 엔진."""
        self._refresh()
        return self._result

    def validate_target(self, path: Path) -> str | None:
        return validate_dir(path)
