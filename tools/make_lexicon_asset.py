"""우리말샘 내려받기 ZIP → 앱에 포함할 명사 목록 자산을 만든다.

사용법:
    python tools/make_lexicon_asset.py "F:\\...\\전체 내려받기_우리말샘_xml_20261202.zip"

결과: kiwitrim/assets/urimalsaem_nouns.txt.gz (약 1.5MB, 약 44만 단어)
"""

from __future__ import annotations

import gzip
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kiwitrim.core.lexicon import BUNDLE_NAME, extract_nouns, write_nouns

ASSETS = ROOT / "kiwitrim" / "assets"


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    zip_path = Path(argv[1])
    if not zip_path.is_file():
        print(f"ZIP 없음: {zip_path}")
        return 1

    words = extract_nouns(zip_path, progress=_progress)
    print()
    ASSETS.mkdir(parents=True, exist_ok=True)
    target = ASSETS / BUNDLE_NAME.replace(".gz", ".txt")
    count = write_nouns(words, target)
    archive = ASSETS / BUNDLE_NAME
    with target.open("rb") as src, gzip.open(archive, "wb", compresslevel=9) as dst:
        while chunk := src.read(1 << 20):
            dst.write(chunk)
    target.unlink()
    size_mb = archive.stat().st_size / 1e6
    print(f"명사 {count:,}개 → {archive.relative_to(ROOT)} ({size_mb:.1f}MB)")
    return 0


def _progress(fraction: float) -> None:
    print(f"\r  추출 중… {fraction * 100:5.1f}%", end="", flush=True)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
