"""PyInstaller 单文件构建脚本。

要点：
- ffmpeg.exe / ffprobe.exe 用 --add-binary 打进 `bin/`，运行时由 core.tools.tool_path()
  按「环境变量 → exe 同级 bin → _MEIPASS/bin」三级定位；绿色部署时把 ffmpeg 放到 exe
  旁边的 bin/ 即可免解包。
- PySide6 装了完整 Addons（600MB+），必须 --exclude-module 掉用不到的大件，
  否则产物会超过 300MB。

用法：
    python tools/build_exe.py                # 完整构建
    python tools/build_exe.py --selftest     # 构建后跑 exe 自检
    python tools/build_exe.py --ffmpeg-dir D:/pyc/ffmpeg-8.1.2-essentials_build/bin
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
BUILD = ROOT / "build"
EXE_NAME = "ONVIFMonitor"
FINAL_NAME = "ONVIF拉流模拟器.exe"

DEFAULT_FFMPEG_DIRS = (
    os.environ.get("ONVIF_FFMPEG_DIR", ""),
    r"D:/pyc/ffmpeg-8.1.2-essentials_build/bin",
    r"C:/ffmpeg/bin",
)

EXCLUDES = [
    "tkinter",
    "unittest",
    "pydoc",
    "lib2to3",
    "test",
    "setuptools",
    "pip",
    "numpy",
    "zeroconf",
    "pydoc_data",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuick3D",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DExtras",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtNetworkAuth",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtPositioning",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtSpatialAudio",
    "PySide6.QtWebSockets",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtStateMachine",
    "PySide6.QtHttpServer",
    "PySide6.QtGraphs",
    "PySide6.QtGraphsWidgets",
]

VERSION_TEMPLATE = """VSVersionInfo(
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
      StringTable('080404b0', [
        StringStruct('CompanyName', 'ONVIF Monitor'),
        StringStruct('FileDescription', 'ONVIF 拉流模拟器'),
        StringStruct('FileVersion', '1.0.0.0'),
        StringStruct('InternalName', 'ONVIFMonitor'),
        StringStruct('OriginalFilename', 'ONVIF拉流模拟器.exe'),
        StringStruct('ProductName', 'ONVIF 拉流模拟器'),
        StringStruct('ProductVersion', '1.0.0.0')
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"""


def find_ffmpeg_dir(explicit: str = "") -> Path:
    candidates = [Path(explicit)] if explicit else []
    candidates += [Path(p) for p in DEFAULT_FFMPEG_DIRS if p]
    which = shutil.which("ffmpeg")
    if which:
        candidates.append(Path(which).parent)
    for path in candidates:
        if (path / "ffmpeg.exe").is_file():
            return path
    raise SystemExit(
        "[ERROR] 找不到 ffmpeg.exe。用 --ffmpeg-dir 指定目录，或设置环境变量 ONVIF_FFMPEG_DIR"
    )


def ensure_icon() -> Path:
    icon = ROOT / "assets" / "app.ico"
    if not icon.exists():
        subprocess.run([sys.executable, str(ROOT / "tools" / "make_icon.py")], check=True)
    return icon


def build(ffmpeg_dir: Path, extra_args: list[str]) -> int:
    icon = ensure_icon()
    splash = ROOT / "assets" / "splash.png"
    BUILD.mkdir(parents=True, exist_ok=True)
    version_file = BUILD / "version.txt"
    version_file.write_text(VERSION_TEMPLATE, encoding="utf-8")

    ffmpeg = ffmpeg_dir / "ffmpeg.exe"
    ffprobe = ffmpeg_dir / "ffprobe.exe"
    if not ffprobe.is_file():
        print(f"[WARN] 未找到 {ffprobe}，将不打包 ffprobe（实测校验功能降级）")

    args = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--onefile", "--windowed", "--noupx",
        "--name", EXE_NAME,
        "--icon", str(icon),
        "--version-file", str(version_file),
        "--add-binary", f"{ffmpeg}{os.pathsep}bin",
        "--distpath", str(DIST),
        "--workpath", str(BUILD / "work"),
        "--specpath", str(BUILD),
        "--log-level", "WARN",
        "--hidden-import", "selftest",
    ]
    if ffprobe.is_file():
        args += ["--add-binary", f"{ffprobe}{os.pathsep}bin"]
    # 注：PyInstaller 的 --splash 依赖 tkinter，本环境未装，因此不用 splash；
    # 首启解包期间 Windows 会显示光标加载状态，exe 体积与启动时间已在 README 说明。
    for module in EXCLUDES:
        args += ["--exclude-module", module]
    args += extra_args
    args.append(str(ROOT / "app.py"))

    print(f"[build] ffmpeg: {ffmpeg}")
    print("[build] 开始构建（首次约 1-3 分钟）…")
    code = subprocess.run(args, cwd=str(ROOT)).returncode
    if code != 0:
        print(f"[ERROR] PyInstaller 退出码 {code}")
        return code

    src = DIST / f"{EXE_NAME}.exe"
    dst = DIST / FINAL_NAME
    if src.exists():
        shutil.copy2(src, dst)
        size = dst.stat().st_size / 1048576
        print(f"[OK] {dst}  ({size:.1f} MB)")
    return 0


def main() -> int:
    argv = sys.argv[1:]
    ffmpeg_dir = ""
    if "--ffmpeg-dir" in argv:
        index = argv.index("--ffmpeg-dir")
        ffmpeg_dir = argv[index + 1]
        del argv[index : index + 2]
    run_selftest = "--selftest" in argv

    code = build(find_ffmpeg_dir(ffmpeg_dir), [])
    if code != 0 or not run_selftest:
        return code

    exe = DIST / FINAL_NAME
    report = DIST / "selftest_report.json"
    print("[selftest] 运行打包后的自检…")
    result = subprocess.run([str(exe), "--selftest", "--report", str(report)], cwd=str(DIST))
    print(f"[selftest] 退出码 {result.returncode}，报告：{report}")
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
