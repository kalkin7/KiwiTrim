"""원본 ↔ 정리본 좌우 비교 미리보기 창."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import font as tkfont
from tkinter import ttk

from ..core.cleaner import CleanResult
from ..core.encoding import format_bytes
from ..core.segment import MODE_LABELS


class PreviewWindow(tk.Toplevel):
    """저장 전에 결과를 눈으로 확인하는 창."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        path: Path,
        before: str,
        clean: CleanResult,
        in_size: int,
        out_size: int,
        highlight: bool = True,
        on_save: Callable[[], bool | None] | None = None,
    ) -> None:
        super().__init__(master)
        self.title(f"미리보기 — {path.name}")
        self.transient(master.winfo_toplevel())
        self.geometry("1100x680")
        self.minsize(700, 420)
        self._on_save = on_save
        self._highlight = highlight

        body_font = tkfont.nametofont("TkDefaultFont").copy()
        body_font.configure(size=10)
        self._body_font = body_font

        header = ttk.Frame(self, padding=(12, 10, 12, 6))
        header.pack(fill="x")
        ttk.Label(
            header,
            text=path.name,
            font=tkfont.nametofont("TkDefaultFont").copy(),
        ).pack(side="left")
        ttk.Label(header, text=self._summary(clean, in_size, out_size), foreground="#555555").pack(
            side="left", padx=(12, 0)
        )
        if clean.mode_reason:
            ttk.Label(header, text=f"· {clean.mode_reason}", foreground="#0b5cad").pack(
                side="left", padx=(12, 0)
            )

        panes = ttk.Frame(self, padding=(12, 0, 12, 0))
        panes.pack(fill="both", expand=True)
        panes.rowconfigure(0, weight=1)
        panes.columnconfigure(0, weight=1)
        panes.columnconfigure(1, weight=1)

        self.left = self._make_pane(panes, 0, "원본", before)
        self.right = self._make_pane(panes, 1, "정리본", clean.text)

        self.scroll = ttk.Scrollbar(panes, orient="vertical", command=self._scroll_both)
        self.scroll.grid(row=0, column=2, sticky="ns", padx=(4, 0))
        self.left.configure(yscrollcommand=self.scroll.set)
        self.right.configure(yscrollcommand=self.scroll.set)

        footer = ttk.Frame(self, padding=12)
        footer.pack(fill="x")
        marked = sum(len(cols) for cols in clean.highlights.values())
        ttk.Label(
            footer,
            text=f"줄이 이어진 지점 {marked}곳"
            + (" (노란색)" if self._highlight and marked else ""),
            foreground="#555555",
        ).pack(side="left")
        ttk.Button(footer, text="닫기", command=self.destroy).pack(side="right")
        if self._on_save is not None:
            ttk.Button(footer, text="이 결과로 저장", command=self._save).pack(
                side="right", padx=(0, 6)
            )

        if self._highlight:
            self._apply_highlights(clean.highlights)

        self.bind("<Escape>", lambda _e: self.destroy())
        self.left.focus_set()

    # ------------------------------------------------------------------ 구성
    def _make_pane(
        self,
        parent: ttk.Frame,
        column: int,
        title: str,
        content: str,
    ) -> tk.Text:
        frame = ttk.Frame(parent)
        frame.grid(row=0, column=column, sticky="nsew", padx=(0, 6) if column == 0 else (6, 0))
        frame.rowconfigure(1, weight=1)
        frame.columnconfigure(0, weight=1)

        ttk.Label(frame, text=title, foreground="#333333").grid(row=0, column=0, sticky="w")
        text = tk.Text(
            frame,
            wrap="word",
            font=self._body_font,
            undo=False,
            borderwidth=1,
            relief="solid",
            padx=8,
            pady=6,
            spacing3=2,
        )
        text.grid(row=1, column=0, sticky="nsew")
        text.insert("1.0", content)
        text.configure(state="disabled")
        text.tag_configure("junction", background="#fff1a8")
        text.bind("<MouseWheel>", self._on_wheel)
        text.bind("<Prior>", lambda _e: self._page(-1))
        text.bind("<Next>", lambda _e: self._page(1))
        return text

    def _apply_highlights(self, highlights: dict[int, list[int]]) -> None:
        for line_index, columns in highlights.items():
            line_no = line_index + 1
            for column in columns:
                start = f"{line_no}.{max(0, column - 1)}"
                end = f"{line_no}.{column + 1}"
                self.right.tag_add("junction", start, end)

    @staticmethod
    def _summary(clean: CleanResult, in_size: int, out_size: int) -> str:
        stats = clean.stats
        mode = MODE_LABELS.get(clean.mode_used, clean.mode_used)
        return (
            f"[{mode}] 줄 {stats.in_lines} → {stats.out_lines} · "
            f"접합 {stats.junctions}곳(띄움 {stats.space_joins}/붙임 {stats.no_space_joins}) · "
            f"{format_bytes(in_size)} → {format_bytes(out_size)}"
        )

    # -------------------------------------------------------------- 스크롤 동기
    def _scroll_both(self, *args: str) -> None:
        self.left.yview(*args)
        self.right.yview(*args)

    def _on_wheel(self, event: tk.Event) -> str:
        step = -1 if getattr(event, "delta", 0) > 0 else 1
        self.left.yview_scroll(step, "units")
        self.right.yview_scroll(step, "units")
        return "break"

    def _page(self, direction: int) -> str:
        self.left.yview_scroll(direction, "pages")
        self.right.yview_scroll(direction, "pages")
        return "break"

    # ------------------------------------------------------------------ 저장
    def _save(self) -> None:
        if self._on_save is None:
            return
        saved = self._on_save()
        if saved is not False:
            self.destroy()
