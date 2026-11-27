"""程序图标：红包与狙击镜重合的简笔图案，供托盘与窗口使用。"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

PAPER = (243, 241, 234, 255)
INK = (22, 22, 22, 255)
AMBER = (255, 179, 31, 255)
CREAM = (243, 231, 207, 255)
RED = (192, 57, 43, 255)
RED_LIGHT = (211, 74, 58, 255)


def app_image(size: int = 64) -> Image.Image:
    scale = 4
    side = size * scale
    image = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    stroke = max(1, int(side * 0.022))
    margin = int(side * 0.035)
    draw.rectangle(
        (margin, margin, side - margin, side - margin),
        fill=PAPER,
        outline=AMBER,
        width=max(1, int(side * 0.016)),
    )

    center = side // 2
    radius = int(side * 0.36)
    # 狙击镜外圈：先画在底层，红包覆盖后只留下四角弧线。
    draw.ellipse(
        (center - radius, center - radius, center + radius, center + radius),
        outline=INK,
        width=stroke,
    )
    tick = int(side * 0.035)
    for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        x = center + dx * radius
        y = center + dy * radius
        draw.line(
            (x - dy * tick, y - dx * tick, x + dy * tick, y + dx * tick),
            fill=AMBER,
            width=stroke,
        )

    left, right = int(side * 0.22), int(side * 0.78)
    top, bottom = int(side * 0.27), int(side * 0.73)
    draw.rectangle((left, top, right, bottom), fill=RED, outline=CREAM, width=stroke)
    flap_bottom = top + int((bottom - top) * 0.34)
    draw.polygon(
        [(left, top), (center, flap_bottom), (right, top)],
        fill=RED_LIGHT,
        outline=CREAM,
    )
    draw.line(
        [(left, top), (center, flap_bottom), (right, top)],
        fill=CREAM,
        width=stroke,
    )

    coin_radius = int(side * 0.095)
    gap = coin_radius + stroke
    # 十字准线穿过红包，在金币处断开，金币成为瞄准中心。
    draw.line(
        (center, center - radius + stroke, center, center - gap),
        fill=INK,
        width=stroke,
    )
    draw.line(
        (center, center + gap, center, center + radius - stroke),
        fill=INK,
        width=stroke,
    )
    draw.line(
        (center - radius + stroke, center, center - gap, center),
        fill=INK,
        width=stroke,
    )
    draw.line(
        (center + gap, center, center + radius - stroke, center),
        fill=INK,
        width=stroke,
    )

    draw.ellipse(
        (
            center - coin_radius,
            center - coin_radius,
            center + coin_radius,
            center + coin_radius,
        ),
        fill=AMBER,
        outline=INK,
        width=stroke,
    )
    inner = int(coin_radius * 0.62)
    draw.line(
        (
            center - inner,
            center - int(coin_radius * 0.42),
            center,
            center,
            center + inner,
            center - int(coin_radius * 0.42),
        ),
        fill=INK,
        width=max(1, int(stroke * 0.8)),
    )
    draw.line(
        (center, center, center, center + int(coin_radius * 0.45)),
        fill=INK,
        width=max(1, int(stroke * 0.8)),
    )
    draw.line(
        (
            center - int(coin_radius * 0.42),
            center + int(coin_radius * 0.22),
            center + int(coin_radius * 0.42),
            center + int(coin_radius * 0.22),
        ),
        fill=INK,
        width=max(1, int(stroke * 0.8)),
    )
    return image.resize((size, size), Image.Resampling.LANCZOS)


def ensure_ico(path: Path, size: int = 64) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    app_image(size).save(
        path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    return path
