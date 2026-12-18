"""主窗口：设备列表 + ONVIF 参数侧栏 + 视频画面 + 重连状态机。

线程模型：
- 扫描 / ONVIF 参数读取 / 起流都放 QThread（Job 或 StreamWorker），UI 线程只做绘制。
- 帧不走信号载荷：StreamWorker 写自己的 FrameRing，这里只在「有新帧」信号里取最新一帧。
- 所有异步回调都带代次号（gen），切换设备/码流/停止时代次 +1，旧回调直接丢弃。
"""

from __future__ import annotations

import logging
import time
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from core import tools
from core.discovery import discover
from core.metrics import format_count, format_duration
from core.models import DeviceDetail, DeviceInfo, SessionStats, StreamProfile
from core.onvif import OnvifClient, OnvifError, mask_url, ping_rtt
from core.pipeline import StreamWorker
from core.probe import probe_stream
from core.state import STATE_PILL, STATE_TEXT, SessionState, backoff_delay, watchdog_timeout

from . import theme
from .widgets import (
    DeviceCard,
    KeyRow,
    MetricCard,
    Pill,
    Section,
    Sparkline,
    VideoView,
    make_logo,
)

log = logging.getLogger("onvif.ui")

PROBE_TIMEOUT_MS = 15000
START_TIMEOUT_MS = 20000


