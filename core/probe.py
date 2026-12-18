"""ffprobe 一次性探测：校验码流真实参数与首帧类型。

为什么单独探测：ONVIF 报的是**配置值**，实际码流可能不同（分辨率谎报、Profile 与
编码配置不同步）。这里用 ffprobe 读第一帧，拿真实分辨率/帧率/编码，并看首帧是不是
I 帧——侧栏的「首帧耗时」只有在首帧是 IDR 时才有解释力。

探测失败绝不阻断播放：设备 RTSP 并发会话有限（常见 2~6 路），ffprobe 与 ffmpeg
同时占两路；失败就只显示 ONVIF 的标称参数。
"""

from __future__ import annotations

import json
import logging
import subprocess
import time
from typing import Optional

from .models import ProbeResult
from .tools import creationflags, ffprobe_path

log = logging.getLogger("onvif.probe")

_PROBE_TIMEOUT = 12.0


def probe_stream(url: str, transport: str = "tcp", timeout: float = _PROBE_TIMEOUT) -> ProbeResult:
    """读第一帧的元信息。任何异常都收敛成 ProbeResult.error，不抛。"""
    result = ProbeResult()
    if not url:
        result.error = "无取流地址"
        return result

    cmd = [
        ffprobe_path(),
        "-hide_banner",
        "-v", "error",
        "-rtsp_transport", transport,
        "-select_streams", "v:0",
        "-read_intervals", "%+#1",
        "-show_entries",
        "stream=codec_name,profile,width,height,r_frame_rate,avg_frame_rate,level"
        ":frame=pict_type,key_frame",
        "-of", "json",
        url,
    ]

    started = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=creationflags(),
        )
    except subprocess.TimeoutExpired:
        result.error = f"探测超时（{timeout:.0f}s）"
        result.elapsed_ms = (time.perf_counter() - started) * 1000
        return result
    except OSError as exc:
        result.error = f"无法启动 ffprobe：{exc}"
        return result

    result.elapsed_ms = (time.perf_counter() - started) * 1000

    if proc.returncode != 0 and not proc.stdout.strip():
        result.error = _short_error(proc.stderr)
        return result

    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        result.error = f"探测结果解析失败：{exc}"
        return result

    streams = payload.get("streams") or []
    if streams:
        stream = streams[0]
        result.codec = (stream.get("codec_name") or "").upper()
        result.profile = stream.get("profile") or ""
        result.width = int(stream.get("width") or 0)
        result.height = int(stream.get("height") or 0)
        result.level = str(stream.get("level") or "")
        result.fps = _ratio(stream.get("avg_frame_rate")) or _ratio(stream.get("r_frame_rate"))

    frames = payload.get("frames") or []
    if frames:
        result.first_pict_type = (frames[0].get("pict_type") or "").upper()
    return result


def _ratio(text: Optional[str]) -> float:
    if not text or "/" not in text:
        try:
            return float(text or 0)
        except (TypeError, ValueError):
            return 0.0
    num, _, den = text.partition("/")
    try:
        n = float(num)
        d = float(den)
    except ValueError:
        return 0.0
    return n / d if d else 0.0


def _short_error(stderr: str) -> str:
    """把 ffprobe 的 stderr 收敛成一句能看懂的失败原因。"""
    text = (stderr or "").strip()
    if not text:
        return "探测失败（无输出）"
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line:
            continue
        low = line.lower()
        if "401" in low or "unauthorized" in low:
            return "RTSP 认证失败（401）：账号密码与该码流不匹配"
        if "404" in low or "not found" in low:
            return "RTSP 地址不存在（404）：流的路径已变更"
        if "timed out" in low or "timeout" in low:
            return "RTSP 连接超时：设备无响应或端口被占用"
        if "refused" in low:
            return "RTSP 连接被拒绝：端口未开放"
        if "method describe failed" in low:
            return f"RTSP DESCRIBE 失败：{line}"
        return line
    return "探测失败"
