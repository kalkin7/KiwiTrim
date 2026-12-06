"""다운로드 유틸 — 진행률·체크섬·취소·원자적 교체."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kiwitrim.core.download import (
    DownloadCancelled,
    DownloadError,
    download_file,
)


def _payload(tmp_path: Path, data: bytes = b"hello") -> tuple[Path, str]:
    source = tmp_path / "source.bin"
    source.write_bytes(data)
    return source, hashlib.sha256(data).hexdigest()


def test_download_installs_file_and_reports_progress(tmp_path: Path) -> None:
    source, digest = _payload(tmp_path)
    target = tmp_path / "out" / "asset.bin"
    seen: list[tuple[str, float]] = []

    download_file(
        source.as_uri(),
        target,
        sha256=digest,
        progress=lambda text, fraction: seen.append((text, fraction)),
    )

    assert target.read_bytes() == b"hello"
    assert seen and seen[-1][1] == 1.0
    assert not list(target.parent.glob("*.download"))


def test_download_rejects_wrong_checksum_and_keeps_old_file(tmp_path: Path) -> None:
    source, _digest = _payload(tmp_path)
    target = tmp_path / "asset.bin"
    target.write_bytes(b"old")

    with pytest.raises(DownloadError):
        download_file(source.as_uri(), target, sha256="0" * 64)

    assert target.read_bytes() == b"old"
    assert not list(tmp_path.glob("*.download"))


def test_download_cancel_keeps_old_file(tmp_path: Path) -> None:
    source, digest = _payload(tmp_path)
    target = tmp_path / "asset.bin"
    target.write_bytes(b"old")

    with pytest.raises(DownloadCancelled):
        download_file(source.as_uri(), target, sha256=digest, cancelled=lambda: True)

    assert target.read_bytes() == b"old"


def test_download_missing_source_reports_error(tmp_path: Path) -> None:
    target = tmp_path / "asset.bin"

    with pytest.raises(DownloadError) as caught:
        download_file((tmp_path / "none.bin").as_uri(), target)

    assert "내려받기 실패" in str(caught.value) or "연결하지 못했습니다" in str(caught.value)
    assert not target.exists()
