# Cubby Windows 桌面启动器：检查 Python 后以无控制台方式启动 `cubby desktop`。
$ErrorActionPreference = 'Stop'

function Show-CubbyError([string]$Message) {
    Add-Type -AssemblyName System.Windows.Forms
    [void][System.Windows.Forms.MessageBox]::Show(
        $Message,
        'Cubby',
        [System.Windows.Forms.MessageBoxButtons]::OK,
        [System.Windows.Forms.MessageBoxIcon]::Error
    )
}

$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

$python = Get-Command python.exe -ErrorAction SilentlyContinue
if (-not $python) {
    Show-CubbyError '未找到 Python 3.11 或更高版本。请先安装 Python（安装时勾选 Add python.exe to PATH），再重新双击 Cubby。'
    exit 1
}
& $python.Source -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" 2>$null
if ($LASTEXITCODE -ne 0) {
    Show-CubbyError 'Python 版本过低，需要 Python 3.11 或更高版本。请升级 Python 后重试。'
    exit 1
}

$pythonw = Get-Command pythonw.exe -ErrorAction SilentlyContinue
if (-not $pythonw) {
    Show-CubbyError '未找到 pythonw.exe，请确认 Python 安装完整并在 PATH 中。'
    exit 1
}
try {
    Start-Process -FilePath $pythonw.Source -ArgumentList @('-m', 'cubby_library', 'desktop') -WorkingDirectory $root
} catch {
    Show-CubbyError ("启动 Cubby 失败：" + $_.Exception.Message)
    exit 1
}
exit 0