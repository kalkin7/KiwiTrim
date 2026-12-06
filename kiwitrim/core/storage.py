"""파일 읽기/쓰기, 백업, 되돌리기.

원본을 절대 잃지 않도록 모든 쓰기는 임시 파일 → 교체 방식으로 처리한다.
"""

from __future__ import annotations

import contextlib
import os
import shutil
from pathlib import Path

TEMP_SUFFIX = ".kiwitrim-tmp"
BACKUP_SUFFIX = ".bak"
RESTORE_SAFETY_SUFFIX = ".before-restore"


class StorageError(RuntimeError):
    """파일 작업 실패."""


def read_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise StorageError(f"{path.name} 읽기 실패: {exc.strerror or exc}") from exc


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """같은 폴더의 임시 파일에 쓴 뒤 원자적으로 교체한다."""
    tmp = path.with_name(path.name + TEMP_SUFFIX)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(data)
        os.replace(tmp, path)
    except OSError as exc:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise StorageError(f"{path.name} 저장 실패: {exc.strerror or exc}") from exc


def backup_name(path: Path, index: int) -> Path:
    """0이면 .bak, 이후는 .bak.1 부터."""
    name = f"{path.name}{BACKUP_SUFFIX}"
    return path.with_name(name if index == 0 else f"{name}.{index}")


def make_backup(path: Path, limit: int = 99) -> Path:
    """원본을 .bak 으로 보존하고 그 경로를 돌려준다."""
    for index in range(limit + 1):
        candidate = backup_name(path, index)
        if not candidate.exists():
            break
    else:
        raise StorageError(f"{path.name} 백업이 너무 많습니다(.bak ~ .bak.{limit}).")

    try:
        shutil.copy2(path, candidate)
    except OSError as exc:
        raise StorageError(f"{path.name} 백업 실패: {exc.strerror or exc}") from exc
    return candidate


def list_backups(path: Path) -> list[Path]:
    """해당 파일의 백업 목록(최신 우선)."""
    pattern = f"{path.name}{BACKUP_SUFFIX}*"
    try:
        found = [p for p in path.parent.glob(pattern) if p.is_file()]
    except OSError:
        return []
    return sorted(found, key=lambda p: p.name, reverse=True)


def restore_backup(backup: Path, target: Path) -> Path | None:
    """백업을 원본 자리로 되돌린다. 현재 파일은 .before-restore로 남긴다."""
    safety: Path | None = None
    try:
        if target.exists():
            safety = target.with_name(target.name + RESTORE_SAFETY_SUFFIX)
            shutil.copy2(target, safety)
        shutil.copy2(backup, target)
    except OSError as exc:
        raise StorageError(f"{target.name} 복원 실패: {exc.strerror or exc}") from exc
    return safety


def is_writable_dir(path: Path) -> bool:
    """폴더에 쓸 수 있는지 가볍게 확인한다."""
    probe = path / f".kiwitrim-probe{TEMP_SUFFIX}"
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe.write_bytes(b"")
        probe.unlink(missing_ok=True)
    except OSError:
        return False
    return True
