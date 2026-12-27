$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$setup = Join-Path $root "release\领地战考勤_v1.0_安装包.exe"
$dst = Join-Path $env:TEMP "nshm_install_test"
if (Test-Path -LiteralPath $dst) { Remove-Item -LiteralPath $dst -Recurse -Force }

Write-Host "== 静默安装到 $dst"
$args = @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOICONS", "/DIR=$dst")
$p = Start-Process -FilePath $setup -ArgumentList $args -Wait -PassThru
Write-Host "setup exit=$($p.ExitCode)"

$exe = Join-Path $dst "领地战考勤.exe"
Write-Host "exe exists: $(Test-Path -LiteralPath $exe)"
Get-ChildItem -LiteralPath $dst | Select-Object Name | Format-Table -AutoSize
foreach ($name in @("使用说明.html", "示例报表.xlsx", "版本.txt", "诊断.bat")) {
    Write-Host ("{0}: {1}" -f $name, (Test-Path -LiteralPath (Join-Path $dst $name)))
}
Write-Host "outputs: $(Test-Path -LiteralPath (Join-Path $dst 'outputs'))  logs: $(Test-Path -LiteralPath (Join-Path $dst 'logs'))"
$leaked = @(Get-ChildItem -LiteralPath (Join-Path $dst "logs") -ErrorAction SilentlyContinue)
Write-Host "安装后 logs 里应没有文件，实际: $($leaked.Count)"

Write-Host "== 安装目录自检（windowed exe 无 stdout，看日志）"
$sp = Start-Process -FilePath $exe -ArgumentList "--self-test" -Wait -PassThru
Write-Host "self-test exit=$($sp.ExitCode)"
$log = Join-Path $dst "logs\self-test.log"
if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log | ForEach-Object { Write-Host "  $_" } }

Write-Host "== 造一份用户报表，验证卸载不会删"
$report = Join-Path $dst "outputs\测试报表.xlsx"
"dummy" | Set-Content -LiteralPath $report -Encoding utf8

Write-Host "== 卸载"
$uninst = Join-Path $dst "unins000.exe"
Start-Process -FilePath $uninst -ArgumentList @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART") | Out-Null
$deadline = (Get-Date).AddSeconds(120)
while ((Get-Date) -lt $deadline -and (Test-Path -LiteralPath $exe)) { Start-Sleep -Milliseconds 500 }
Start-Sleep -Seconds 2
Write-Host "exe 已删除吗: $(-not (Test-Path -LiteralPath $exe))"
Write-Host "报表还在吗: $(Test-Path -LiteralPath $report)"
