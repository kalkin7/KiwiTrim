"""KiwiTrim 메인 창."""

from __future__ import annotations

import contextlib
import ctypes
import os
import queue
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from ..core.cleaner import (
    OUTPUT_CUSTOM_DIR,
    OUTPUT_OVERWRITE,
    CleanOptions,
    DestinationError,
    JobResult,
    commit_staged,
    destination_key,
    existing_destinations,
    plan_destinations,
    resolve_out_path,
    save_payload,
)
from ..core.download import DownloadError
from ..core.glossary import (
    GlossaryError,
    import_series_glossary,
    migrate_legacy,
    series_dir,
    series_path,
)
from ..core.glue import GlueEngine, GlueMode
from ..core.lexicon import bundled_path as bundled_asset_path
from ..core.lexicon import ensure_asset, installed_asset_path
from ..core.runtime import (
    RuntimeInfo,
    activate,
    describe_resolution,
    ensure_engine,
    resolve,
)
from ..core.settings import AppSettings, settings_path
from ..core.storage import StorageError, file_identity, list_backups
from .download_dialog import DownloadDialog
from .filelist import FileList
from .info import BackupDialog, InfoDialog
from .options import OptionsPanel
from .preview import PreviewWindow
from .runtime_dialog import RuntimeDialog
from .worker import CleanWorker, WorkerEvent

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD

    _ROOT_BASE = TkinterDnD.Tk
    DND_AVAILABLE = True
except Exception:  # noqa: BLE001 - DnD는 없어도 동작해야 한다
    DND_FILES = None
    _ROOT_BASE = tk.Tk
    DND_AVAILABLE = False


APP_TITLE = "KiwiTrim — 한글 TXT 정리"
MODE_BATCH = "batch"
MODE_PREVIEW = "preview"
SW_SHOWNORMAL = 1
SHELL_EXEC_SUCCESS = 32


def app_icon_path() -> Path | None:
    """앱 창·작업 표시줄용 아이콘(`kiwitrim.ico`) 경로를 찾는다."""
    meipass = getattr(sys, "_MEIPASS", None)
    candidates: list[Path] = []
    if meipass:
        candidates.append(Path(str(meipass)) / "kiwitrim" / "assets" / "kiwitrim.ico")
        candidates.append(Path(str(meipass)) / "assets" / "kiwitrim.ico")
    candidates.append(Path(__file__).resolve().parent.parent / "assets" / "kiwitrim.ico")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def shell_open(target: Path) -> bool:
    """탐색기로 폴더를 연다(콘솔 창을 만들지 않는다)."""
    if not hasattr(ctypes, "windll"):
        return False
    with contextlib.suppress(AttributeError, OSError, ValueError):
        handle = ctypes.windll.shell32.ShellExecuteW(
            None, "open", str(target), None, None, SW_SHOWNORMAL
        )
        return int(handle) > SHELL_EXEC_SUCCESS
    return False


