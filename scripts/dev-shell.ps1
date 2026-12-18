$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Activate = Join-Path $Root ".venv\Scripts\Activate.ps1"

if (-not (Test-Path -LiteralPath $Activate)) {
    throw "未找到 .venv，请先执行：.\scripts\setup-dev.ps1"
}

Set-Location -LiteralPath $Root
. $Activate
$env:CUBBY_ENV = "dev"
Write-Host "已激活 Cubby 开发环境（CUBBY_ENV=dev）：$Root"
Write-Host "首次使用请执行：cubby home set <目录>"