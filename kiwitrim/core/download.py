"""인터넷에서 파일을 받아 **원자적으로** 설치한다(진행률·취소·sha256 검증).

첫 실행 다운로드(일반어 사전, Kiwi 엔진)에 공통으로 쓰는 작은 유틸이다.

- 항상 같은 폴더의 고유한 임시 파일에 쓰고, 검증을 통과한 뒤에만 교체한다.
  (중간에 끊기거나 체크섬이 틀리면 기존 파일은 그대로 남는다.)
- 취소는 호출자가 넘긴 `cancelled()` 콜백으로 확인한다.
- 네트워크 오류·HTTP 오류는 사용자에게 보여 줄 한국어 메시지로 바꾼다.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import tempfile
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

DEFAULT_TIMEOUT = 60.0
CHUNK_SIZE = 256 * 1024
USER_AGENT = "KiwiTrim/1.3 (+https://github.com/kalkin7/KiwiTrim)"

ProgressFn = Callable[[str, float], None]


class DownloadError(RuntimeError):
    """다운로드·설치 실패(사용자에게 그대로 보여 줄 수 있는 메시지)."""


class DownloadCancelled(DownloadError):
    """사용자가 취소했다."""


def _temp_beside(target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(
        dir=str(target.parent), prefix=f".{target.name}.", suffix=".download"
    )
    os.close(handle)
    return Path(name)


def download_file(
    url: str,
    target: Path,
    *,
    sha256: str = "",
    progress: ProgressFn | None = None,
    cancelled: Callable[[], bool] | None = None,
    label: str = "",
    timeout: float = DEFAULT_TIMEOUT,
    chunk_size: int = CHUNK_SIZE,
) -> Path:
    """`url`을 받아 `target`에 설치한다. 실패하면 기존 파일은 건드리지 않는다."""
    tmp: Path | None = None
    digest = hashlib.sha256()
    shown = label or target.name
    try:
        tmp = _temp_beside(target)
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            response = urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise DownloadError(
                    f"{shown}: 배포 파일이 아직 없습니다(HTTP 404). "
                    "릴리스가 게시되었는지 확인해 주세요."
                ) from exc
            raise DownloadError(f"{shown}: 내려받기 실패(HTTP {exc.code}).") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise DownloadError(
                f"{shown}: 인터넷에 연결하지 못했습니다({exc}). "
                "네트워크·방화벽 설정을 확인해 주세요."
            ) from exc

        with response:
            try:
                total = int(response.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                total = 0
            received = 0
            with tmp.open("wb") as handle:
                while True:
                    if cancelled is not None and cancelled():
                        raise DownloadCancelled(f"{shown}: 사용자가 취소했습니다.")
                    data = response.read(chunk_size)
                    if not data:
                        break
                    handle.write(data)
                    digest.update(data)
                    received += len(data)
                    if progress is not None:
                        fraction = (received / total) if total else 0.0
                        progress(f"{shown} 내려받는 중… {received / 1048576:.1f}MB", fraction)
                handle.flush()
                os.fsync(handle.fileno())

        if sha256 and digest.hexdigest() != sha256.strip().lower():
            raise DownloadError(
                f"{shown}: 무결성 검사 실패(체크섬 불일치). 기존 파일을 유지했습니다."
            )
        os.replace(tmp, target)
        tmp = None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise DownloadError(f"{shown}: 내려받기 실패({exc}).") from exc
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)
    if progress is not None:
        progress(f"{shown} 설치 완료", 1.0)
    return target
