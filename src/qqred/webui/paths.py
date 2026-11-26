"""WebUI 路径：源码运行取项目根目录，打包后取 exe 所在目录。"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

from qqred.config import Config


def application_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[3]


def default_config_path() -> Path:
    return application_dir() / "config.yaml"


def ensure_config_file(path: Path) -> Path:
    """首次运行时把内置配置复制到 exe 同目录，便于用户直接编辑。"""
    if path.exists():
        return path
    bundled = Path(getattr(sys, "_MEIPASS", "")) / "config.yaml"
    if bundled.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(bundled, path)
    return path


def resolve_data_dir(config: Config, config_path: Path) -> Path:
    path = config.app.data_dir
    if path.is_absolute():
        return path
    return (config_path.parent / path).resolve()


def frontend_dir() -> Path:
    return Path(__file__).resolve().parent / "frontend"


def frontend_index() -> Path:
    return frontend_dir() / "index.html"
