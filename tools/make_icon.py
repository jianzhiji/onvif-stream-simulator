"""生成 assets/app.ico 与 assets/splash.png（纯 PIL，无 Qt 依赖）。

用法：python tools/make_icon.py
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
ASSETS.mkdir(parents=True, exist_ok=True)

ACCENT_TOP = (31, 111, 235)
ACCENT_BOTTOM = (76, 194, 255)
DARK = (8, 14, 22)


def _font(size: int) -> ImageFont.FreeTypeFont:
    for name in ("msyhbd.ttc", "msyh.ttc", "segoeuib.ttf", "arialbd.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _gradient(size: int) -> Image.Image:
    img = Image.new("RGB", (size, size))
    draw = ImageDraw.Draw(img)
    for y in range(size):
        t = y / max(1, size - 1)
        color = tuple(int(ACCENT_TOP[i] + (ACCENT_BOTTOM[i] - ACCENT_TOP[i]) * t) for i in range(3))
        draw.line([(0, y), (size, y)], fill=color)
    return img


def make_icon(size: int) -> Image.Image:
    scale = 8
    big = size * scale
    canvas = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, big - 1, big - 1], radius=int(big * 0.26), fill=255)
    canvas.paste(_gradient(big), (0, 0), mask)

    draw = ImageDraw.Draw(canvas)
    center = big / 2
    outer = big * 0.235
    draw.ellipse(
        [center - outer, center - outer, center + outer, center + outer],
        fill=DARK + (255,),
    )
    inner = big * 0.105
    draw.ellipse(
        [center - inner, center - inner, center + inner, center + inner],
        fill=(159, 224, 255, 255),
    )
    glare = big * 0.045
    gx, gy = center - outer * 0.42, center - outer * 0.42
    draw.ellipse([gx - glare, gy - glare, gx + glare, gy + glare], fill=(255, 255, 255, 210))
    return canvas.resize((size, size), Image.LANCZOS)


def make_splash() -> Image.Image:
    width, height = 520, 300
    img = Image.new("RGB", (width, height), (15, 19, 26))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, width - 1, height - 1], outline=(34, 44, 58))

    logo = make_icon(64)
    img.paste(logo, (36, 40), logo)

    draw.text((116, 44), "ONVIF 拉流模拟器", font=_font(26), fill=(231, 237, 245))
    draw.text((118, 80), "局域网设备发现 · 参数读取 · 实时拉流", font=_font(14), fill=(127, 142, 163))

    draw.rectangle([36, 150, width - 36, 151], fill=(34, 44, 58))
    draw.text((36, 176), "正在解包运行时（首次启动约 3-5 秒）…", font=_font(15), fill=(182, 196, 212))

    bar_bg = [36, 236, width - 36, 242]
    draw.rounded_rectangle(bar_bg, radius=3, fill=(28, 38, 52))
    draw.rounded_rectangle([36, 236, 36 + (width - 72) * 0.45, 242], radius=3, fill=ACCENT_BOTTOM)

    draw.text((36, 264), "ffmpeg 已内置，无需单独安装", font=_font(12), fill=(93, 107, 125))
    return img


def main() -> int:
    icon_sizes = [16, 24, 32, 48, 64, 128, 256]
    images = [make_icon(s) for s in icon_sizes]
    ico_path = ASSETS / "app.ico"
    images[-1].save(ico_path, format="ICO", sizes=[(s, s) for s in icon_sizes])
    images[-1].save(ASSETS / "app.png")

    splash = make_splash()
    splash.save(ASSETS / "splash.png")

    print(f"已生成 {ico_path}（{ico_path.stat().st_size / 1024:.0f} KB）")
    print(f"已生成 {ASSETS / 'splash.png'}（{splash.size[0]}x{splash.size[1]}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
