@echo off
chcp 936 >nul
cd /d "%~dp0"
rem 游戏以管理员权限运行，工具也必须提权，否则模拟点击/拖动会被 Windows 直接丢弃。
rem 如果当前已经是管理员（例如 Codex 以管理员启动），这里会直接往下走，不再弹 UAC。
whoami /groups | find "S-1-16-12288" >nul 2>&1
if errorlevel 1 (
  echo 正在申请管理员权限...
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
echo 请先在游戏里打开“成员管理 -> 成员信息”，再回到本窗口。
python -m nsh_tool.wizard
if errorlevel 1 pause
