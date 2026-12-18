"""数据模型：设备、码流 Profile、会话统计。

全部用 dataclass，不依赖 Qt，方便 selftest 在没有 QApplication 的情况下断言。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional


# ---------------------------------------------------------------- 设备
@dataclass
class DeviceInfo:
    """一台 ONVIF 设备（发现结果或手动添加）。"""

    ip: str
    xaddr: str = ""                 # 设备服务地址，必须来自 WS-Discovery 的 XAddrs
    endpoint: str = ""              # EndpointReference，用于区重名设备
    name: str = ""
    hardware: str = ""              # Scopes 里的 hardware/xxx，通常就是型号
    location: str = ""
    types: str = ""
    origin: str = "discovery"       # discovery / manual
    port: int = 0                   # 从 xaddr 解析；0 表示未知

    def __post_init__(self) -> None:
        if not self.port and self.xaddr:
            self.port = parse_port(self.xaddr)

    @property
    def address(self) -> str:
        return f"{self.ip}:{self.port}" if self.port else self.ip

    @property
    def display_name(self) -> str:
        """优先用 Scopes 里的 name，其次 hardware，最后 IP。"""
        for value in (self.name, self.hardware):
            text = (value or "").strip()
            if text and text.lower() not in ("ipcamera", "name"):
                return text
        return self.ip

    def key(self) -> str:
        return self.endpoint or self.xaddr or self.ip


def parse_port(url: str) -> int:
    """从 http://1.2.3.4:8080/onvif/device_service 里取端口。"""
    text = (url or "").strip()
    if "://" not in text:
        return 0
    rest = text.split("://", 1)[1]
    host_port = rest.split("/", 1)[0]
    if ":" in host_port:
        tail = host_port.rsplit(":", 1)[1]
        if tail.isdigit():
            return int(tail)
    return 80 if text.startswith("http://") else 443


# ---------------------------------------------------------------- 码流
@dataclass
class StreamProfile:
    """一路视频码流（ONVIF Profile）。"""

    token: str
    name: str = ""
    encoding: str = ""              # H264 / H265 / JPEG / MPEG4
    width: int = 0
    height: int = 0
    fps: float = 0.0                # FrameRateLimit
    gop: int = 0                    # GovLength，码流里 I 帧间隔
    bitrate_kbps: int = 0           # BitrateLimit（kbps）
    h264_profile: str = ""          # Baseline / Main / High
    quality: float = 0.0
    audio: str = ""                 # 音轨编码，空表示无音轨
    params_from: str = "profile"    # profile（GetProfiles 内嵌）/ encoder（GetVideoEncoderConfigurations）

    @property
    def resolution(self) -> str:
        if self.width and self.height:
            return f"{self.width}×{self.height}"
        return "—"

    @property
    def label(self) -> str:
        name = self.name or self.token
        bits = [name]
        if self.encoding:
            bits.append(self.encoding)
        if self.width and self.height:
            bits.append(f"{self.width}×{self.height}")
        if self.fps:
            bits.append(f"{self.fps:g}fps")
        return " · ".join(bits)


@dataclass
class DeviceDetail:
    """设备信息 + 能力地址。"""

    manufacturer: str = ""
    model: str = ""
    firmware: str = ""
    serial: str = ""
    hardware_id: str = ""
    device_url: str = ""
    media_url: str = ""
    media_ok: bool = False
    soap_calls: int = 0
    soap_last_ms: float = 0.0
    soap_max_ms: float = 0.0
    errors: List[str] = field(default_factory=list)

    @property
    def summary(self) -> str:
        parts = [p for p in (self.manufacturer, self.model) if p]
        return " ".join(parts) if parts else "—"


@dataclass
class ProbeResult:
    """ffprobe 一次性探测结果（可能为空，不影响播放）。"""

    codec: str = ""
    profile: str = ""
    width: int = 0
    height: int = 0
    fps: float = 0.0
    level: str = ""
    first_pict_type: str = ""       # I / P / B / 空
    elapsed_ms: float = 0.0
    error: str = ""


# ---------------------------------------------------------------- 统计
@dataclass
class SessionStats:
    """会话统计。重连不清零，切换码流/重新连接清零。"""

    started_at: float = 0.0         # 本次会话起点（monotonic）
    first_frame_ms: int = 0         # 连接相机 → 收到首个完整帧
    handshake_ms: int = 0           # Popen → stderr 出现 Input #0
    frames: int = 0                 # 已解码帧
    displayed: int = 0              # 已上屏帧
    dropped: int = 0                # 环形缓冲被覆盖 + 无空闲槽丢弃
    reconnects: int = 0
    outage_total: float = 0.0       # 累计断流秒
    outage_current: float = 0.0     # 本次断流秒（恢复后置 0）
    last_frame_at: float = 0.0      # 最近一帧的时刻（monotonic）
    jitter_ms: float = 0.0
    transport: str = "tcp"
    scale_note: str = ""            # 触发过 -vf scale 兜底时填说明

    def reset(self) -> None:
        self.started_at = time.perf_counter()
        self.first_frame_ms = 0
        self.handshake_ms = 0
        self.frames = 0
        self.displayed = 0
        self.dropped = 0
        self.reconnects = 0
        self.outage_total = 0.0
        self.outage_current = 0.0
        self.last_frame_at = 0.0
        self.jitter_ms = 0.0
        self.scale_note = ""

    def uptime(self) -> float:
        if not self.started_at:
            return 0.0
        return max(0.0, time.perf_counter() - self.started_at)


# ---------------------------------------------------------------- 元信息
SCOPE_KEYS: Dict[str, str] = {
    "name": "name",
    "hardware": "hardware",
    "location": "location",
    "type": "type",
    "profile": "profile",
}

__all__ = [
    "DeviceInfo",
    "DeviceDetail",
    "StreamProfile",
    "ProbeResult",
    "SessionStats",
    "parse_port",
    "SCOPE_KEYS",
]
