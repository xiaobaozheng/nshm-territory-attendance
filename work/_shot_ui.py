"""生成 README 用的界面截图（offscreen 渲染，不需要游戏）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from nsh_tool.wizard import Wizard  # noqa: E402


def main() -> int:
    app = QApplication.instance() or QApplication([])
    app.setFont(QFont("Microsoft YaHei UI", 10))
    window = Wizard()
    # 用真实平台渲染但不真正显示窗口：offscreen 插件拿不到中文字形。
    window.setAttribute(Qt.WA_DontShowOnScreen, True)
    window.resize(1180, 840)
    window.show()
    for _ in range(10):
        app.processEvents()
    # 截图里不要出现本机用户名路径和真实俱乐部名
    window.output_edit.setText(r"D:\俱乐部考勤\outputs")
    window.club_edit.setText("示例俱乐部")
    for _ in range(4):
        app.processEvents()
    out = ROOT / "docs"
    out.mkdir(exist_ok=True)
    path = out / "ui-step1.png"
    window.grab().save(str(path))
    print(path, path.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
