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
echo   Money_cliker 红包助手
echo ==============================
echo   1. 健康检查（不产生输入）
echo   2. 观察模式
echo   3. 自动模式
echo   0. 退出
echo.
set /p choice=请选择 [0-3]:
if "%choice%"=="1" (
  ".venv\Scripts\python.exe" -m qqred.main --check
  pause
  goto menu
)
if "%choice%"=="2" (
  ".venv\Scripts\python.exe" -m qqred.main --mode observe
  goto menu
)
if "%choice%"=="3" (
  ".venv\Scripts\python.exe" -m qqred.main --mode automatic
  goto menu
)
if "%choice%"=="0" exit /b 0
goto menu
