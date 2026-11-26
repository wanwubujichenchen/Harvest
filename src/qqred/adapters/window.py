"""Win32 / UIA 窗口定位与焦点辅助。"""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any, Callable

import uiautomation as auto

from qqred.domain.models import Rect


@dataclass(frozen=True)
class WindowInfo:
    pid: int
    hwnd: int
    title: str
    class_name: str
    rect: Rect
    control: Any


def set_dpi_awareness() -> None:
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass


def process_path(pid: int) -> str | None:
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buffer))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return buffer.value
        return None
    finally:
        kernel32.CloseHandle(handle)


def rect_of(control: Any) -> Rect | None:
    try:
        rect = control.BoundingRectangle
        return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    except Exception:
        return None


def window_from_control(control: Any) -> WindowInfo | None:
    try:
        hwnd = int(control.NativeWindowHandle)
        rect = rect_of(control)
        if hwnd == 0 or rect is None:
            return None
        return WindowInfo(
            pid=int(control.ProcessId),
            hwnd=hwnd,
            title=control.Name or "",
            class_name=control.ClassName or "",
            rect=rect,
            control=control,
        )
    except Exception:
        return None


def find_windows(process_name: str, window_class: str, title: str) -> list[WindowInfo]:
    """按进程、窗口类和标题查找顶层窗口；优先精确标题，其次包含匹配。"""
    root = auto.GetRootControl()
    exact: list[WindowInfo] = []
    contains: list[WindowInfo] = []
    for control in root.GetChildren():
        try:
            class_name = control.ClassName or ""
            if window_class and window_class not in class_name:
                continue
            path = process_path(int(control.ProcessId)) or ""
            if process_name and not path.lower().endswith("\\" + process_name.lower()):
                continue
            info = window_from_control(control)
            if info is None:
                continue
            if not title:
                exact.append(info)
            elif info.title == title:
                exact.append(info)
            elif title in info.title:
                contains.append(info)
        except Exception:
            continue
    return exact or contains


def find_top_windows(process_name: str, window_class: str, title: str = "") -> list[WindowInfo]:
    """枚举所有顶层窗口（含隐藏窗口），按面积从大到小返回。"""
    results: list[WindowInfo] = []
    user32 = ctypes.windll.user32
    wndenumproc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd: int, _: int) -> bool:
        try:
            class_buffer = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, class_buffer, 256)
            class_name = class_buffer.value
            if window_class and window_class not in class_name:
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            path = process_path(pid.value) or ""
            if process_name and not path.lower().endswith("\\" + process_name.lower()):
                return True
            title_buffer = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, title_buffer, 512)
            if title and title not in title_buffer.value:
                return True
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            control = auto.ControlFromHandle(hwnd)
            results.append(
                WindowInfo(
                    pid=int(pid.value),
                    hwnd=int(hwnd),
                    title=title_buffer.value,
                    class_name=class_name,
                    rect=(rect.left, rect.top, rect.right, rect.bottom),
                    control=control,
                )
            )
        except Exception:
            pass
        return True

    user32.EnumWindows(wndenumproc(callback), 0)
    results.sort(
        key=lambda w: (w.rect[2] - w.rect[0]) * (w.rect[3] - w.rect[1]),
        reverse=True,
    )
    return results


def show_window(hwnd: int) -> None:
    """从托盘/最小化恢复窗口，但不抢前台。"""
    try:
        user32 = ctypes.windll.user32
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    except Exception:
        pass


def minimize_window(hwnd: int) -> None:
    """把窗口恢复为最小化；用于后台领取后还原用户原有的窗口状态。"""
    try:
        ctypes.windll.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
    except Exception:
        pass


def is_minimized(hwnd: int) -> bool:
    try:
        return bool(ctypes.windll.user32.IsIconic(hwnd))
    except Exception:
        return False


def is_window_visible(hwnd: int) -> bool:
    try:
        return bool(ctypes.windll.user32.IsWindowVisible(hwnd))
    except Exception:
        return False


def nudge_mouse() -> None:
    """归还前台专用：产生一次 1px 鼠标移动并还原，用于获取前台权限。"""
    try:
        user32 = ctypes.windll.user32
        user32.mouse_event(0x0001, 1, 0, 0, 0)
        user32.mouse_event(0x0001, -1, 0, 0, 0)
    except Exception:
        pass


def get_window(hwnd: int) -> WindowInfo | None:
    try:
        return window_from_control(auto.ControlFromHandle(hwnd))
    except Exception:
        return None


def foreground_hwnd() -> int:
    try:
        control = auto.GetForegroundControl()
        if control is None:
            return 0
        return int(control.NativeWindowHandle)
    except Exception:
        return 0


def is_foreground(hwnd: int) -> bool:
    return foreground_hwnd() == hwnd


def focus_window(window: WindowInfo, settle_ms: int) -> WindowInfo | None:
    """用 UIA SetFocus 聚焦目标窗口；返回刷新后的窗口信息。"""
    try:
        user32 = ctypes.windll.user32
        if user32.IsIconic(window.hwnd):
            user32.ShowWindow(window.hwnd, 9)  # SW_RESTORE
            time.sleep(0.2)
        window.control.SetFocus()
        time.sleep(max(0, settle_ms) / 1000)
        return get_window(window.hwnd)
    except Exception:
        return None


def set_foreground(hwnd: int) -> bool:
    """尝试把窗口带回前台；受系统前台锁限制，失败返回 False。"""
    if not hwnd:
        return False
    if is_foreground(hwnd):
        return True
    try:
        return bool(ctypes.windll.user32.SetForegroundWindow(hwnd))
    except Exception:
        return False


class _LastInputInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def last_input_age_ms() -> int:
    """返回距最近一次键鼠输入的毫秒数；读取失败时返回 0（按活跃处理）。"""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    info = _LastInputInfo()
    info.cbSize = ctypes.sizeof(_LastInputInfo)
    try:
        if not user32.GetLastInputInfo(ctypes.byref(info)):
            return 0
        tick = kernel32.GetTickCount() & 0xFFFFFFFF
        return (tick - info.dwTime) & 0xFFFFFFFF
    except Exception:
        return 0


def get_children(control: Any) -> list[Any]:
    try:
        return list(control.GetChildren())
    except Exception:
        return []


def find_descendant(
    control: Any,
    predicate: Callable[[Any], bool],
    max_depth: int = 20,
) -> Any | None:
    """在子树中查找第一个满足 predicate 的节点。"""
    if max_depth < 0:
        return None
    for child in get_children(control):
        try:
            if predicate(child):
                return child
        except Exception:
            continue
        found = find_descendant(child, predicate, max_depth - 1)
        if found is not None:
            return found
    return None
