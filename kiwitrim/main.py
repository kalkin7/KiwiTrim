"""KiwiTrim 앱 진입 로직 (패키지 내부).

개발: python run_kiwitrim.py  또는  python -m kiwitrim.main
배포: kiwitrim/build.ps1 로 단일 exe 생성
"""

from __future__ import annotations

import contextlib
import ctypes
import sys
from pathlib import Path

APP_USER_MODEL_ID = "KiwiTrim.App"


def bootstrap_path() -> None:
    """패키지로 실행할 때 프로젝트 루트를 sys.path에 넣는다."""
    if getattr(sys, "frozen", False):
        return
    root = str(Path(__file__).resolve().parent.parent)
    if root not in sys.path:
        sys.path.insert(0, root)


def enable_dpi_awareness() -> None:
    """고해상도 화면에서 흐릿하게 보이지 않게 한다."""
    if sys.platform != "win32":
        return
    with contextlib.suppress(AttributeError, OSError):
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        return
    with contextlib.suppress(AttributeError, OSError):
        ctypes.windll.user32.SetProcessDPIAware()


def set_app_id() -> None:
    """작업 표시줄에서 앱이 하나로 묶이게 한다."""
    if sys.platform != "win32":
        return
    with contextlib.suppress(AttributeError, OSError):
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)


def main() -> int:
    bootstrap_path()
    enable_dpi_awareness()
    set_app_id()

    if "--selftest" in sys.argv:
        from .selftest import run as run_selftest

        return run_selftest(sys.argv[1:])

    from .ui.app import KiwiTrimApp

    app = KiwiTrimApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
