@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo 首次运行，正在安装环境...
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
  if errorlevel 1 (
    echo 环境安装失败。
    pause
    exit /b 1
  )
)

if not "%~1"=="" (
  ".venv\Scripts\python.exe" -m qqred.main %*
  exit /b %errorlevel%
)

:menu
cls
echo ==============================
echo   HongBao Hunter 红包猎手
echo ==============================
echo   1. 图形界面（推荐）
echo   2. 健康检查（不产生输入）
echo   3. 观察模式
echo   4. 自动模式
echo   0. 退出
echo.
set /p choice=请选择 [0-4]:
if "%choice%"=="1" (
  ".venv\Scripts\python.exe" -m qqred.webui.app
  goto menu
)
if "%choice%"=="2" (
  ".venv\Scripts\python.exe" -m qqred.main --check
  pause
  goto menu
)
if "%choice%"=="3" (
  ".venv\Scripts\python.exe" -m qqred.main --mode observe
  goto menu
)
if "%choice%"=="4" (
  ".venv\Scripts\python.exe" -m qqred.main --mode automatic
  goto menu
)
if "%choice%"=="0" exit /b 0
goto menu
