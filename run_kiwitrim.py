"""KiwiTrim 실행 진입점.

개발: python run_kiwitrim.py
빌드: kiwitrim/build.ps1 (이 파일을 PyInstaller 엔트리로 사용)
"""

from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__":
    root = str(Path(__file__).resolve().parent)
    if root not in sys.path:
        sys.path.insert(0, root)

    from kiwitrim.main import main

    raise SystemExit(main())
