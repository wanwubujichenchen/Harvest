"""Harvest 程序图标：纸色底、墨色飞蜂与琥珀金币，供窗口与托盘使用。"""

from __future__ import annotations

import shutil
from pathlib import Path

from PIL import Image

ASSET_DIR = Path(__file__).resolve().parent / "frontend"
PNG_PATH = ASSET_DIR / "harvest.png"
ICO_PATH = ASSET_DIR / "harvest.ico"


def app_image(size: int = 64) -> Image.Image:
    with Image.open(PNG_PATH) as image:
        return image.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)


def ensure_ico(path: Path, size: int = 64) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if ICO_PATH.is_file():
        shutil.copyfile(ICO_PATH, path)
        return path
    app_image(size).save(
        path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    return path
