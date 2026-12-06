"""우리말샘 내려받기 ZIP → 앱에 포함할 명사 목록 자산을 만든다.

사용법:
    python tools/make_lexicon_asset.py "F:\\...\\전체 내려받기_우리말샘_xml_20261202.zip"
    python tools/make_lexicon_asset.py <ZIP> --expect-sha256 <앞 64자 해시>

결과:
    kiwitrim/assets/urimalsaem_nouns.txt.gz   (한 줄 한 단어, LF, gzip mtime=0)
    kiwitrim/assets/urimalsaem_nouns.json     (개수·자산 해시·원본 ZIP 해시)

같은 ZIP으로 다시 만들면 **같은 바이트**가 나온다(mtime·개행·파일명 고정).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kiwitrim.core.lexicon import BUNDLE_META, BUNDLE_NAME, extract_nouns, write_nouns
from kiwitrim.core.storage import atomic_write_text

ASSETS = ROOT / "kiwitrim" / "assets"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_archive(source: Path, target: Path) -> None:
    """gzip 헤더(mtime·파일명)를 고정해 재현 가능한 압축 파일을 만든다."""
    with (
        source.open("rb") as raw,
        target.open("wb") as out,
        gzip.GzipFile(filename="", mode="wb", compresslevel=9, mtime=0, fileobj=out) as archive,
    ):
        shutil.copyfileobj(raw, archive)


def _expected_hash(argv: list[str]) -> str | None:
    for index, arg in enumerate(argv):
        if arg == "--expect-sha256" and index + 1 < len(argv):
            return argv[index + 1].strip().lower()
    return None


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    zip_path = Path(argv[1])
    if not zip_path.is_file():
        print(f"ZIP 없음: {zip_path}")
        return 1

    source_hash = _sha256(zip_path)
    expected = _expected_hash(argv[2:])
    if expected and source_hash != expected:
        print(f"ZIP 해시가 다릅니다(기대 {expected}, 실제 {source_hash})")
        return 1

    words = extract_nouns(zip_path, progress=_progress)
    print()
    ASSETS.mkdir(parents=True, exist_ok=True)
    plain = ASSETS / BUNDLE_NAME.replace(".gz", ".txt")
    count = write_nouns(words, plain)
    archive = ASSETS / BUNDLE_NAME
    write_archive(plain, archive)
    plain.unlink()
    meta = {
        "asset": BUNDLE_NAME,
        "words": count,
        "sha256": _sha256(archive),
        "source_zip": zip_path.name,
        "source_sha256": source_hash,
        "format": "한 줄 한 단어(UTF-8, LF) — 우리말샘 명사 표제어",
    }
    atomic_write_text(ASSETS / BUNDLE_META, json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
    size_mb = archive.stat().st_size / 1e6
    print(f"명사 {count:,}개 → {archive.relative_to(ROOT)} ({size_mb:.1f}MB)")
    print(f"원본 ZIP sha256: {source_hash}")
    return 0


def _progress(fraction: float) -> None:
    print(f"\r  추출 중… {fraction * 100:5.1f}%", end="", flush=True)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
