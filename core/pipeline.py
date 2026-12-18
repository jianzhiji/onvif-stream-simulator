"""ffmpeg 拉流管线：Popen → rawvideo 管道 → QImage（零拷贝）。

帧为什么不走 Qt 信号：1080p 一帧 5.9MB，30fps 走信号会在 UI 事件队列里无限堆积。
这里用「4 张预分配 QImage 环形槽 + busy 标记」，工作线程直读像素进 QImage 缓冲，
UI 只取最新一帧；信号只做无载荷唤醒（并做合并），从机制上杜绝积压与延迟累积。

首帧耗时口径：Popen 之前打点 → 首个完整帧字节读满。
"""

from __future__ import annotations

import logging
import statistics
import subprocess
import threading
import time
from collections import deque
from typing import Deque, Dict, Optional, Tuple

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage

from .metrics import RateWindow
from .models import SessionStats
from .tools import creationflags, ffmpeg_path

log = logging.getLogger("onvif.pipeline")

RING_SIZE = 4


class FrameRing:
    """预分配 QImage 环形槽：工作线程写，UI 读，busy 标记防撕裂。"""

    def __init__(self, width: int, height: int, count: int = RING_SIZE) -> None:
        self.width = width
        self.height = height
        self.images = [
            QImage(width, height, QImage.Format.Format_BGR888) for _ in range(count)
        ]
        self._busy = [False] * count
        self._lock = threading.Lock()
        self._latest = -1
        self._seq = 0
        self._meta: Dict[str, float] = {}
        self.dropped = 0          # UI 没来得及取，被新帧覆盖的帧数

    def writable(self) -> Tuple[int, Optional[QImage]]:
        with self._lock:
            for index in range(len(self.images)):
                if not self._busy[index] and index != self._latest:
                    return index, self.images[index]
            self.dropped += 1
            return -1, None

    def publish(self, index: int, ts: float) -> None:
        with self._lock:
            if self._latest >= 0 and not self._busy[self._latest]:
                self.dropped += 1
            self._latest = index
            self._meta = {"ts": ts}
            self._seq += 1

    def take(self, last_seq: int) -> Optional[Tuple[int, QImage, Dict[str, float], int]]:
        with self._lock:
            if self._seq == last_seq or self._latest < 0:
                return None
            index = self._latest
            self._busy[index] = True
            return index, self.images[index], dict(self._meta), self._seq

    def release(self, index: int) -> None:
        if index < 0:
            return
        with self._lock:
            self._busy[index] = False

    def clear(self) -> None:
        with self._lock:
            self._latest = -1
            self._meta = {}
            self._seq += 1
            self._busy = [False] * len(self._busy)
            self.dropped = 0


