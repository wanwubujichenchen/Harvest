"""WebUI 桌面入口：pywebview（WebView2）+ 托盘。"""

from __future__ import annotations

import argparse
import ctypes
import os
import sys
import tempfile
import threading
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# pyrefly: ignore[missing-import]
import webview

from qqred import __version__
from qqred.adapters.single_instance import AlreadyRunning, acquire
from qqred.adapters.window import set_dpi_awareness
from qqred.app.qq import environment_status as qq_environment_status, launch_qq
from qqred.config import load_config
from qqred.webui.api import DesktopApi
from qqred.webui.icons import app_image, ensure_ico
from qqred.webui.paths import (
    default_config_path,
    ensure_config_file,
    frontend_index,
)

try:
    import pystray
except Exception:  # pragma: no cover - 托盘不可用时降级为普通窗口
    pystray = None


def message_box(title: str, text: str, *, error: bool = False) -> None:
    flags = 0x10 if error else 0x40
    ctypes.windll.user32.MessageBoxW(None, text, title, flags)


def set_app_user_model_id() -> None:
    """独立 AppUserModelID，让任务栏使用窗口图标而不是 python.exe 的图标。"""
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "Wanwubujichenchen.Harvest"
        )
    except Exception:
        pass


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Harvest 图形界面（WebUI）")
    parser.add_argument(
        "--config", default=None, help="配置文件路径，默认取程序目录下 config.yaml"
    )
    parser.add_argument("--debug", action="store_true", help="开启 WebView 调试")
    parser.add_argument(
        "--autostart",
        action="store_true",
        help="由开机自启或任务计划拉起：静默启动到托盘并执行定时计划",
    )
    parser.add_argument(
        "--version", action="version", version=f"Harvest {__version__}"
    )
    return parser.parse_args()


def screen_size() -> tuple[int, int]:
    """返回逻辑像素尺寸；pywebview 会再按 DPI 缩放到物理像素。"""
    try:
        user32 = ctypes.windll.user32
        physical_width = int(user32.GetSystemMetrics(0))
        physical_height = int(user32.GetSystemMetrics(1))
        try:
            scale = user32.GetDpiForSystem() / 96.0
        except Exception:
            scale = 1.0
        if scale <= 0:
            scale = 1.0
        return int(physical_width / scale), int(physical_height / scale)
    except Exception:
        return 1280, 800


