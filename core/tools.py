"""外部工具定位：ffmpeg / ffprobe。

查找顺序（三级回退，兼顾开发态、绿色版、onefile 打包）：
1. 环境变量 ONVIF_FFMPEG_DIR 指定的目录
2. 可执行文件同级的 bin/（绿色版：把 ffmpeg.exe 放到 exe 旁边即可免解包）
3. PyInstaller 的 sys._MEIPASS/bin（--add-binary 打进来的）
4. 项目根目录 bin/（开发态自备）
5. 系统 PATH
6. 本机已知安装位置（开发机兜底，仅开发态生效）
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

FFMPEG = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
FFPROBE = "ffprobe.exe" if os.name == "nt" else "ffprobe"

_DEV_FALLBACK_DIRS = (
    r"D:/pyc/ffmpeg-8.1.2-essentials_build/bin",
    r"C:/ffmpeg/bin",
)

_creation_flags = 0
if os.name == "nt":
    _creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _candidates(name: str) -> list[Path]:
    paths: list[Path] = []

    env = os.environ.get("ONVIF_FFMPEG_DIR")
    if env:
        paths.append(Path(env) / name)

    if getattr(sys, "frozen", False):
        paths.append(Path(sys.executable).parent / "bin" / name)
        paths.append(Path(sys.executable).parent / name)

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        paths.append(Path(meipass) / "bin" / name)
        paths.append(Path(meipass) / name)

    paths.append(project_root() / "bin" / name)

    which = shutil.which(name)
    if which:
        paths.append(Path(which))

    for directory in _DEV_FALLBACK_DIRS:
        paths.append(Path(directory) / name)

    return paths


def tool_path(name: str) -> str:
    """返回可用的工具路径；找不到时返回裸名字（交给 PATH 兜底，让报错更直观）。"""
    for path in _candidates(name):
        try:
            if path.is_file():
                return str(path)
        except OSError:
            continue
    return name


def ffmpeg_path() -> str:
    return tool_path(FFMPEG)


def ffprobe_path() -> str:
    return tool_path(FFPROBE)


def creationflags() -> int:
    """隐藏子进程控制台窗口（--windowed 打包后同样需要）。"""
    return _creation_flags


def version(binary: str) -> str:
    """取版本首行，用于日志与界面自检。"""
    try:
        proc = subprocess.run(
            [binary, "-version"],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=_creation_flags,
        )
        line = (proc.stdout or proc.stderr or "").splitlines()
        return line[0].strip() if line else ""
    except (OSError, subprocess.SubprocessError) as exc:
        return f"不可用：{exc}"


def self_check() -> dict:
    ff = ffmpeg_path()
    fp = ffprobe_path()
    return {
        "ffmpeg": ff,
        "ffmpeg_version": version(ff),
        "ffmpeg_ok": Path(ff).is_file() if ff != FFMPEG else bool(shutil.which(FFMPEG)),
        "ffprobe": fp,
        "ffprobe_version": version(fp),
        "ffprobe_ok": Path(fp).is_file() if fp != FFPROBE else bool(shutil.which(FFPROBE)),
    }
