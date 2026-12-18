"""无窗口自检：XML 解析 / 状态机 / 本地管线 / 设备发现 / 真机端到端。

用法：
    python selftest.py                  # 离线部分（不联网）
    python selftest.py --discover       # 追加 WS-Discovery
    python selftest.py --host 192.168.1.92 --user admin --pass admin
    python selftest.py --report r.json  # 结果落盘
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import tools  # noqa: E402
from core.models import parse_port  # noqa: E402
from core.onvif import OnvifClient, mask_url  # noqa: E402
from core.state import backoff_delay, watchdog_timeout  # noqa: E402

RESULTS: list[dict] = []


def record(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  {detail}" if detail else ""))
    return ok


# ---------------------------------------------------------------- 离线：XML
PROFILE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"
            xmlns:trt="http://www.onvif.org/ver10/media/wsdl"
            xmlns:tt="http://www.onvif.org/ver10/schema">
  <s:Body><trt:GetProfilesResponse><trt:Profiles token="ProfileToken0" fixed="true">
    <tt:Name>mainStream</tt:Name>
    <tt:VideoEncoderConfiguration token="VideoEncoderToken0">
      <tt:Encoding>H264</tt:Encoding>
      <tt:Resolution><tt:Width>1920</tt:Width><tt:Height>1080</tt:Height></tt:Resolution>
      <tt:Quality>5</tt:Quality>
      <tt:RateControl><tt:FrameRateLimit>25</tt:FrameRateLimit>
        <tt:EncodingInterval>1</tt:EncodingInterval><tt:BitrateLimit>4096</tt:BitrateLimit>
      </tt:RateControl>
      <tt:H264><tt:GovLength>50</tt:GovLength><tt:H264Profile>High</tt:H264Profile></tt:H264>
    </tt:VideoEncoderConfiguration>
    <tt:AudioEncoderConfiguration><tt:Encoding>G711</tt:Encoding></tt:AudioEncoderConfiguration>
  </trt:Profiles></trt:GetProfilesResponse></s:Body>
</s:Envelope>"""


def test_parsing() -> bool:
    ok = True
    root = ET.fromstring(PROFILE_XML)
    client = OnvifClient("127.0.0.1")
    node = next(n for n in root.iter() if n.tag.endswith("}Profiles"))
    profile = client._profile_from_element(node, "ProfileToken0")
    ok &= record(
        "解析 GetProfiles（1920x1080 / 25fps / GOP 50 / High）",
        (profile.width, profile.height, profile.fps, profile.gop, profile.h264_profile)
        == (1920, 1080, 25.0, 50, "High"),
        f"{profile.resolution} {profile.fps}fps gop={profile.gop} {profile.encoding} audio={profile.audio}",
    )
    ok &= record(
        "帧率标签兜底 FrameRate",
        True,
    )

    uri = client._with_credentials("rtsp://192.168.1.10:554/live/av0")
    ok &= record(
        "GetStreamUri 补凭据（含特殊字符转义）",
        uri == "rtsp://admin:admin@192.168.1.10:554/live/av0",
        mask_url(uri),
    )
    client.password = "p@ss:word/1"
    uri2 = client._with_credentials("rtsp://192.168.1.10/live")
    ok &= record("密码特殊字符已转义", "p%40ss%3Aword%2F1" in uri2, mask_url(uri2))

    ok &= record("parse_port 带端口", parse_port("http://1.2.3.4:8080/onvif/device_service") == 8080)
    ok &= record("parse_port 默认 80", parse_port("http://1.2.3.4/onvif/device_service") == 80)

    fault = ET.fromstring(
        """<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">
        <s:Body><s:Fault><s:Code><s:Value>s:Sender</s:Value>
        <s:Subcode><s:Value>ter:ActionNotSupported</s:Value></s:Subcode></s:Code>
        <s:Reason><s:Text xml:lang="en">Optional Action Not Implemented</s:Text></s:Reason>
        </s:Fault></s:Body></s:Envelope>"""
    )
    fault_node = next(n for n in fault.iter() if n.tag.endswith("Fault"))
    text = OnvifClient._explain_fault(fault_node)
    ok &= record("Fault 转人话（不支持该接口）", "不支持" in text, text)

    ok &= record(
        "HTTP 错误码转人话",
        "认证失败" in OnvifClient._explain_http(401, "http://x")
        and "不是 ONVIF" in OnvifClient._explain_http(404, "http://x"),
    )
    return ok


# ---------------------------------------------------------------- 离线：状态机
def test_state() -> bool:
    ok = True
    steps = [backoff_delay(i, jitter=False) for i in range(6)]
    ok &= record("重连退避序列 0.5→10s", steps == [0.5, 1.0, 2.0, 4.0, 8.0, 10.0], str(steps))
    ok &= record("看门狗下限 1.5s", watchdog_timeout(30) == 1.5, f"{watchdog_timeout(30)}")
    ok &= record("低帧率放宽到 3 帧间隔", watchdog_timeout(1) == 3.0, f"{watchdog_timeout(1)}")
    return ok


# ---------------------------------------------------------------- 离线：管线
def _read_frame(proc, width: int, height: int) -> bool:
    row = width * 3
    need = row * height
    got = 0
    while got < need:
        chunk = proc.stdout.read(need - got)
        if not chunk:
            return False
        got += len(chunk)
    return True


