"""Windows 任务计划与开机自启（HKCU Run）。"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

from qqred.domain.schedule import normalize_days, parse_range

TASK_NAME = "Harvest-Schedule"
LEGACY_TASK_NAME = "HongBaoHunter-Schedule"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "Harvest"
LEGACY_RUN_VALUE = "HongBaoHunter"
AUTOSTART_ARGUMENT = "--autostart"

_CREATE_NO_WINDOW = 0x08000000
_DAY_TAGS = {
    1: "Monday",
    2: "Tuesday",
    3: "Wednesday",
    4: "Thursday",
    5: "Friday",
    6: "Saturday",
    7: "Sunday",
}


def is_packaged() -> bool:
    return bool(getattr(sys, "frozen", False))


def executable_path() -> Path | None:
    if not is_packaged():
        return None
    return Path(sys.executable).resolve()


def autostart_command() -> str | None:
    exe = executable_path()
    if exe is None:
        return None
    return f'"{exe}" {AUTOSTART_ARGUMENT}'


def _decode(raw: bytes) -> str:
    for encoding in ("utf-8", "gbk"):
        try:
            return raw.decode(encoding).strip()
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace").strip()


def _run(args: list[str]) -> tuple[int, str]:
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            creationflags=_CREATE_NO_WINDOW,
        )
    except OSError as exc:
        return 1, str(exc)
    return completed.returncode, _decode(completed.stdout + completed.stderr)


def _days_xml(days: list[int]) -> str:
    return "".join(f"<{_DAY_TAGS[day]} />" for day in days)


def build_task_xml(
    days: list[int], ranges: list[str], exe_path: Path, *, today: date | None = None
) -> str:
    """生成 Task Scheduler 1.2 XML；每个时间段一个每周触发器。"""
    values = normalize_days(days)
    if not values:
        raise ValueError("至少选择一个星期")
    if not ranges:
        raise ValueError("至少填写一个时间段")
    triggers = []
    for text in ranges:
        item = parse_range(text)
        boundary_date = today
        if boundary_date is None:
            boundary_date = date.today()
            if item.start <= datetime.now().time():
                boundary_date += timedelta(days=1)
        triggers.append(
            "    <CalendarTrigger>\n"
            f"      <StartBoundary>{boundary_date.isoformat()}T{item.start:%H:%M:%S}</StartBoundary>\n"
            "      <Enabled>true</Enabled>\n"
            "      <ScheduleByWeek>\n"
            f"        <DaysOfWeek>{_days_xml(values)}</DaysOfWeek>\n"
            "        <WeeksInterval>1</WeeksInterval>\n"
            "      </ScheduleByWeek>\n"
            "    </CalendarTrigger>"
        )
    command = escape(str(exe_path))
    working_dir = escape(str(exe_path.parent))
    return (
        '<?xml version="1.0" encoding="UTF-16"?>\n'
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\n'
        "  <RegistrationInfo>\n"
        "    <Description>Harvest 定时运行：按计划拉起程序。</Description>\n"
        "  </RegistrationInfo>\n"
        "  <Triggers>\n"
        f"{chr(10).join(triggers)}\n"
        "  </Triggers>\n"
        "  <Principals>\n"
        '    <Principal id="Author">\n'
        "      <LogonType>InteractiveToken</LogonType>\n"
        "      <RunLevel>LeastPrivilege</RunLevel>\n"
        "    </Principal>\n"
        "  </Principals>\n"
        "  <Settings>\n"
        "    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>\n"
        "    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\n"
        "    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\n"
        "    <AllowHardTerminate>true</AllowHardTerminate>\n"
        "    <StartWhenAvailable>true</StartWhenAvailable>\n"
        "    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>\n"
        "    <IdleSettings>\n"
        "      <StopOnIdleEnd>false</StopOnIdleEnd>\n"
        "      <RestartOnIdle>false</RestartOnIdle>\n"
        "    </IdleSettings>\n"
        "    <AllowStartOnDemand>true</AllowStartOnDemand>\n"
        "    <Enabled>true</Enabled>\n"
        "    <Hidden>false</Hidden>\n"
        "    <RunOnlyIfIdle>false</RunOnlyIfIdle>\n"
        "    <WakeToRun>false</WakeToRun>\n"
        "    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>\n"
        "    <Priority>7</Priority>\n"
        "  </Settings>\n"
        '  <Actions Context="Author">\n'
        "    <Exec>\n"
        f"      <Command>{command}</Command>\n"
        f"      <Arguments>{AUTOSTART_ARGUMENT}</Arguments>\n"
        f"      <WorkingDirectory>{working_dir}</WorkingDirectory>\n"
        "    </Exec>\n"
        "  </Actions>\n"
        "</Task>\n"
    )


def register_schedule_task(days: list[int], ranges: list[str]) -> dict:
    exe = executable_path()
    if exe is None:
        return {
            "ok": False,
            "code": "not_packaged",
            "error": "源码运行不注册任务计划；请使用打包后的 Harvest.exe。",
        }
    try:
        xml_text = build_task_xml(days, ranges, exe)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    task_file = Path(tempfile.gettempdir()) / "harvest-schedule.xml"
    try:
        task_file.write_text(xml_text, encoding="utf-16")
    except OSError as exc:
        return {"ok": False, "error": f"写入任务计划文件失败: {exc}"}
    code, output = _run(
        ["schtasks", "/Create", "/TN", TASK_NAME, "/XML", str(task_file), "/F"]
    )
    if code != 0:
        return {
            "ok": False,
            "error": f"注册任务计划失败（可能需要管理员权限）: {output or code}",
        }
    # 升级旧品牌时清理旧任务，避免旧 exe 与新任务同时触发。
    _run(["schtasks", "/Delete", "/TN", LEGACY_TASK_NAME, "/F"])
    return {
        "ok": True,
        "message": "任务计划已注册或更新。",
        "command": autostart_command(),
    }


def remove_schedule_task() -> dict:
    _run(["schtasks", "/Delete", "/TN", LEGACY_TASK_NAME, "/F"])
    code, output = _run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"])
    if code != 0:
        lowered = output.lower()
        if "cannot find" in lowered or "找不到" in output or "不存在" in output:
            return {"ok": True, "message": "任务计划不存在，无需移除。"}
        return {"ok": False, "error": f"移除任务计划失败: {output or code}"}
    return {"ok": True, "message": "任务计划已移除。"}


def schedule_task_exists() -> bool:
    code, _output = _run(["schtasks", "/Query", "/TN", TASK_NAME])
    return code == 0


def cleanup_legacy() -> None:
    """升级旧品牌时清理旧任务计划与旧开机自启项。"""
    _run(["schtasks", "/Delete", "/TN", LEGACY_TASK_NAME, "/F"])
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            try:
                winreg.DeleteValue(key, LEGACY_RUN_VALUE)
            except FileNotFoundError:
                pass
    except OSError:
        pass


def set_autostart(enabled: bool) -> dict:
    command = autostart_command()
    if enabled and command is None:
        return {
            "ok": False,
            "code": "not_packaged",
            "error": "源码运行不写入开机自启；请使用打包后的 Harvest.exe。",
        }
    try:
        import winreg
    except ImportError:
        return {"ok": False, "error": "当前系统不支持注册表自启。"}
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            if enabled:
                winreg.SetValueEx(
                    key, RUN_VALUE, 0, winreg.REG_SZ, command or ""
                )
            else:
                for name in (RUN_VALUE, LEGACY_RUN_VALUE):
                    try:
                        winreg.DeleteValue(key, name)
                    except FileNotFoundError:
                        pass
            # 清理旧品牌自启项，避免旧 exe 随系统启动。
            try:
                winreg.DeleteValue(key, LEGACY_RUN_VALUE)
            except FileNotFoundError:
                pass
    except OSError as exc:
        return {"ok": False, "error": f"写入开机自启失败: {exc}"}
    return {"ok": True, "message": "开机自启已更新。"}


def autostart_enabled() -> bool:
    try:
        import winreg
    except ImportError:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _kind = winreg.QueryValueEx(key, RUN_VALUE)
    except OSError:
        return False
    return bool(value)
