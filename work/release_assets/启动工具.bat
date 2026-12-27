@echo off
chcp 936 >nul
cd /d "%~dp0"
title 逆水寒 · 领地战考勤助手
rem 游戏以管理员权限运行；本工具不提权的话，Windows 会静默丢弃所有模拟点击/拖动。
whoami /groups | find "S-1-16-12288" >nul 2>&1
if errorlevel 1 (
  echo 正在申请管理员权限，请在弹窗中点“是”...
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
if not exist "%~dp0python\python.exe" (
  echo 没有找到 python 目录，压缩包可能没解压完整。
  echo 请重新解压整个文件夹后再运行。
  pause
  exit /b 1
)
"%~dp0python\python.exe" -m nsh_tool.wizard
if errorlevel 1 (
  echo.
  echo 程序异常退出，上面的信息可以截图发回。
  echo 也可以运行“诊断.bat”生成诊断报告。
  pause
)
