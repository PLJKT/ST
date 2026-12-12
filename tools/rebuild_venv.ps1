# 用独立安装的 Python 重建 .venv，摆脱对豆包沙盒运行时（AppData\Local\Doubao\...）的依赖。
# 用法（仓库根目录，PowerShell）：  powershell -ExecutionPolicy Bypass -File tools\rebuild_venv.ps1
# 计划任务指向的是 .venv\Scripts\pythonw.exe，路径不变，所以不用改任务。
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

$cfg = Get-Content .venv\pyvenv.cfg -ErrorAction SilentlyContinue | Out-String
if ($cfg -and $cfg -notmatch "Doubao") {
    Write-Host "当前 .venv 已不依赖豆包运行时：" -ForegroundColor Green
    Write-Host $cfg
    $ans = Read-Host "仍要重建吗？(y/N)"
    if ($ans -ne "y") { exit 0 }
}

# 1) 找 uv；没有就装（官方安装脚本，装到用户目录，不需要管理员）
$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) {
    Write-Host "未找到 uv，正在安装（https://astral.sh/uv）…"
    powershell -ExecutionPolicy Bypass -c "irm https://astral.sh/uv/install.ps1 | iex"
    $uv = Join-Path $env:USERPROFILE ".local\bin\uv.exe"
    if (-not (Test-Path $uv)) { throw "uv 安装失败，请手动安装后重跑" }
}
Write-Host "uv: $uv"

# 2) 装一份独立 Python 3.13（放在 uv 自己的目录，不随任何应用升级而变）
& $uv python install 3.13

# 3) 旧 venv 改名保留，出问题可以改回来
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
if (Test-Path .venv) { Rename-Item .venv ".venv.old-$stamp" }
& $uv venv .venv --python 3.13 --seed
& .venv\Scripts\python.exe -m pip install -r requirements.txt

# 4) 自检
& .venv\Scripts\python.exe -X utf8 -c "import fastapi, uvicorn, yfinance; print('依赖 OK')"
Get-Content .venv\pyvenv.cfg
& .venv\Scripts\python.exe -X utf8 tools\daily_sync.py --dry-run
Write-Host "`n完成。确认无误后可删除 .venv.old-$stamp（约 150 MB）。" -ForegroundColor Green
