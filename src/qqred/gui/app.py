"""GUI 入口：托盘 + 主窗口。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QMenu,
    QMessageBox,
    QSystemTrayIcon,
)

from qqred import __version__
from qqred.adapters.single_instance import AlreadyRunning, acquire
from qqred.adapters.window import set_dpi_awareness
from qqred.config import load_config
from qqred.gui.icons import app_icon
from qqred.gui.main_window import MainWindow
from qqred.gui.paths import default_config_path, ensure_config_file


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Money_cliker 图形界面")
    parser.add_argument("--config", default=None, help="配置文件路径，默认取程序目录下 config.yaml")
    parser.add_argument("--version", action="version", version=f"Money_cliker {__version__}")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    set_dpi_awareness()
    app = QApplication(sys.argv)
    app.setApplicationName("Money_cliker")
    app.setQuitOnLastWindowClosed(False)
    icon = app_icon()
    app.setWindowIcon(icon)

    try:
        acquire("MoneyCliker-gui")
    except AlreadyRunning:
        QMessageBox.information(None, "已在运行", "Money_cliker 图形界面已经启动。")
        return 1
    except OSError as exc:
        QMessageBox.critical(None, "启动失败", f"单实例检查失败：{exc}")
        return 1

    config_path = (
        Path(args.config).expanduser().resolve()
        if args.config
        else ensure_config_file(default_config_path())
    )
    try:
        config = load_config(config_path)
    except Exception as exc:
        QMessageBox.critical(
            None,
            "配置错误",
            f"无法加载配置文件：\n{config_path}\n\n{exc}",
        )
        return 1

    tray_available = QSystemTrayIcon.isSystemTrayAvailable()
    window = MainWindow(config, config_path, tray_available=tray_available)

    tray: QSystemTrayIcon | None = None
    quit_action: QAction | None = None
    if tray_available:
        tray = QSystemTrayIcon(icon, app)
        tray.setToolTip("Money_cliker 红包助手")
        menu = QMenu()
        show_action = QAction("显示主窗口", menu)
        start_action = QAction("开始", menu)
        stop_action = QAction("停止", menu)
        quit_action = QAction("退出", menu)
        menu.addAction(show_action)
        menu.addSeparator()
        menu.addAction(start_action)
        menu.addAction(stop_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        tray.setContextMenu(menu)

        def show_main() -> None:
            window.showNormal()
            window.raise_()
            window.activateWindow()

        def on_activated(reason: QSystemTrayIcon.ActivationReason) -> None:
            if reason in (
                QSystemTrayIcon.ActivationReason.Trigger,
                QSystemTrayIcon.ActivationReason.DoubleClick,
            ):
                show_main()

        show_action.triggered.connect(show_main)
        start_action.triggered.connect(window.start_run)
        stop_action.triggered.connect(window.stop_run)
        tray.activated.connect(on_activated)
        window.notification.connect(
            lambda title, message: tray.showMessage(title, message, icon, 5000)
        )
    else:
        window.notification.connect(
            lambda title, message: window.statusBar().showMessage(
                f"{title}: {message}", 6000
            )
        )

    def quit_app() -> None:
        window.prepare_quit()
        if tray is not None:
            tray.hide()
        app.quit()

    if quit_action is not None:
        quit_action.triggered.connect(quit_app)
    app.aboutToQuit.connect(window.prepare_quit)

    window.show()
    if tray is not None:
        tray.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
