# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 单文件构建：GUI 入口 + 内置默认配置。"""

from pathlib import Path

import uiautomation

project_root = Path(SPECPATH).parent
src_dir = project_root / "src"
uia_bin = Path(uiautomation.__file__).parent / "bin"
uia_dlls = [(str(path), "uiautomation/bin") for path in uia_bin.glob("*.dll")]

a = Analysis(
    [str(src_dir / "qqred" / "gui" / "app.py")],
    pathex=[str(src_dir)],
    binaries=uia_dlls,
    datas=[(str(project_root / "config.yaml"), ".")],
    hiddenimports=["qqred.gui.main_window", "qqred.gui.worker"],
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtPdf",
        "PySide6.QtQuick",
        "PySide6.QtQml",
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
    name="MoneyCliker",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)