class Job(QThread):
    """把一段阻塞函数丢到线程里跑，结果通过信号回 UI。"""

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, parent=None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:  # noqa: N802
        try:
            self.done.emit(self._fn())
        except Exception as exc:  # noqa: BLE001 - 统一回传给 UI 显示
            log.exception("后台任务失败")
            self.failed.emit(str(exc) or exc.__class__.__name__)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("ONVIF 拉流模拟器")
        self.setWindowIcon(QIcon(make_logo(64)))
        self.resize(1440, 900)
        self.setMinimumSize(1180, 740)

        # ---- 状态
        self.devices: Dict[str, DeviceInfo] = {}
        self.detail = DeviceDetail()
        self.profiles: List[StreamProfile] = []
        self.stream_uris: Dict[str, str] = {}
        self.active_device: Optional[DeviceInfo] = None
        self.active_profile: Optional[StreamProfile] = None
        self.probe_result = None
        self.stats = SessionStats()
        self.state = SessionState.IDLE

        self.worker: Optional[StreamWorker] = None
        self._held: Optional[Tuple[StreamWorker, int]] = None
        self._held_seq = -1
        self._gen = 0
        self._jobs: set = set()
        self._scan_cancel = False
        self._reconnect_enabled = True
        self._restarting = False
        self._editing = False

        self._probe_started = 0.0
        self._start_started = 0.0
        self._rtt = -1.0
        self._last_rtt_at = 0.0
        self._outage_started: Optional[float] = None
        self._disp_times: List[float] = []
        self._decoded_size: Optional[tuple] = None

        self._build_ui()
        self._set_state(SessionState.IDLE)
        self._add_log("就绪：先「扫描局域网」，或用「手动添加」填 IP / 账号密码")
        self._log_env()

        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

        self._spark_timer = QTimer(self)
        self._spark_timer.setInterval(1000)
        self._spark_timer.timeout.connect(self._spark_push)
        self._spark_timer.start()

    # ================================================================== 界面
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addWidget(self._build_header())

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self._build_sidebar())
        stage_wrap = QWidget()
        stage_layout = QVBoxLayout(stage_wrap)
        stage_layout.setContentsMargins(0, 10, 12, 10)
        self.view = VideoView()
        self.view.doubleClicked.connect(self._toggle_fullscreen)
        stage_layout.addWidget(self.view)
        self.splitter.addWidget(stage_wrap)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([380, 1060])
        outer.addWidget(self.splitter, 1)

        self._build_statusbar()

    def _build_header(self) -> QWidget:
        header = QFrame()
        header.setObjectName("Header")
        header.setFixedHeight(56)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(16, 8, 16, 8)
        layout.setSpacing(10)

        logo = QLabel()
        logo.setPixmap(make_logo(30))
        logo.setFixedSize(30, 30)

        title_box = QVBoxLayout()
        title_box.setContentsMargins(0, 0, 0, 0)
        title_box.setSpacing(0)
        title = QLabel("ONVIF 拉流模拟器")
        title.setObjectName("AppTitle")
        sub = QLabel("局域网设备发现 · 参数读取 · 实时拉流监测")
        sub.setObjectName("AppSub")
        title_box.addWidget(title)
        title_box.addWidget(sub)

        self.scan_btn = QPushButton("扫描局域网")
        self.scan_btn.setObjectName("Ghost")
        self.scan_btn.clicked.connect(self.start_scan)

        self.manual_btn = QPushButton("手动添加")
        self.manual_btn.setObjectName("Ghost")
        self.manual_btn.setCheckable(True)
        self.manual_btn.toggled.connect(self._toggle_manual)

        self.connect_btn = QPushButton("连接")
        self.connect_btn.setObjectName("Primary")
        self.connect_btn.setMinimumWidth(84)
        self.connect_btn.clicked.connect(self.toggle_connect)

        self.pill = Pill("未连接")

        layout.addWidget(logo)
        layout.addLayout(title_box)
        layout.addStretch(1)
        layout.addWidget(self.scan_btn)
        layout.addWidget(self.manual_btn)
        layout.addWidget(self.connect_btn)
        layout.addWidget(self.pill)
        return header

    def _build_sidebar(self) -> QWidget:
        area = QScrollArea()
        area.setObjectName("Sidebar")
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setMinimumWidth(340)
        area.setMaximumWidth(460)

        inner = QWidget()
        inner.setObjectName("SidebarInner")
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(12, 10, 8, 12)
        layout.setSpacing(14)

        layout.addWidget(self._build_device_section())
        layout.addWidget(self._build_param_section())
        layout.addWidget(self._build_stats_section())
        layout.addWidget(self._build_log_section())
        layout.addStretch(1)

        area.setWidget(inner)
        return area

    # ---------------------------------------------------------------- 设备
    def _build_device_section(self) -> Section:
        section = Section("设备")
        self.device_section = section

        row = QHBoxLayout()
        row.setSpacing(6)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("按名称 / IP 过滤…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._filter_devices)
        row.addWidget(self.search_edit, 1)
        section.add_layout(row)

        self.device_list = QListWidget()
        self.device_list.setFixedHeight(122)
        self.device_list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.device_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        section.add(self.device_list)

        self.manual_box = QFrame()
        self.manual_box.setObjectName("InfoBox")
        manual_layout = QGridLayout(self.manual_box)
        manual_layout.setContentsMargins(9, 8, 9, 9)
        manual_layout.setHorizontalSpacing(6)
        manual_layout.setVerticalSpacing(6)

        self.manual_ip = QLineEdit()
        self.manual_ip.setPlaceholderText("IP，如 192.168.1.92")
        self.manual_port = QLineEdit()
        self.manual_port.setPlaceholderText("端口(可空)")
        self.manual_port.setFixedWidth(82)
        self.manual_user = QLineEdit("admin")
        self.manual_user.setPlaceholderText("ONVIF 账号")
        self.manual_pass = QLineEdit("admin")
        self.manual_pass.setPlaceholderText("密码")
        self.manual_pass.setEchoMode(QLineEdit.EchoMode.Password)

        add_btn = QPushButton("添加并读取参数")
        add_btn.clicked.connect(self.add_manual_device)

        manual_layout.addWidget(QLabel("地址"), 0, 0)
        manual_layout.addWidget(self.manual_ip, 0, 1)
        manual_layout.addWidget(self.manual_port, 0, 2)
        manual_layout.addWidget(QLabel("账号"), 1, 0)
        manual_layout.addWidget(self.manual_user, 1, 1, 1, 2)
        manual_layout.addWidget(QLabel("密码"), 2, 0)
        manual_layout.addWidget(self.manual_pass, 2, 1, 1, 2)
        manual_layout.addWidget(add_btn, 3, 0, 1, 3)
        for label in manual_layout.findChildren(QLabel):
            label.setObjectName("FieldLabel")

        self.manual_box.setVisible(False)
        section.add(self.manual_box)
        return section

    # ---------------------------------------------------------------- 参数
    def _build_param_section(self) -> Section:
        section = Section("ONVIF 视频参数")
        self.param_section = section

        info = QFrame()
        info.setObjectName("InfoBox")
        info_layout = QVBoxLayout(info)
        info_layout.setContentsMargins(10, 7, 10, 7)
        info_layout.setSpacing(1)
        self.kv_device = {
            "vendor": KeyRow("厂商"),
            "model": KeyRow("型号"),
            "firmware": KeyRow("固件"),
            "serial": KeyRow("序列号"),
            "service": KeyRow("服务", "—", mono=True),
        }
        for row in self.kv_device.values():
            info_layout.addWidget(row)
        section.add(info)

        profile_row = QHBoxLayout()
        profile_row.setSpacing(6)
        self.profile_combo = QComboBox()
        self.profile_combo.setPlaceholderText("选择码流 Profile")
        self.profile_combo.currentIndexChanged.connect(self._on_profile_changed)
        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.setFixedWidth(52)
        self.refresh_btn.clicked.connect(lambda: self._probe_device(self.active_device))
        profile_row.addWidget(self.profile_combo, 1)
        profile_row.addWidget(self.refresh_btn)
        section.add_layout(profile_row)

        enc = QFrame()
        enc.setObjectName("InfoBox")
        enc_layout = QVBoxLayout(enc)
        enc_layout.setContentsMargins(10, 7, 10, 7)
        enc_layout.setSpacing(1)
        self.kv_enc = {
            "encoding": KeyRow("编码格式"),
            "resolution": KeyRow("分辨率", "—", mono=True),
            "fps": KeyRow("帧率", "—", mono=True),
            "gop": KeyRow("GOP", "—", mono=True),
            "bitrate": KeyRow("码率上限", "—", mono=True),
            "audio": KeyRow("音轨"),
        }
        for row in self.kv_enc.values():
            enc_layout.addWidget(row)
        section.add(enc)

        uri_row = QHBoxLayout()
        uri_row.setSpacing(6)
        self.uri_edit = QLineEdit()
        self.uri_edit.setObjectName("Mono")
        self.uri_edit.setReadOnly(True)
        self.uri_edit.setPlaceholderText("RTSP 取流地址")
        self.copy_btn = QPushButton("复制")
        self.copy_btn.setFixedWidth(52)
        self.copy_btn.clicked.connect(self._copy_uri)
        uri_row.addWidget(self.uri_edit, 1)
        uri_row.addWidget(self.copy_btn)
        section.add_layout(uri_row)

        self.verify_label = QLabel("实测校验：—")
        self.verify_label.setObjectName("Hint")
        self.verify_label.setWordWrap(True)
        section.add(self.verify_label)
        return section

    # ---------------------------------------------------------------- 统计
    def _build_stats_section(self) -> Section:
        section = Section("实时统计")
        self.stats_section = section

        grid = QGridLayout()
        grid.setHorizontalSpacing(7)
        grid.setVerticalSpacing(7)
        self.cards: Dict[str, MetricCard] = {
            "first": MetricCard("首帧耗时", "连接→首个 I 帧"),
            "fps": MetricCard("实测帧率", "1s 滑窗"),
            "disp": MetricCard("显示帧率", "上屏帧 / 秒"),
            "mbit": MetricCard("解码带宽", "解码后，非线上码率"),
            "frames": MetricCard("解码帧数", "累计"),
            "dropped": MetricCard("丢弃帧", "环形缓冲覆盖"),
            "uptime": MetricCard("运行时长", "本会话"),
            "reconnects": MetricCard("重连次数", "自动重连"),
            "outage": MetricCard("断流时长", "累计"),
            "rtt": MetricCard("TCP RTT", "到 ONVIF 端口"),
            "soap": MetricCard("SOAP 耗时", "最近 / 最大"),
            "jitter": MetricCard("帧间隔抖动", "标准差"),
        }
        order = [
            ("first", 0, 0), ("fps", 0, 1),
            ("disp", 1, 0), ("mbit", 1, 1),
            ("frames", 2, 0), ("dropped", 2, 1),
            ("uptime", 3, 0), ("reconnects", 3, 1),
            ("outage", 4, 0), ("rtt", 4, 1),
            ("soap", 5, 0), ("jitter", 5, 1),
        ]
        for key, row, col in order:
            grid.addWidget(self.cards[key], row, col)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        section.add_layout(grid)

        self.spark = Sparkline()
        section.add(self.spark)
        return section

    # ---------------------------------------------------------------- 日志
    def _build_log_section(self) -> Section:
        section = Section("运行日志")
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("LogView")
        self.log_view.setReadOnly(True)
        self.log_view.setFixedHeight(150)
        self.log_view.setMaximumBlockCount(500)
        section.add(self.log_view)
        section.body.setVisible(False)
        self.log_section = section
        return section

    def _build_statusbar(self) -> None:
        bar = self.statusBar()
        self.status_device = QLabel("设备 —")
        self.status_spec = QLabel("画面 —")
        self.status_reconnect = QLabel("重连 0")
        self.status_ffmpeg = QLabel("")
        bar.addWidget(self.status_device)
        bar.addPermanentWidget(self.status_spec)
        bar.addPermanentWidget(self.status_reconnect)
        bar.addPermanentWidget(self.status_ffmpeg)

    # ================================================================== 工具
    def _add_log(self, text: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log_view.appendPlainText(f"{stamp}  {text}")

    def _log_env(self) -> None:
        info = tools.self_check()
        ok = "✓" if info["ffmpeg_ok"] else "✗"
        self._add_log(f"ffmpeg {ok} {info['ffmpeg']}")
        if not info["ffmpeg_ok"]:
            self._add_log("警告：未找到 ffmpeg，将无法拉流。可设置环境变量 ONVIF_FFMPEG_DIR 指向 ffmpeg 目录")
        version = info["ffmpeg_version"]
        short = ""
        if "version" in version:
            token = version.split("version", 1)[1].strip().split(" ")[0]
            short = f"ffmpeg {token}"
        self.status_ffmpeg.setText(short if info["ffmpeg_ok"] else "ffmpeg 缺失")

    def _set_state(self, state: SessionState, message: str = "") -> None:
        self.state = state
        self.pill.set_state(STATE_PILL[state], STATE_TEXT[state])
        view_state = {
            SessionState.STALLED: "stalled",
            SessionState.LIVE: "live",
        }.get(state, "idle")
        self.view.set_state(view_state)
        if state in (SessionState.STARTING, SessionState.PROBING, SessionState.RECONNECT):
            self.connect_btn.setText("停止")
            self.connect_btn.setObjectName("Danger")
        elif state == SessionState.LIVE:
            self.connect_btn.setText("停止")
            self.connect_btn.setObjectName("Danger")
        else:
            self.connect_btn.setText("连接")
            self.connect_btn.setObjectName("Primary")
        self._repolish(self.connect_btn)
        if message:
            self._add_log(message)

    @staticmethod
    def _repolish(widget: QWidget) -> None:
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()

    def _spawn(self, fn) -> Job:
        job = Job(fn, self)
        self._jobs.add(job)
        job.finished.connect(lambda j=job: self._jobs.discard(j))
        job.start()
        return job

    # ================================================================== 扫描
    def start_scan(self) -> None:
        if self._scan_cancel:
            return
        self.scan_btn.setEnabled(False)
        self.scan_btn.setText("扫描中…")
        self._scan_cancel = False
        self.device_section.set_meta("扫描中…")
        self._add_log("开始 WS-Discovery 扫描（组播 239.255.255.250:3702）")

        def task():
            found = []
            def on_found(device: DeviceInfo) -> None:
                found.append(device)
            return discover(timeout=4.0, rounds=3, on_found=on_found, cancel=lambda: self._scan_cancel)

        job = self._spawn(task)
        job.done.connect(self._on_scan_done)
        job.failed.connect(self._on_scan_failed)

    def _on_scan_done(self, devices: List[DeviceInfo]) -> None:
        self.scan_btn.setEnabled(True)
        self.scan_btn.setText("扫描局域网")
        for device in devices:
            self.devices[device.key()] = device
        self._rebuild_device_list()
        self.device_section.set_meta(f"{len(self.devices)} 台")
        self._add_log(f"发现 {len(devices)} 台设备，列表共 {len(self.devices)} 台")
        if not devices:
            self._add_log("没有收到 ProbeMatch：可能被防火墙拦截，请改用「手动添加」")

    def _on_scan_failed(self, message: str) -> None:
        self.scan_btn.setEnabled(True)
        self.scan_btn.setText("扫描局域网")
        self.device_section.set_meta("扫描失败")
        self._add_log(f"扫描失败：{message}")

    def _rebuild_device_list(self) -> None:
        self.device_list.clear()
        for device in sorted(self.devices.values(), key=lambda d: tuple(int(x) for x in d.ip.split("."))):
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, 52))
            card = DeviceCard(device, active=self.active_device is not None and device.key() == self.active_device.key())
            card.clicked.connect(self._probe_device)
            card.doubleClicked.connect(self._probe_device)
            self.device_list.addItem(item)
            self.device_list.setItemWidget(item, card)
        self._filter_devices(self.search_edit.text())

    def _filter_devices(self, text: str) -> None:
        needle = (text or "").strip().lower()
        for index in range(self.device_list.count()):
            item = self.device_list.item(index)
            widget = self.device_list.itemWidget(item)
            if widget is None:
                continue
            info: DeviceInfo = widget.info
            haystack = f"{info.display_name} {info.ip} {info.hardware}".lower()
            item.setHidden(bool(needle) and needle not in haystack)

    def _toggle_manual(self, checked: bool) -> None:
        self.manual_box.setVisible(checked)
        if checked:
            self.manual_ip.setFocus()

    def add_manual_device(self) -> None:
        ip = self.manual_ip.text().strip()
        if not ip:
            self._add_log("请先填写设备 IP")
            return
        port_text = self.manual_port.text().strip()
        port = int(port_text) if port_text.isdigit() else 0
        xaddr = f"http://{ip}:{port}/onvif/device_service" if port else ""
        device = DeviceInfo(
            ip=ip,
            port=port,
            xaddr=xaddr,
            name=f"{ip}:{port}" if port else ip,
            origin="manual",
        )
        self.devices[device.key()] = device
        self._rebuild_device_list()
        self._probe_device(device)

    # ================================================================== 读参数
    def _credentials(self) -> Tuple[str, str]:
        return self.manual_user.text().strip() or "admin", self.manual_pass.text() or "admin"

    def _probe_device(self, device: Optional[DeviceInfo]) -> None:
        if device is None:
            return
        user, password = self._credentials()
        if self.worker is not None:
            self._stop_stream(reason="切换设备")
        self.active_device = device
        for index in range(self.device_list.count()):
            widget = self.device_list.itemWidget(self.device_list.item(index))
            if widget is not None:
                widget.set_active(widget.info.key() == device.key())

        self.probe_result = None
        self.stream_uris.clear()
        self.profiles = []
        self.profile_combo.clear()
        self.verify_label.setText("实测校验：探测中…")
        self._probe_started = time.perf_counter()
        self._set_state(SessionState.PROBING, f"读取 {device.ip} 的 ONVIF 参数…")
        self.connect_btn.setEnabled(False)

        def task(d: DeviceInfo = device):
            client = OnvifClient.from_device(d, user, password, timeout=4.0)
            try:
                detail = client.open()
                uris: Dict[str, str] = {}
                errors: List[str] = list(detail.errors)
                for profile in client.profiles:
                    try:
                        uris[profile.token] = client.get_stream_uri(profile.token)
                    except OnvifError as exc:
                        errors.append(f"{profile.token} 取流地址：{exc}")
                return detail, list(client.profiles), uris, errors, client.port
            finally:
                client.close()

        job = self._spawn(task)
        job.done.connect(lambda payload, dev=device: self._on_probe_done(dev, payload))
        job.failed.connect(lambda msg, dev=device: self._on_probe_failed(dev, msg))

    def _on_probe_done(self, device: DeviceInfo, payload) -> None:
        detail, profiles, uris, errors, port = payload
        if port and device.port != port:
            device.port = port
            device.xaddr = detail.device_url
        self.detail = detail
        self.profiles = profiles
        self.stream_uris = uris
        elapsed = (time.perf_counter() - self._probe_started) * 1000

        self.kv_device["vendor"].set_value(detail.manufacturer or "—")
        self.kv_device["model"].set_value(detail.model or "—")
        self.kv_device["firmware"].set_value(detail.firmware or "—")
        self.kv_device["serial"].set_value(detail.serial or "—")
        self.kv_device["service"].set_value(detail.media_url or detail.device_url or "—")

        self._editing = True
        self.profile_combo.clear()
        for profile in profiles:
            self.profile_combo.addItem(profile.label, profile.token)
        self._editing = False

        self.param_section.set_meta(f"{len(profiles)} 路码流")
        self._set_state(SessionState.READY, f"参数读取完成：{len(profiles)} 路码流，用时 {elapsed:.0f} ms")
        self.connect_btn.setEnabled(bool(uris))

        if profiles:
            self._apply_profile(profiles[0], probe=False)
        for err in errors:
            self._add_log(f"提示：{err}")

        # 后台探测真实码流参数（失败不影响播放）
        self._start_verify_probe(profiles[0], uris.get(profiles[0].token, ""))

    def _on_probe_failed(self, device: DeviceInfo, message: str) -> None:
        self._set_state(SessionState.FAILED, f"读取 {device.ip} 失败：{message}")
        self.device_section.set_meta("读取失败")
        self.verify_label.setText(f"实测校验：—（{message}）")
        self.connect_btn.setEnabled(False)

    def _start_verify_probe(self, profile: StreamProfile, uri: str) -> None:
        if not uri:
            self.verify_label.setText("实测校验：无取流地址")
            return
        self.verify_label.setText("实测校验：ffprobe 探测中…")

        def task(u: str = uri):
            return probe_stream(u, transport="tcp")

        job = self._spawn(task)
        job.done.connect(lambda result, p=profile: self._on_verify_done(p, result))
        job.failed.connect(lambda msg: self.verify_label.setText(f"实测校验：探测失败（{msg}）"))

    def _on_verify_done(self, profile: StreamProfile, result) -> None:
        self.probe_result = result
        if result.error:
            self.verify_label.setText(f"实测校验：探测失败（{result.error}）")
            return

        nominal_fps = profile.fps or 0.0
        actual_fps = result.fps or 0.0
        bits = []
        if result.width and result.height:
            bits.append(f"{result.width}×{result.height}")
        if result.codec:
            bits.append(result.codec + (f" {result.profile}" if result.profile else ""))
        if actual_fps:
            bits.append(f"{actual_fps:g} fps")
        if result.first_pict_type:
            bits.append("首帧 " + ("I" if result.first_pict_type == "I" else result.first_pict_type))

        warnings = []
        if result.width and profile.width and (result.width != profile.width or result.height != profile.height):
            warnings.append("分辨率与 ONVIF 上报不一致")
        if actual_fps and nominal_fps and abs(actual_fps - nominal_fps) > max(2.0, nominal_fps * 0.35):
            warnings.append(f"帧率与上报值({nominal_fps:g})不符")
        if result.first_pict_type and result.first_pict_type != "I":
            warnings.append("首帧非 IDR，首帧耗时不代表 I 帧间隔")
        if profile.bitrate_kbps and profile.bitrate_kbps < 16:
            warnings.append(f"码率上限上报为 {profile.bitrate_kbps} kbps，明显异常")

        text = "实测校验：" + " · ".join(bits)
        if warnings:
            text += "\n⚠ " + "；".join(warnings)
        self.verify_label.setText(text)
        self.verify_label.setStyleSheet(f"color: {theme.WARN if warnings else theme.DIM};")

    # ================================================================== 码流
    def _apply_profile(self, profile: StreamProfile, probe: bool = False) -> None:
        self.active_profile = profile
        self.kv_enc["encoding"].set_value(
            " ".join(x for x in (profile.encoding, profile.h264_profile) if x) or "—"
        )
        self.kv_enc["resolution"].set_value(profile.resolution)
        self.kv_enc["fps"].set_value(f"{profile.fps:g}" if profile.fps else "—")
        self.kv_enc["gop"].set_value(str(profile.gop) if profile.gop else "—")
        self.kv_enc["bitrate"].set_value(
            f"{profile.bitrate_kbps} kbps" if profile.bitrate_kbps else "—"
        )
        self.kv_enc["audio"].set_value(profile.audio or "无")
        uri = self.stream_uris.get(profile.token, "")
        self.uri_edit.setText(mask_url(uri))
        self.uri_edit.setToolTip(uri)
        if probe and uri:
            self._start_verify_probe(profile, uri)

    def _on_profile_changed(self, index: int) -> None:
        if self._editing or index < 0:
            return
        token = self.profile_combo.itemData(index)
        profile = next((p for p in self.profiles if p.token == token), None)
        if profile is None:
            return
        playing = self.worker is not None and self.state in (
            SessionState.LIVE,
            SessionState.STARTING,
            SessionState.STALLED,
            SessionState.RECONNECT,
        )
        self._apply_profile(profile)
        self.probe_result = None
        self._decoded_size = None
        self._add_log(f"切换码流：{profile.label}")
        if playing:
            self.verify_label.setText("实测校验：切流后由解码帧直接确认尺寸与帧率")
            self.verify_label.setStyleSheet("")
            self._stop_stream(reason="切换码流")
            self.stats.reset()
            self._start_stream()
        else:
            self._start_verify_probe(profile, self.stream_uris.get(profile.token, ""))

    # ================================================================== 连接
    def toggle_connect(self) -> None:
        if self.worker is not None or self.state in (
            SessionState.LIVE,
            SessionState.STARTING,
            SessionState.RECONNECT,
            SessionState.STALLED,
        ):
            self._stop_stream(reason="手动停止")
            self._set_state(SessionState.READY)
            return
        if not self.stream_uris:
            self._add_log("请先选择一台设备并读取到取流地址")
            return
        self._start_stream()

    def _start_stream(self) -> None:
        profile = self.active_profile
        uri = self.stream_uris.get(profile.token, "") if profile else ""
        if profile is None or not uri:
            self._set_state(SessionState.READY, "没有可用的取流地址")
            return

        self._release_held()
        self._gen += 1
        gen = self._gen
        self.stats.reset()
        self.stats.started_at = time.perf_counter()
        self._start_started = time.perf_counter()
        self._outage_started = None
        self._disp_times.clear()
        self._decoded_size = None

        worker = StreamWorker(
            url=uri,
            width=profile.width or 1920,
            height=profile.height or 1080,
            stats=self.stats,
            transport="tcp",
            low_latency=True,
        )
        self.worker = worker
        worker.frameReady.connect(lambda w=worker, g=gen: self._on_frame_ready(w, g))
        worker.firstFrame.connect(lambda ms, g=gen: self._on_first_frame(ms, g))
        worker.failed.connect(lambda msg, g=gen: self._on_stream_failed(msg, g))
        worker.message.connect(self._add_log)
        worker.scaleFallback.connect(self._add_log)

        self.spark.clear()
        self.view.clear("连接中…", f"{self.active_device.display_name if self.active_device else ''} · {profile.label}")
        self.view.set_overlay(profile.label, profile.resolution, "", False)
        self._set_state(SessionState.STARTING, f"启动 ffmpeg：{mask_url(uri)}")
        worker.start()

    def _on_first_frame(self, ms: int, gen: int) -> None:
        if gen != self._gen:
            return
        if self._outage_started is not None:
            self.stats.outage_total += max(0.0, time.perf_counter() - self._outage_started)
            self._outage_started = None
        self._set_state(SessionState.LIVE, f"画面已出：首帧 {ms} ms")
        self.cards["first"].set_value(
            f"{ms} ms",
            "ok" if ms < 4000 else "warn",
            "连接→首个 I 帧",
        )
        self._refresh_overlay()

    def _on_frame_ready(self, worker: StreamWorker, gen: int) -> None:
        if gen != self._gen or worker is not self.worker or worker.ring is None:
            return
        got = worker.ring.take(self._held_seq)
        worker.ui_took_frame()
        if got is None:
            return
        index, image, _meta, seq = got
        self._release_held()
        self._held = (worker, index)
        self._held_seq = seq
        self.view.set_frame(image)
        self.stats.displayed += 1
        self._note_decoded_size(image)
        now = time.perf_counter()
        self._disp_times.append(now)
        while self._disp_times and now - self._disp_times[0] > 2.0:
            self._disp_times.pop(0)

        if self.state == SessionState.STARTING:
            self._set_state(SessionState.LIVE)
        elif self.state == SessionState.STALLED:
            self._set_state(SessionState.LIVE, "画面恢复")

    def _note_decoded_size(self, image) -> None:
        """用解码帧的实际尺寸复核 ONVIF 上报的分辨率（不额外占用 RTSP 会话）。"""
        size = (image.width(), image.height())
        if self._decoded_size == size:
            return
        self._decoded_size = size
        profile = self.active_profile
        nominal = (profile.width, profile.height) if profile else (0, 0)
        odd_bitrate = bool(profile and profile.bitrate_kbps and profile.bitrate_kbps < 16)
        if self.probe_result is not None and not getattr(self.probe_result, "error", ""):
            return  # ffprobe 的结果更完整，保留它的展示
        warn = nominal != size or odd_bitrate
        bits = [f"实测解码：{size[0]}×{size[1]}"]
        if nominal == size:
            bits.append("（与 ONVIF 上报一致）")
        else:
            bits.append(f"　⚠ 与 ONVIF 上报 {nominal[0]}×{nominal[1]} 不一致")
        if odd_bitrate:
            bits.append(f"　⚠ 上报码率上限 {profile.bitrate_kbps} kbps 异常")
        self.verify_label.setStyleSheet(f"color: {theme.WARN};" if warn else "")
        self.verify_label.setText("".join(bits))

    def _release_held(self) -> None:
        if self._held is None:
            return
        worker, index = self._held
        self._held = None
        self._held_seq = -1
        if worker.ring is not None:
            worker.ring.release(index)

    def _on_stream_failed(self, message: str, gen: int) -> None:
        if gen != self._gen:
            return
        self._add_log(f"拉流失败：{message}")
        self.worker = None
        if self._reconnect_enabled and self.stream_uris:
            self._schedule_reconnect(message)
        else:
            self._set_state(SessionState.FAILED, message)
            self.view.clear("拉流失败", message)

    def _schedule_reconnect(self, reason: str) -> None:
        self._gen += 1
        gen = self._gen
        self.stats.reconnects += 1
        if self._outage_started is None:
            self._outage_started = self.stats.last_frame_at or time.perf_counter()
        delay = backoff_delay(self.stats.reconnects - 1)
        self._set_state(
            SessionState.RECONNECT,
            f"{reason}；{delay:.1f}s 后第 {self.stats.reconnects} 次重连",
        )
        self.view.set_state("stalled")
        QTimer.singleShot(int(delay * 1000), lambda: self._restart(gen))

    def _restart(self, gen: int) -> None:
        if gen != self._gen or self.worker is not None:
            return
        if self.state not in (SessionState.RECONNECT, SessionState.STALLED):
            return
        self._add_log("执行重连…")
        self._start_stream_keep_stats()

    def _start_stream_keep_stats(self) -> None:
        """重连：统计不清零，只重置每路流的瞬时量。"""
        profile = self.active_profile
        uri = self.stream_uris.get(profile.token, "") if profile else ""
        if profile is None or not uri:
            self._set_state(SessionState.FAILED, "无可用取流地址")
            return

        self._release_held()
        self._gen += 1
        gen = self._gen
        self._start_started = time.perf_counter()

        worker = StreamWorker(
            url=uri,
            width=profile.width or 1920,
            height=profile.height or 1080,
            stats=self.stats,
            transport="tcp",
            low_latency=True,
        )
        self.worker = worker
        worker.frameReady.connect(lambda w=worker, g=gen: self._on_frame_ready(w, g))
        worker.firstFrame.connect(lambda ms, g=gen: self._on_first_frame(ms, g))
        worker.failed.connect(lambda msg, g=gen: self._on_stream_failed(msg, g))
        worker.message.connect(self._add_log)
        worker.scaleFallback.connect(self._add_log)
        self._set_state(SessionState.STARTING, "重连中…")
        worker.start()

    def _stop_stream(self, reason: str = "") -> None:
        self._gen += 1
        worker = self.worker
        self.worker = None
        if worker is not None:
            worker.stop()
            worker.wait(2500)
        self._release_held()
        if reason:
            self._add_log(f"停止拉流（{reason}）")
        self.view.clear("未连接相机", "在左侧选择一台 ONVIF 设备，然后点击「连接」开始拉流")
        self.view.set_overlay("", "", "")

    # ================================================================== 刷新
    def _tick(self) -> None:
        self._check_watchdog()
        self._refresh_metrics()
        self._refresh_rtt()

    def _check_watchdog(self) -> None:
        now = time.perf_counter()
        worker = self.worker
        if worker is None:
            return

        if not worker.isRunning() and self.state in (SessionState.LIVE, SessionState.STARTING):
            self.worker = None
            self._add_log("ffmpeg 进程已退出")
            if self._reconnect_enabled:
                self._schedule_reconnect("拉流中断")
            else:
                self._set_state(SessionState.FAILED, "拉流中断")
            return

        if self.state == SessionState.STARTING:
            if (now - self._start_started) * 1000 > START_TIMEOUT_MS:
                self._add_log("等待首帧超时")
                self._stop_worker_only()
                if self._reconnect_enabled:
                    self._schedule_reconnect("首帧超时")
                else:
                    self._set_state(SessionState.FAILED, "首帧超时")
            return

        if self.state == SessionState.LIVE:
            limit = watchdog_timeout(self.active_profile.fps if self.active_profile else 0)
            last = self.stats.last_frame_at or now
            if now - last > limit:
                self.stats.outage_current = 0.0
                self._add_log(f"超过 {limit:.1f}s 没有新帧，判定断流")
                self._stop_worker_only()
                if self._reconnect_enabled:
                    self._schedule_reconnect("断流")
                else:
                    self._set_state(SessionState.STALLED, "无信号")

    def _stop_worker_only(self) -> None:
        worker = self.worker
        self.worker = None
        if worker is not None:
            worker.stop()
            worker.wait(2000)
        self._release_held()

    def _refresh_metrics(self) -> None:
        stats = self.stats
        worker = self.worker
        now = time.perf_counter()

        fps = worker.measured_fps() if worker is not None else 0.0
        mbit = worker.measured_mbps() if worker is not None else 0.0

        self.cards["fps"].set_value(
            f"{fps:.1f} fps" if fps else "—",
            "ok" if fps >= 1 else "idle",
            "1s 滑窗",
        )
        self.cards["disp"].set_value(f"{self._display_rate():.0f} fps", "idle", "上屏帧 / 秒")
        self.cards["mbit"].set_value(f"{mbit:.1f} Mb/s" if mbit else "—", "idle", "解码后带宽")
        self.cards["frames"].set_value(format_count(stats.frames), "idle", "累计")
        dropped = worker.ring.dropped if worker is not None and worker.ring is not None else 0
        self.cards["dropped"].set_value(
            format_count(dropped), "warn" if dropped > 30 else "idle", "环形缓冲覆盖"
        )
        self.cards["uptime"].set_value(format_duration(stats.uptime()), "idle", "本会话")
        self.cards["reconnects"].set_value(
            str(stats.reconnects), "warn" if stats.reconnects else "idle", "自动重连"
        )

        current = max(0.0, now - self._outage_started) if self._outage_started else 0.0
        outage = stats.outage_total + current
        self.cards["outage"].set_value(
            f"{outage:.1f} s" if outage > 0.05 else "0 s",
            "warn" if outage > 0.05 else "idle",
            "累计",
        )
        self.cards["jitter"].set_value(
            f"{stats.jitter_ms:.1f} ms" if stats.jitter_ms else "—",
            "warn" if stats.jitter_ms > 30 else "idle",
            "标准差",
        )
        self.cards["soap"].set_value(
            f"{self.detail.soap_last_ms:.0f} ms" if self.detail.soap_calls else "—",
            "idle",
            f"最大 {self.detail.soap_max_ms:.0f} ms" if self.detail.soap_calls else "无调用",
        )

        if stats.first_frame_ms:
            self.cards["first"].set_value(
                f"{stats.first_frame_ms} ms",
                "ok" if stats.first_frame_ms < 4000 else "warn",
                "连接→首个 I 帧",
            )

        if self.active_device is not None:
            name = self.active_device.display_name
            address = self.active_device.address
            if name == address or name == self.active_device.ip:
                label = address
            else:
                label = f"{name} · {address}"
            self.status_device.setText(f"设备 {label}")
        if self.active_profile is not None:
            self.status_spec.setText(
                f"画面 {self.active_profile.resolution} · {self.active_profile.encoding or '—'}"
            )
        self.status_reconnect.setText(f"重连 {stats.reconnects}")

        self._refresh_overlay()

    def _display_rate(self) -> float:
        """最近 1 秒实际上屏的帧数（受绘制能力限制，可能低于解码帧率）。"""
        now = time.perf_counter()
        return float(sum(1 for t in self._disp_times if now - t <= 1.0))

    def _refresh_overlay(self) -> None:
        profile = self.active_profile
        if profile is None or self.worker is None:
            return
        worker = self.worker
        fps = worker.measured_fps()
        source = f"{self.active_device.display_name if self.active_device else '相机'} · {profile.name or profile.token}"
        spec = f"{profile.resolution} · {profile.encoding or ''}".strip(" ·")
        foot = f"首帧 {self.stats.first_frame_ms} ms · 实测 {fps:.0f} fps" if self.stats.first_frame_ms else ""
        self.view.set_overlay(source, spec, foot, self.state == SessionState.LIVE)

    def _refresh_rtt(self) -> None:
        now = time.perf_counter()
        if self.active_device is None or self.active_device.port <= 0:
            return
        if now - self._last_rtt_at < 2.0:
            return
        self._last_rtt_at = now
        device = self.active_device
        self._rtt = ping_rtt(device.ip, device.port, timeout=1.5)
        if self._rtt >= 0:
            self.cards["rtt"].set_value(
                f"{self._rtt:.1f} ms",
                "ok" if self._rtt < 50 else "warn",
                f"ONVIF {device.port} 端口",
            )
        else:
            self.cards["rtt"].set_value("超时", "err", "ONVIF 端口不可达")

    def _spark_push(self) -> None:
        worker = self.worker
        if worker is None:
            self.spark.push(0.0, 0.0)
            return
        self.spark.push(worker.measured_fps(), worker.measured_mbps())

    # ================================================================== 其它
    def _copy_uri(self) -> None:
        profile = self.active_profile
        uri = self.stream_uris.get(profile.token, "") if profile else ""
        if not uri:
            return
        QApplication.clipboard().setText(uri)
        self.view.flash("RTSP 地址已复制")
        self._add_log("已复制完整 RTSP 地址（含账号密码）")

    def _toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
            self.statusBar().show()
        else:
            self.statusBar().hide()
            self.showFullScreen()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        self._spark_timer.stop()
        self._gen += 1
        self._stop_stream(reason="关闭窗口")
        for job in list(self._jobs):
            job.wait(1500)
        super().closeEvent(event)
