"""ONVIF 拉流模拟器 — 程序入口。

用法：
    python app.py                      # 正常启动
    python app.py --selftest           # 无窗口自检（打包后用于验证 _MEIPASS 里的 ffmpeg）
    python app.py --host 1.2.3.4 --user admin --pass admin --frames 30
"""

from __future__ import annotations

import argparse
import faulthandler
import logging
import os
import sys
import tempfile
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

APP_NAME = "ONVIF拉流模拟器"
VERSION = "1.0.0"


# ---------------------------------------------------------------- 日志
def log_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    path = Path(base) / "ONVIFMonitor" / "logs"
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        path = Path(tempfile.gettempdir())
    return path


def setup_logging(verbose: bool = False) -> Path:
    logfile = log_dir() / "app.log"
    handler = RotatingFileHandler(logfile, maxBytes=2 * 1024 * 1024, backupCount=2, encoding="utf-8")
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")
    )
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    root.addHandler(handler)
    if sys.stderr is not None:
        stream = logging.StreamHandler()
        stream.setFormatter(logging.Formatter("%(levelname)-7s %(name)s: %(message)s"))
        root.addHandler(stream)

    crash = log_dir() / "crash.log"
    try:
        faulthandler.enable(open(crash, "a", encoding="utf-8"))  # noqa: SIM115
    except OSError:
        pass
    return logfile


# ---------------------------------------------------------------- 打包残留
def cleanup_stale_meipass(max_age_hours: float = 24.0) -> None:
    """onefile 每次启动会解包到 %TEMP%\\_MEIxxxx；异常退出会留下几百 MB 残留。"""
    if not getattr(sys, "frozen", False):
        return
    temp = Path(tempfile.gettempdir())
    cutoff = time.time() - max_age_hours * 3600
    for item in temp.glob("_MEI*"):
        try:
            if item.is_dir() and item.stat().st_mtime < cutoff:
                import shutil

                shutil.rmtree(item, ignore_errors=True)
        except OSError:
            continue


def close_splash() -> None:
    """仅在使用 --splash 打包时存在；没有该环境变量就什么都不做。"""
    if "_PYI_SPLASH_IPC" not in os.environ:
        return
    try:
        import pyi_splash  # type: ignore[import-not-found]

        pyi_splash.close()
    except Exception:  # noqa: BLE001 - 非打包环境没有这个模块
        pass


# ---------------------------------------------------------------- 入口
def main() -> int:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} {VERSION}")
    parser.add_argument("--selftest", action="store_true", help="无窗口自检")
    parser.add_argument("--host", default="", help="自检：直接连这台相机")
    parser.add_argument("--user", default="admin")
    parser.add_argument("--password", dest="password", default="admin")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--frames", type=int, default=20, help="自检：拉多少帧")
    parser.add_argument("--report", default="", help="自检报告 JSON 路径")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--screenshot", default="", help="启动后截图保存到该路径并退出")
    parser.add_argument("--shot-delay", type=float, default=10.0, help="截图前等待秒数")
    parser.add_argument("--auto", default="", help="启动后自动连接该 IP")
    parser.add_argument("--auto-user", default="admin")
    parser.add_argument("--auto-pass", default="admin")
    args = parser.parse_args()

    logfile = setup_logging(args.verbose)
    logging.getLogger("app").info("%s %s 启动，日志：%s", APP_NAME, VERSION, logfile)
    cleanup_stale_meipass()

    if args.selftest or args.host:
        import selftest

        argv: list[str] = []
        if args.host:
            argv += ["--host", args.host, "--user", args.user, "--password", args.password]
            if args.port:
                argv += ["--port", str(args.port)]
            if args.frames:
                argv += ["--frames", str(args.frames)]
        if args.report:
            argv += ["--report", args.report]
        return selftest.main(argv)

    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from ui import theme
    from ui.main_window import MainWindow
    from ui.widgets import make_logo

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName("ONVIFMonitor")
    app.setWindowIcon(QIcon(make_logo(64)))
    theme.apply(app)

    window = MainWindow()
    window.show()
    close_splash()

    if args.auto:
        from core.models import DeviceInfo
        from PySide6.QtCore import QTimer

        window.manual_user.setText(args.auto_user)
        window.manual_pass.setText(args.auto_pass)
        device = DeviceInfo(ip=args.auto, name=args.auto, origin="manual")
        window.devices[device.key()] = device
        window._rebuild_device_list()
        window._probe_device(device)
        QTimer.singleShot(6000, window.toggle_connect)

    if args.screenshot:
        from PySide6.QtCore import QTimer

        def shot() -> None:
            path = Path(args.screenshot)
            path.parent.mkdir(parents=True, exist_ok=True)
            window.grab().save(str(path))
            logging.getLogger("app").info("截图已保存：%s", path)
            app.quit()

        QTimer.singleShot(int(args.shot_delay * 1000), shot)

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
