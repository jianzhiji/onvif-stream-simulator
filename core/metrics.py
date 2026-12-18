"""统计窗口与显示格式化。

口径全部写在这里，避免 UI 各算一套：
- 实测 FPS：1 秒滑动窗口内相邻帧间隔的倒数（(n-1)/(t_last-t_first)）。
- 码率：接收到的**解码后**像素字节数 / 时间，标注为「解码后带宽」，不是线上码率。
"""

from __future__ import annotations

from collections import deque
from fractions import Fraction
from typing import Deque, Tuple


class RateWindow:
    """滑动窗口，同时统计帧率与字节速率。"""

    def __init__(self, window: float = 1.0) -> None:
        self._window = float(window)
        self._times: Deque[float] = deque()
        self._bytes: Deque[Tuple[float, int]] = deque()

    def add(self, timestamp: float, nbytes: int = 0) -> None:
        self._times.append(timestamp)
        self._bytes.append((timestamp, nbytes))
        self._trim(timestamp)

    def _trim(self, now: float) -> None:
        limit = now - self._window
        while len(self._times) > 2 and self._times[0] < limit:
            self._times.popleft()
        while len(self._bytes) > 2 and self._bytes[0][0] < limit:
            self._bytes.popleft()

    def fps(self) -> float:
        if len(self._times) < 2:
            return 0.0
        span = self._times[-1] - self._times[0]
        if span <= 0:
            return 0.0
        return (len(self._times) - 1) / span

    def mbps(self) -> float:
        if len(self._bytes) < 2:
            return 0.0
        span = self._bytes[-1][0] - self._bytes[0][0]
        if span <= 0:
            return 0.0
        total = sum(n for _, n in self._bytes)
        return total * 8.0 / span / 1e6

    def reset(self) -> None:
        self._times.clear()
        self._bytes.clear()


def format_fps(numerator: int, denominator: int) -> str:
    """标称帧率：29.97 / 30 / 59.94。"""
    try:
        if denominator <= 0:
            return "—"
        value = numerator / denominator
    except ZeroDivisionError:
        return "—"
    if value <= 0:
        return "—"
    if abs(value - round(value)) < 0.005:
        return f"{int(round(value))} fps"
    return f"{value:.2f} fps"


def format_aspect(par: float, width: int, height: int) -> str:
    """宽高比，优先用 NDI 的 picture_aspect_ratio，退化成像素比。"""
    value = float(par or 0.0)
    if not (0.05 < value < 20.0):
        if width <= 0 or height <= 0:
            return "—"
        value = width / height
    frac = Fraction(value).limit_denominator(40)
    if frac.numerator <= 0:
        return f"{value:.3f}"
    return f"{frac.numerator}:{frac.denominator}"


def format_scan_mode(mode: int) -> str:
    """NDI FrameFormatType -> 中文扫描方式。"""
    return {
        0: "隔行（上场）",
        1: "逐行",
        2: "隔行（下场）",
        3: "隔行（合并）",
    }.get(int(mode), f"未知（{int(mode)}）")


def format_timecode(timecode: int) -> str:
    """NDI 时间码：100ns 为单位，按 24 小时回绕。0 表示源未提供。"""
    value = int(timecode or 0)
    if value <= 0:
        return "—"
    total_ms = (value // 10000) % 86_400_000
    hours, rest = divmod(total_ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"


def format_duration(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_count(value: int) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "—"
