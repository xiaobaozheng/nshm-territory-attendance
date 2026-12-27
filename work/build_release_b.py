"""一键打 B 版（PyInstaller onedir + Inno Setup 安装器）。

用法： python work\\build_release_b.py [--skip-installer]
产物：
  release\\_build\\dist_b\\领地战考勤\\    PyInstaller 目录（绿色版，可直接跑）
  release\\领地战考勤_v1.0_便携版.zip      绿色版压缩包 + SHA256
  release\\领地战考勤_v1.0_安装包.exe      Inno Setup 安装器 + SHA256

设计要点：
- 复用 D 版已经装好依赖的 venv（release\\_build\\venv），只额外装 PyInstaller。
- 只打包 PP-OCRv6 small 三个模型（31MB），rapidocr 自带的 server 模型几百 MB 别带。
- 不写 requireAdministrator manifest，改由 frozen_entry 启动时自己提权：
  --self-test 才能在普通权限下验证，用户双击时也只弹一次 UAC。
- 只清理构建目录，绝不碰用户的 outputs / logs。
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "release"
BUILD = RELEASE / "_build"
VENV = BUILD / "venv"
VPY = VENV / "Scripts" / "python.exe"
DIST = BUILD / "dist_b"
WORKDIR = BUILD / "pyi_b"
APP_NAME = "领地战考勤"
PKG_NAME = "领地战考勤_v1.0"
ICON = ROOT / "work" / "app.ico"
ENTRY = ROOT / "work" / "frozen_entry.py"
VERSION_FILE = ROOT / "work" / "version_info.txt"
ISCC_CANDIDATES = [
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
    Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
    Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
]
OCR_MODELS = (
    "PP-OCRv6_det_small.onnx",
    "PP-OCRv6_rec_small.onnx",
    "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
)
TRIM_GLOBS = (
    "cv2/opencv_videoio_ffmpeg*.dll",
    "PySide6/Qt6Quick*.dll",
    "PySide6/Qt6Qml*.dll",
    "PySide6/Qt6Pdf*.dll",
    "PySide6/Qt6Designer*.dll",
    "PySide6/Qt6UiTools*.dll",
    "PySide6/Qt6Help*.dll",
    "PySide6/Qt6Charts*.dll",
    "PySide6/Qt6Network*.dll",
    "PySide6/assistant.exe",
    "PySide6/designer.exe",
    "PySide6/linguist.exe",
    "PySide6/lupdate.exe",
    "PySide6/lrelease.exe",
    "PySide6/qmlls.exe",
)
TRIM_DIRS = (
    "PySide6/qml",
    "PySide6/translations",
    "PySide6/include",
    "PySide6/doc",
    "PySide6/scripts",
    "PySide6/typesystems",
    "PySide6/plugins/sqldrivers",
    "PySide6/plugins/multimedia",
    "PySide6/plugins/generic",
    "PySide6/plugins/networkinformation",
    "PySide6/plugins/tls",
)


def run(cmd: list[str], cwd: Path | None = None) -> None:
    print(">", " ".join(str(part) for part in cmd), flush=True)
    subprocess.run([str(part) for part in cmd], cwd=cwd, check=True)


def site_packages() -> Path:
    out = subprocess.run(
        [str(VPY), "-c", "import sysconfig;print(sysconfig.get_paths()['purelib'])"],
        capture_output=True,
        text=True,
        check=True,
    )
    return Path(out.stdout.strip())


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def dir_size(path: Path) -> int:
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def ensure_venv() -> None:
    if not VPY.exists():
        print("没找到 D 版 venv，先跑 python work\\build_release.py 做好依赖环境", flush=True)
        raise SystemExit(2)
    probe = subprocess.run(
        [str(VPY), "-m", "PyInstaller", "--version"], capture_output=True, text=True
    )
    if probe.returncode != 0:
        run([
            VPY, "-m", "pip", "install", "--quiet", "--progress-bar", "off",
            "-i", "https://pypi.tuna.tsinghua.edu.cn/simple", "pyinstaller==6.22.3",
        ])
    else:
        print("PyInstaller", probe.stdout.strip())


def write_version_file() -> None:
    VERSION_FILE.write_text(
        """VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=(1, 0, 0, 0),
    prodvers=(1, 0, 0, 0),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '080404B0',
        [StringStruct('CompanyName', '俱乐部自用工具'),
         StringStruct('FileDescription', '逆水寒 领地战考勤助手'),
         StringStruct('FileVersion', '1.0.0.0'),
         StringStruct('InternalName', 'nshm-territory-attendance'),
         StringStruct('OriginalFilename', '领地战考勤.exe'),
         StringStruct('ProductName', '逆水寒 领地战考勤助手'),
         StringStruct('ProductVersion', '1.0.0.0'),
         StringStruct('LegalCopyright', '仅供俱乐部内部使用')])
    ]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
