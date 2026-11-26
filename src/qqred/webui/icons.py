"""程序图标：用 Pillow 画红包，供托盘与窗口使用。"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw


def app_image(size: int = 64) -> Image.Image:
    scale = 4
    side = size * scale
    image = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    margin = int(side * 0.08)
    radius = int(side * 0.12)
    draw.rounded_rectangle(
        (margin, margin, side - margin, side - margin),
        radius=radius,
        fill=(217, 43, 43, 255),
    )
    draw.rounded_rectangle(
        (margin, margin, side - margin, margin + int(side * 0.30)),
        radius=radius,
        fill=(240, 74, 74, 255),
    )
    coin = int(side * 0.26)
    center = side // 2
    draw.ellipse(
        (center - coin // 2, center - coin // 2, center + coin // 2, center + coin // 2),
        fill=(255, 210, 74, 255),
        outline=(184, 134, 11, 255),
        width=max(1, int(side * 0.015)),
    )
    return image.resize((size, size), Image.Resampling.LANCZOS)


def ensure_ico(path: Path, size: int = 64) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    app_image(size).save(path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
    return path
