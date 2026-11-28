"""QQ 进程生命周期：路径探测、运行状态、带参启动与重启。"""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import psutil

from qqred.adapters.qq_shortcut import find_qq_target_from_shortcuts

QQ_PROCESS = "QQ.exe"
ACCESSIBILITY_FLAG = "--force-renderer-accessibility"

COMMON_PATHS = (
    r"C:\Program Files\Tencent\QQNT\QQ.exe",
    r"C:\Program Files (x86)\Tencent\QQNT\QQ.exe",
    r"C:\Program Files\Tencent\QQ\Bin\QQ.exe",
    r"C:\Program Files (x86)\Tencent\QQ\Bin\QQ.exe",
)


@dataclass(frozen=True)
class QQProcess:
    pid: int
    exe: str | None
    command_line: str


def qq_processes() -> list[QQProcess]:
    result: list[QQProcess] = []
    for process in psutil.process_iter(["pid", "name", "exe", "cmdline"]):
        try:
            name = (process.info.get("name") or "").lower()
            if name != QQ_PROCESS.lower():
                continue
            command = " ".join(process.info.get("cmdline") or [])
            result.append(
                QQProcess(
                    pid=int(process.info["pid"]),
                    exe=process.info.get("exe"),
                    command_line=command,
                )
            )
        except (psutil.Error, OSError):
            continue
    return result


def has_accessibility_flag(processes: list[QQProcess] | None = None) -> bool:
    items = processes if processes is not None else qq_processes()
    return any(ACCESSIBILITY_FLAG in item.command_line for item in items)


def find_qq_path(configured: str | None = None) -> str | None:
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.is_file():
            return str(candidate)
    for process in qq_processes():
        if process.exe and Path(process.exe).is_file():
            return process.exe
    for candidate in COMMON_PATHS:
        if Path(candidate).is_file():
            return candidate
    return find_qq_target_from_shortcuts()


def launch_qq(path: str) -> bool:
    executable = Path(path)
    if not executable.is_file():
        return False
    flags = 0
    if hasattr(subprocess, "DETACHED_PROCESS"):
        flags |= subprocess.DETACHED_PROCESS
    if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
        flags |= subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen(
            [str(executable), ACCESSIBILITY_FLAG],
            cwd=str(executable.parent),
            creationflags=flags,
            close_fds=True,
        )
        return True
    except OSError:
        return False


def terminate_qq() -> int:
    terminated = 0
    for process in qq_processes():
        try:
            psutil.Process(process.pid).terminate()
            terminated += 1
        except (psutil.Error, OSError):
            continue
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if not qq_processes():
            return terminated
        time.sleep(0.2)
    for process in qq_processes():
        try:
            psutil.Process(process.pid).kill()
        except (psutil.Error, OSError):
            continue
    return terminated


def wait_for_qq(timeout_seconds: float = 20) -> bool:
    deadline = time.monotonic() + max(0, timeout_seconds)
    while time.monotonic() < deadline:
        if qq_processes():
            return True
        time.sleep(0.4)
    return False


def restart_qq(path: str) -> bool:
    terminate_qq()
    if not launch_qq(path):
        return False
    return wait_for_qq()


def environment_status(configured_path: str | None = None) -> dict:
    processes = qq_processes()
    path = find_qq_path(configured_path)
    return {
        "running": bool(processes),
        "accessibility": has_accessibility_flag(processes),
        "path": path,
        "pids": [item.pid for item in processes],
    }