""",
        encoding="utf-8",
    )


def pyinstaller() -> Path:
    sp = site_packages()
    missing = [name for name in OCR_MODELS if not (sp / "rapidocr" / "models" / name).is_file()]
    if missing:
        raise SystemExit(f"rapidocr 模型缺失：{missing}（先在 venv 里跑一次 OCR 让模型下载好）")
    shutil.rmtree(DIST / APP_NAME, ignore_errors=True)
    shutil.rmtree(WORKDIR, ignore_errors=True)
    args: list[str] = [
        VPY, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--windowed", "--onedir",
        "--name", APP_NAME,
        "--icon", ICON,
        "--version-file", VERSION_FILE,
        "--distpath", DIST,
        "--workpath", WORKDIR,
        "--specpath", WORKDIR,
        "--add-data", f"{ROOT / 'data'};data",
        "--add-data", f"{sp / 'rapidocr' / 'config.yaml'};rapidocr",
        "--add-data", f"{sp / 'rapidocr' / 'default_models.yaml'};rapidocr",
        "--collect-submodules", "rapidocr",
        "--collect-all", "rapidocr_onnxruntime",
        "--hidden-import", "onnxruntime.capi._pybind_state",
        "--hidden-import", "rapidocr.utils.vis_res",
        "--exclude-module", "tkinter",
        "--exclude-module", "matplotlib",
        "--exclude-module", "pandas",
        "--exclude-module", "scipy",
        "--exclude-module", "pytest",
        "--exclude-module", "PySide6.QtQml",
        "--exclude-module", "PySide6.QtQuick",
        "--exclude-module", "PySide6.QtNetwork",
        "--exclude-module", "PySide6.QtWebEngineCore",
        "--exclude-module", "PySide6.QtWebEngineWidgets",
        "--exclude-module", "PySide6.QtMultimedia",
        "--exclude-module", "PySide6.QtSql",
        "--exclude-module", "PySide6.QtTest",
        "--exclude-module", "PySide6.QtDBus",
    ]
    for name in OCR_MODELS:
        args += ["--add-data", f"{sp / 'rapidocr' / 'models' / name};rapidocr/models"]
    args.append(ENTRY)
    run(args, cwd=ROOT)
    app_dir = DIST / APP_NAME
    if not (app_dir / f"{APP_NAME}.exe").is_file():
        raise SystemExit("PyInstaller 没产出 exe")
    return app_dir


def prune(app_dir: Path) -> None:
    contents = app_dir / "_internal"
    for pattern in TRIM_GLOBS:
        for path in contents.glob(pattern):
            if path.is_file():
                path.unlink()
    for name in TRIM_DIRS:
        shutil.rmtree(contents / name, ignore_errors=True)


def add_assets(app_dir: Path) -> None:
    assets = ROOT / "work" / "release_assets"
    shutil.copy2(assets / "使用说明.html", app_dir / "使用说明.html")
    shutil.copy2(ICON, app_dir / "app.ico")
    (app_dir / "版本.txt").write_text(
        "逆水寒 · 领地战考勤助手\n"
        "版本: v1.0\n"
        "构建日期: 2026-12-27\n"
        "运行环境: Windows 10 / 11 64 位（需要管理员权限，游戏同样以管理员运行）\n"
        "打包方式: PyInstaller onedir 单文件程序目录（内置 Python 与依赖，无需安装 Python）\n"
        "包含: nsh_tool 抓取/识别/报表代码、data 校正模板、示例报表.xlsx\n"
        "说明: 本工具不联网上传任何数据，截图与报表都留在本机。\n",
        encoding="utf-8",
    )
    (app_dir / "诊断.bat").write_text(
        "@echo off\r\n"
        "chcp 936 >nul\r\n"
        "cd /d \"%~dp0\"\r\n"
        "set REPORT=%~dp0诊断报告.txt\r\n"
        "echo 领地战考勤 · 诊断报告 > \"%REPORT%\"\r\n"
        "echo 生成时间: %date% %time% >> \"%REPORT%\"\r\n"
        "echo. >> \"%REPORT%\"\r\n"
        "echo [系统] >> \"%REPORT%\"\r\n"
        "ver >> \"%REPORT%\"\r\n"
        "echo. >> \"%REPORT%\"\r\n"
        "echo [权限] >> \"%REPORT%\"\r\n"
        "whoami /groups | find \"S-1-16-12288\" >nul && echo 管理员=True >> \"%REPORT%\" || echo 管理员=False >> \"%REPORT%\"\r\n"
        "echo. >> \"%REPORT%\"\r\n"
        "echo [屏幕] >> \"%REPORT%\"\r\n"
        "powershell -NoProfile -Command \"Add-Type -AssemblyName System.Windows.Forms;"
        "$s=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds;"
        "Write-Output ('分辨率: ' + $s.Width + 'x' + $s.Height)\" >> \"%REPORT%\" 2>&1\r\n"
        "echo. >> \"%REPORT%\"\r\n"
        "echo [游戏进程] >> \"%REPORT%\"\r\n"
        "tasklist /fi \"imagename eq nshm.exe\" >> \"%REPORT%\" 2>&1\r\n"
        "echo. >> \"%REPORT%\" \r\n"
        "echo [自检] >> \"%REPORT%\"\r\n"
        "\"%~dp0领地战考勤.exe\" --self-test >> \"%REPORT%\" 2>&1\r\n"
        "echo. >> \"%REPORT%\"\r\n"
        "echo [日志] >> \"%REPORT%\"\r\n"
        "if exist \"%~dp0logs\" dir /b \"%~dp0logs\" >> \"%REPORT%\" 2>&1\r\n"
        "echo 诊断报告已生成: %REPORT%\r\n"
        "notepad \"%REPORT%\"\r\n",
        encoding="gbk",
    )
    for name in ("outputs", "logs"):
        (app_dir / name).mkdir(exist_ok=True)
    reports = sorted(
        (ROOT / "outputs").glob("领地战成员对比_*.xlsx"), key=lambda p: p.stat().st_mtime
    )
    if reports:
        shutil.copy2(reports[-1], app_dir / "示例报表.xlsx")


def self_test(app_dir: Path) -> None:
    exe = app_dir / f"{APP_NAME}.exe"
    probe = subprocess.run([str(exe), "--self-test"], capture_output=True, text=True, timeout=300)
    log = app_dir / "logs" / "self-test.log"
    text = log.read_text(encoding="utf-8") if log.exists() else "(无日志)"
    print(text, flush=True)
    if probe.returncode != 0 or "FAIL" in text:
        raise SystemExit(f"自检失败，返回码 {probe.returncode}")


def clean_logs(app_dir: Path) -> None:
    """构建期的自检日志不能跟着发行包走，否则用户看到的是打包机器的路径。"""
    for path in (app_dir / "logs").glob("*"):
        if path.is_file():
            path.unlink()
    shutil.rmtree(app_dir / "work", ignore_errors=True)


def zip_portable(app_dir: Path) -> Path:
    zip_path = RELEASE / f"{PKG_NAME}_便携版.zip"
    if zip_path.exists():
        zip_path.unlink()
    files = sorted(p for p in app_dir.rglob("*") if p.is_file())
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as zf:
        for path in files:
            zf.write(path, Path(APP_NAME) / path.relative_to(app_dir))
        for name in ("outputs", "logs"):
            zf.writestr(f"{APP_NAME}/{name}/", "")
    print(f"便携版 {zip_path.stat().st_size / 1024 / 1024:.0f} MB", flush=True)
    return zip_path


def find_iscc() -> Path | None:
    for path in ISCC_CANDIDATES:
        if path.is_file():
            return path
    found = shutil.which("ISCC")
    return Path(found) if found else None


def build_installer() -> Path | None:
    iscc = find_iscc()
    if iscc is None:
        print("!! 没找到 ISCC.exe，跳过安装器（winget install JRSoftware.InnoSetup）", flush=True)
        return None
    run([iscc, "/Qp", ROOT / "work" / "installer.iss"], cwd=ROOT)
    target = RELEASE / f"{PKG_NAME}_安装包.exe"
    if not target.is_file():
        raise SystemExit("安装器没产出")
    print(f"安装包 {target.stat().st_size / 1024 / 1024:.0f} MB", flush=True)
    return target


def main() -> int:
    if sum(1 for p in (ICON, ENTRY) if p.is_file()) != 2:
        raise SystemExit("缺少 work\\app.ico 或 work\\frozen_entry.py")
    ensure_venv()
    write_version_file()
    app_dir = pyinstaller()
    prune(app_dir)
    add_assets(app_dir)
    self_test(app_dir)
    clean_logs(app_dir)
    portable = zip_portable(app_dir)
    installer = None if "--skip-installer" in sys.argv else build_installer()

    lines = [f"{sha256(portable)}  {portable.name}"]
    if installer is not None:
        lines.append(f"{sha256(installer)}  {installer.name}")
    (RELEASE / "SHA256-B.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"目录 {dir_size(app_dir) / 1024 / 1024:.0f} MB / {sum(1 for _ in app_dir.rglob('*') if _.is_file())} 个文件")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
