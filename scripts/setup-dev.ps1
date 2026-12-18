$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Venv = Join-Path $Root ".venv"
$Python = Join-Path $Venv "Scripts\python.exe"

if (-not (Test-Path -LiteralPath $Python)) {
    $Bootstrap = $env:CUBBY_BOOTSTRAP_PYTHON
    if (-not $Bootstrap) { $Bootstrap = "python" }
    Write-Host "创建虚拟环境：$Venv"
    & $Bootstrap -m venv $Venv
    if ($LASTEXITCODE -ne 0) {
        throw "创建 .venv 失败：请确认 Python >= 3.11 可用，或通过 CUBBY_BOOTSTRAP_PYTHON 指定解释器"
    }
}

Push-Location -LiteralPath $Root
try {
    & $Python -m pip install -e ".[dev]"
    if ($LASTEXITCODE -ne 0) {
        throw "安装开发依赖失败（退出码 $LASTEXITCODE）"
    }
} finally {
    Pop-Location
}

Write-Host "开发环境已就绪：.venv 已安装 cubby_library（editable）"
Write-Host "下一步：. .\scripts\dev-shell.ps1；然后执行 cubby home set <目录>"