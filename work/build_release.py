"""一键打 D 版（便携 Python）发行包。

用法： python work\build_release.py
产物： release\领地战考勤_v1.0\ + release\领地战考勤_v1.0.zip + release\SHA256.txt
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "release"
NAME = "领地战考勤_v1.0"
PY_VERSION = "3.13.17"
MIRROR = "https://pypi.tuna.tsinghua.edu.cn/simple"
PINS = [
    "openpyxl==3.1.5",
    "rapidocr==3.10.1",
    "rapidocr_onnxruntime==1.2.3",
    "numpy==2.5.5",
    "onnxruntime==1.32.0",
    "opencv-python==5.1.0.95",
    "pillow==13.0.0",
    "mss==10.2.0",
    "PySide6-Essentials==6.9.1",
]
# 裁剪：视频解码用不到，Qt 的 QML/翻译/示例也不进包。
TRIM_FILES = ("cv2/opencv_videoio_ffmpeg*.dll",)
TRIM_PYSIDE_DIRS = ("qml", "translations", "include", "doc", "scripts", "typesystems")
TRIM_PYSIDE_FILES = (
    "Qt6Quick*.dll", "Qt6Qml*.dll", "Qt6Designer*.dll", "Qt6UiTools*.dll",
    "Qt6Help*.dll", "Qt6Charts*.dll", "qmlls.exe", "designer.exe",
    "lupdate.exe", "lrelease.exe", "linguist.exe", "assistant.exe",
    "Qt6Quick*.pyd", "Qt6Qml*.pyd",
)
# 只在打包机上用得到，装进共享 venv 后别带进 D 版发行包（PyInstaller 一套约 30MB）。
SKIP_SITE_PACKAGES = {
    "__pycache__", "pip",
    "PyInstaller", "pyinstaller", "altgraph", "pefile", "pywin32_ctypes",
    "pyinstaller_hooks_contrib",
}
SKIP_SITE_PREFIXES = (
    "pip-", "PyInstaller-", "pyinstaller-", "altgraph-", "pefile-",
    "pywin32_ctypes-", "pyinstaller_hooks_contrib-",
)


def run(cmd: list[str], cwd: Path | None = None) -> None:
    print(">", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=cwd, check=True)


def copytree(src: Path, dst: Path, skip_names: set[str]) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        if item.name in skip_names:
            continue
        target = dst / item.name
        if item.is_dir():
            copytree(item, target, skip_names)
        elif item.suffix != ".pyc":
            shutil.copy2(item, target)


def main() -> int:
    build = RELEASE / "_build"
    build.mkdir(parents=True, exist_ok=True)
    pkg = RELEASE / NAME
    # 只重建程序部分，保留用户已有的 outputs / logs（重打包不该弄丢上一次的报表）。
    for name in ("python", "nsh_tool", "data"):
        shutil.rmtree(pkg / name, ignore_errors=True)
    py_dir = pkg / "python"

    embed = build / "python-embed.zip"
    if not embed.exists():
        url = f"https://www.python.org/ftp/python/{PY_VERSION}/python-{PY_VERSION}-embed-amd64.zip"
        print("downloading", url)
        urllib.request.urlretrieve(url, embed)
    with zipfile.ZipFile(embed) as zf:
        zf.extractall(py_dir)
    (py_dir / "python313._pth").write_text(
        "python313.zip\r\n.\r\nLib\\site-packages\r\n..\r\nimport site\r\n",
        encoding="ascii",
    )

    venv = build / "venv"
    if not venv.exists():
        run([sys.executable, "-m", "venv", str(venv)])
    vpy = venv / "Scripts" / "python.exe"
    run([str(vpy), "-m", "pip", "install", "--quiet", "--upgrade", "pip"])
    run([
        str(vpy), "-m", "pip", "install", "--ignore-requires-python",
        "--progress-bar", "off", "-i", MIRROR, *PINS,
    ])
    site = venv / "Lib" / "site-packages"
    skip = set(SKIP_SITE_PACKAGES)
    for item in site.iterdir():
        if item.name.startswith(SKIP_SITE_PREFIXES):
            skip.add(item.name)
    copytree(site, py_dir / "Lib" / "site-packages", skip)

    for pattern in TRIM_FILES:
        for f in (py_dir / "Lib" / "site-packages").glob(pattern):
            f.unlink()
    pyside = py_dir / "Lib" / "site-packages" / "PySide6"
    for name in TRIM_PYSIDE_DIRS:
        shutil.rmtree(pyside / name, ignore_errors=True)
    for pattern in TRIM_PYSIDE_FILES:
        for f in pyside.glob(pattern):
            f.unlink()

    copytree(ROOT / "nsh_tool", pkg / "nsh_tool", {"__pycache__"})
    copytree(ROOT / "data", pkg / "data", set())
    assets = ROOT / "work" / "release_assets"
    for name in ("启动工具.bat", "诊断.bat", "使用说明.html", "版本.txt"):
        shutil.copy2(assets / name, pkg / name)
    shutil.copy2(ROOT / "work" / "app.ico", pkg / "app.ico")
    for name in ("outputs", "logs"):
        (pkg / name).mkdir(exist_ok=True)
    reports = sorted((ROOT / "outputs").glob("领地战成员对比_*.xlsx"), key=lambda p: p.stat().st_mtime)
    if reports:
        shutil.copy2(reports[-1], pkg / "示例报表.xlsx")

    zip_path = RELEASE / f"{NAME}.zip"
    if zip_path.exists():
        zip_path.unlink()
    # 抓取帧是临时文件，别打进发行包（一次实测就几十 MB）。
    shutil.rmtree(pkg / "work", ignore_errors=True)
    # outputs / logs 里的东西是用户自己的数据，只在 zip 里留空目录。
    skip_dirs = {pkg / "outputs", pkg / "logs"}
    files = sorted(
        p
        for p in pkg.rglob("*")
        if p.is_file() and not any(parent in skip_dirs for parent in p.parents)
    )
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as zf:
        for path in files:
            zf.write(path, Path(NAME) / path.relative_to(pkg))
        for name in ("outputs", "logs"):
            zf.writestr(f"{NAME}/{name}/", "")

    digest = hashlib.sha256()
    with zip_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    (RELEASE / "SHA256.txt").write_text(
        f"{digest.hexdigest()}  {NAME}.zip\n", encoding="utf-8"
    )
    size = sum(p.stat().st_size for p in pkg.rglob("*") if p.is_file())
    print(f"OK {len(files)} files, 解压 {size/1024/1024:.0f} MB, 压缩包 {zip_path.stat().st_size/1024/1024:.0f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
