@echo off
chcp 936 >nul
cd /d "%~dp0"
set REPORT=%~dp0诊断报告.txt
echo 领地战考勤工具 诊断报告 > "%REPORT%"
echo 生成时间: %date% %time% >> "%REPORT%"
echo. >> "%REPORT%"
echo [系统] >> "%REPORT%"
ver >> "%REPORT%"
wmic os get Caption,Version /value 2>nul | find "=" >> "%REPORT%"
echo. >> "%REPORT%"
echo [屏幕] >> "%REPORT%"
powershell -NoProfile -Command "Add-Type -AssemblyName System.Windows.Forms; $s=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds; Write-Output ('分辨率: ' + $s.Width + 'x' + $s.Height)" >> "%REPORT%" 2>&1
powershell -NoProfile -Command "Get-ItemProperty 'HKCU:\Control Panel\Desktop' -Name LogPixels -ErrorAction SilentlyContinue | ForEach-Object { 'DPI(LogPixels): ' + $_.LogPixels }" >> "%REPORT%" 2>&1
echo. >> "%REPORT%"
echo [游戏进程] >> "%REPORT%"
tasklist /fi "imagename eq nshm.exe" >> "%REPORT%" 2>&1
echo. >> "%REPORT%"
echo [运行环境] >> "%REPORT%"
"%~dp0python\python.exe" -c "import sys; print('python', sys.version)" >> "%REPORT%" 2>&1
"%~dp0python\python.exe" -c "import PySide6, onnxruntime, cv2, rapidocr; print('依赖 OK')" >> "%REPORT%" 2>&1
echo. >> "%REPORT%"
echo [拍照目录] >> "%REPORT%"
if exist "%~dp0logs" dir /b "%~dp0logs" >> "%REPORT%" 2>&1
echo. >> "%REPORT%"
echo 诊断报告已生成：%REPORT%
notepad "%REPORT%"
