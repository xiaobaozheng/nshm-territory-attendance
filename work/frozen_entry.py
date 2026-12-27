"""PyInstaller 打包入口（windowed）。

- 崩溃时写 logs\\crash-*.log 并弹窗，而不是静默消失。
- 带 --self-test 参数时只做依赖自检（含一次真实 OCR），供打包后验证。
- 游戏以管理员运行，工具必须同级；启动时自己提权，不用 exe manifest，
  这样 --self-test 在普通权限下也能跑，打包验证不受 UAC 干扰。
"""
from __future__ import annotations

import ctypes
import subprocess
import sys
import traceback
from datetime import datetime
from pathlib import Path


def base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def _log_dir() -> Path:
    logs = base_dir() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    return logs


def write_log(name: str, text: str) -> Path:
    path = _log_dir() / name
    path.write_text(text, encoding="utf-8")
    return path


def _redirect_streams() -> None:
    """windowed 模式下 stdout/stderr 是 None，print 会直接崩，先接一个文件。"""
    if sys.stdout is None or sys.stderr is None:
        handle = open(_log_dir() / "app.log", "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = handle
        if sys.stderr is None:
            sys.stderr = handle


def _show_crash(text: str, path: Path) -> None:
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance() or QApplication(sys.argv)
        QMessageBox.critical(
            None,
            "程序出错",
            f"错误详情已保存到：\n{path}\n\n{text[-1200:]}",
        )
    except Exception:
        pass


def _is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _elevate() -> bool:
    """以管理员重新启动自己。返回 False 表示用户点了“否”或系统拒绝。"""
    params = subprocess.list2cmdline(sys.argv[1:])
    try:
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", sys.executable, params, str(base_dir()), 1
        )
    except Exception:
        return False
    return int(rc) > 32


def _warn_no_admin() -> None:
    text = (
        "本工具需要管理员权限才能操作游戏窗口。\n\n"
        "游戏《逆水寒手游桌面版》是管理员进程，普通权限的工具发送的鼠标事件\n"
        "会被 Windows 静默丢弃（表现为“滚动没反应”）。\n\n"
        "请重新打开，并在弹出的系统提示里选择“是”。"
    )
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance() or QApplication(sys.argv)
        QMessageBox.warning(None, "需要管理员权限", text)
    except Exception:
        print(text)


def self_test() -> int:
    lines: list[str] = []
    ok = True
    for module in (
        "PySide6.QtWidgets",
        "cv2",
        "numpy",
        "onnxruntime",
        "rapidocr",
        "openpyxl",
        "mss",
        "PIL",
    ):
        try:
            __import__(module)
            lines.append(f"OK   {module}")
        except Exception as exc:  # noqa: BLE001
            ok = False
            lines.append(f"FAIL {module}: {exc}")
    try:
        from nsh_tool import wizard

        lines.append(f"OK   nsh_tool.wizard  APP_DIR={wizard.APP_DIR}")
    except Exception as exc:  # noqa: BLE001
        ok = False
        lines.append(f"FAIL nsh_tool.wizard: {exc}")
    try:
        lines.append("OK   " + _ocr_smoke())
    except Exception as exc:  # noqa: BLE001
        ok = False
        lines.append(f"FAIL OCR 推理: {exc}")
    try:
        from nsh_tool import ocr_tables

        lines.append(f"INFO OCR 引擎 = {ocr_tables.LAST_ENGINE}")
        if ocr_tables.LAST_V6_ERROR:
            lines.append(f"WARN PP-OCRv6 未启用，回退旧模型：{ocr_tables.LAST_V6_ERROR}")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"WARN 引擎信息读取失败: {exc}")
    path = write_log("self-test.log", "\n".join(lines))
    print("\n".join(lines))
    print(path)
    return 0 if ok else 1


def _ocr_smoke() -> str:
    """真跑一次识别，验证模型文件和 onnxruntime 在打包后能正常加载。"""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont

    from nsh_tool.ocr_tables import run_ocr

    font = ImageFont.load_default(size=84)
    image = Image.new("RGB", (900, 220), "white")
    ImageDraw.Draw(image).text((40, 60), "1234 5678", fill="black", font=font)
    target = _log_dir() / "self-test-ocr.png"
    image.save(target)
    tokens = run_ocr(target)
    text = " ".join(token.text for token in tokens)
    array = np.array(image)
    if array.size == 0:
        raise RuntimeError("numpy 读图异常")
    return f"OCR 推理 ok，识别 {len(tokens)} 段：{text[:40]!r}"


def ocr_image(path: Path) -> int:
    """诊断入口：对一张真实截图跑 OCR，输出引擎、耗时和识别结果。"""
    import time

    from nsh_tool import ocr_tables

    started = time.perf_counter()
    tokens = ocr_tables.run_ocr(path)
    cost = time.perf_counter() - started
    lines = [
        f"图片: {path}",
        f"引擎: {ocr_tables.LAST_ENGINE}",
        f"耗时: {cost:.2f}s",
        f"段数: {len(tokens)}",
    ]
    if ocr_tables.LAST_V6_ERROR:
        lines.append(f"v6 失败原因: {ocr_tables.LAST_V6_ERROR}")
    for token in tokens[:40]:
        lines.append(f"{token.score:.3f}\t{token.text}")
    text = "\n".join(lines)
    target = write_log("ocr-image.log", text)
    print(text)
    print(target)
    return 0


def main() -> int:
    _redirect_streams()
    if "--self-test" in sys.argv:
        return self_test()
    if "--ocr-image" in sys.argv:
        index = sys.argv.index("--ocr-image")
        if index + 1 >= len(sys.argv):
            print("用法: --ocr-image <图片路径>")
            return 2
        return ocr_image(Path(sys.argv[index + 1]))
    if "--no-elevate" not in sys.argv and not _is_admin():
        if _elevate():
            return 0
        _warn_no_admin()
        return 2
    try:
        from nsh_tool.wizard import main as run

        run()
        return 0
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001
        text = traceback.format_exc()
        path = write_log(f"crash-{datetime.now():%Y%m%d_%H%M%S}.log", text)
        _show_crash(text, path)
        return 1


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    raise SystemExit(main())
