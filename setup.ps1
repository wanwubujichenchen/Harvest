param(
    [ValidateSet("tuna", "aliyun", "ustc", "official")]
    [string]$Mirror = "tuna"
)

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

$indexes = @{
    tuna     = "https://pypi.tuna.tsinghua.edu.cn/simple"
    aliyun   = "https://mirrors.aliyun.com/pypi/simple/"
    ustc     = "https://pypi.mirrors.ustc.edu.cn/simple/"
    official = "https://pypi.org/simple"
}
$indexUrl = $indexes[$Mirror]

Write-Host "== HongBao Hunter 环境安装 =="
Write-Host "镜像源: $Mirror ($indexUrl)"

$pyExe = $null
$pyArgs = @()
$version = $null

if (Get-Command py -ErrorAction SilentlyContinue) {
    $version = & py -3 -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
    if ($LASTEXITCODE -eq 0) {
        $pyExe = "py"
        $pyArgs = @("-3")
    }
}
if (-not $pyExe -and (Get-Command python -ErrorAction SilentlyContinue)) {
    $version = & python -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
    if ($LASTEXITCODE -eq 0) {
        $pyExe = "python"
    }
}

if (-not $pyExe) {
    Write-Host "未找到 Python。请先安装 Python 3.11 或更高版本：" -ForegroundColor Yellow
    Write-Host "https://www.python.org/downloads/windows/"
    exit 1
}

$parts = $version.Trim().Split(".")
$major = [int]$parts[0]
$minor = [int]$parts[1]
if ($major -lt 3 -or ($major -eq 3 -and $minor -lt 11)) {
    Write-Host "当前 Python 版本为 $version，需要 3.11 或更高版本。" -ForegroundColor Yellow
    exit 1
}
Write-Host "Python: $version ($pyExe)"

$venv = Join-Path $PSScriptRoot ".venv"
$venvPython = Join-Path $venv "Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "创建虚拟环境 .venv ..."
    & $pyExe @pyArgs -m venv $venv
    if ($LASTEXITCODE -ne 0) {
        Write-Host "创建虚拟环境失败。" -ForegroundColor Red
        exit 1
    }
}

Write-Host "安装依赖（首次可能较慢）..."
& $venvPython -m pip install --upgrade pip --index-url $indexUrl --disable-pip-version-check
& $venvPython -m pip install -e ".[webui]" --index-url $indexUrl --disable-pip-version-check
if ($LASTEXITCODE -ne 0) {
    Write-Host "依赖安装失败。可换镜像重试，例如：" -ForegroundColor Yellow
    Write-Host "powershell -ExecutionPolicy Bypass -File setup.ps1 -Mirror official"
    exit 1
}

& $venvPython -c "import uiautomation, webview, pystray, psutil, qqred; print('依赖校验通过，HongBao Hunter', qqred.__version__)"
if ($LASTEXITCODE -ne 0) {
    Write-Host "依赖校验失败。" -ForegroundColor Red
    exit 1
}

Write-Host ""
Write-Host "安装完成。双击 start.bat，或运行：" -ForegroundColor Green
Write-Host ".venv\Scripts\python.exe -m qqred.main --check"
