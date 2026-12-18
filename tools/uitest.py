"""界面自动化冒烟：连真机 → 截图 → 切码流 → 截图 → 掐断 ffmpeg → 验证重连。

这是开发期工具，不参与打包。用法：
    python tools/uitest.py 192.168.1.92 admin admin
产物：tools/out/ui_main.png / ui_sub.png / ui_reconnect.png、tools/out/uitest.json
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from core.models import DeviceInfo  # noqa: E402
from ui import theme  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402

OUT = ROOT / "tools" / "out"
OUT.mkdir(parents=True, exist_ok=True)


def main() -> int:
    host = sys.argv[1] if len(sys.argv) > 1 else "192.168.1.92"
    user = sys.argv[2] if len(sys.argv) > 2 else "admin"
    password = sys.argv[3] if len(sys.argv) > 3 else "admin"

    app = QApplication(sys.argv)
    theme.apply(app)
    window = MainWindow()
    window.resize(1440, 900)
    window.show()
    window.manual_user.setText(user)
    window.manual_pass.setText(password)

    report: dict = {"host": host, "steps": []}
    timeline = time.perf_counter()

    def mark(name: str, extra: dict | None = None) -> None:
        entry = {"step": name, "t_ms": round((time.perf_counter() - timeline) * 1000)}
        if extra:
            entry.update(extra)
        report["steps"].append(entry)
        print(f"[{entry['t_ms']:>6} ms] {name} {extra or ''}", flush=True)

    def shot(name: str) -> None:
        path = OUT / f"{name}.png"
        window.grab().save(str(path))
        mark("screenshot", {"file": str(path)})

    device = DeviceInfo(ip=host, name=host, origin="manual")
    window.devices[device.key()] = device
    window._rebuild_device_list()

    QTimer.singleShot(300, lambda: (mark("probe"), window._probe_device(device)))
    QTimer.singleShot(4000, lambda: (mark("connect", {"uris": len(window.stream_uris)}), window.toggle_connect()))
    QTimer.singleShot(13000, lambda: (
        mark("first_shot", {"state": window.state.value, "first_ms": window.stats.first_frame_ms,
                            "fps": round(window.worker.measured_fps(), 1) if window.worker else 0}),
        shot("ui_main"),
    ))

    def switch_profile() -> None:
        if window.profile_combo.count() < 2:
            mark("switch_skip", {"count": window.profile_combo.count()})
            return
        window.profile_combo.setCurrentIndex(1)
        mark("switch_profile", {"index": 1, "label": window.profile_combo.currentText()})

    QTimer.singleShot(14000, switch_profile)
    QTimer.singleShot(22000, lambda: (
        mark("sub_shot", {"state": window.state.value, "resolution": window.active_profile.resolution,
                          "frames": window.stats.frames, "reconnects": window.stats.reconnects}),
        shot("ui_sub"),
    ))

    def kill_ffmpeg() -> None:
        worker = window.worker
        proc = getattr(worker, "_proc", None) if worker else None
        if proc is not None:
            proc.kill()
            mark("kill_ffmpeg", {"pid": proc.pid})
        else:
            mark("kill_skip")

    QTimer.singleShot(23000, kill_ffmpeg)
    QTimer.singleShot(34000, lambda: (
        mark("reconnect_shot", {"state": window.state.value, "reconnects": window.stats.reconnects,
                                 "outage": round(window.stats.outage_total, 2),
                                 "frames": window.stats.frames}),
        shot("ui_reconnect"),
    ))

    def finish() -> None:
        report["final"] = {
            "state": window.state.value,
            "first_frame_ms": window.stats.first_frame_ms,
            "frames": window.stats.frames,
            "reconnects": window.stats.reconnects,
            "outage_total": round(window.stats.outage_total, 2),
            "profile": window.active_profile.resolution if window.active_profile else "",
        }
        (OUT / "uitest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        mark("finish", report["final"])
        window.close()
        app.quit()

    QTimer.singleShot(35000, finish)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
