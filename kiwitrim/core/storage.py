"""파일 읽기/쓰기, 백업, 되돌리기, 파일 잠금.

원본을 절대 잃지 않도록 모든 쓰기는 **고유한 임시 파일** → 교체 방식으로 처리한다.
임시 파일 이름이 고정이면 두 인스턴스가 동시에 쓸 때 서로의 임시 파일을 덮어쓴다.

용어집·설정처럼 read-modify-write가 필요한 파일은 `FileLock`으로 직렬화한다
(프로세스 안은 threading 락, 프로세스 밖은 OS 파일 잠금).
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO, Self

TEMP_SUFFIX = ".kiwitrim-tmp"
BACKUP_SUFFIX = ".bak"
RESTORE_SAFETY_SUFFIX = ".before-restore"
LOCK_SUFFIX = ".lock"

LOCK_TIMEOUT = 10.0
LOCK_POLL = 0.05

# 같은 프로세스 안의 스레드끼리는 OS 잠금보다 먼저 직렬화한다.
_PROCESS_LOCK = threading.RLock()


class StorageError(RuntimeError):
    """파일 작업 실패."""


class DestinationExists(StorageError):
    """대상이 이미 있어 쓰지 않았을 때(no-clobber)."""


def read_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise StorageError(f"{path.name} 읽기 실패: {exc.strerror or exc}") from exc


def file_identity(path: Path) -> tuple[int, int] | None:
    """파일 신원(볼륨, inode). 파일 시스템이 inode를 주지 않으면 None.

    경로가 아니라 **파일 자체**를 식별해, 확인 후 정션 재지정으로 다른 파일을
    읽거나 덮어쓰는 것을 막는다. 상태를 읽지 못하면 `StorageError`(fail-closed).
    """
    try:
        info = path.stat()
    except OSError as exc:
        raise StorageError(
            f"{path.name} 상태를 확인하지 못했습니다: {exc.strerror or exc}"
        ) from exc
    if not info.st_ino:
        return None
    return (info.st_dev, info.st_ino)


def read_bytes_with_identity(
    path: Path, identity: tuple[int, int] | None = None
) -> tuple[bytes, tuple[int, int] | None]:
    """연 핸들의 신원을 확인·기록한 뒤 **같은 핸들**에서 읽는다(경로 재해석 경쟁 차단)."""
    try:
        handle = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except OSError as exc:
        raise StorageError(f"{path.name} 읽기 실패: {exc.strerror or exc}") from exc
    try:
        info = os.fstat(handle)
        actual = (info.st_dev, info.st_ino) if info.st_ino else None
        if identity is not None and (info.st_dev, info.st_ino) != identity:
            raise StorageError(
                "원본 파일이 확인 이후에 바뀌었습니다. 원본을 읽거나 덮어쓰지 않았습니다."
            )
        chunks: list[bytes] = []
        while True:
            chunk = os.read(handle, 1 << 20)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks), actual
    except OSError as exc:
        raise StorageError(f"{path.name} 읽기 실패: {exc.strerror or exc}") from exc
    finally:
        with contextlib.suppress(OSError):
            os.close(handle)


def read_bytes_verified(path: Path, identity: tuple[int, int] | None) -> bytes:
    """연 핸들의 신원을 확인한 뒤 **같은 핸들**에서 읽는다(경로 재해석 경쟁 차단)."""
    data, _actual = read_bytes_with_identity(path, identity)
    return data


def file_stamp(path: Path) -> tuple[int, int] | None:
    """(크기, 수정시각 ns). 없으면 None. 원본이 바뀌었는지 비교할 때 쓴다."""
    try:
        info = path.stat()
    except OSError:
        return None
    return (info.st_size, info.st_mtime_ns)


def file_sha256(path: Path) -> str | None:
    """파일 내용의 sha256. 없거나 읽을 수 없으면 None.

    크기·수정시각이 같아도 내용이 바뀔 수 있어(복사·복원) 미리보기 저장에 함께 쓴다.
    """
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def _state(info: object) -> tuple[int, int, int, int]:
    """비교용 파일 상태(신원 + 크기 + 수정시각)."""
    return (
        info.st_dev,  # type: ignore[attr-defined]
        info.st_ino,  # type: ignore[attr-defined]
        info.st_size,  # type: ignore[attr-defined]
        info.st_mtime_ns,  # type: ignore[attr-defined]
    )


def _hash_stream(handle: int) -> str:
    """열린 핸들 전체를 해시한다."""
    digest = hashlib.sha256()
    while True:
        chunk = os.read(handle, 1 << 20)
        if not chunk:
            break
        digest.update(chunk)
    return digest.hexdigest()


CHANGE_TIME_UNSUPPORTED = object()
"""파일 시스템이 변경 시각을 제공하지 않는다는 표시(오류와 구분한다)."""


def _change_time(handle: int) -> int | object:
    """파일이 마지막으로 **변경된 시각**. 지원하지 않으면 `CHANGE_TIME_UNSUPPORTED`.

    POSIX는 `st_ctime_ns`, Windows는 `FILE_BASIC_INFO.ChangeTime`을 쓴다
    (`st_ctime`은 Windows에서 생성 시각이라 쓸 수 없다).
    질의 자체가 실패하면 `StorageError`(fail-closed) — 지원 안 함과 구분한다.
    """
    if os.name != "nt":
        try:
            info = os.fstat(handle)
        except OSError as exc:
            # 질의 오류는 '지원 안 함'이 아니다 — 그대로 실패한다.
            raise StorageError(f"파일 변경 시각 확인 실패: {exc}") from exc
        value = getattr(info, "st_ctime_ns", None)
        return CHANGE_TIME_UNSUPPORTED if value is None else int(value)
    try:  # pragma: no cover - 플랫폼 분기
        import ctypes
        import msvcrt

        class _FileBasicInfo(ctypes.Structure):
            _fields_ = [
                ("CreationTime", ctypes.c_longlong),
                ("LastAccessTime", ctypes.c_longlong),
                ("LastWriteTime", ctypes.c_longlong),
                ("ChangeTime", ctypes.c_longlong),
                ("FileAttributes", ctypes.c_uint),
            ]

        win_dll = getattr(ctypes, "WinDLL", None)
        if win_dll is None:
            return CHANGE_TIME_UNSUPPORTED
        kernel32 = win_dll("kernel32", use_last_error=True)
        raw = msvcrt.get_osfhandle(handle)
        info = _FileBasicInfo()
        ok = kernel32.GetFileInformationByHandleEx(
            ctypes.c_void_p(raw), 0, ctypes.byref(info), ctypes.sizeof(info)
        )
        if ok:
            return int(info.ChangeTime)
        code = int(ctypes.get_last_error())
        if code in (50, 87):  # ERROR_NOT_SUPPORTED, ERROR_INVALID_PARAMETER
            return CHANGE_TIME_UNSUPPORTED
        raise StorageError(
            f"파일 변경 시각을 확인하지 못했습니다(오류 {code}). 저장하지 않았습니다."
        )
    except StorageError:
        raise
    except Exception as exc:
        raise StorageError(f"파일 변경 시각 확인 실패: {exc}") from exc


def sha256_stable(path: Path, identity: tuple[int, int] | None = None) -> str:
    """한 핸들로 해시하고, **읽는 동안** 파일이 바뀌지 않았는지 확인한다.

    해시 도중 다른 편집기가 내용을 바꿔 버리면(같은 inode), 그 사실을 놓칠 수 있다.
    읽기 전후 `fstat`의 크기·수정시각을 비교하고, 읽기 전 신원도 함께 본다.
    """
    try:
        handle = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except OSError as exc:
        raise StorageError(f"{path.name} 확인 실패: {exc.strerror or exc}") from exc
    try:
        before = os.fstat(handle)
        if identity is not None and (before.st_dev, before.st_ino) != identity:
            raise StorageError("대상 파일이 확인 이후에 바뀌었습니다. 저장하지 않았습니다.")
        change_before = _change_time(handle)
        # 같은 핸들로 **두 번** 해시한다. 크기·수정시각을 되돌리는 편집이라도
        # 해시 중에 내용이 바뀌면 두 결과가 달라진다.
        first = _hash_stream(handle)
        os.lseek(handle, 0, os.SEEK_SET)
        second = _hash_stream(handle)
        if first != second:
            raise StorageError(
                "저장 대상 내용이 확인 중에 바뀌었습니다. 저장하지 않았습니다."
            )
        after = os.fstat(handle)
        change_after = _change_time(handle)
        if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
            raise StorageError(
                "저장 대상이 확인 중에 바뀌었습니다. 저장하지 않았습니다."
            )
        # 마지막 확인: 경로가 지금 가리키는 파일을 **새 핸들**로 열어 상태·변경 시각을 본다.
        try:
            verify_handle = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        except OSError as exc:
            raise StorageError(
                f"{path.name} 확인 실패: {exc.strerror or exc}"
            ) from exc
        try:
            final = os.fstat(verify_handle)
            final_change = _change_time(verify_handle)
        finally:
            with contextlib.suppress(OSError):
                os.close(verify_handle)
        if _state(final) != _state(after):
            raise StorageError(
                "저장 대상이 확인 중에 바뀌었습니다. 저장하지 않았습니다."
            )
        tokens = (change_before, change_after, final_change)
        unsupported = [token is CHANGE_TIME_UNSUPPORTED for token in tokens]
        if any(unsupported) and not all(unsupported):
            # 일관되지 않은 응답은 '지원 안 함'이 아니라 확인 실패다.
            raise StorageError(
                "변경 시각 확인이 일관되지 않았습니다. 저장하지 않았습니다."
            )
        if not any(unsupported) and len(set(tokens)) != 1:
            # 크기·mtime을 되돌려도 파일 시스템의 변경 시각은 움직인다.
            raise StorageError(
                "저장 대상 내용이 확인 중에 바뀌었습니다. 저장하지 않았습니다."
            )
        return second
    except OSError as exc:
        raise StorageError(f"{path.name} 확인 실패: {exc.strerror or exc}") from exc
    finally:
        with contextlib.suppress(OSError):
            os.close(handle)


def _temp_beside(path: Path) -> Path:
    """대상과 같은 폴더에 **고유한** 임시 파일을 만든다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(
        dir=str(path.parent),
        prefix=f".{path.name}.",
        suffix=TEMP_SUFFIX,
    )
    os.close(handle)
    return Path(name)


