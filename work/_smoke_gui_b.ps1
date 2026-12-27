$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$exe = Join-Path $root "release\_build\dist_b\领地战考勤\领地战考勤.exe"
$logDir = Join-Path $root "release\_build\dist_b\领地战考勤\logs"
$env:QT_QPA_PLATFORM = "offscreen"
$p = Start-Process -FilePath $exe -ArgumentList "--no-elevate" -PassThru
Start-Sleep -Seconds 12
$alive = -not $p.HasExited
Write-Host "12 秒后仍在运行: $alive"
if (-not $alive) { Write-Host "退出码: $($p.ExitCode)" }
Get-Process -Id $p.Id -ErrorAction SilentlyContinue | ForEach-Object {
    Write-Host ("工作集 {0:N0} MB, 线程 {1}" -f ($_.WorkingSet64/1MB), $_.Threads.Count)
    Stop-Process -Id $_.Id -Force
}
$crashes = @(Get-ChildItem -LiteralPath $logDir -Filter "crash-*.log" -ErrorAction SilentlyContinue)
Write-Host "crash 日志数: $($crashes.Count)"
$crashes | ForEach-Object { Get-Content -LiteralPath $_.FullName -Tail 20 }
$app = Join-Path $logDir "app.log"
if (Test-Path -LiteralPath $app) { Write-Host "app.log 尾部:"; Get-Content -LiteralPath $app -Tail 20 }