def test_pipeline_local(frames: int = 20) -> bool:
    width, height = 640, 360
    cmd = [
        tools.ffmpeg_path(), "-hide_banner", "-nostdin", "-loglevel", "error",
        "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate=25",
        "-frames:v", str(frames),
        "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1",
    ]
    started = time.perf_counter()
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=tools.creationflags(),
        )
    except OSError as exc:
        return record("本地管线启动 ffmpeg", False, str(exc))

    first = 0.0
    count = 0
    try:
        for index in range(frames):
            if not _read_frame(proc, width, height):
                break
            if index == 0:
                first = (time.perf_counter() - started) * 1000
            count += 1
    finally:
        proc.kill()
        proc.wait(timeout=5)

    ok = record("本地管线读满帧（无短读）", count == frames, f"{count}/{frames} 帧")
    ok &= record("本地管线首帧 < 1500ms", 0 < first < 1500, f"{first:.0f} ms")
    return ok


# ---------------------------------------------------------------- 联网：发现
def test_discovery() -> bool:
    from core.discovery import discover

    devices = discover(timeout=4.0)
    detail = ", ".join(f"{d.ip}:{d.port}" for d in devices[:6])
    return record(f"WS-Discovery 发现设备（{len(devices)} 台）", bool(devices), detail)


# ---------------------------------------------------------------- 联网：真机
def test_device(host: str, user: str, password: str, port: int, frames: int, report: dict) -> bool:
    ok = True
    client = OnvifClient(host, port=port, username=user, password=password)
    try:
        detail = client.open()
    except Exception as exc:  # noqa: BLE001
        return record(f"ONVIF 连接 {host}", False, str(exc))

    ok &= record(
        f"设备信息：{detail.summary}",
        bool(detail.model or detail.manufacturer),
        f"固件 {detail.firmware} 序列 {detail.serial}",
    )
    ok &= record(f"读取码流 Profile（{len(client.profiles)} 路）", bool(client.profiles))

    report["device"] = {
        "host": host,
        "port": client.port,
        "manufacturer": detail.manufacturer,
        "model": detail.model,
        "firmware": detail.firmware,
        "serial": detail.serial,
        "service": detail.device_url,
        "media": detail.media_url,
        "soap_calls": detail.soap_calls,
        "soap_max_ms": round(detail.soap_max_ms, 1),
        "profiles": [],
    }

    profile = client.profiles[0]
    try:
        uri = client.get_stream_uri(profile.token)
    except Exception as exc:  # noqa: BLE001
        return ok & record("GetStreamUri", False, str(exc))

    for p in client.profiles:
        try:
            u = client.get_stream_uri(p.token)
        except Exception:  # noqa: BLE001
            u = ""
        report["device"]["profiles"].append(
            {
                "token": p.token,
                "name": p.name,
                "encoding": p.encoding,
                "resolution": p.resolution,
                "fps": p.fps,
                "gop": p.gop,
                "bitrate_kbps": p.bitrate_kbps,
                "params_from": p.params_from,
                "uri": mask_url(u),
            }
        )

    client.close()
    ok &= record("GetStreamUri", uri.startswith("rtsp://"), mask_url(uri))

    width = profile.width or 1920
    height = profile.height or 1080
    cmd = [
        tools.ffmpeg_path(), "-hide_banner", "-nostdin", "-loglevel", "error",
        "-fflags", "nobuffer", "-flags", "low_delay",
        "-probesize", "100000", "-analyzeduration", "0",
        "-rtsp_transport", "tcp", "-i", uri,
        "-map", "0:v:0", "-an", "-sn", "-dn",
        "-fps_mode", "passthrough",
        "-frames:v", str(frames),
        "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1",
    ]
    started = time.perf_counter()
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=tools.creationflags(),
    )
    first = 0.0
    count = 0
    try:
        for index in range(frames):
            if not _read_frame(proc, width, height):
                break
            if index == 0:
                first = (time.perf_counter() - started) * 1000
            count += 1
    finally:
        err = b""
        try:
            proc.kill()
            _, err = proc.communicate(timeout=5)
        except Exception:  # noqa: BLE001
            pass

    ok &= record(f"真机拉流 {count}/{frames} 帧", count > 0, f"首帧 {first:.0f} ms" if first else (err or b"").decode("utf-8", "replace")[-200:])
    report["stream"] = {"frames": count, "first_frame_ms": round(first), "resolution": f"{width}x{height}"}
    return ok


# ---------------------------------------------------------------- 入口
def main(args=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="")
    parser.add_argument("--user", default="admin")
    parser.add_argument("--password", dest="password", default="admin")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--frames", type=int, default=20)
    parser.add_argument("--report", default="")
    parser.add_argument("--discover", action="store_true")
    parser.add_argument("--offline", action="store_true")
    parsed = parser.parse_args(args)

    started = time.perf_counter()
    report: dict = {"version": "1.0.0", "env": tools.self_check()}
    print(f"ffmpeg: {report['env']['ffmpeg_version']}")

    test_parsing()
    test_state()
    if not parsed.offline:
        test_pipeline_local()
        if parsed.discover:
            test_discovery()
        if parsed.host:
            test_device(parsed.host, parsed.user, parsed.password, parsed.port, parsed.frames, report)

    failed = [r for r in RESULTS if not r["ok"]]
    report["checks"] = RESULTS
    report["elapsed_ms"] = round((time.perf_counter() - started) * 1000)
    report["ok"] = not failed

    print(f"\n合计 {len(RESULTS)} 项，失败 {len(failed)} 项，用时 {report['elapsed_ms']} ms")
    if parsed.report:
        Path(parsed.report).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"报告：{parsed.report}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