def atomic_write_bytes(
    path: Path,
    data: bytes,
    *,
    replace: bool = True,
    verify: Callable[[], None] | None = None,
) -> None:
    """원자적으로 저장한다.

    - 항상 같은 폴더의 **고유한 임시 파일**에 먼저 쓰고 sync한다(부분 출력 노출 없음)
    - `verify`는 교체 직전에 호출된다(경쟁 재확인용)
    - `replace=False`면 임시 파일을 **덮어쓰지 않는 원자적 발행**으로 옮긴다
      (Windows `os.rename`, POSIX `os.link`). 이미 있으면 반드시 실패한다.
    """
    tmp: Path | None = None
    try:
        tmp = _temp_beside(path)
        with tmp.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if verify is not None:
            verify()
        if replace:
            os.replace(tmp, path)
        else:
            _publish_no_replace(tmp, path)
        tmp = None
    except OSError as exc:
        raise StorageError(f"{path.name} 저장 실패: {exc.strerror or exc}") from exc
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)


def _publish_no_replace(tmp: Path, path: Path) -> None:
    """임시 파일을 **대상이 없을 때만** 원자적으로 발행한다(대체 경로 없음).

    Windows `os.rename`은 대상이 있으면 실패하고, POSIX는 `os.link`가 원자적이다.
    성공해도 대상 경로에는 항상 완성된 내용만 보인다(부분 출력 없음).
    """
    try:
        if os.name == "nt":
            os.rename(tmp, path)
        else:
            os.link(tmp, path)
            for _ in range(2):  # 임시 이름 정리는 실패해도 발행은 성공이다
                try:
                    tmp.unlink()
                    break
                except OSError:
                    continue
    except FileExistsError as exc:
        raise DestinationExists(
            f"{path.name}이(가) 이미 있습니다. 덮어쓰지 않았습니다."
        ) from exc
    except OSError as exc:
        raise StorageError(f"{path.name} 저장 실패: {exc.strerror or exc}") from exc


