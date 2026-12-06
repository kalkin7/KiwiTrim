"""빌드용 아이콘/스플래시 이미지를 만든다 (Pillow 필요).

사용법: python tools/make_assets.py
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kiwitrim import __version__

ASSETS = ROOT / "kiwitrim" / "assets"

BG = (31, 58, 95)
BG_LIGHT = (43, 78, 124)
ACCENT = (255, 214, 102)
WHITE = (255, 255, 255)
SUBTLE = (196, 210, 228)

FONT_BOLD = Path("C:/Windows/Fonts/malgunbd.ttf")
FONT_REGULAR = Path("C:/Windows/Fonts/malgun.ttf")


def load_font(path: Path, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.truetype(str(path), size)
    except OSError:
        return ImageFont.load_default()


def rounded_card(
    size: tuple[int, int], radius: int, top: tuple[int, int, int], bottom: tuple[int, int, int]
) -> Image.Image:
    """세로 그라데이션 + 둥근 모서리 카드."""
    width, height = size
    grad = Image.new("RGB", (1, height))
    for y in range(height):
        ratio = y / max(1, height - 1)
        grad.putpixel(
            (0, y),
            (
                int(top[0] + (bottom[0] - top[0]) * ratio),
                int(top[1] + (bottom[1] - top[1]) * ratio),
                int(top[2] + (bottom[2] - top[2]) * ratio),
            ),
        )
    card = grad.resize(size)
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, width - 1, height - 1], radius=radius, fill=255)
    result = Image.new("RGBA", size, (0, 0, 0, 0))
    result.paste(card, (0, 0), mask)
    return result


def make_icon() -> Path:
    size = 256
    image = rounded_card((size, size), 56, BG_LIGHT, BG)
    draw = ImageDraw.Draw(image)
    glyph = load_font(FONT_BOLD, 150)
    draw.text((size // 2, size // 2 - 14), "가", font=glyph, fill=WHITE, anchor="mm")
    draw.rounded_rectangle([58, 196, 198, 212], radius=8, fill=ACCENT)
    icon_path = ASSETS / "kiwitrim.ico"
    image.save(
        icon_path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    )
    return icon_path


def make_splash() -> Path:
    width, height = 460, 210
    image = rounded_card((width, height), 22, BG_LIGHT, BG)
    draw = ImageDraw.Draw(image)

    title = load_font(FONT_BOLD, 44)
    body = load_font(FONT_REGULAR, 19)
    small = load_font(FONT_REGULAR, 15)

    draw.text((36, 52), "KiwiTrim", font=title, fill=WHITE)
    draw.rounded_rectangle([38, 112, 150, 118], radius=3, fill=ACCENT)
    draw.text((36, 134), "한글 TXT 하드랩 정리", font=body, fill=WHITE)
    draw.text((36, 164), "앱을 준비하는 중입니다…", font=small, fill=SUBTLE)
    draw.text((width - 46, height - 34), f"v{__version__}", font=small, fill=SUBTLE, anchor="rs")

    splash_path = ASSETS / "splash.png"
    image.save(splash_path)
    return splash_path


def main() -> int:
    ASSETS.mkdir(parents=True, exist_ok=True)
    icon = ASSETS / "kiwitrim.ico"
    if "--force-icon" in sys.argv or not icon.is_file():
        icon = make_icon()
    else:
        print(f"icon   : {icon} (기존 아이콘 유지; 덮어쓰려면 --force-icon)")
    splash = make_splash()
    print(f"icon   : {icon} ({icon.stat().st_size} bytes)")
    print(f"splash : {splash} ({splash.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
