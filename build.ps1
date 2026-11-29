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

$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "未找到 .venv，请先运行 setup.ps1。" -ForegroundColor Yellow
    exit 1
}

Write-Host "== 构建 Harvest 便携 exe =="
Write-Host "镜像源: $Mirror"

$pyprojectVersion = (Select-String -Path (Join-Path $PSScriptRoot "pyproject.toml") -Pattern '^version\s*=\s*"([^"]+)"').Matches.Groups[1].Value
$initVersion = (Select-String -Path (Join-Path $PSScriptRoot "src\qqred\__init__.py") -Pattern '__version__\s*=\s*"([^"]+)"').Matches.Groups[1].Value
if (-not $pyprojectVersion -or $pyprojectVersion -ne $initVersion) {
    Write-Host "版本号不一致：pyproject=$pyprojectVersion，__init__=$initVersion。请先对齐再构建。" -ForegroundColor Red
    exit 1
}
Write-Host "版本: $pyprojectVersion"

& $venvPython -m pip install -e ".[webui,build]" --index-url $indexUrl --disable-pip-version-check

Write-Host "运行 PyInstaller..."
& $venvPython -m PyInstaller --noconfirm --clean (Join-Path $PSScriptRoot "packaging\money_cliker.spec")
if ($LASTEXITCODE -ne 0) {
    Write-Host "构建失败。" -ForegroundColor Red
    exit 1
}

$exe = Join-Path $PSScriptRoot "dist\Harvest.exe"
if (-not (Test-Path $exe)) {
    Write-Host "未生成 dist\Harvest.exe。" -ForegroundColor Red
    exit 1
}

$defaultConfig = Join-Path $PSScriptRoot "packaging\config.yaml"
$distConfig = Join-Path $PSScriptRoot "dist\config.yaml"
if (-not (Test-Path $defaultConfig)) {
    Write-Host "缺少 packaging\config.yaml（随包默认配置）。" -ForegroundColor Red
    exit 1
}
if (-not (Test-Path $distConfig)) {
    Copy-Item $defaultConfig $distConfig
}

Write-Host ""
Write-Host "构建完成：$exe" -ForegroundColor Green
Write-Host "随包默认配置：packaging\config.yaml（中性值，已内置到 exe）。"
Write-Host "dist\config.yaml 是运行时产物，可能含本机路径与昵称；分发时只上传 exe，不要整体打包 dist 目录。" -ForegroundColor Yellow