def atomic_write_text(
    path: Path,
    text: str,
    *,
    replace: bool = True,
    verify: Callable[[], None] | None = None,
) -> None:
    """UTF-8 텍스트를 원자적으로 저장한다(개행은 변환하지 않는다)."""
    atomic_write_bytes(path, text.encode("utf-8"), replace=replace, verify=verify)


# 이전 이름 유지(호출부가 여러 곳이다).
write_bytes_atomic = atomic_write_bytes


# ------------------------------------------------------------------ 파일 잠금
if os.name == "nt":  # pragma: no cover - 플랫폼 분기
    import msvcrt

    def _lock_handle(handle: IO[bytes]) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock_handle(handle: IO[bytes]) -> None:
        with contextlib.suppress(OSError, ValueError):
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

else:  # pragma: no cover - 플랫폼 분기
    import fcntl

    def _lock_handle(handle: IO[bytes]) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock_handle(handle: IO[bytes]) -> None:
        with contextlib.suppress(OSError, ValueError):
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class FileLock:
    """대상 파일 옆 `.lock` 파일로 read-modify-write 구간을 직렬화한다.

    시간 제한이 있다(기본 10초). 잠금을 못 잡으면 예외로 알린다 —
    조용히 기다리다 사용자가 멈춘 것처럼 보이는 상황을 만들지 않는다.
    """

    def __init__(self, target: Path, timeout: float = LOCK_TIMEOUT) -> None:
        self.target = target
        self.path = target.with_name(target.name + LOCK_SUFFIX)
        self.timeout = max(0.0, timeout)
        self._handle: IO[bytes] | None = None

    def __enter__(self) -> Self:
        deadline = time.monotonic() + self.timeout
        if not _PROCESS_LOCK.acquire(timeout=self.timeout):
            raise StorageError(
                f"{self.target.name}을(를) 다른 작업이 사용 중입니다. 잠시 뒤 다시 시도해 주세요."
            )
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            try:
                handle = self.path.open("a+b")
            except OSError as exc:
                raise StorageError(
                    f"{self.target.name} 잠금 파일을 열지 못했습니다: {exc.strerror or exc}"
                ) from exc
            if handle.seek(0, os.SEEK_END) == 0:
                handle.write(b"\0")  # 0바이트 파일은 잠금 구간이 없다
                handle.flush()
            while True:
                try:
                    _lock_handle(handle)
                except OSError:
                    if time.monotonic() >= deadline:
                        handle.close()
                        raise StorageError(
                            f"{self.target.name}을(를) 다른 인스턴스가 사용 중입니다. "
                            "잠시 뒤 다시 시도해 주세요."
                        ) from None
                    time.sleep(LOCK_POLL)
                    continue
                self._handle = handle
                return self
        except BaseException:
            _PROCESS_LOCK.release()
            raise

    def __exit__(self, *exc_info: object) -> None:
        handle = self._handle
        self._handle = None
        try:
            if handle is not None:
                _unlock_handle(handle)
                with contextlib.suppress(OSError):
                    handle.close()
        finally:
            _PROCESS_LOCK.release()


