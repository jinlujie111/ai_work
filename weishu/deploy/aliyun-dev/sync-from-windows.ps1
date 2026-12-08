# 把本机微述同步到阿里云（需已配置可登录的 ssh Host）
# 用法：
#   .\deploy\aliyun-dev\sync-from-windows.ps1 -SshHost zly-dev
# 同步后会重启 weishu-api，并对已有作品执行「补压旁白」。

param(
  [Parameter(Mandatory = $true)]
  [string]$SshHost,
  [string]$RemoteRoot = "/opt/ai_work/weishu"
)

$ErrorActionPreference = "Stop"
$local = Resolve-Path (Join-Path $PSScriptRoot "..\..")

Write-Host "==> sync $local -> ${SshHost}:$RemoteRoot"
ssh $SshHost "mkdir -p $RemoteRoot"
# 排除大缓存与本地 venv
$excludes = @(
  "--exclude", ".venv",
  "--exclude", "server/.venv",
  "--exclude", "data/works",
  "--exclude", "__pycache__",
  "--exclude", "*.pyc",
  "--exclude", ".git"
)

# Windows 若无 rsync，退回 scp 关键目录
$hasRsync = Get-Command rsync -ErrorAction SilentlyContinue
if ($hasRsync) {
  & rsync -avz @excludes `
    "$($local)\server" "$($local)\web" "$($local)\deploy" "$($local)\README.md" `
    "${SshHost}:$RemoteRoot/"
} else {
  Write-Host "rsync 不可用，使用 scp 传 server/web/deploy/scripts/README（尽量对齐 rsync 范围）"
  ssh $SshHost "mkdir -p $RemoteRoot/server $RemoteRoot/web $RemoteRoot/deploy $RemoteRoot/scripts"
  scp -r "$($local)\server\app" "${SshHost}:$RemoteRoot/server/"
  if (Test-Path "$($local)\server\requirements.txt") {
    scp "$($local)\server\requirements.txt" "${SshHost}:$RemoteRoot/server/"
  }
  scp -r "$($local)\web\*" "${SshHost}:$RemoteRoot/web/"
  scp -r "$($local)\deploy\*" "${SshHost}:$RemoteRoot/deploy/"
  if (Test-Path "$($local)\scripts") {
    scp -r "$($local)\scripts\*" "${SshHost}:$RemoteRoot/scripts/"
  }
  if (Test-Path "$($local)\README.md") {
    scp "$($local)\README.md" "${SshHost}:$RemoteRoot/"
  }
}

Write-Host "==> restart service"
ssh $SshHost @"
set -e
cd $RemoteRoot
if [ -f server/.venv/bin/pip ]; then
  server/.venv/bin/pip install -q -r server/requirements.txt || true
fi
sudo systemctl restart weishu-api
sleep 2
curl -s http://127.0.0.1:7104/health
test -f $RemoteRoot/server/app/fonts/simhei.ttf && echo FONT_OK || echo FONT_MISSING
"@

Write-Host @"

同步完成。请在手机打开微述后：
1. 强制刷新（或清缓存）
2. 打开该作品，点「补压旁白」
发布包里的图片会把旁白压在上方。
"@
