# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 单文件构建：WebUI 入口 + 前端资源 + 内置默认配置。"""

from pathlib import Path

import uiautomation

project_root = Path(SPECPATH).parent
src_dir = project_root / "src"
uia_bin = Path(uiautomation.__file__).parent / "bin"
uia_dlls = [(str(path), "uiautomation/bin") for path in uia_bin.glob("*.dll")]
frontend_dir = src_dir / "qqred" / "webui" / "frontend"

a = Analysis(
    [str(src_dir / "qqred" / "webui" / "app.py")],
    pathex=[str(src_dir)],
    binaries=uia_dlls,
    datas=[
        # 随包默认配置必须是中性值，不能使用仓库根目录的开发配置。
        (str(project_root / "packaging" / "config.yaml"), "."),
        (str(frontend_dir), "qqred/webui/frontend"),
    ],
    hiddenimports=["webview", "webview.platforms.winforms", "pystray._win32"],
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "PySide6",
        "PyQt5",
        "PyQt6",
        "tkinter",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Harvest",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(frontend_dir / "harvest.ico"),
)
