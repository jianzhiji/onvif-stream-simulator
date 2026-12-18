"""WS-Discovery：扫描局域网 ONVIF 设备。

为什么不猜端口：实测同一网段 13 台设备，设备服务端口分布在 80 / 81 / 8080 / 2000，
只能从 ProbeMatch 的 XAddrs 里取。猜 80 端口会直接 404。

实现要点：
- 组播 239.255.255.250:3702 连发 3 轮 Probe（UDP 会丢包，单发命中率不够）。
- 收包窗口内持续收，按 EndpointReference/XAddrs 去重。
- 只取第一个 IPv4 的 http(s) XAddr，跳过 IPv6 字面量（Windows 上大概率不可达）。
"""

from __future__ import annotations

import logging
import socket
import time
import uuid
import xml.etree.ElementTree as ET
from typing import Callable, Dict, List, Optional

from .models import DeviceInfo

log = logging.getLogger("onvif.discovery")

MULTICAST_ADDR = "239.255.255.250"
MULTICAST_PORT = 3702

NS = {
    "s": "http://www.w3.org/2003/05/soap-envelope",
    "a": "http://schemas.xmlsoap.org/ws/2004/08/addressing",
    "d": "http://schemas.xmlsoap.org/ws/2005/04/discovery",
    "dn": "http://www.onvif.org/ver10/network/wsdl",
}

PROBE_TEMPLATE = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope"'
    ' xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing"'
    ' xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery"'
    ' xmlns:dn="http://www.onvif.org/ver10/network/wsdl">'
    "<e:Header>"
    "<w:MessageID>uuid:{message_id}</w:MessageID>"
    '<w:To e:mustUnderstand="true">urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>'
    '<w:Action e:mustUnderstand="true">'
    "http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action>"
    "</e:Header>"
    "<e:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></e:Body>"
    "</e:Envelope>"
)


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _find_text(root: ET.Element, name: str) -> str:
    for node in root.iter():
        if _local(node.tag) == name:
            return (node.text or "").strip()
    return ""


def _parse_scopes(text: str) -> Dict[str, str]:
    """把 onvif://www.onvif.org/name/xxx 之类的 scope 拆成字典。"""
    result: Dict[str, str] = {}
    for token in (text or "").split():
        if not token.startswith("onvif://"):
            continue
        path = token[len("onvif://") :]
        parts = [p for p in path.split("/") if p]
        if len(parts) < 3:
            continue
        key = parts[1]
        value = "/".join(parts[2:])
        result.setdefault(key, value)
    return result


def _pick_xaddr(raw: str) -> str:
    for token in (raw or "").split():
        if token.startswith("http://") or token.startswith("https://"):
            host = token.split("://", 1)[1].split("/", 1)[0]
            if "[" in host:  # IPv6 字面量，Windows 上基本连不通，跳过
                continue
            return token
    return ""


def _parse_match(payload: bytes, sender_ip: str) -> Optional[DeviceInfo]:
    try:
        root = ET.fromstring(payload)
    except ET.ParseError:
        return None

    xaddr = _pick_xaddr(_find_text(root, "XAddrs"))
    endpoint = _find_text(root, "Address")
    types = _find_text(root, "Types")
    scopes_raw = _find_text(root, "Scopes")
    scopes = _parse_scopes(scopes_raw)

    ip = sender_ip
    if xaddr:
        host = xaddr.split("://", 1)[1].split("/", 1)[0]
        ip = host.rsplit(":", 1)[0] if ":" in host else host

    return DeviceInfo(
        ip=ip,
        xaddr=xaddr,
        endpoint=endpoint,
        name=scopes.get("name", ""),
        hardware=scopes.get("hardware", ""),
        location="/".join(
            v for k, v in sorted(scopes.items()) if k in ("location",) and v
        ),
        types=types,
        origin="discovery",
    )


def discover(
    timeout: float = 4.0,
    rounds: int = 3,
    round_interval: float = 0.35,
    on_found: Optional[Callable[[DeviceInfo], None]] = None,
    cancel: Optional[Callable[[], bool]] = None,
) -> List[DeviceInfo]:
    """扫描在线设备。阻塞调用，请放在工作线程里跑。"""
    found: Dict[str, DeviceInfo] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(0.4)
        sock.bind(("", 0))

        started = time.perf_counter()
        sent = 0
        for index in range(max(1, rounds)):
            message_id = str(uuid.uuid4())
            payload = PROBE_TEMPLATE.format(message_id=message_id).encode("utf-8")
            try:
                sock.sendto(payload, (MULTICAST_ADDR, MULTICAST_PORT))
                sent += 1
            except OSError as exc:
                log.warning("发送 Probe 失败：%s", exc)
                break
            # 轮次之间稍等，设备回包通常在第一轮后就开始到
            round_deadline = time.perf_counter() + (
                round_interval if index < rounds - 1 else 0.0
            )
            while time.perf_counter() < round_deadline:
                if cancel is not None and cancel():
                    return list(found.values())
                _drain(sock, found, on_found)

        while time.perf_counter() - started < timeout:
            if cancel is not None and cancel():
                break
            _drain(sock, found, on_found)
    except OSError as exc:
        log.warning("WS-Discovery 失败：%s", exc)
    finally:
        sock.close()

    log.info("发现 %d 台设备（发出 %d 轮 Probe）", len(found), sent)
    return sorted(found.values(), key=lambda d: tuple(int(x) for x in d.ip.split(".") if x.isdigit()))


def _drain(sock: socket.socket, found: Dict[str, DeviceInfo], on_found) -> None:
    try:
        payload, addr = sock.recvfrom(65535)
    except socket.timeout:
        return
    except OSError:
        return
    info = _parse_match(payload, addr[0])
    if info is None or not info.xaddr:
        return
    key = info.key()
    if key in found:
        return
    found[key] = info
    if on_found is not None:
        on_found(info)