class StreamWorker(QThread):
    """一路 RTSP 拉流。停止靠 kill 子进程让阻塞 read 返回，不做 join 等待。"""

    frameReady = Signal()          # 无载荷：有新帧可取
    firstFrame = Signal(int)       # 首帧耗时 ms
    handshake = Signal(int)        # RTSP 握手完成（Input #0）ms
    failed = Signal(str)           # 致命失败（UI 决定是否重连）
    message = Signal(str)          # 日志行
    scaleFallback = Signal(str)    # 触发过分辨率兜底

    def __init__(
        self,
        url: str,
        width: int,
        height: int,
        stats: SessionStats,
        transport: str = "tcp",
        low_latency: bool = True,
        hwaccel: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.url = url
        self.width = max(2, int(width or 0))
        self.height = max(2, int(height or 0))
        self.stats = stats
        self.transport = transport or "tcp"
        self.low_latency = bool(low_latency)
        self.hwaccel = bool(hwaccel)

        self.ring: Optional[FrameRing] = None
        self._proc: Optional[subprocess.Popen] = None
        self._cancel = False
        self._pending = False
        self._pending_lock = threading.Lock()
        self._rate = RateWindow(1.0)
        self._intervals: Deque[float] = deque(maxlen=30)
        self._last_ts = 0.0
        self._stderr_tail: Deque[str] = deque(maxlen=24)
        self._handshake_ms = 0
        self._scratch: Optional[bytearray] = None
        self._first_done = False

    # ------------------------------------------------------------------ 命令
    def _build_cmd(self, scale: bool) -> list[str]:
        cmd = [
            ffmpeg_path(),
            "-hide_banner",
            "-nostdin",
            "-loglevel", "info",
            "-stats", "-stats_period", "1",
        ]
        if self.low_latency:
            cmd += [
                "-fflags", "nobuffer",
                "-flags", "low_delay",
                "-probesize", "100000",
                "-analyzeduration", "0",
            ]
        cmd += ["-rtsp_transport", self.transport, "-timeout", "5000000"]
        if self.hwaccel:
            cmd += ["-hwaccel", "d3d11va"]
        cmd += ["-i", self.url]
        if scale:
            cmd += ["-vf", f"scale={self.width}:{self.height}:flags=fast_bilinear"]
        cmd += [
            "-map", "0:v:0",
            "-an", "-sn", "-dn",
            "-fps_mode", "passthrough",
            "-f", "rawvideo",
            "-pix_fmt", "bgr24",
            "pipe:1",
        ]
        return cmd

    # ------------------------------------------------------------------ 生命周期
    def stop(self) -> None:
        self._cancel = True
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    def run(self) -> None:  # noqa: N802 - QThread 约定
        frame_bytes = self.width * self.height * 3
        self.ring = FrameRing(self.width, self.height)
        self._scratch = bytearray(frame_bytes)

        status, detail = self._attempt(scale=False)
        if status == "mismatch" and not self._cancel:
            self.message.emit("检测到实际分辨率与 ONVIF 上报不一致，按上报尺寸缩放后重连")
            self.stats.scale_note = "已按 ONVIF 分辨率缩放（实际码流尺寸不同）"
            self.scaleFallback.emit(self.stats.scale_note)
            self.ring.clear()
            self._first_done = False
            status, detail = self._attempt(scale=True)

        if self._cancel:
            return
        if status == "ok":
            return
        self.failed.emit(detail or "拉流中断")

    def _attempt(self, scale: bool) -> Tuple[str, str]:
        cmd = self._build_cmd(scale)
        self._stderr_tail.clear()
        self._handshake_ms = 0
        frame_bytes = self.width * self.height * 3

        started = time.perf_counter()
        self._t_launch = started
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                bufsize=0,
                creationflags=creationflags(),
            )
        except OSError as exc:
            return "fail", f"无法启动 ffmpeg：{exc}"
        self._proc = proc

        reader = threading.Thread(target=self._read_stderr, args=(proc,), daemon=True)
        reader.start()

        stdout = proc.stdout
        if stdout is None:
            return "fail", "ffmpeg 管道不可用"

        while not self._cancel:
            index, image = self.ring.writable() if self.ring else (-1, None)
            if image is None:
                # 没有空闲缓冲：仍要把这一帧读掉，否则字节流错位
                got = self._read_into(stdout, self._scratch, frame_bytes)
                if got < 0:
                    break
                self.stats.dropped += 1
                continue

            got = self._read_frame(stdout, image)
            if got < 0:
                break

            now = time.perf_counter()
            if not self._first_done:
                self._first_done = True
                elapsed = int((now - started) * 1000)
                self.stats.first_frame_ms = elapsed
                self.stats.handshake_ms = self._handshake_ms
                self.firstFrame.emit(elapsed)
                self.message.emit(
                    f"收到首个完整帧：{elapsed} ms"
                    + (f"（握手 {self._handshake_ms} ms）" if self._handshake_ms else "")
                )

            if self._last_ts:
                self._intervals.append(now - self._last_ts)
                if len(self._intervals) >= 5:
                    self.stats.jitter_ms = statistics.pstdev(self._intervals) * 1000.0
            self._last_ts = now
            self.stats.frames += 1
            self.stats.last_frame_at = now
            self._rate.add(now, frame_bytes)
            if self.ring is not None:
                self.ring.publish(index, now)
            self._wake()

        self._shutdown(proc)
        if self._cancel:
            return "cancel", ""

        returncode = proc.poll()
        tail = self._error_summary()

        # 已经出过画面又被掐断：当作正常中断，交给 UI 的重连逻辑
        if self._first_done and self.stats.frames > 0:
            return "ok", tail
        if returncode is None:
            return "ok", tail
        return "fail", tail or f"ffmpeg 退出码 {returncode}"

    def _read_frame(self, fd, image: QImage) -> int:
        row_bytes = self.width * 3
        stride = image.bytesPerLine()
        view = image.bits()
        if stride == row_bytes:
            return self._read_into(fd, view, row_bytes * self.height)

        total = 0
        for row in range(self.height):
            offset = row * stride
            got = self._read_into(fd, view[offset : offset + row_bytes], row_bytes)
            if got < 0:
                return -1
            total += got
        return total

    @staticmethod
    def _read_into(fd, buffer, size: int) -> int:
        """把 size 字节读满；返回实际字节，EOF/取消返回 -1。"""
        filled = 0
        view = buffer if isinstance(buffer, memoryview) else memoryview(buffer)
        target = view[:size]
        while filled < size:
            try:
                count = fd.readinto(target[filled:])
            except (OSError, ValueError):
                return -1
            if not count:
                return -1
            filled += count
        return filled

    def _wake(self) -> None:
        with self._pending_lock:
            if self._pending:
                return
            self._pending = True
        self.frameReady.emit()

    def ui_took_frame(self) -> None:
        """UI 取完帧后调用，允许再次发送唤醒信号。"""
        with self._pending_lock:
            self._pending = False

    def measured_fps(self) -> float:
        """最近 1 秒的解码帧率（来自读帧线程，不受 UI 刷新频率影响）。"""
        return self._rate.fps()

    def measured_mbps(self) -> float:
        """解码后带宽（bgr24 像素字节 / 时间），不是线上码率。"""
        return self._rate.mbps()

    def _shutdown(self, proc: subprocess.Popen) -> None:
        try:
            if proc.poll() is None:
                proc.kill()
        except OSError:
            pass
        for stream in (proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except (OSError, ValueError):
                pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        self._proc = None

    # ------------------------------------------------------------------ stderr
    def _read_stderr(self, proc: subprocess.Popen) -> None:
        stream = proc.stderr
        if stream is None:
            return
        try:
            for raw in iter(stream.readline, b""):
                try:
                    line = raw.decode("utf-8", "replace").strip()
                except Exception:  # noqa: BLE001
                    continue
                if not line:
                    continue
                self._stderr_tail.append(line)
                if not self._handshake_ms and "Input #0" in line:
                    self._handshake_ms = int((time.perf_counter() - self._start_ref()) * 1000)
                    self.handshake.emit(self._handshake_ms)
                if any(k in line for k in ("error", "Error", "failed", "Failed", "Invalid", "denied")):
                    self.message.emit(f"ffmpeg: {line}")
        except (ValueError, OSError):
            # 进程被 kill 后管道关闭，属于正常收尾
            pass
        finally:
            try:
                stream.close()
            except (OSError, ValueError):
                pass

    def _start_ref(self) -> float:
        return getattr(self, "_t_launch", time.perf_counter())

    def _error_summary(self) -> str:
        tail = [line for line in self._stderr_tail if line]
        if not tail:
            return ""
        joined = " | ".join(tail[-6:])
        low = joined.lower()
        if "401" in low or "unauthorized" in low:
            return "RTSP 认证失败（401）：ONVIF 账号与该码流不匹配"
        if "404" in low or "not found" in low:
            return "RTSP 地址不存在（404）：码流路径已变更"
        if "connection refused" in low:
            return "RTSP 连接被拒绝：554 端口未开放"
        if "timed out" in low or "timeout" in low:
            return "RTSP 连接超时：设备无响应"
        if "invalid data" in low:
            return "码流数据异常（可能是 UDP 丢包或分辨率不匹配）"
        if "non-existing pps" in low or "no frame!" in low:
            return "码流缺少 SPS/PPS，解码器未能启动（可尝试切换 TCP/UDP）"
        return tail[-1]
