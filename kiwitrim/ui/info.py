"""정보(통계) 대화상자와 백업 복원 대화상자."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk

from ..core.cleaner import JobResult
from ..core.encoding import format_bytes
from ..core.segment import MODE_LABELS
from ..core.storage import StorageError, restore_backup


class InfoDialog(tk.Toplevel):
    """선택한 파일의 정리 통계를 보여준다."""

    def __init__(self, master: tk.Misc, result: JobResult | None) -> None:
        super().__init__(master)
        self.title("정보")
        self.transient(master.winfo_toplevel())
        self.resizable(True, False)
        self._lines = self._build_lines(result)

        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        for row, (label, value) in enumerate(self._lines):
            ttk.Label(body, text=label, foreground="#555555", width=12).grid(
                row=row, column=0, sticky="nw", pady=1
            )
            ttk.Label(body, text=value, justify="left", wraplength=460).grid(
                row=row, column=1, sticky="w", pady=1
            )

        buttons = ttk.Frame(self, padding=(14, 0, 14, 12))
        buttons.pack(fill="x")
        ttk.Button(buttons, text="클립보드로 복사", command=self._copy).pack(side="left")
        ttk.Button(buttons, text="닫기", command=self.destroy).pack(side="right")

        self.bind("<Escape>", lambda _e: self.destroy())
        self.update_idletasks()
        self._center(master)

    def _center(self, master: tk.Misc) -> None:
        parent = master.winfo_toplevel()
        x = parent.winfo_rootx() + (parent.winfo_width() - self.winfo_width()) // 2
        y = parent.winfo_rooty() + 80
        self.geometry(f"+{max(0, x)}+{max(0, y)}")

    @staticmethod
    def _build_lines(result: JobResult | None) -> list[tuple[str, str]]:
        if result is None:
            return [("안내", "목록에서 파일을 먼저 선택해 주세요.")]

        stats = result.stats
        rows: list[tuple[str, str]] = [("파일", result.src.name)]
        if result.out_path is not None:
            rows.append(("저장", str(result.out_path)))
        rows.append(("인코딩", f"{result.encoding_in} → {result.encoding_out}"))
        if stats is not None:
            rows.append(
                (
                    "용량",
                    f"{format_bytes(result.in_size)} → {format_bytes(result.out_size)}",
                )
            )
            rows.append(("줄 수", f"{stats.in_lines} → {stats.out_lines}"))
            rows.append(("문단", f"{stats.paragraphs}개"))
            rows.append(
                (
                    "줄 잇기",
                    f"{stats.junctions}곳 (띄움 {stats.space_joins} / 붙임 {stats.no_space_joins})",
                )
            )
            rows.append(("마침표 보정", f"{stats.period_fixes}곳"))
            rows.append(("공백 정리", f"{stats.space_collapses}곳"))
        rows.append(("규칙", MODE_LABELS.get(result.mode_used, result.mode_used or "-")))
        if result.mode_reason:
            rows.append(("판정 이유", result.mode_reason))
        if result.decode_lossy:
            rows.append(("주의", "원본 인코딩을 완전히 해석하지 못했습니다(일부 글자 손실 가능)."))
        if result.backup_path is not None:
            rows.append(("백업", result.backup_path.name))
        if result.message:
            rows.append(("메시지", result.message))
        return rows

    def _copy(self) -> None:
        text = "\n".join(f"{label}: {value}" for label, value in self._lines)
        self.clipboard_clear()
        self.clipboard_append(text)


class BackupDialog(tk.Toplevel):
    """백업(.bak) 목록에서 골라 원본 자리로 되돌린다."""

    def __init__(
        self,
        master: tk.Misc,
        target: Path,
        backups: list[Path],
        *,
        on_done: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(master)
        self.title("백업에서 복원")
        self.transient(master.winfo_toplevel())
        self._target = target
        self._backups = backups
        self._on_done = on_done

        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=f"대상: {target.name}").pack(anchor="w")
        ttk.Label(
            body,
            text="복원하면 현재 파일은 .before-restore 로 남습니다.",
            foreground="#555555",
        ).pack(anchor="w", pady=(2, 8))

        self.listbox = tk.Listbox(body, height=min(8, max(3, len(backups))), activestyle="dotbox")
        for item in backups:
            self.listbox.insert("end", self._describe(item))
        self.listbox.pack(fill="both", expand=True)
        if backups:
            self.listbox.selection_set(0)

        buttons = ttk.Frame(self, padding=(14, 0, 14, 12))
        buttons.pack(fill="x")
        ttk.Button(buttons, text="복원", command=self._restore).pack(side="right")
        ttk.Button(buttons, text="취소", command=self.destroy).pack(side="right", padx=(0, 6))

        self.bind("<Escape>", lambda _e: self.destroy())
        self.listbox.bind("<Double-1>", lambda _e: self._restore())

    @staticmethod
    def _describe(path: Path) -> str:
        try:
            stat = path.stat()
            size = format_bytes(stat.st_size)
            stamp = datetime.fromtimestamp(stat.st_mtime).astimezone().strftime("%Y-%m-%d %H:%M:%S")
        except OSError:
            size, stamp = "?", "?"
        return f"{path.name}    {size}    {stamp}"

    def _restore(self) -> None:
        selection = self.listbox.curselection()
        if not selection:
            messagebox.showinfo("복원", "백업을 먼저 선택해 주세요.", parent=self)
            return
        backup = self._backups[selection[0]]
        if not messagebox.askyesno(
            "복원 확인",
            f"{backup.name} 내용으로 {self._target.name} 을(를) 되돌릴까요?",
            parent=self,
        ):
            return
        try:
            restore_backup(backup, self._target)
        except StorageError as exc:
            messagebox.showerror("복원 실패", str(exc), parent=self)
            return
        messagebox.showinfo("복원 완료", f"{self._target.name} 을(를) 되돌렸습니다.", parent=self)
        self.destroy()
        if self._on_done is not None:
            self._on_done()
