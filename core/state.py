"""会话状态机所需的枚举与退避策略（纯逻辑，可离线自测）。"""

from __future__ import annotations

import random
from enum import Enum

BACKOFF_STEPS = (0.5, 1.0, 2.0, 4.0, 8.0, 10.0)
STABLE_RESET_SECONDS = 30.0     # LIVE 持续这么久后，重连计数归零
WATCHDOG_MIN_SECONDS = 1.5


class SessionState(str, Enum):
    IDLE = "idle"
    PROBING = "probing"         # 读取 ONVIF 参数
    READY = "ready"             # 参数就绪，等待连接
    STARTING = "starting"       # ffmpeg 已启动，等首帧
    LIVE = "live"
    STALLED = "stalled"         # 曾经有画面，现在超时无帧
    RECONNECT = "reconnect"     # 退避等待中
    FAILED = "failed"


STATE_TEXT = {
    SessionState.IDLE: "未连接",
    SessionState.PROBING: "读取参数…",
    SessionState.READY: "就绪",
    SessionState.STARTING: "连接中…",
    SessionState.LIVE: "拉流中",
    SessionState.STALLED: "无信号",
    SessionState.RECONNECT: "重连中…",
    SessionState.FAILED: "失败",
}

STATE_PILL = {
    SessionState.IDLE: "idle",
    SessionState.PROBING: "busy",
    SessionState.READY: "idle",
    SessionState.STARTING: "busy",
    SessionState.LIVE: "live",
    SessionState.STALLED: "busy",
    SessionState.RECONNECT: "busy",
    SessionState.FAILED: "err",
}


def backoff_delay(attempt: int, jitter: bool = True) -> float:
    """第 attempt 次重连前的等待秒数（attempt 从 0 开始）。"""
    if attempt < 0:
        attempt = 0
    base = BACKOFF_STEPS[min(attempt, len(BACKOFF_STEPS) - 1)]
    if not jitter:
        return base
    return base * random.uniform(0.85, 1.15)


def watchdog_timeout(fps: float, default: float = WATCHDOG_MIN_SECONDS) -> float:
    """多久没新帧算卡死：至少 1.5s，帧率很低时放宽到 3 个帧间隔。"""
    if fps and fps > 0:
        return max(WATCHDOG_MIN_SECONDS, 3.0 / fps)
    return default
