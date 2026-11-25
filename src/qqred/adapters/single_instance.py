"""单实例互斥：同一会话同一时刻只允许一个进程操作桌面。"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

ERROR_ALREADY_EXISTS = 183
_handle: int | None = None


class AlreadyRunning(RuntimeError):
    """已有实例持有同名互斥量。"""


def acquire(name: str) -> None:
    global _handle
    if _handle is not None:
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    handle = kernel32.CreateMutexW(None, False, f"Local\\{name}")
    if not handle:
        raise OSError(ctypes.get_last_error(), "创建单实例互斥量失败")
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        raise AlreadyRunning(name)
    # 句柄随进程生命周期持有，退出时由系统释放。
    _handle = int(handle)


def release() -> None:
    """释放互斥量；GUI 每次运行结束后调用，允许修改会话后再次启动。"""
    global _handle
    if _handle is None:
        return
    try:
        ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(_handle))
    finally:
        _handle = None
