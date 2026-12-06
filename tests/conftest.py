"""pytest가 kiwitrim 패키지를 찾을 수 있게 하고, 설정 폴더를 임시로 격리한다."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# 테스트가 실제 %APPDATA%\KiwiTrim(용어집·설정)을 건드리지 않게 한다.
# APPDATA를 바꾸면 파이썬 사용자 site-packages 경로까지 흔들리므로 전용 변수를 쓴다.
os.environ["KIWITRIM_HOME"] = tempfile.mkdtemp(prefix="kiwitrim_test_home_")

ROOT = Path(__file__).resolve().parents[1]
KIWITRIM = ROOT / "kiwitrim"
for entry in (str(KIWITRIM), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)
