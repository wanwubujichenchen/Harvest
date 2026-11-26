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

Write-Host "== 构建 HongBao Hunter 便携 exe =="
Write-Host "镜像源: $Mirror"
& $venvPython -m pip install -e ".[webui,build]" --index-url $indexUrl --disable-pip-version-check

Write-Host "运行 PyInstaller..."
& $venvPython -m PyInstaller --noconfirm --clean (Join-Path $PSScriptRoot "packaging\money_cliker.spec")
if ($LASTEXITCODE -ne 0) {
    Write-Host "构建失败。" -ForegroundColor Red
    exit 1
}

$exe = Join-Path $PSScriptRoot "dist\HongBaoHunter.exe"
if (-not (Test-Path $exe)) {
    Write-Host "未生成 dist\HongBaoHunter.exe。" -ForegroundColor Red
    exit 1
}

$distConfig = Join-Path $PSScriptRoot "dist\config.yaml"
if (-not (Test-Path $distConfig)) {
    Copy-Item (Join-Path $PSScriptRoot "config.yaml") $distConfig
}

Write-Host ""
Write-Host "构建完成：$exe" -ForegroundColor Green
Write-Host "将 dist\HongBaoHunter.exe 与 dist\config.yaml 放在同一目录即可便携运行。"
