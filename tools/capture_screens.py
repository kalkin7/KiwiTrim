"""UI 스크린샷/GIF 생성 도구 (개발자용, Windows + Pillow 필요).

실제 앱을 띄워 화면을 캡처합니다. 문서(`docs/images/`)에 쓰는 이미지를 만듭니다.

    python tools/capture_screens.py            # 전체
    python tools/capture_screens.py --only preview

캡처 중 잠깐 창이 화면에 나타납니다(최상위 창). 약 15초 소요.
사용자 설정은 건드리지 않습니다(`settings.json` 저장 안 함).
"""

from __future__ import annotations

import argparse
import contextlib
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image, ImageGrab

from kiwitrim.core.cleaner import CleanOptions, process_file
from kiwitrim.main import enable_dpi_awareness, set_app_id
from kiwitrim.ui.app import KiwiTrimApp
from kiwitrim.ui.preview import PreviewWindow
from kiwitrim.ui.runtime_dialog import RuntimeDialog

SAMPLE = ROOT / "00_구출대_변환전.txt"
OUT_DIR = ROOT / "docs" / "images"
GIF_FRAMES = 5
GIF_WIDTH = 820
GIF_COLORS = 128


def pump(app: KiwiTrimApp, seconds: float) -> None:
    """tkinter 이벤트 루프를 잠시 돌린다(mainloop 대신)."""
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        app.update()
        time.sleep(0.02)


def grab(widget, path: Path, *, resize: int | None = None) -> Image.Image:
    """위젯 영역을 화면에서 캡처한다."""
    widget.update_idletasks()
    widget.update()
    x, y = widget.winfo_rootx(), widget.winfo_rooty()
    width, height = widget.winfo_width(), widget.winfo_height()
    image = ImageGrab.grab(bbox=(x, y, x + width, y + height))
    if resize and image.width > resize:
        ratio = resize / image.width
        image = image.resize((resize, int(image.height * ratio)), Image.Resampling.LANCZOS)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path)
    print(f"  saved {path.name} ({image.width}x{image.height}, {path.stat().st_size // 1024}KB)")
    return image


def focus(app: KiwiTrimApp) -> None:
    with contextlib.suppress(Exception):
        app.deiconify()
        app.attributes("-topmost", True)
        app.lift()
        app.focus_force()
        app.update()
    pump(app, 0.4)


def prepare_files(work: Path) -> list[Path]:
    """목록이 그럴듯하게 보이도록 샘플 복사본을 만든다."""
    names = ["01_구출대.txt", "02_눈물을_마시는_새.txt", "03_다른소설.txt"]
    paths: list[Path] = []
    for name in names:
        target = work / name
        shutil.copy2(SAMPLE, target)
        paths.append(target)
    return paths


def capture_main(app: KiwiTrimApp) -> None:
    print("[1/4] 메인 창")
    focus(app)
    grab(app, OUT_DIR / "01-main.png")


def capture_preview(app: KiwiTrimApp, opts: CleanOptions) -> PreviewWindow:
    print("[2/4] 미리보기 창")
    result = process_file(SAMPLE, opts, app.engine, write=False, keep_text=True)
    if result.result is None:
        raise RuntimeError("미리보기 데이터를 만들지 못했습니다(엔진 확인 필요)")
    window = PreviewWindow(
        app,
        path=SAMPLE,
        before=result.text_before,
        clean=result.result,
        in_size=result.in_size,
        out_size=result.out_size,
        highlight=True,
    )
    window.geometry("1080x660+120+80")
    with contextlib.suppress(Exception):
        window.attributes("-topmost", True)
    pump(app, 0.5)
    grab(window, OUT_DIR / "02-preview.png")
    return window


def capture_preview_gif(app: KiwiTrimApp, window: PreviewWindow) -> None:
    print("[3/4] 미리보기 스크롤 GIF")
    frames: list[Image.Image] = []
    total_lines = int(window.right.index("end-1c").split(".")[0])
    step = max(1, total_lines // (GIF_FRAMES + 2))
    for index in range(GIF_FRAMES):
        line = 1 + index * step
        window.left.yview(f"{line}.0")
        window.right.yview(f"{line}.0")
        pump(app, 0.18)
        frame = grab(window, OUT_DIR / "_frame.png", resize=GIF_WIDTH)
        frames.append(frame.quantize(colors=GIF_COLORS))
    (OUT_DIR / "_frame.png").unlink(missing_ok=True)
    target = OUT_DIR / "03-preview-scroll.gif"
    frames[0].save(
        target,
        save_all=True,
        append_images=frames[1:],
        duration=900,
        loop=0,
        optimize=True,
    )
    print(f"  saved {target.name} ({target.stat().st_size // 1024}KB)")


def capture_runtime(app: KiwiTrimApp) -> None:
    print("[4/4] Kiwi 엔진 관리 창")
    from kiwitrim.core import runtime as runtime_mod

    info = runtime_mod.resolve(app.settings.runtime_source, app.settings.runtime_path)
    dialog = RuntimeDialog(
        app,
        source=app.settings.runtime_source,
        custom_path=app.settings.runtime_path,
        version=app.settings.kiwi_version,
        current=info,
    )
    dialog.geometry("640x480+160+120")
    with contextlib.suppress(Exception):
        dialog.attributes("-topmost", True)
    pump(app, 0.5)
    grab(dialog, OUT_DIR / "04-runtime.png")
    dialog.destroy()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default=None, help="main|preview|gif|runtime")
    args = parser.parse_args()

    if not SAMPLE.is_file():
        print(f"샘플 파일이 없습니다: {SAMPLE}")
        return 1

    enable_dpi_awareness()
    set_app_id()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    work = Path(tempfile.mkdtemp(prefix="kiwitrim_shots_"))
    out_work = work / "out"
    app: KiwiTrimApp | None = None
    try:
        app = KiwiTrimApp()
        app.geometry("1000x800+60+40")
        # 사용자 설정을 건드리지 않도록 임시 출력 폴더로 바꾼다
        app.settings.output_mode = "custom_dir"
        app.settings.out_dir = str(out_work)
        app.options.load_from(app.settings)

        files = prepare_files(work)
        app._add_paths(files)
        app._start_run()
        for _ in range(600):
            pump(app, 0.1)
            if not app._busy:
                break
        pump(app, 0.3)

        opts = app.options.to_clean_options()
        if args.only in (None, "main"):
            capture_main(app)
        window = None
        if args.only in (None, "preview", "gif"):
            window = capture_preview(app, opts)
        if args.only in (None, "gif") and window is not None:
            capture_preview_gif(app, window)
        if window is not None:
            window.destroy()
            pump(app, 0.2)
        if args.only in (None, "runtime"):
            capture_runtime(app)
    finally:
        if app is not None:
            with contextlib.suppress(Exception):
                app.destroy()
        shutil.rmtree(work, ignore_errors=True)

    print("\n완료:", OUT_DIR)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
