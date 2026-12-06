"""백그라운드 정리 워커.

tkinter는 메인 스레드에서만 만질 수 있으므로,
워커는 queue에 이벤트만 넣고 UI가 주기적으로 꺼내 간다.
"""

from __future__ import annotations

import queue
import threading
from dataclasses import dataclass
from pathlib import Path

from ..core.cleaner import CleanOptions, JobResult, process_file
from ..core.glue import GlueEngine


@dataclass
class WorkerEvent:
    """워커 → UI 이벤트."""

    kind: str  # warmup | job_start | job_progress | job_done | batch_done | cancelled | fatal
    path: Path | None = None
    result: JobResult | None = None
    index: int = 0
    total: int = 0
    progress: float = 0.0
    message: str = ""


class CleanWorker(threading.Thread):
    """파일 목록을 순서대로 정리하는 스레드."""

    def __init__(
        self,
        engine: GlueEngine,
        options: CleanOptions,
        paths: list[Path],
        events: queue.Queue[WorkerEvent],
        *,
        write: bool = True,
        keep_text: bool = False,
        approved: list[str] | None = None,
        protected: list[str] | None = None,
        bound_sources: dict[str, str] | None = None,
        bound_paths: dict[str, str] | None = None,
        bound_ids: dict[str, tuple[int, int]] | None = None,
    ) -> None:
        super().__init__(daemon=True, name="KiwiTrimWorker")
        self.engine = engine
        self.options = options
        self.paths = paths
        self.events = events
        self.write = write
        self.keep_text = keep_text
        self.approved = list(approved or [])
        self.protected = list(protected or [])
        self.bound_sources: dict[str, str] = dict(bound_sources or {})
        self.bound_paths: dict[str, str] = dict(bound_paths or {})
        self.bound_ids: dict[str, tuple[int, int]] = dict(bound_ids or {})
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def _emit(self, kind: str, **kwargs: object) -> None:
        self.events.put(WorkerEvent(kind=kind, **kwargs))  # type: ignore[arg-type]

    def run(self) -> None:
        try:
            self._warmup()
        except Exception as exc:  # noqa: BLE001 - 워커는 어떤 예외도 UI로 넘긴다
            self._emit("fatal", message=f"Kiwi 준비 중 오류: {exc}")
            return

        total = len(self.paths)
        for index, path in enumerate(self.paths, start=1):
            if self.cancelled:
                self._emit(
                    "cancelled",
                    index=index - 1,
                    total=total,
                    message="사용자가 중지했습니다.",
                )
                return

            self._emit("job_start", path=path, index=index, total=total)
            try:
                result = process_file(
                    path,
                    self.options,
                    self.engine,
                    write=self.write,
                    keep_text=self.keep_text,
                    approved=self.approved,
                    protected=self.protected,
                    source_key=self.bound_sources.get(str(path)),
                    source_path=self._bound_path(path),
                    source_identity=self.bound_ids.get(str(path)),
                    progress=lambda fraction, i=index, p=path: self._emit(
                        "job_progress", path=p, index=i, total=total, progress=fraction
                    ),
                )
            except Exception as exc:  # noqa: BLE001
                result = JobResult(src=path, status="error", message=f"예상하지 못한 오류: {exc}")
            self._emit(
                "job_done",
                path=path,
                result=result,
                index=index,
                total=total,
                progress=1.0,
            )

        self._emit("batch_done", index=total, total=total, progress=1.0)

    def _bound_path(self, path: Path) -> Path | None:
        """확인 시점에 고정한 실제 읽기 경로(없으면 None → 주어진 경로를 쓴다)."""
        bound = self.bound_paths.get(str(path))
        return Path(bound) if bound else None

    def _warmup(self) -> None:
        self._emit("warmup", message="Kiwi 준비 중…", progress=0.0)
        self.engine.set_mode(self.options.glue_mode)
        ready = self.engine.warmup()
        message = self.engine.describe()
        if not ready and self.engine.warmup_error:
            message = f"{message} ({self.engine.warmup_error})"
        elif ready and self.engine.model_note:
            message = f"{message} · {self.engine.model_note}"
        self._emit("warmup", message=message, progress=1.0 if ready else 0.0)
