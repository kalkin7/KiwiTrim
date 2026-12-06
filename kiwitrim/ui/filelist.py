"""파일 목록 Treeview."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from tkinter import font as tkfont
from tkinter import ttk
from typing import Literal

from ..core.cleaner import JobResult
from ..core.encoding import format_bytes
from ..core.segment import MODE_LABELS

STATUS_WAIT = "대기"
STATUS_RUNNING = "처리 중"
STATUS_DONE = "완료"
STATUS_ERROR = "실패"
STATUS_STOPPED = "중지"
STATUS_WARN = "확인 필요"

_Anchor = Literal["nw", "n", "ne", "w", "center", "e", "sw", "s", "se"]

_TREE_STYLE = "KiwiTrim.Treeview"

_COLUMNS: tuple[tuple[str, str, int, _Anchor], ...] = (
    ("name", "파일명", 320, "w"),
    ("enc", "인코딩", 90, "center"),
    ("size", "크기 전→후", 150, "e"),
    ("lines", "줄수 전→후", 120, "e"),
    ("mode", "규칙", 150, "center"),
    ("status", "상태", 90, "center"),
)

_COLUMN_SAMPLES: dict[str, str] = {
    "name": "묵향 01권_샘플_파일명.txt",
    "enc": "UTF-8 BOM",
    "size": "999.9 KB → 999.9 KB",
    "lines": "123456 → 123456",
    "mode": "문장부호 기반 (범용)",
    "status": "확인 필요",
}


@dataclass(frozen=True)
class Row:
    """목록 한 줄의 표시 값."""

    name: str
    enc: str = "-"
    size: str = "-"
    lines: str = "-"
    mode: str = "-"
    status: str = STATUS_WAIT


class FileList(ttk.Frame):
    """파일 목록 + 드래그앤드롭 수신."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        on_activate: Callable[[Path], None] | None = None,
        on_drop: Callable[[list[Path]], None] | None = None,
    ) -> None:
        super().__init__(master)
        self._paths: list[Path] = []
        self._keys: dict[str, Path] = {}
        self._on_activate = on_activate
        self._on_drop = on_drop

        font = tkfont.nametofont("TkDefaultFont")
        linespace = max(16, int(font.metrics("linespace")))
        rowheight = max(24, linespace + 8)
        pad = max(20, linespace)
        ttk.Style(self).configure(_TREE_STYLE, rowheight=rowheight)

        self.tree = ttk.Treeview(
            self,
            style=_TREE_STYLE,
            columns=[c[0] for c in _COLUMNS],
            show="headings",
            selectmode="extended",
            height=12,
        )
        for key, title, base_width, anchor in _COLUMNS:
            sample = _COLUMN_SAMPLES.get(key, title)
            measured = max(font.measure(title), font.measure(sample)) + pad
            width = max(base_width, measured)
            self.tree.heading(key, text=title)
            self.tree.column(
                key,
                width=width,
                minwidth=min(width, max(60, base_width)),
                anchor=anchor,
                stretch=(key == "name"),
            )

        scroll = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        self.tree.tag_configure("ok", foreground="#1a7f37")
        self.tree.tag_configure("error", foreground="#b3261e")
        self.tree.tag_configure("warn", foreground="#9a6700")
        self.tree.tag_configure("running", foreground="#0b5cad")
        self.tree.tag_configure("wait", foreground="#4a4a4a")

        self.tree.bind("<Double-1>", self._handle_double_click)
        self.tree.bind("<Return>", self._handle_double_click)

    # ------------------------------------------------------------------ DnD
    def enable_drop(self, register: Callable[[tk.Misc], None]) -> None:
        """드래그앤드롭 등록을 호출자(앱)에게 위임한다."""
        register(self.tree)
        register(self)

    def handle_drop_data(self, data: str, splitlist: Callable[[str], tuple[str, ...]]) -> None:
        """tkdnd가 준 Tcl 리스트 문자열을 경로로 바꿔 콜백에 넘긴다."""
        if self._on_drop is None:
            return
        try:
            raw = splitlist(data)
        except tk.TclError:
            raw = tuple(data.split())
        paths = [Path(item) for item in raw if str(item).strip()]
        if paths:
            self._on_drop(paths)

    def _handle_double_click(self, _event: tk.Event) -> None:
        path = self.selected_path()
        if path is not None and self._on_activate is not None:
            self._on_activate(path)

    # --------------------------------------------------------------- 내용
    @staticmethod
    def key_for(path: Path) -> str:
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        return str(resolved).lower()

    def add_paths(self, paths: Iterable[Path]) -> int:
        """중복을 제외하고 목록에 추가한다. 추가된 개수를 돌려준다."""
        added = 0
        for path in paths:
            key = self.key_for(path)
            if key in self._keys:
                continue
            self._keys[key] = path
            self._paths.append(path)
            self.tree.insert(
                "",
                "end",
                iid=key,
                values=(path.name, "-", "-", "-", "-", STATUS_WAIT),
                tags=("wait",),
            )
            added += 1
        return added

    def clear(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self._paths.clear()
        self._keys.clear()

    def all_paths(self) -> list[Path]:
        return list(self._paths)

    def remove_paths(self, paths: Iterable[Path]) -> None:
        for path in paths:
            key = self.key_for(path)
            if key not in self._keys:
                continue
            self._keys.pop(key, None)
            if path in self._paths:
                self._paths.remove(path)
            if self.tree.exists(key):
                self.tree.delete(key)

    def selected_paths(self) -> list[Path]:
        return [self._keys[iid] for iid in self.tree.selection() if iid in self._keys]

    def selected_path(self) -> Path | None:
        selected = self.selected_paths()
        return selected[0] if selected else None

    # ------------------------------------------------------------- 표시 갱신
    def _update_cells(self, path: Path, row: Row, tag: str) -> None:
        key = self.key_for(path)
        if not self.tree.exists(key):
            return
        self.tree.item(
            key,
            values=(row.name, row.enc, row.size, row.lines, row.mode, row.status),
            tags=(tag,),
        )

    def set_running(self, path: Path) -> None:
        self._update_cells(path, Row(name=path.name, status=STATUS_RUNNING), "running")

    def set_waiting(self, path: Path) -> None:
        self._update_cells(path, Row(name=path.name, status=STATUS_WAIT), "wait")

    def apply_result(self, result: JobResult) -> None:
        stats = result.stats
        size_text = "-"
        lines_text = "-"
        if stats is not None:
            size_text = f"{format_bytes(result.in_size)} → {format_bytes(result.out_size)}"
            lines_text = f"{stats.in_lines} → {stats.out_lines}"

        if result.status == "ok":
            status, tag = STATUS_DONE, "ok"
        elif result.status == "error":
            status, tag = STATUS_ERROR, "error"
        else:
            status, tag = STATUS_STOPPED, "wait"

        if result.status == "ok" and stats is not None and stats.junctions == 0:
            status, tag = STATUS_WARN, "warn"

        row = Row(
            name=result.src.name,
            enc=result.encoding_in or "-",
            size=size_text,
            lines=lines_text,
            mode=MODE_LABELS.get(result.mode_used, "-"),
            status=status,
        )
        self._update_cells(result.src, row, tag)
