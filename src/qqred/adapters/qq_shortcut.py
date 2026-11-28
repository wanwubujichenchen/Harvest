"""QQ 专用启动快捷方式：快捷方式带辅助功能参数，双击即可让 QQ 可被 UI Automation 读取。"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

SHORTCUT_NAME = "QQ（收成者）.lnk"
ACCESSIBILITY_FLAG = "--force-renderer-accessibility"

_cached_qq_path: str | None = None


def _quote(value: str) -> str:
    """PowerShell 单引号字符串转义。"""
    return "'" + value.replace("'", "''") + "'"


def _shortcut_dirs() -> str:
    """PowerShell 里列举桌面、开始菜单与任务栏固定的快捷方式目录。"""
    return (
        "$dirs = @("
        "[Environment]::GetFolderPath('Desktop'),"
        "[Environment]::GetFolderPath('CommonDesktopDirectory'),"
        "(Join-Path ([Environment]::GetFolderPath('StartMenu')) 'Programs'),"
        "(Join-Path ([Environment]::GetFolderPath('CommonStartMenu')) 'Programs'),"
        "(Join-Path $env:APPDATA 'Microsoft\\Internet Explorer\\Quick Launch\\User Pinned\\TaskBar')"
        ")"
    )


def _run_powershell(script: str, timeout: int = 20) -> subprocess.CompletedProcess | None:
    script_path = Path(tempfile.gettempdir()) / "hb-qq-shortcut.ps1"
    script_path.write_text(script, encoding="utf-8-sig")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        return subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
            timeout=timeout,
        )
    except Exception:  # pragma: no cover - 依赖 PowerShell 环境
        return None


def find_qq_target_from_shortcuts() -> str | None:
    """从桌面/开始菜单/任务栏快捷方式里读取 QQ.exe 路径（只读，带缓存）。"""
    global _cached_qq_path
    if _cached_qq_path:
        return _cached_qq_path
    script = "\n".join(
        [
            "$ErrorActionPreference = 'SilentlyContinue'",
            _shortcut_dirs(),
            "$shell = New-Object -ComObject WScript.Shell",
            "foreach ($dir in $dirs) {",
            "  if (-not $dir -or -not (Test-Path $dir)) { continue }",
            "  Get-ChildItem -Path $dir -Filter *.lnk -Recurse -ErrorAction SilentlyContinue | ForEach-Object {",
            "    $target = $shell.CreateShortcut($_.FullName).TargetPath",
            "    if ($target -and $target -like '*QQ.exe') { Write-Output $target; exit }",
            "  }",
            "}",
        ]
    )
    completed = _run_powershell(script)
    if completed is None:
        return None
    for line in (completed.stdout or "").splitlines():
        candidate = line.strip()
        if candidate and Path(candidate).is_file():
            _cached_qq_path = candidate
            return candidate
    return None



def _build_script(qq_path: str, enabled: bool) -> str:
    link_name = _quote(SHORTCUT_NAME)
    target = _quote(qq_path)
    workdir = _quote(str(Path(qq_path).parent)) if qq_path else "''"
    icon = _quote(f"{qq_path},0") if qq_path else "''"
    parts = [
        "$ErrorActionPreference = 'Stop'",
        "$desktop = [Environment]::GetFolderPath('Desktop')",
        f"$link = Join-Path $desktop {link_name}",
        "try {",
    ]
    if enabled:
        parts += [
            "  $shell = New-Object -ComObject WScript.Shell",
            "  $sc = $shell.CreateShortcut($link)",
            f"  $sc.TargetPath = {target}",
            f"  $sc.Arguments = {_quote(ACCESSIBILITY_FLAG)}",
            f"  $sc.WorkingDirectory = {workdir}",
            f"  $sc.IconLocation = {icon}",
            "  $sc.Description = 'QQ（收成者）：带辅助功能参数启动，供 Harvest 识别红包'",
            "  $sc.Save()",
        ]
    else:
        parts += [
            "  if (Test-Path -LiteralPath $link) { Remove-Item -LiteralPath $link -Force }",
        ]
    parts += [
        "  Write-Output ('OK|' + $link)",
        "} catch {",
        "  Write-Output ('ERR|' + $_.Exception.Message)",
        "}",
    ]
    return "\n".join(parts)


def update_launch_shortcut(qq_path: str, enabled: bool) -> dict:
    """创建或删除桌面上的 QQ（收成者）快捷方式。"""
    completed = _run_powershell(_build_script(qq_path, enabled))
    if completed is None:
        return {"ok": False, "error": "快捷方式操作失败：无法调用 PowerShell"}

    lines = [line.strip() for line in (completed.stdout or "").splitlines() if line.strip()]
    result = lines[-1] if lines else ""
    if result.startswith("OK|"):
        return {"ok": True, "enabled": enabled, "path": result[3:]}
    message = result[4:] if result.startswith("ERR|") else "未能创建快捷方式"
    return {"ok": False, "error": message}
