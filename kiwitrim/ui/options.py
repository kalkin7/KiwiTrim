"""옵션 패널 (기본/고급 탭)."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, ttk

from ..core.cleaner import (
    OUTPUT_CUSTOM_DIR,
    OUTPUT_MODE_CHOICES,
    CleanOptions,
)
from ..core.corpus import SCOPE_CHOICES, SCOPE_FOLDER
from ..core.encoding import ENCODING_CHOICES, NEWLINE_CHOICES
from ..core.glue import GLUE_MODE_CHOICES, GlueMode
from ..core.lexicon import build_from_zip, default_path, describe_available
from ..core.segment import MODE_CHOICES, Mode
from ..core.settings import AppSettings

_MODE_HINTS: dict[str, str] = {
    Mode.AUTO.value: "들여쓰기·문장부호 분포를 보고 규칙을 자동으로 고릅니다.",
    Mode.LAYOUT.value: "들여쓰기 2칸으로 문단을 구분합니다(원본 서식 유지 파일용).",
    Mode.PUNCT.value: "줄 끝 문장부호로 문장 경계를 판단합니다(일반 하드랩 파일용).",
}


class OptionsPanel(ttk.Frame):
    """정리 규칙과 저장 규칙을 편집한다."""

    def __init__(self, master: tk.Misc, *, on_change: Callable[[], None] | None = None) -> None:
        super().__init__(master)
        self._on_change = on_change

        self.var_mode = tk.StringVar(value=Mode.AUTO.value)
        self.var_preserve_titles = tk.BooleanVar(value=True)
        self.var_slash_section = tk.BooleanVar(value=True)
        self.var_collapse_spaces = tk.BooleanVar(value=True)
        self.var_trim_lines = tk.BooleanVar(value=True)
        self.var_period_fix = tk.BooleanVar(value=True)
        self.var_blank = tk.IntVar(value=1)
        self.var_glue = tk.StringVar(value=GlueMode.KIWI.value)
        self.var_learn_style = tk.BooleanVar(value=False)
        self.var_series_scope = tk.StringVar(value=SCOPE_FOLDER)

        self.var_encoding = tk.StringVar(value="same")
        self.var_newline = tk.StringVar(value="same")
        self.var_output_mode = tk.StringVar(value="same_dir")
        self.var_suffix = tk.StringVar(value="-cleaned")
        self.var_out_dir = tk.StringVar(value="")
        self.var_backup = tk.BooleanVar(value=True)
        self.var_highlight = tk.BooleanVar(value=True)
        self.var_lexicon = tk.StringVar(value="")

        notebook = ttk.Notebook(self)
        notebook.pack(fill="both", expand=True)
        basic = ttk.Frame(notebook, padding=10)
        advanced = ttk.Frame(notebook, padding=10)
        notebook.add(basic, text="기본")
        notebook.add(advanced, text="고급")

        self._build_basic(basic)
        self._build_advanced(advanced)

    # ------------------------------------------------------------------ 기본
    def _build_basic(self, parent: ttk.Frame) -> None:
        rules = ttk.LabelFrame(parent, text="문단 규칙", padding=8)
        rules.pack(fill="x")
        for value, label in MODE_CHOICES:
            ttk.Radiobutton(
                rules,
                text=label,
                value=value,
                variable=self.var_mode,
                command=self._notify,
            ).pack(anchor="w")
        self.mode_hint = ttk.Label(rules, text="", foreground="#555555", wraplength=520)
        self.mode_hint.pack(anchor="w", padx=(22, 0), pady=(4, 0))

        detail = ttk.LabelFrame(parent, text="세부 정리", padding=8)
        detail.pack(fill="x", pady=(8, 0))
        checks = (
            (self.var_preserve_titles, "제목·시 줄 보존"),
            (self.var_slash_section, "/// 구분줄 보존"),
            (self.var_collapse_spaces, "이중 공백 정리"),
            (self.var_trim_lines, "좌우 여백 삭제"),
            (self.var_period_fix, "마침표 뒤 공백 보정"),
        )
        for index, (var, label) in enumerate(checks):
            ttk.Checkbutton(
                detail,
                text=label,
                variable=var,
                command=self._notify,
            ).grid(row=index // 2, column=index % 2, sticky="w", padx=(0, 18), pady=2)

        blank_row = (len(checks) + 1) // 2
        ttk.Label(detail, text="문단 사이 빈 줄").grid(
            row=blank_row, column=0, sticky="w", pady=(8, 0)
        )
        spin = ttk.Spinbox(
            detail,
            from_=0,
            to=3,
            width=4,
            textvariable=self.var_blank,
            command=self._notify,
        )
        spin.grid(row=blank_row, column=1, sticky="w", pady=(8, 0))
        spin.bind("<KeyRelease>", lambda _e: self._notify())

        glue = ttk.LabelFrame(parent, text="줄 잇기 판정", padding=8)
        glue.pack(fill="x", pady=(8, 0))
        row = ttk.Frame(glue)
        row.pack(fill="x")
        ttk.Label(row, text="방식").pack(side="left")
        combo = ttk.Combobox(
            row,
            state="readonly",
            width=22,
            values=[label for _value, label in GLUE_MODE_CHOICES],
        )
        combo.current(0)
        combo.pack(side="left", padx=(8, 12))
        combo.bind("<<ComboboxSelected>>", lambda _e: self._glue_selected(combo))
        self._glue_combo = combo
        self.glue_status = ttk.Label(row, text="Kiwi 대기 중", foreground="#0b5cad")
        self.glue_status.pack(side="left")

        ttk.Checkbutton(
            glue,
            text="시리즈 표기 학습 (같은 폴더 텍스트의 붙여쓰기 관례를 따라 보정)",
            variable=self.var_learn_style,
            command=self._notify,
        ).pack(anchor="w", pady=(6, 0))

        scope = ttk.Frame(glue)
        scope.pack(fill="x", pady=(2, 0), padx=(22, 0))
        ttk.Label(scope, text="시리즈 범위").pack(side="left")
        for value, label in SCOPE_CHOICES:
            ttk.Radiobutton(
                scope,
                text=label,
                value=value,
                variable=self.var_series_scope,
                command=self._notify,
            ).pack(side="left", padx=(8, 0))
        ttk.Label(
            glue,
            text=(
                "Kiwi가 띄운 지점만 다시 판단합니다. 같은 폴더의 원본 txt를 참고하므로 "
                "한 시리즈를 한 폴더에 모아 둘 때 효과가 큽니다."
            ),
            foreground="#555555",
            wraplength=520,
        ).pack(anchor="w", pady=(2, 0))

    def _glue_selected(self, combo: ttk.Combobox) -> None:
        index = combo.current()
        if 0 <= index < len(GLUE_MODE_CHOICES):
            self.var_glue.set(GLUE_MODE_CHOICES[index][0])
        self._notify()

    # ------------------------------------------------------------------ 고급
    def _build_advanced(self, parent: ttk.Frame) -> None:
        save = ttk.LabelFrame(parent, text="저장", padding=8)
        save.pack(fill="x")
        save.columnconfigure(1, weight=1)

        ttk.Label(save, text="출력 인코딩").grid(row=0, column=0, sticky="w", pady=2)
        enc = ttk.Combobox(
            save,
            state="readonly",
            width=18,
            values=[label for _value, label in ENCODING_CHOICES],
        )
        enc.grid(row=0, column=1, sticky="w", padx=(8, 0), pady=2)
        enc.current(0)
        enc.bind(
            "<<ComboboxSelected>>",
            lambda _e: self._choice_selected(enc, ENCODING_CHOICES, self.var_encoding),
        )
        self._enc_combo = enc

        ttk.Label(save, text="줄바꿈").grid(row=0, column=2, sticky="w", padx=(18, 0), pady=2)
        nl = ttk.Combobox(
            save,
            state="readonly",
            width=18,
            values=[label for _value, label in NEWLINE_CHOICES],
        )
        nl.grid(row=0, column=3, sticky="w", padx=(8, 0), pady=2)
        nl.current(0)
        nl.bind(
            "<<ComboboxSelected>>",
            lambda _e: self._choice_selected(nl, NEWLINE_CHOICES, self.var_newline),
        )
        self._nl_combo = nl

        ttk.Label(save, text="저장 위치").grid(row=1, column=0, sticky="w", pady=(8, 2))
        out = ttk.Combobox(
            save,
            state="readonly",
            width=18,
            values=[label for _value, label in OUTPUT_MODE_CHOICES],
        )
        out.grid(row=1, column=1, sticky="w", padx=(8, 0), pady=(8, 2))
        out.current(0)
        out.bind("<<ComboboxSelected>>", lambda _e: self._output_selected(out))
        self._output_combo = out

        self.dir_button = ttk.Button(save, text="폴더 선택", command=self._browse_dir)
        self.dir_button.grid(row=1, column=2, sticky="w", padx=(18, 0), pady=(8, 2))

        ttk.Label(save, text="폴더").grid(row=2, column=0, sticky="w", pady=2)
        self.dir_entry = ttk.Entry(save, textvariable=self.var_out_dir)
        self.dir_entry.grid(row=2, column=1, columnspan=3, sticky="ew", padx=(8, 0), pady=2)

        ttk.Label(save, text="파일명 접미사").grid(row=3, column=0, sticky="w", pady=2)
        ttk.Entry(save, textvariable=self.var_suffix, width=18).grid(
            row=3, column=1, sticky="w", padx=(8, 0), pady=2
        )

        ttk.Checkbutton(
            save,
            text="원본을 덮어쓸 때 .bak 백업 만들기",
            variable=self.var_backup,
            command=self._notify,
        ).grid(row=4, column=0, columnspan=4, sticky="w", pady=(8, 0))

        view = ttk.LabelFrame(parent, text="미리보기", padding=8)
        view.pack(fill="x", pady=(8, 0))
        ttk.Checkbutton(
            view,
            text="줄이 이어진 지점을 노란색으로 강조",
            variable=self.var_highlight,
            command=self._notify,
        ).pack(anchor="w")

        lex = ttk.LabelFrame(parent, text="일반어 사전(우리말샘)", padding=8)
        lex.pack(fill="x", pady=(8, 0))
        row = ttk.Frame(lex)
        row.pack(fill="x")
        ttk.Entry(row, textvariable=self.var_lexicon).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="찾아보기", command=self._browse_lexicon).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(row, text="ZIP에서 만들기", command=self._build_lexicon).pack(
            side="left", padx=(6, 0)
        )
        ttk.Label(
            lex,
            text=(
                "우리말샘 전체 내려받기 ZIP에서 명사 목록을 만들어 접합 판정 근거로만 씁니다"
                "(Kiwi 전역 사전은 건드리지 않습니다). 시리즈 표기 학습을 켜야 적용됩니다."
            ),
            foreground="#555555",
            wraplength=520,
        ).pack(anchor="w", pady=(4, 0))
        self.lexicon_status = ttk.Label(lex, text="", foreground="#0b5cad")
        self.lexicon_status.pack(anchor="w")

    @staticmethod
    def _choice_selected(
        combo: ttk.Combobox,
        choices: tuple[tuple[str, str], ...],
        var: tk.StringVar,
    ) -> None:
        index = combo.current()
        if 0 <= index < len(choices):
            var.set(choices[index][0])

    def _output_selected(self, combo: ttk.Combobox) -> None:
        self._choice_selected(combo, OUTPUT_MODE_CHOICES, self.var_output_mode)
        self._sync_dir_state()
        self._notify()

    def _sync_dir_state(self) -> None:
        enabled = self.var_output_mode.get() == OUTPUT_CUSTOM_DIR
        state = "normal" if enabled else "disabled"
        self.dir_entry.configure(state=state)
        self.dir_button.configure(state=state)

    def _browse_dir(self) -> None:
        selected = filedialog.askdirectory(parent=self, title="정리본을 저장할 폴더")
        if not selected:
            return
        self.var_out_dir.set(selected)
        self.var_output_mode.set(OUTPUT_CUSTOM_DIR)
        index = [value for value, _label in OUTPUT_MODE_CHOICES].index(OUTPUT_CUSTOM_DIR)
        self._output_combo.current(index)
        self._sync_dir_state()
        self._notify()

    # ------------------------------------------------------------- 일반어 사전
    def _refresh_lexicon_status(self, explicit: str = "", count: int | None = None) -> None:
        """지금 어떤 사전을 쓸지 보여 준다(사전을 실제로 펼치지 않는다)."""
        source, known = describe_available(explicit)
        if source == "없음":
            self.lexicon_status.configure(
                text="사전 없음 — 고유어·일반어 구분 없이 용어집에 쌓입니다",
                foreground="#b3261e",
            )
            return
        total = count if count is not None else known
        suffix = f" · 명사 {total:,}개" if total else ""
        self.lexicon_status.configure(
            text=f"사용: {source}{suffix}",
            foreground="#b3261e" if "손상" in source else "#0b5cad",
        )

    def _browse_lexicon(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="일반어 명사 목록 파일",
            filetypes=[("텍스트", "*.txt"), ("모든 파일", "*.*")],
        )
        if path:
            self.var_lexicon.set(path)
            self._refresh_lexicon_status(path)
            self._notify()

    def _build_lexicon(self) -> None:
        """우리말샘 ZIP에서 명사 목록을 만든다(백그라운드 스레드 + 진행률)."""
        zip_path = filedialog.askopenfilename(
            parent=self,
            title="우리말샘 전체 내려받기 ZIP 선택",
            filetypes=[("ZIP", "*.zip"), ("모든 파일", "*.*")],
        )
        if not zip_path:
            return
        target = default_path()
        events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.lexicon_status.configure(text="명사 목록 만드는 중… (약 40초)")

        def worker() -> None:
            try:
                count = build_from_zip(
                    Path(zip_path),
                    target,
                    progress=lambda fraction: events.put(("progress", fraction)),
                )
            except Exception as exc:  # noqa: BLE001 - UI로 오류를 전달
                events.put(("error", str(exc)))
            else:
                events.put(("done", count))

        threading.Thread(target=worker, daemon=True).start()
        self._poll_lexicon(events, target)

    def _poll_lexicon(self, events: queue.Queue[tuple[str, object]], target: Path) -> None:
        try:
            kind, value = events.get_nowait()
        except queue.Empty:
            self.after(250, lambda: self._poll_lexicon(events, target))
            return
        if kind == "progress":
            fraction = float(value)  # type: ignore[arg-type]
            self.lexicon_status.configure(text=f"명사 목록 만드는 중… {fraction * 100:.0f}%")
            self.after(120, lambda: self._poll_lexicon(events, target))
        elif kind == "done":
            self.var_lexicon.set(str(target))
            made = value if isinstance(value, int) else None
            self._refresh_lexicon_status(str(target), count=made)
            self._notify()
        else:
            self.lexicon_status.configure(text=f"실패: {value}", foreground="#b3261e")

    # ------------------------------------------------------------------ 상태
    def _notify(self) -> None:
        self._sync_mode_hint()
        if self._on_change is not None:
            self._on_change()

    def _sync_mode_hint(self) -> None:
        self.set_mode_hint(_MODE_HINTS.get(self.var_mode.get(), ""))

    def set_glue_status(self, text: str, warn: bool = False) -> None:
        self.glue_status.configure(text=text, foreground="#b3261e" if warn else "#0b5cad")

    def set_mode_hint(self, text: str) -> None:
        self.mode_hint.configure(text=text)

    # -------------------------------------------------------------- 값 읽기/쓰기
    def load_from(self, settings: AppSettings) -> None:
        self.var_mode.set(settings.mode)
        self.var_preserve_titles.set(settings.preserve_titles)
        self.var_slash_section.set(settings.slash_section)
        self.var_collapse_spaces.set(settings.collapse_spaces)
        self.var_trim_lines.set(settings.trim_lines)
        self.var_period_fix.set(settings.period_fix)
        self.var_blank.set(settings.paragraph_blank)
        self.var_glue.set(settings.glue_mode)
        self.var_learn_style.set(settings.learn_style)
        self.var_series_scope.set(settings.series_scope)
        self.var_encoding.set(settings.out_encoding)
        self.var_newline.set(settings.out_newline)
        self.var_output_mode.set(settings.output_mode)
        self.var_suffix.set(settings.suffix)
        self.var_out_dir.set(settings.out_dir)
        self.var_backup.set(settings.backup)
        self.var_highlight.set(settings.highlight_junctions)
        self.var_lexicon.set(settings.lexicon_path.strip())
        self._refresh_lexicon_status(settings.lexicon_path)

        self._sync_combo(self._glue_combo, GLUE_MODE_CHOICES, settings.glue_mode)
        self._sync_combo(self._enc_combo, ENCODING_CHOICES, settings.out_encoding)
        self._sync_combo(self._nl_combo, NEWLINE_CHOICES, settings.out_newline)
        self._sync_combo(self._output_combo, OUTPUT_MODE_CHOICES, settings.output_mode)
        self._sync_dir_state()
        self._sync_mode_hint()

    def _sync_combo(
        self,
        combo: ttk.Combobox,
        choices: tuple[tuple[str, str], ...],
        current: str,
    ) -> None:
        values = [value for value, _label in choices]
        if current in values:
            combo.current(values.index(current))
        else:
            combo.current(0)

    def apply_to(self, settings: AppSettings) -> AppSettings:
        settings.mode = self.var_mode.get()
        settings.preserve_titles = bool(self.var_preserve_titles.get())
        settings.slash_section = bool(self.var_slash_section.get())
        settings.collapse_spaces = bool(self.var_collapse_spaces.get())
        settings.trim_lines = bool(self.var_trim_lines.get())
        settings.period_fix = bool(self.var_period_fix.get())
        settings.paragraph_blank = self._blank_value()
        settings.glue_mode = self.var_glue.get()
        settings.learn_style = bool(self.var_learn_style.get())
        settings.series_scope = self.var_series_scope.get()
        settings.out_encoding = self.var_encoding.get()
        settings.out_newline = self.var_newline.get()
        settings.output_mode = self.var_output_mode.get()
        settings.suffix = self.var_suffix.get()
        settings.out_dir = self.var_out_dir.get()
        settings.backup = bool(self.var_backup.get())
        settings.highlight_junctions = bool(self.var_highlight.get())
        settings.lexicon_path = self.var_lexicon.get().strip()
        return settings

    def _blank_value(self) -> int:
        try:
            value = int(self.var_blank.get())
        except (tk.TclError, ValueError):
            value = 1
        return max(0, min(3, value))

    def to_clean_options(self) -> CleanOptions:
        return CleanOptions(
            mode=self.var_mode.get(),
            preserve_titles=bool(self.var_preserve_titles.get()),
            slash_section=bool(self.var_slash_section.get()),
            collapse_spaces=bool(self.var_collapse_spaces.get()),
            trim_lines=bool(self.var_trim_lines.get()),
            period_fix=bool(self.var_period_fix.get()),
            paragraph_blank=self._blank_value(),
            glue_mode=self.var_glue.get(),
            learn_style=bool(self.var_learn_style.get()),
            series_scope=self.var_series_scope.get(),
            lexicon_path=self.var_lexicon.get().strip(),
            out_encoding=self.var_encoding.get(),
            out_newline=self.var_newline.get(),
            output_mode=self.var_output_mode.get(),
            suffix=self.var_suffix.get(),
            out_dir=self.var_out_dir.get(),
            backup=bool(self.var_backup.get()),
        )