def apply_titlebar_theme(hwnd: int) -> None:
    """把系统标题栏调成与页面纸色背景一致（Windows 11）。"""
    try:
        from ctypes import wintypes

        dwmapi = ctypes.windll.dwmapi
        set_attribute = dwmapi.DwmSetWindowAttribute
        set_attribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        set_attribute.restype = ctypes.c_long
        light = ctypes.c_int(0)
        # 20 是新版属性，19 兼容早期 Windows 10/11 构建；先关闭深色标题栏。
        for attribute in (20, 19):
            set_attribute(hwnd, attribute, ctypes.byref(light), ctypes.sizeof(light))
        caption = ctypes.c_int(0x00EAF1F3)  # 暖纸色 #F3F1EA，COLORREF: 0x00BBGGRR
        text = ctypes.c_int(0x00161616)  # 墨色 #161616
        border = ctypes.c_int(0x00CCD8DC)  # 细线灰 #DCD8CC
        for attribute, value in ((35, caption), (36, text), (34, border)):
            set_attribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value))
        # 颜色属性写入后刷新一次非客户区，确保标题栏立即重绘。
        set_window_pos = ctypes.windll.user32.SetWindowPos
        set_window_pos.argtypes = [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        set_window_pos(
            hwnd, 0, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0004 | 0x0020 | 0x0010
        )
    except Exception:
        pass


class TrayController:
    def __init__(self, api: DesktopApi, window: webview.Window) -> None:
        # 托盘依赖可选的 pystray：在构造函数内导入，避免模块级 Optional 类型。
        # pyrefly: ignore[missing-import]
        import pystray

        self.api = api
        self.window = window
        self._hint_shown = False
        menu = pystray.Menu(
            pystray.MenuItem("显示主窗口", self.show, default=True),
            pystray.MenuItem("开始", self.start),
            pystray.MenuItem("停止", self.stop),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", self.quit),
        )
        self.icon = pystray.Icon(
            "Harvest",
            app_image(64),
            f"Harvest · 收成者 v{__version__}",
            menu,
        )
        threading.Thread(target=self.icon.run, name="qqred-tray", daemon=True).start()

    def show(self, *_args) -> None:
        try:
            self.window.show()
            self.window.restore()
        except Exception:
            pass

    def start(self, *_args) -> None:
        result = self.api._start_saved()
        if not result.get("ok"):
            self.notify("启动失败", result.get("error", "未知错误"))

    def stop(self, *_args) -> None:
        self.api.stop_run()

    def quit(self, *_args) -> None:
        self.api.quit_app()

    def notify(self, title: str, message: str) -> None:
        try:
            self.icon.notify(message, title)
        except Exception:
            pass

    def hint_once(self) -> None:
        if self._hint_shown:
            return
        self._hint_shown = True
        self.notify("Harvest", "程序仍在托盘运行；右键托盘图标可退出。")

    def stop_icon(self) -> None:
        try:
            self.icon.stop()
        except Exception:
            pass


class DesktopApp:
    def __init__(self, config_path: Path, *, autostart: bool = False) -> None:
        config = load_config(config_path)
        self.config_path = config_path
        self.autostart = autostart
        self.quitting = False
        self.api = DesktopApi(config, config_path, on_quit=self.quit)
        self.window: webview.Window | None = None
        self.tray: TrayController | None = None
        self._exit_prompt_pending = False
        self._exit_watchdog_seconds = 8.0

    def run(self, *, debug: bool = False) -> int:
        set_app_user_model_id()
        index = frontend_index()
        if not index.is_file():
            message_box("启动失败", f"前端资源缺失：{index}", error=True)
            return 2

        width_screen, height_screen = screen_size()
        width = min(980, max(760, width_screen - 80))
        height = min(760, max(500, height_screen - 120))
        x = max(0, (width_screen - width) // 2)
        y = max(0, (height_screen - height) // 2)
        icon_path = ensure_ico(Path(tempfile.gettempdir()) / "harvest.ico")
        # 开机自启/任务计划拉起时隐藏主窗口；托盘不可用时仍显示窗口，
        # 避免出现无法唤出的隐藏进程。
        hidden = self.autostart and pystray is not None

        window = webview.create_window(
            f"Harvest · 收成者 v{__version__}",
            url=index.as_uri(),
            js_api=self.api,
            width=width,
            height=height,
            x=x,
            y=y,
            min_size=(680, 420),
            background_color="#f4f5f7",
            text_select=True,
            hidden=hidden,
        )
        if window is None:
            message_box("启动失败", "窗口创建失败，请检查 WebView2 运行库。", error=True)
            return 2
        self.window = window
        self.api._attach_window(window)
        window.events.closing += self._on_closing
        window.events.loaded += self._on_loaded

        if pystray is not None:
            try:
                self.tray = TrayController(self.api, window)
            except Exception:
                self.tray = None

        self.api.start_scheduler()
        if self.autostart and self.api.config.startup.launch_qq:
            threading.Thread(
                target=self._launch_qq_for_startup, name="qqred-qq-chain", daemon=True
            ).start()

        webview.start(debug=debug, icon=str(icon_path))
        try:
            self.api._shutdown()
        except Exception:
            pass
        if self.tray is not None:
            try:
                self.tray.stop_icon()
            except Exception:
                pass
        return 0

    def _on_loaded(self, *_args) -> None:
        self._apply_titlebar_theme()
        timer = threading.Timer(0.8, self._apply_titlebar_theme)
        timer.daemon = True
        timer.start()

    def _native_handle(self) -> int:
        try:
            window = self.window
            native = getattr(window, "native", None)
            handle = getattr(native, "Handle", None) if native is not None else None
            if handle is None:
                return 0
            return int(handle.ToInt64() if hasattr(handle, "ToInt64") else handle)
        except Exception:
            return 0

    def _apply_titlebar_theme(self) -> None:
        hwnd = self._native_handle()
        if not hwnd:
            return
        try:
            apply_titlebar_theme(hwnd)
        except Exception:
            pass

    def _launch_qq_for_startup(self) -> None:
        try:
            status = qq_environment_status(self.api.config.platform.qq_path)
            if status["running"]:
                self.api.scheduler_report("[启动] QQ 已在运行，无需连锁启动。")
                return
            path = status["path"]
            if not path:
                self.api.scheduler_log_event(
                    "qq_chain_launch_failed", reason="qq_not_found"
                )
                self.api.scheduler_report(
                    "[启动] 已启用 QQ 连锁启动，但未找到 QQ.exe；请在配置页设置路径。"
                )
                return
            if launch_qq(path):
                self.api.scheduler_log_event("qq_chain_launch", ok=True)
                self.api.scheduler_report("[启动] 已按开机自启连锁启动 QQ。")
            else:
                self.api.scheduler_log_event(
                    "qq_chain_launch_failed", reason="launch_failed"
                )
                self.api.scheduler_report("[启动] QQ 连锁启动失败，请手动启动。")
        except Exception as exc:
            self.api.scheduler_log_event(
                "qq_chain_launch_failed", reason="exception", message=str(exc)
            )
            self.api.scheduler_report(f"[启动] QQ 连锁启动异常: {exc}")

    def _on_closing(self) -> bool:
        if self.quitting or self.tray is None:
            return True
        # 关闭窗口交给前端按“显示关闭退出弹窗”设置处理。
        # 不能在 FormClosing 回调里同步调用 evaluate_js：该调用会阻塞 UI 线程
        # 等待一个必须由 UI 线程执行的 WebView2 回调，造成关闭时死锁。
        if not self._exit_prompt_pending:
            self._exit_prompt_pending = True
            threading.Thread(
                target=self._request_exit_prompt,
                name="qqred-exit-prompt",
                daemon=True,
            ).start()
        return False

    def _request_exit_prompt(self) -> None:
        window = self.window
        if window is None:
            return
        shown = False
        try:
            shown = bool(
                window.evaluate_js(
                    "Boolean(window.hbRequestExit) && (window.hbRequestExit(), true)"
                )
            )
        except Exception:
            shown = False
        finally:
            self._exit_prompt_pending = False
        if shown:
            return
        # 前端尚未就绪时退回托盘，避免窗口既无法关闭也无法隐藏。
        try:
            window.hide()
        except Exception:
            pass
        if self.tray is not None:
            self.tray.hint_once()

    def quit(self) -> None:
        if self.quitting:
            return
        self.quitting = True
        # 兜底看门狗：窗口/WebView2 关闭链路异常时也必须让进程退出。
        seconds = getattr(self, "_exit_watchdog_seconds", None)
        if seconds:
            watchdog = threading.Timer(float(seconds), self._force_exit)
            watchdog.daemon = True
            watchdog.start()
        try:
            self.api._shutdown()
        except Exception:
            pass
        if self.tray is not None:
            try:
                self.tray.stop_icon()
            except Exception:
                pass
        self._close_window()

    @staticmethod
    def _force_exit() -> None:
        os._exit(0)

    def _close_window(self) -> None:
        window = self.window
        if window is None:
            return
        hwnd = self._native_handle()
        if hwnd:
            try:
                from ctypes import wintypes

                post = ctypes.windll.user32.PostMessageW
                post.argtypes = [
                    wintypes.HWND,
                    wintypes.UINT,
                    wintypes.WPARAM,
                    wintypes.LPARAM,
                ]
                post.restype = wintypes.BOOL
                if post(hwnd, 0x0010, 0, 0):  # WM_CLOSE
                    return
            except Exception:
                pass
        try:
            window.destroy()
        except Exception:
            self._force_exit()


def main() -> int:
    args = parse_args()
    set_dpi_awareness()
    try:
        acquire("MoneyCliker-gui")
    except AlreadyRunning:
        if args.autostart:
            # 已有一个实例在运行，任务计划/开机自启不需要再弹窗。
            return 0
        message_box("已在运行", "Harvest 图形界面已经启动。")
        return 1
    except OSError as exc:
        message_box("启动失败", f"单实例检查失败：{exc}", error=True)
        return 1

    config_path = (
        Path(args.config).expanduser().resolve()
        if args.config
        else ensure_config_file(default_config_path())
    )
    try:
        app = DesktopApp(config_path, autostart=args.autostart)
    except Exception as exc:
        message_box("配置错误", f"无法加载配置文件：\n{config_path}\n\n{exc}", error=True)
        return 2
    return app.run(debug=args.debug)


if __name__ == "__main__":
    raise SystemExit(main())