# --------------------------------------------------------------------- 백업
def backup_name(path: Path, index: int) -> Path:
    """0이면 .bak, 이후는 .bak.1 부터."""
    name = f"{path.name}{BACKUP_SUFFIX}"
    return path.with_name(name if index == 0 else f"{name}.{index}")


def make_backup(path: Path, limit: int = 99, data: bytes | None = None) -> Path:
    """원본을 .bak 으로 보존하고 그 경로를 돌려준다.

    - 원본을 **먼저 읽는다**(읽기 실패 시 백업 흔적을 남기지 않는다)
    - `data`를 주면 다시 읽지 않는다(이미 확인한 바이트를 그대로 보존)
    - 백업은 임시 파일에 완성한 뒤 **덮어쓰지 않는 원자적 발행**으로 올린다
      (중간에 끊겨도 반쯤 쓴 .bak이 복원 목록에 보이지 않는다)
    """
    payload = read_bytes(path) if data is None else data
    for index in range(limit + 1):
        candidate = backup_name(path, index)
        try:
            atomic_write_bytes(candidate, payload, replace=False)
        except DestinationExists:
            continue
        with contextlib.suppress(OSError):
            shutil.copystat(path, candidate)
        return candidate
    raise StorageError(f"{path.name} 백업이 너무 많습니다(.bak ~ .bak.{limit}).")


def list_backups(path: Path) -> list[Path]:
    """해당 파일의 백업 목록(최신 우선)."""
    prefix = f"{path.name}{BACKUP_SUFFIX}"
    prefix_key = os.path.normcase(prefix)
    found: list[tuple[int, Path]] = []
    try:
        entries = list(path.parent.iterdir())
    except OSError:
        return []
    for entry in entries:
        if not entry.is_file():
            continue
        name = entry.name
        if not os.path.normcase(name).startswith(prefix_key):
            continue
        tail = name[len(prefix) :]
        if tail == "":
            found.append((0, entry))
        elif tail.startswith(".") and tail[1:].isdigit():
            found.append((int(tail[1:]), entry))
    found.sort(key=lambda item: item[0], reverse=True)
    return [entry for _index, entry in found]


def restore_backup(backup: Path, target: Path) -> Path | None:
    """백업을 원본 자리로 원자적으로 되돌린다. 현재 파일은 .before-restore로 남긴다."""
    payload = read_bytes(backup)
    safety: Path | None = None
    try:
        target_exists = target.exists()
    except OSError as exc:
        raise StorageError(f"{target.name} 복원 실패: {exc.strerror or exc}") from exc
    if target_exists:
        safety = target.with_name(target.name + RESTORE_SAFETY_SUFFIX)
        atomic_write_bytes(safety, read_bytes(target))
        with contextlib.suppress(OSError):
            shutil.copystat(target, safety)
    atomic_write_bytes(target, payload)
    with contextlib.suppress(OSError):
        shutil.copystat(backup, target)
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
