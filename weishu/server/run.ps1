# 启动微述 API + H5（默认 http://127.0.0.1:7104）
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Server = $PSScriptRoot
Set-Location $Server

if (-not (Test-Path "$Root\.env")) {
  Copy-Item "$Root\.env.example" "$Root\.env"
  Write-Host "已复制 .env.example → .env，请填入 WEISHU_TOKEN 与 LLM Key" -ForegroundColor Yellow
}

$venv = Join-Path $Server ".venv"
if (-not (Test-Path "$venv\Scripts\python.exe")) {
  Write-Host "创建 venv…" -ForegroundColor Cyan
  $py = $null
  foreach ($c in @(
    "C:\Users\lujie.jin\AppData\Local\Programs\Python\Python312\python.exe",
    "C:\Users\lujie.jin\AppData\Local\Programs\Python\Python310\python.exe"
  )) {
    if (Test-Path $c) { $py = $c; break }
  }
  if (-not $py) { $py = (Get-Command py -ErrorAction SilentlyContinue).Source }
  if (-not $py) { throw "未找到 Python，请先安装 Python 3.12" }
  & $py -m venv $venv
  & "$venv\Scripts\pip.exe" install -r (Join-Path $Server "requirements.txt") -i https://pypi.tuna.tsinghua.edu.cn/simple
}

$port = 7104
if (Test-Path "$Root\.env") {
  $m = Select-String -Path "$Root\.env" -Pattern '^\s*APP_PORT\s*=\s*(\d+)' | Select-Object -First 1
  if ($m) { $port = [int]$m.Matches.Groups[1].Value }
}

Write-Host "微述 → http://127.0.0.1:$port" -ForegroundColor Green
& "$venv\Scripts\uvicorn.exe" app.main:app --host 0.0.0.0 --port $port --reload