class KiwiTrimApp(_ROOT_BASE):  # type: ignore[misc,valid-type]
    """LuxuryTrim을 대체하는 하드랩 정리 GUI."""

    def __init__(self) -> None:
        super().__init__()
        self.settings = AppSettings.load()
        with contextlib.suppress(OSError):
            migrate_legacy()  # 이전 %APPDATA% 용어집을 프로그램 폴더로 이관
        self.engine = GlueEngine(self.settings.glue_mode)
        self.events: queue.Queue[WorkerEvent] = queue.Queue()
        self.worker: CleanWorker | None = None
        self.results: dict[str, JobResult] = {}
        self._preview_path: Path | None = None
        self._worker_mode = MODE_BATCH
        self._total = 0
        self._busy = False
        self._warned_fallback = False
        self.runtime: RuntimeInfo | None = None

        self.title(APP_TITLE)
        self._apply_icon()
        self.minsize(860, 640)
        if self.settings.window_geometry:
            with contextlib.suppress(tk.TclError):
                self.geometry(self.settings.window_geometry)

        self._build_menu()
        self._build_ui()
        self.options.load_from(self.settings)
        self._activate_runtime()
        self._sync_engine_mode()
        self._register_dnd()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(80, self._poll_events)
        self.after(200, self._close_splash)
        self.after(600, self._maybe_first_run)
        self.status_var.set(
            "파일을 추가하고 [정리 실행]을 누르세요. txt 파일을 끌어다 놓아도 됩니다."
        )

    # ------------------------------------------------------------------ 구성
    def _apply_icon(self) -> None:
        """메인 창과 모든 하위 대화상자에 앱 아이콘을 적용한다."""
        icon = app_icon_path()
        if icon is None:
            return
        with contextlib.suppress(tk.TclError, OSError):
            self.iconbitmap(default=str(icon))

    def _build_menu(self) -> None:
        menubar = tk.Menu(self)

        file_menu = tk.Menu(menubar, tearoff=False)
        file_menu.add_command(label="파일 열기…", command=self._open_files)
        file_menu.add_command(label="폴더 열기…", command=self._open_folder)
        file_menu.add_separator()
        file_menu.add_command(label="설정 저장", command=self._save_settings)
        file_menu.add_separator()
        file_menu.add_command(label="종료", command=self._on_close)
        menubar.add_cascade(label="파일", menu=file_menu)

        tools = tk.Menu(menubar, tearoff=False)
        tools.add_command(label="정리 실행", command=self._start_run)
        tools.add_command(label="미리보기", command=self._start_preview)
        tools.add_command(label="중지", command=self._cancel_run)
        tools.add_separator()
        tools.add_command(label="백업에서 복원…", command=self._restore_backup)
        tools.add_command(label="일반어 사전 내려받기…", command=self._download_lexicon)
        tools.add_command(
            label="이전 시리즈 용어집 가져오기…", command=self._import_series_glossary
        )
        tools.add_command(label="출력 폴더 열기", command=self._open_output_dir)
        tools.add_separator()
        tools.add_command(label="Kiwi 엔진 관리…", command=self._open_runtime_dialog)
        menubar.add_cascade(label="도구", menu=tools)

        help_menu = tk.Menu(menubar, tearoff=False)
        help_menu.add_command(label="정보", command=self._show_info)
        help_menu.add_command(label="사용법", command=self._show_help)
        menubar.add_cascade(label="도움말", menu=help_menu)

        self.configure(menu=menubar)
        self.bind("<Control-o>", lambda _e: self._open_files())
        self.bind("<F5>", lambda _e: self._start_run())
        self.bind("<Control-p>", lambda _e: self._start_preview())

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        toolbar = ttk.Frame(self, padding=(10, 8, 10, 6))
        toolbar.grid(row=0, column=0, sticky="ew")
        ttk.Button(toolbar, text="파일 열기", command=self._open_files).pack(side="left")
        ttk.Button(toolbar, text="폴더 열기", command=self._open_folder).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(toolbar, text="목록 비우기", command=self._clear_list).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(toolbar, text="선택 제거", command=self._remove_selected).pack(
            side="left", padx=(6, 0)
        )

        self.btn_stop = ttk.Button(toolbar, text="중지", command=self._cancel_run, state="disabled")
        self.btn_stop.pack(side="right")
        self.btn_run = ttk.Button(toolbar, text="정리 실행", command=self._start_run)
        self.btn_run.pack(side="right", padx=(0, 6))
        self.btn_preview = ttk.Button(toolbar, text="미리보기", command=self._start_preview)
        self.btn_preview.pack(side="right", padx=(0, 6))

        self.filelist = FileList(
            self,
            on_activate=lambda _path: self._start_preview(),
            on_drop=self._add_paths,
        )
        self.filelist.grid(row=1, column=0, sticky="nsew", padx=10)

        bottom = ttk.Frame(self, padding=(10, 6, 10, 4))
        bottom.grid(row=2, column=0, sticky="ew")
        self.options = OptionsPanel(bottom, on_change=self._on_option_change)
        self.options.pack(fill="x")

        actions = ttk.Frame(bottom)
        actions.pack(fill="x", pady=(6, 0))
        ttk.Button(actions, text="설정 저장", command=self._save_settings).pack(side="left")
        ttk.Button(actions, text="Kiwi 엔진", command=self._open_runtime_dialog).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(actions, text="백업에서 복원", command=self._restore_backup).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(actions, text="출력 폴더 열기", command=self._open_output_dir).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(actions, text="정보", command=self._show_info).pack(side="left", padx=(6, 0))
        ttk.Button(actions, text="종료", command=self._on_close).pack(side="right")

        status = ttk.Frame(self, padding=(10, 0, 10, 8))
        status.grid(row=3, column=0, sticky="ew")
        self.status_var = tk.StringVar(value="")
        ttk.Label(status, textvariable=self.status_var).pack(side="left")
        self.progress = ttk.Progressbar(status, mode="determinate", length=200, maximum=1.0)
        self.progress.pack(side="right")
        self.kiwi_var = tk.StringVar(value="Kiwi 대기 중")
        ttk.Label(status, textvariable=self.kiwi_var, foreground="#0b5cad").pack(
            side="right", padx=(0, 12)
        )

    def _register_dnd(self) -> None:
        if DND_AVAILABLE and DND_FILES is not None:
            for widget in (self.filelist.tree,):
                with contextlib.suppress(tk.TclError):
                    widget.drop_target_register(DND_FILES)  # type: ignore[attr-defined]
                    widget.dnd_bind("<<Drop>>", self._on_drop)  # type: ignore[attr-defined]
            return
        self.status_var.set(
            "드래그앤드롭 모듈이 없어 [파일 열기]/[폴더 열기]만 사용할 수 있습니다."
        )

    def _on_drop(self, event: tk.Event) -> str:
        self.filelist.handle_drop_data(str(getattr(event, "data", "")), self.tk.splitlist)
        return "break"

    # -------------------------------------------------------------- 파일 추가
    def _initial_dir(self) -> str:
        if self.settings.last_dir and Path(self.settings.last_dir).is_dir():
            return self.settings.last_dir
        return str(Path.home())

    def _open_files(self) -> None:
        names = filedialog.askopenfilenames(
            parent=self,
            title="TXT 파일 선택",
            initialdir=self._initial_dir(),
            filetypes=(("텍스트 파일", "*.txt"), ("모든 파일", "*.*")),
        )
        if not names:
            return
        self.settings.last_dir = str(Path(names[0]).parent)
        self._add_paths([Path(name) for name in names])

    def _open_folder(self) -> None:
        selected = filedialog.askdirectory(
            parent=self, title="폴더 선택", initialdir=self._initial_dir()
        )
        if not selected:
            return
        folder = Path(selected)
        self.settings.last_dir = str(folder)
        self._add_paths([folder])

    @staticmethod
    def _collect_text_files(folder: Path, recursive: bool) -> list[Path]:
        try:
            iterator = folder.rglob("*") if recursive else folder.glob("*")
            return sorted(
                path for path in iterator if path.is_file() and path.suffix.lower() == ".txt"
            )
        except OSError:
            return []

    def _add_paths(self, paths: list[Path]) -> None:
        collected: list[Path] = []
        for path in paths:
            if path.is_dir():
                found = self._collect_text_files(path, self.settings.include_subdirs)
                collected.extend(found)
            elif path.is_file():
                collected.append(path)
        if not collected:
            self.status_var.set("추가할 txt 파일을 찾지 못했습니다.")
            return
        added = self.filelist.add_paths(collected)
        total = len(self.filelist.all_paths())
        self.status_var.set(f"{added}개 추가 · 목록 {total}개")

    def _clear_list(self) -> None:
        if self._busy:
            return
        self.filelist.clear()
        self.results.clear()
        self.status_var.set("목록을 비웠습니다.")

    def _remove_selected(self) -> None:
        if self._busy:
            return
        selected = self.filelist.selected_paths()
        if not selected:
            return
        self.filelist.remove_paths(selected)
        for path in selected:
            self.results.pop(FileList.key_for(path), None)
        self.status_var.set(f"{len(selected)}개 제거 · 목록 {len(self.filelist.all_paths())}개")

    # ------------------------------------------------------------- 옵션/엔진
    def _current_options(self) -> CleanOptions:
        self.options.apply_to(self.settings)
        return self.options.to_clean_options()

    def _on_option_change(self) -> None:
        if self._busy:
            self.status_var.set(
                "진행 중에는 옵션을 바꿀 수 없습니다. 끝난 뒤 다시 시도해 주세요."
            )
            return
        self.engine.clear_cache()
        self._sync_engine_mode()

    def _sync_engine_mode(self) -> None:
        self.engine.set_mode(self.options.var_glue.get())
        if self.engine.mode is GlueMode.SPACE:
            self.options.set_glue_status("항상 띄우기 (Kiwi 미사용)")
            self.kiwi_var.set("Kiwi 미사용")
            return
        if self.engine.mode is GlueMode.NOSPACE:
            self.options.set_glue_status("항상 붙이기 (Kiwi 미사용)")
            self.kiwi_var.set("Kiwi 미사용")
            return
        if self.runtime is None:
            self.options.set_glue_status("Kiwi 엔진 없음 — [Kiwi 엔진]에서 설치", warn=True)
            self.kiwi_var.set("Kiwi 엔진 없음")
            return
        self.options.set_glue_status(self._ready_label())
        self.kiwi_var.set(self.runtime.describe())

    def _ready_label(self) -> str:
        """상태 표시 문자열. 용어집·사전 개수를 함께 보여 준다."""
        if self.runtime is None:
            return "Kiwi 엔진 없음 — [Kiwi 엔진]에서 설치"
        label = f"준비됨 · {self.runtime.label}"
        if self.engine.lexicon_words:
            label += f" · 사전 {len(self.engine.lexicon_words):,}개"
        if self.engine.glossary_words:
            label += f" · 용어집 {self.engine.glossary_words}개"
        return label

    def _activate_runtime(self) -> RuntimeInfo | None:
        """설정에 맞는 엔진을 찾아 sys.path에 연결한다."""
        self.runtime = resolve(self.settings.runtime_source, self.settings.runtime_path)
        if self.runtime is not None:
            activate(self.runtime)
        self.engine.reset()
        return self.runtime

    def _open_runtime_dialog(self) -> None:
        if self._busy:
            messagebox.showinfo(
                "Kiwi 엔진", "진행 중인 작업이 끝난 뒤에 시도해 주세요.", parent=self
            )
            return
        dialog = RuntimeDialog(
            self,
            source=self.settings.runtime_source,
            custom_path=self.settings.runtime_path,
            version=self.settings.kiwi_version,
            current=self.runtime,
        )
        self.wait_window(dialog)
        self.settings.runtime_source = dialog.var_source.get()
        self.settings.runtime_path = dialog.var_custom.get()
        version = dialog.var_version.get().strip()
        self.settings.kiwi_version = version
        self._activate_runtime()
        self._sync_engine_mode()
        self.status_var.set(
            describe_resolution(self.settings.runtime_source, self.settings.runtime_path)
        )

    # ------------------------------------------------------------------ 실행
    def _start_run(self) -> None:
        if self._busy:
            return
        paths = self.filelist.all_paths()
        if not paths:
            messagebox.showinfo("정리 실행", "먼저 txt 파일을 추가해 주세요.", parent=self)
            return
        opts = self._current_options()
        if opts.output_mode == OUTPUT_CUSTOM_DIR and not opts.out_dir.strip():
            messagebox.showwarning(
                "저장 폴더", "고급 탭에서 정리본을 저장할 폴더를 먼저 지정해 주세요.", parent=self
            )
            return
        # 확인 대화상자 **전에** 각 입력의 실제 경로와 신원 키를 **한 번의 해석**으로 고정한다.
        # (두 번 해석하면 그 사이 정션이 바뀔 때 키와 읽기 경로가 서로 다른 파일을 가리킨다.)
        bound: dict[str, tuple[str, str]] = {}
        bound_ids: dict[str, tuple[int, int] | None] = {}
        for path in paths:
            resolved = os.path.realpath(str(path))
            bound[str(path)] = (destination_key(Path(resolved)), resolved)
            try:
                bound_ids[str(path)] = file_identity(Path(resolved))
            except StorageError as exc:
                messagebox.showerror("원본 확인", str(exc), parent=self)
                return
        bound_sources = {key: value[0] for key, value in bound.items()}
        bound_paths = {key: value[1] for key, value in bound.items()}
        # inode를 제공하지 않는 파일 시스템만 경로 검사로 물러난다(문서화된 예외).
        ids = {key: value for key, value in bound_ids.items() if value is not None}
        if opts.output_mode == OUTPUT_OVERWRITE and not messagebox.askyesno(
            "원본 덮어쓰기",
            "원본 파일을 덮어씁니다. 계속할까요?\n(백업 옵션이 켜져 있으면 .bak 파일을 먼저 만듭니다.)",
            parent=self,
        ):
            return

        # 실행 전에 저장 경로를 정규화해 본다: 다른 입력이나 서로 같은 경로를 덮어쓰면 안 된다.
        try:
            plan_destinations(paths, opts, allow_existing=True)
        except DestinationError as exc:
            messagebox.showerror(
                "저장 경로 충돌",
                f"{exc}\n\n파일 목록이나 저장 옵션(접미사·저장 폴더)을 조정해 주세요.",
                parent=self,
            )
            return
        existing = existing_destinations(paths, opts)
        # 승인·보호 키는 **대화상자 전에** 고정한다 — 그 사이 경로가 바뀌면 승인이 따라가지 않는다.
        approved = [destination_key(path) for path in existing]
        protected = list(bound_sources.values())
        if existing and not messagebox.askyesno(
            "이미 있는 파일",
            f"이미 있는 정리본 {len(existing)}개를 덮어씁니다:\n"
            + "\n".join(path.name for path in existing[:5])
            + ("\n…" if len(existing) > 5 else "")
            + "\n\n계속할까요?",
            parent=self,
        ):
            return

        self.results.clear()
        for path in paths:
            self.filelist.set_waiting(path)
        self._worker_mode = MODE_BATCH
        self._begin_worker(
            CleanWorker(
                self.engine,
                opts,
                paths,
                self.events,
                write=True,
                approved=approved,
                protected=protected,
                bound_sources=bound_sources,
                bound_paths=bound_paths,
                bound_ids=ids,
            ),
            len(paths),
        )

    def _start_preview(self) -> None:
        if self._busy:
            messagebox.showinfo(
                "미리보기", "진행 중인 작업이 끝난 뒤에 시도해 주세요.", parent=self
            )
            return
        path = self.filelist.selected_path()
        if path is None:
            messagebox.showinfo("미리보기", "목록에서 파일을 먼저 선택해 주세요.", parent=self)
            return
        opts = self._current_options()
        self._preview_path = path
        self._worker_mode = MODE_PREVIEW
        self.status_var.set(f"미리보기 계산 중… {path.name}")
        self._begin_worker(
            # 미리보기는 **독립 엔진**을 쓴다(공유 엔진의 근거·캐시를 바꾸지 않는다).
            CleanWorker(
                self.engine.fork(),
                opts,
                [path],
                self.events,
                write=False,
                keep_text=True,
            ),
            1,
        )

    def _begin_worker(self, worker: CleanWorker, total: int) -> None:
        self.worker = worker
        self._total = total
        self._busy = True
        self.btn_run.configure(state="disabled")
        self.btn_preview.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self.progress.configure(value=0.0, maximum=1.0)
        worker.start()

    def _cancel_run(self) -> None:
        if self.worker is not None and self.worker.is_alive():
            self.worker.cancel()
            self.btn_stop.configure(state="disabled")
            self.status_var.set("중지 요청… 현재 파일을 마치면 멈춥니다.")

    def _finish_worker(self, message: str | None = None) -> None:
        self._busy = False
        self.worker = None
        self.btn_run.configure(state="normal")
        self.btn_preview.configure(state="normal")
        self.btn_stop.configure(state="disabled")
        self.progress.configure(value=0.0)
        if message:
            self.status_var.set(message)

    # ------------------------------------------------------------------ 이벤트
    def _poll_events(self) -> None:
        with contextlib.suppress(queue.Empty):
            while True:
                self._handle_event(self.events.get_nowait())
        self.after(80, self._poll_events)

    def _handle_event(self, event: WorkerEvent) -> None:
        if event.kind == "warmup":
            if self._worker_mode == MODE_PREVIEW and self.worker is not None:
                self.engine.adopt_backend(self.worker.engine)
            label = event.message or ""
            if self.engine.warmup_error:
                self.kiwi_var.set(label)
                self.options.set_glue_status(label, warn=True)
                self._warn_fallback_once()
                return
            self.kiwi_var.set(self._runtime_short())
            self.options.set_glue_status(label)
            return

        if event.kind == "job_start" and event.path is not None:
            self.filelist.set_running(event.path)
            if self._worker_mode == MODE_BATCH:
                self.status_var.set(f"[{event.index}/{event.total}] {event.path.name} 처리 중…")
            self.progress.configure(value=(event.index - 1) / max(1, event.total))
            return

        if event.kind == "job_progress":
            if event.total:
                done = event.index - 1 + max(0.0, min(1.0, event.progress))
                self.progress.configure(value=done / event.total)
            return

        if event.kind == "job_done" and event.result is not None:
            self._accept_result(event.result)
            self.progress.configure(value=event.index / max(1, event.total))
            return

        if event.kind == "batch_done":
            self._sync_engine_mode()  # 용어집 개수 갱신
            self._finish_worker(self._summary_text())
            return

        if event.kind == "cancelled":
            self._finish_worker(event.message or "중지했습니다.")
            return

        if event.kind == "fatal":
            self._finish_worker()
            messagebox.showerror("오류", event.message, parent=self)

    def _runtime_short(self) -> str:
        """상태 표시줄에 보여줄 짧은 엔진 정보."""
        if self.runtime is None:
            return self.engine.describe()
        version = f" v{self.runtime.version}" if self.runtime.version else ""
        note = " · 모델 복사" if self.engine.model_note else ""
        return f"{self.runtime.label}{version}{note}"

    def _warn_fallback_once(self) -> None:
        """Kiwi를 쓸 수 없을 때 한 번만 경고한다."""
        if self._warned_fallback:
            return
        self._warned_fallback = True
        messagebox.showwarning(
            "Kiwi 사용 불가",
            f"{self.engine.warmup_error}\n\n"
            "이 상태로 정리하면 '남 자가'처럼 띄어쓰기가 남을 수 있습니다.\n"
            "kiwipiepy_model 설치를 확인하거나 오프라인 배포판(KiwiTrim-full.exe)을 사용해 주세요.",
            parent=self,
        )

    def _accept_result(self, result: JobResult) -> None:
        self.results[FileList.key_for(result.src)] = result
        is_preview = self._worker_mode == MODE_PREVIEW
        if is_preview:
            self._preview_path = None
            self._finish_worker()
            self.filelist.apply_result(result)
            self._show_preview(result)
            return
        self.filelist.apply_result(result)

    def _summary_text(self) -> str:
        ok = sum(1 for result in self.results.values() if result.status == "ok")
        errors = sum(1 for result in self.results.values() if result.status == "error")
        parts = [f"완료 {ok}개"]
        if errors:
            parts.append(f"실패 {errors}개")
        parts.append(f"전체 {len(self.results)}개")
        return " · ".join(parts)

    # ------------------------------------------------------------------ 대화상자
    def _show_preview(self, result: JobResult) -> None:
        if result.result is None:
            messagebox.showerror(
                "미리보기", result.message or "미리보기를 만들지 못했습니다.", parent=self
            )
            return
        PreviewWindow(
            self,
            path=result.src,
            before=result.text_before,
            clean=result.result,
            in_size=result.in_size,
            out_size=result.out_size,
            highlight=bool(self.settings.highlight_junctions),
            on_save=lambda target=result: self._save_preview(target),
        )

    def _save_preview(self, result: JobResult) -> bool:
        if result.payload is None:
            messagebox.showerror("저장", "저장할 데이터가 없습니다.", parent=self)
            return False
        # 미리보기는 **만들 때의 옵션**으로 저장한다(화면 옵션이 바뀌어도 바이트는 그대로).
        opts = result.options or self._current_options()
        listed = [*self.filelist.all_paths(), result.src]
        try:
            # 목록의 **다른 입력**을 덮어쓰는지까지 확인한다(미리보기 저장도 같은 정책).
            plan_destinations(listed, opts, allow_existing=True)
        except DestinationError as exc:
            messagebox.showerror("저장 경로", str(exc), parent=self)
            return False

        out_path = resolve_out_path(result.src, opts)
        src_key = destination_key(result.src)
        in_place = destination_key(out_path) == src_key
        # 경로 키는 **대화상자 전에** 고정한다 — 그 사이 경로가 바뀌면 승인이 따라가지 않는다.
        protected = [
            destination_key(path)
            for path in self.filelist.all_paths()
            if destination_key(path) != src_key
        ]
        approved: str | None = None
        expected = destination_key(out_path)
        if in_place:
            if not messagebox.askyesno(
                "원본 덮어쓰기",
                f"'{result.src.name}' 원본을 덮어씁니다. 계속할까요?",
                parent=self,
            ):
                return False
        elif out_path.exists():
            if not messagebox.askyesno(
                "덮어쓰기 확인",
                f"'{out_path.name}'이(가) 이미 있습니다. 덮어쓸까요?",
                parent=self,
            ):
                return False
        else:
            expected = None
        if expected is not None:
            # **대화상자 전에 만든** 키를 그대로 발행까지 넘긴다.
            approved = expected
        try:
            out_path = save_payload(
                result.src,
                result.payload,
                opts,
                stamp=result.stamp,
                source_digest=result.source_digest,
                lossy=result.decode_lossy,
                approved=approved,
                protected=protected,
                source_identity=result.source_identity,
                source_bytes=result.source_bytes,
            )
        except StorageError as exc:
            messagebox.showerror("저장 실패", str(exc), parent=self)
            return False
        result.status = "ok"  # 텍스트 저장이 끝났다 — 이제야 학습 결과를 반영한다
        notes = commit_staged(result)
        if opts.learn_style:
            self.engine.clear_glossary()
        result.out_path = out_path
        self.results[FileList.key_for(result.src)] = result
        self.filelist.apply_result(result)
        if notes:
            self.status_var.set(f"저장했습니다: {out_path} · {' '.join(notes)}")
        else:
            self.status_var.set(f"저장했습니다: {out_path}")
        return True

    def _show_info(self) -> None:
        path = self.filelist.selected_path()
        result = self.results.get(FileList.key_for(path)) if path is not None else None
        InfoDialog(self, result)

    def _restore_backup(self) -> None:
        path = self.filelist.selected_path()
        if path is None:
            messagebox.showinfo("백업 복원", "목록에서 파일을 먼저 선택해 주세요.", parent=self)
            return
        backups = list_backups(path)
        if not backups:
            messagebox.showinfo("백업 복원", f"{path.name} 의 백업(.bak)이 없습니다.", parent=self)
            return
        BackupDialog(self, path, backups, on_done=self._after_restore)

    def _after_restore(self) -> None:
        self.status_var.set(
            "백업에서 복원했습니다. 목록에서 지우고 다시 추가하면 최신 상태로 계산됩니다."
        )

    # --------------------------------------------------- 첫 실행(사전·엔진)
    def _needs_download(self) -> tuple[bool, bool]:
        """(사전 필요 여부, 엔진 필요 여부).

        개발 실행·full 빌드는 사전이 exe/저장소에 들어 있으므로 내려받지 않는다.
        """
        need_asset = installed_asset_path() is None and not bundled_asset_path().is_file()
        return need_asset, self.runtime is None

    def _maybe_first_run(self) -> None:
        """처음 실행할 때 사전·엔진이 없으면 **한 번** 묻고 내려받는다."""
        need_asset, need_engine = self._needs_download()
        if not (need_asset or need_engine):
            return
        if self.settings.first_run_done:
            return
        lines = []
        if need_asset:
            lines.append("· 일반어 사전(약 1.6MB)")
        if need_engine:
            lines.append("· Kiwi 엔진(약 100MB, 처음 한 번만)")
        if not messagebox.askyesno(
            "처음 실행 준비",
            "프로그램 폴더에 필요한 파일이 없습니다. 지금 내려받을까요?\n\n"
            + "\n".join(lines)
            + "\n\n나중에 [도구] 메뉴에서 다시 받을 수 있습니다.",
            parent=self,
        ):
            self.settings.first_run_done = True
            self.settings.save()
            self.status_var.set(
                "사전·엔진 없이 시작합니다. [도구]에서 나중에 내려받을 수 있습니다."
            )
            return
        self._run_first_download(need_asset, need_engine)

    def _run_first_download(self, need_asset: bool, need_engine: bool) -> None:
        """사전 → 엔진 순서로 내려받는다(한 대화상자에서 진행률을 보여 준다)."""

        def task(progress, cancelled) -> tuple[bool, str]:
            notes: list[str] = []
            if need_asset:
                progress("일반어 사전 준비 중…", 0.0)
                ensure_asset(progress=progress, cancelled=cancelled)
                notes.append("사전 설치 완료")
            if need_engine:
                progress("Kiwi 엔진 준비 중…", 0.0)
                info, error = ensure_engine(
                    progress=progress,
                    version=self.settings.kiwi_version,
                    cancelled=cancelled,
                )
                if info is None:
                    raise DownloadError(error or "Kiwi 엔진을 설치하지 못했습니다.")
                notes.append("엔진 설치 완료")
            return True, " · ".join(notes)

        DownloadDialog(
            self,
            title="처음 실행 준비",
            message="필요한 파일을 내려받아 이 폴더에 설치합니다.",
            task=task,
            on_done=self._after_first_download,
        )

    def _after_first_download(self, ok: bool) -> None:
        self.settings.first_run_done = True
        self.settings.save()
        if ok:
            self._activate_runtime()
            self._sync_engine_mode()
            self.options._refresh_lexicon_status(self.settings.lexicon_path)
            self.status_var.set("처음 실행 준비 완료 — 이제 파일을 추가해 정리할 수 있습니다.")
        else:
            self.status_var.set(
                "내려받기를 마치지 못했습니다. [도구] 메뉴에서 다시 시도할 수 있습니다."
            )

    def _download_lexicon(self) -> None:
        """일반어 사전을 내려받는다(이미 있을 때는 확인 후 덮어쓴다)."""
        if self._busy:
            messagebox.showinfo(
                "일반어 사전", "진행 중인 작업이 끝난 뒤에 시도해 주세요.", parent=self
            )
            return
        if installed_asset_path() is not None and not messagebox.askyesno(
            "일반어 사전",
            "이미 사전이 설치되어 있습니다. 그래도 다시 내려받을까요?",
            parent=self,
        ):
            return

        def task(progress, cancelled) -> tuple[bool, str]:
            ensure_asset(progress=progress, cancelled=cancelled, force=True)
            return True, "일반어 사전 설치 완료"

        def done(ok: bool) -> None:
            if ok:
                self.options._refresh_lexicon_status(self.settings.lexicon_path)
                self.status_var.set("일반어 사전을 설치했습니다.")

        DownloadDialog(
            self,
            title="일반어 사전",
            message="우리말샘 명사 사전(약 1.6MB)을 내려받아 이 폴더에 설치합니다.",
            task=task,
            on_done=done,
        )

    def _import_series_glossary(self) -> None:
        """이전 이름으로 저장된 시리즈 용어집을 지금 시리즈로 **합친다**(원본 유지)."""
        if self._busy:
            messagebox.showinfo(
                "용어집 가져오기", "진행 중인 작업이 끝난 뒤에 시도해 주세요.", parent=self
            )
            return
        path = self.filelist.selected_path()
        if path is None:
            messagebox.showinfo(
                "용어집 가져오기", "목록에서 시리즈 파일을 먼저 선택해 주세요.", parent=self
            )
            return
        source = filedialog.askopenfilename(
            parent=self,
            title="합칠 이전 시리즈 용어집",
            initialdir=str(series_dir()),
            filetypes=(("용어집", "*.txt"), ("모든 파일", "*.*")),
        )
        if not source:
            return
        opts = self._current_options()
        target = series_path(path, opts.series_scope)
        try:
            added, total = import_series_glossary(Path(source), target)
        except (GlossaryError, OSError) as exc:
            messagebox.showerror("용어집 가져오기", str(exc), parent=self)
            return
        self.status_var.set(
            f"용어집 {added}개 추가 → {target.name} (전체 {total}개). 원본 파일은 그대로 두었습니다."
        )
        self.engine.clear_glossary()
        self._sync_engine_mode()

    def _open_output_dir(self) -> None:
        target = self._output_target()
        if target is None:
            return
        if not shell_open(target):
            messagebox.showinfo("출력 폴더", str(target), parent=self)

    def _output_target(self) -> Path | None:
        opts = self._current_options()
        if opts.output_mode == OUTPUT_CUSTOM_DIR and opts.out_dir.strip():
            target = Path(opts.out_dir.strip())
        else:
            paths = self.filelist.all_paths()
            path = self.filelist.selected_path() or (paths[0] if paths else None)
            if path is None:
                messagebox.showinfo("출력 폴더", "파일을 먼저 추가해 주세요.", parent=self)
                return None
            target = path.parent
        if not target.is_dir():
            messagebox.showinfo("출력 폴더", f"폴더가 없습니다.\n{target}", parent=self)
            return None
        return target

    def _show_help(self) -> None:
        messagebox.showinfo(
            "사용법",
            "1) txt 파일을 창에 끌어다 놓거나 [파일 열기]로 추가합니다.\n"
            "2) 필요하면 [미리보기]로 결과를 확인합니다.\n"
            "3) [정리 실행]을 누르면 파일마다 정리본이 만들어집니다.\n\n"
            "· 기본값은 원본을 건드리지 않고 같은 폴더에 '-cleaned.txt'를 만듭니다.\n"
            "· 고급 탭에서 저장 위치·인코딩·접미사를 바꿀 수 있습니다.\n"
            "· 원본을 덮어쓰도록 설정하면 .bak 백업을 먼저 만듭니다.",
            parent=self,
        )

    # ------------------------------------------------------------------ 설정
    def _save_settings(self) -> None:
        self.options.apply_to(self.settings)
        self.settings.window_geometry = self.geometry()
        self.settings.save()
        self.status_var.set(f"설정을 저장했습니다: {settings_path()}")

    def _on_close(self) -> None:
        if self.worker is not None and self.worker.is_alive():
            self.worker.cancel()
        with contextlib.suppress(tk.TclError):
            self.options.apply_to(self.settings)
            self.settings.window_geometry = self.geometry()
            self.settings.save()
        self.destroy()

    @staticmethod
    def _close_splash() -> None:
        with contextlib.suppress(ImportError, AttributeError, RuntimeError):
            import pyi_splash  # type: ignore[import-not-found]

            pyi_splash.close()
