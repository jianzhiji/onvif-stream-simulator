"""ONVIF 客户端（Device + Media 两个服务）。

不依赖 onvif-zeep：SOAP 报文手写，WS-Security UsernameToken digest 用 hashlib 算，
XML 用标准库解析。传输层逻辑来自同目录下「相机协议侧边栏获取参数工具」里已经
打过实机的实现，这里升级为：多 Profile、视频编码参数、GetStreamUri、端口自动探测。

三个必须保留的回退（都是实测遇到的厂商行为）：
1. 服务端口不能猜 → 用 WS-Discovery 的 XAddrs；手动添加时逐端口探测。
2. 相机时钟错乱 → 先 GetSystemDateAndTime 求偏移，再签 Created。
3. GetVideoEncoderConfigurations 不支持（实测 192.168.1.92 返回 400）→ 回退
   GetProfiles 里内嵌的 VideoEncoderConfiguration。
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import re
import socket
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit, urlunsplit

import requests

from .models import DeviceDetail, DeviceInfo, StreamProfile, parse_port

log = logging.getLogger("onvif.client")

NS_S = "http://www.w3.org/2003/05/soap-envelope"
NS_TDS = "http://www.onvif.org/ver10/device/wsdl"
NS_TRT = "http://www.onvif.org/ver10/media/wsdl"
NS_TT = "http://www.onvif.org/ver10/schema"
NS_WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
NS_WSU = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"

# 手动添加时依次尝试的 ONVIF 端口（先 TCP 探活，不通的很快跳过）
PORT_CANDIDATES = (80, 81, 8080, 8000, 8081, 2000, 2020, 8888)

ENVELOPE = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    f'<s:Envelope xmlns:s="{NS_S}" xmlns:tds="{NS_TDS}" '
    f'xmlns:trt="{NS_TRT}" xmlns:tt="{NS_TT}">'
    "<s:Header>{header}</s:Header><s:Body>{body}</s:Body></s:Envelope>"
)


class OnvifError(RuntimeError):
    """带人话描述的 ONVIF 错误。"""


@dataclass
class OnvifTiming:
    calls: int = 0
    last_ms: float = 0.0
    max_ms: float = 0.0
    total_ms: float = 0.0

    @property
    def avg_ms(self) -> float:
        return self.total_ms / self.calls if self.calls else 0.0


# ---------------------------------------------------------------- XML 工具
def _local(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _first(el: Optional[ET.Element], name: str) -> Optional[ET.Element]:
    """按本地名递归找第一个同名节点，忽略各厂商命名空间前缀差异。"""
    if el is None:
        return None
    for node in el.iter():
        if _local(node.tag) == name:
            return node
    return None


def _all(el: Optional[ET.Element], name: str) -> List[ET.Element]:
    if el is None:
        return []
    return [n for n in el.iter() if _local(n.tag) == name]


def _text(el: Optional[ET.Element], name: str) -> str:
    node = _first(el, name)
    if node is None or node.text is None:
        return ""
    return node.text.strip()


def _number(text: str, default: float = 0.0) -> float:
    raw = (text or "").strip()
    if not raw:
        return default
    if raw.startswith("PT") or raw.startswith("P"):  # xs:duration
        body = raw[2:] if raw.startswith("PT") else raw[1:]
        raw = body[:-1] if body.endswith("S") else body
    try:
        return float(raw)
    except ValueError:
        return default


def _escape(text: str) -> str:
    return (
        (text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def port_alive(host: str, port: int, timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def mask_url(url: str) -> str:
    """rtsp://admin:pass@ip/path → rtsp://admin:****@ip/path，用于界面展示。"""
    if not url:
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    if not parts.password:
        return url
    netloc = parts.netloc.replace(f":{parts.password}@", ":****@", 1)
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


class OnvifClient:
    """一台相机的 ONVIF 会话。线程内使用；不要跨线程共享。"""

    def __init__(
        self,
        host: str,
        port: int = 0,
        username: str = "admin",
        password: str = "admin",
        xaddr: str = "",
        timeout: float = 4.0,
        transport_hint: str = "http",
    ) -> None:
        self.host = (host or "").strip()
        self.port = int(port or 0)
        self.username = username or "admin"
        self.password = password or "admin"
        self.xaddr = (xaddr or "").strip()
        self.timeout = float(timeout)
        self.transport_hint = transport_hint or "http"

        self.device_url = ""
        self.media_url = ""
        self.detail = DeviceDetail()
        self.timing = OnvifTiming()
        self.profiles: List[StreamProfile] = []

        self._session: Optional[requests.Session] = None
        self._time_offset = 0.0
        self._tried: List[str] = []

    # ------------------------------------------------------------------ 连接
    @classmethod
    def from_device(cls, device: DeviceInfo, username: str, password: str, **kwargs) -> "OnvifClient":
        return cls(
            host=device.ip,
            port=device.port,
            username=username,
            password=password,
            xaddr=device.xaddr,
            **kwargs,
        )

    def open(self) -> DeviceDetail:
        """建立会话：定位服务地址 → 时间同步 → 设备信息 → 能力 → Profiles。"""
        if not self.host:
            raise OnvifError("请先填写设备 IP 地址")

        self._session = requests.Session()
        self._session.headers.update({"Connection": "keep-alive"})

        self._locate_device_url()
        self.detail.device_url = self.device_url

        self._sync_time()

        self._read_device_information()
        self._read_capabilities()
        self.profiles = self._read_profiles()
        if not self.profiles:
            raise OnvifError("设备未返回媒体 Profile，无法定位视频源（可能未开通 Media 服务）")
        return self.detail

    def close(self) -> None:
        if self._session is not None:
            try:
                self._session.close()
            finally:
                self._session = None

    def __enter__(self) -> "OnvifClient":
        self.open()
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # ------------------------------------------------------------------ 地址
    def _locate_device_url(self) -> None:
        if self.xaddr:
            self.device_url = self.xaddr
            self.port = parse_port(self.xaddr)
            if self._probe_url(self.device_url):
                return
            self._tried.append(f"{self.xaddr} ×")
            log.info("XAddrs 不可用，回退端口探测：%s", self.xaddr)

        ports: List[int] = []
        if self.port:
            ports.append(self.port)
        for candidate in PORT_CANDIDATES:
            if candidate not in ports:
                ports.append(candidate)

        for index, port in enumerate(ports):
            if index > 0 and not port_alive(self.host, port):
                self._tried.append(f"{port}×")
                continue
            url = f"{self.transport_hint}://{self.host}:{port}/onvif/device_service"
            if self._probe_url(url):
                self.device_url = url
                self.port = port
                self._tried.append(f"{port}✓")
                return
            self._tried.append(f"{port}×")

        tried = "、".join(self._tried) or "无"
        raise OnvifError(
            f"未找到 ONVIF 服务（已尝试 {tried}）。"
            "请确认设备已开启 ONVIF、端口正确，或改用「扫描」发现的设备条目。"
        )

    def _probe_url(self, url: str) -> bool:
        """用免认证的 GetSystemDateAndTime 判断该地址是不是 ONVIF 设备服务。"""
        body = "<tds:GetSystemDateAndTime/>"
        try:
            root = self._post(url, NS_TDS + "/GetSystemDateAndTime", body, secure=False, retry=False)
        except OnvifError:
            return False
        body_node = _first(root, "Body")
        return body_node is not None and _first(body_node, "Fault") is None

    def _sync_time(self) -> None:
        """相机时钟偏差会让 WS-Security 的 Created 超期（401），先求偏移。"""
        body = "<tds:GetSystemDateAndTime/>"
        try:
            root = self._post(
                self.device_url, NS_TDS + "/GetSystemDateAndTime", body, secure=False
            )
        except OnvifError:
            return
        utc = _first(root, "UTCDateTime")
        if utc is None:
            utc = _first(root, "LocalDateTime")
        if utc is None:
            return
        try:
            year = int(_text(utc, "Year") or 0)
            month = int(_text(utc, "Month") or 1)
            day = int(_text(utc, "Day") or 1)
            hour = int(_text(utc, "Hour") or 0)
            minute = int(_text(utc, "Minute") or 0)
            second = int(_text(utc, "Second") or 0)
        except ValueError:
            return
        if year < 2000:
            return
        try:
            device_dt = datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)
        except ValueError:
            return
        self._time_offset = (device_dt - datetime.now(timezone.utc)).total_seconds()
        if abs(self._time_offset) > 30:
            log.info("相机时钟偏差 %.0f 秒，已按设备时间签名", self._time_offset)

    # ------------------------------------------------------------------ SOAP
    def _security_header(self) -> str:
        nonce = os.urandom(16)
        created = datetime.now(timezone.utc) + timedelta(seconds=self._time_offset)
        stamp = created.strftime("%Y-%m-%dT%H:%M:%S.") + f"{created.microsecond // 1000:03d}Z"
        digest = base64.b64encode(
            hashlib.sha1(nonce + stamp.encode() + self.password.encode()).digest()
        ).decode()
        return (
            f'<wsse:Security xmlns:wsse="{NS_WSSE}" xmlns:wsu="{NS_WSU}" s:mustUnderstand="1">'
            "<wsse:UsernameToken>"
            f"<wsse:Username>{_escape(self.username)}</wsse:Username>"
            '<wsse:Password Type="http://docs.oasis-open.org/wss/2004/01/'
            'oasis-200401-wss-username-token-profile-1.0#PasswordDigest">'
            f"{digest}</wsse:Password>"
            '<wsse:Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/'
            'oasis-200401-wss-soap-message-security-1.0#Base64Binary">'
            f"{base64.b64encode(nonce).decode()}</wsse:Nonce>"
            f"<wsu:Created>{stamp}</wsu:Created>"
            "</wsse:UsernameToken></wsse:Security>"
        )

    def _post(
        self,
        url: str,
        action: str,
        body: str,
        secure: bool = True,
        retry: bool = True,
        tolerate_fault: bool = False,
    ) -> ET.Element:
        if self._session is None:
            raise OnvifError("ONVIF 会话未建立")

        header = self._security_header() if secure else ""
        payload = ENVELOPE.format(header=header, body=body).encode("utf-8")
        headers = {"Content-Type": f'application/soap+xml; charset=utf-8; action="{action}"'}
        timeout = max(self.timeout, 3.0)

        started = time.perf_counter()
        try:
            resp = self._session.post(url, data=payload, headers=headers, timeout=timeout)
        except requests.RequestException as exc:
            raise OnvifError(f"请求 {url} 失败：{exc}") from exc
        finally:
            self._record(time.perf_counter() - started)

        if resp.status_code == 401 and retry:
            # 少数国产机只认 HTTP Digest：带 auth 再发一次
            try:
                started = time.perf_counter()
                resp = self._session.post(
                    url,
                    data=payload,
                    headers=headers,
                    auth=requests.auth.HTTPDigestAuth(self.username, self.password),
                    timeout=timeout,
                )
            except requests.RequestException as exc:
                raise OnvifError(f"请求 {url} 失败：{exc}") from exc
            finally:
                self._record(time.perf_counter() - started)
            if resp.status_code == 401:
                raise OnvifError("认证失败：请检查 ONVIF 账号密码，或该账号未开放 Media 权限")

        if resp.status_code >= 400 and not resp.content:
            raise OnvifError(self._explain_http(resp.status_code, url))

        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError as exc:
            if resp.status_code >= 400:
                raise OnvifError(self._explain_http(resp.status_code, url)) from exc
            raise OnvifError("设备返回的不是合法 XML，该端口可能不是 ONVIF 服务") from exc

        fault = _first(root, "Fault")
        if fault is not None:
            if tolerate_fault:
                return root
            raise OnvifError(self._explain_fault(fault))
        return root

    def _record(self, seconds: float) -> None:
        ms = seconds * 1000.0
        self.timing.calls += 1
        self.timing.last_ms = ms
        self.timing.total_ms += ms
        self.timing.max_ms = max(self.timing.max_ms, ms)
        self.detail.soap_calls = self.timing.calls
        self.detail.soap_last_ms = ms
        self.detail.soap_max_ms = self.timing.max_ms

    @staticmethod
    def _explain_http(status: int, url: str) -> str:
        if status == 401:
            return "认证失败（HTTP 401）：账号或密码不正确"
        if status == 403:
            return "无访问权限（HTTP 403）：该账号没有 ONVIF 权限"
        if status == 404:
            return f"该地址不是 ONVIF 服务（HTTP 404）：{url}"
        if status == 405:
            return "设备拒绝 POST 请求（HTTP 405）：可能不是 ONVIF 端口"
        if status >= 500:
            return f"设备内部错误（HTTP {status}）"
        return f"HTTP {status}：{url}"

    @staticmethod
    def _explain_fault(fault: ET.Element) -> str:
        reason = _text(fault, "Text") or _text(fault, "faultstring") or "未知错误"
        codes = " ".join(
            (node.text or "").strip()
            for node in fault.iter()
            if _local(node.tag) in ("Value", "Subcode") and (node.text or "").strip()
        )
        joined = f"{reason} {codes}"
        if "NotAuthorized" in joined or "Not Authorized" in joined:
            return f"认证失败或无权限：{reason}"
        if "ActionNotSupported" in joined or "ActionNotImplemented" in joined:
            return f"设备固件不支持该接口：{reason}"
        if "InvalidArgVal" in joined:
            return f"参数不被设备接受：{reason}"
        return f"{reason}{' / ' + codes if codes else ''}".strip()

    # ------------------------------------------------------------------ 读取
    def _read_device_information(self) -> None:
        body = "<tds:GetDeviceInformation/>"
        try:
            root = self._post(self.device_url, NS_TDS + "/GetDeviceInformation", body)
        except OnvifError as exc:
            self.detail.errors.append(f"设备信息：{exc}")
            return
        self.detail.manufacturer = _text(root, "Manufacturer")
        self.detail.model = _text(root, "Model")
        self.detail.firmware = _text(root, "FirmwareVersion")
        self.detail.serial = _text(root, "SerialNumber")
        self.detail.hardware_id = _text(root, "HardwareId")

    def _read_capabilities(self) -> None:
        body = "<tds:GetCapabilities><tds:Category>All</tds:Category></tds:GetCapabilities>"
        media_addr = ""
        try:
            root = self._post(self.device_url, NS_TDS + "/GetCapabilities", body)
            media_addr = _text(_first(root, "Media"), "XAddr")
        except OnvifError as exc:
            self.detail.errors.append(f"能力查询：{exc}")

        if not media_addr:
            # 兜底：按设备服务地址推 Media 服务
            base = self.device_url.rsplit("/onvif/", 1)[0]
            media_addr = f"{base}/onvif/media_service"
            self.detail.errors.append("能力未声明 Media 服务，按固定路径尝试")

        self.media_url = media_addr
        self.detail.media_url = media_addr
        self.detail.media_ok = True

    def _read_profiles(self) -> List[StreamProfile]:
        body = "<trt:GetProfiles/>"
        root = self._post(self.media_url, NS_TRT + "/GetProfiles", body)

        encoder_map = self._read_encoder_configs()
        profiles: List[StreamProfile] = []
        for node in _all(root, "Profiles"):
            token = node.get("token") or ""
            profile = self._profile_from_element(node, token)
            override = encoder_map.get(token)
            if override is not None:
                # GetVideoEncoderConfigurations 的信息更权威（含 GovLength 等）
                override.name = profile.name or override.name
                override.audio = profile.audio or override.audio
                override.params_from = "encoder"
                profile = override
            profiles.append(profile)
        return profiles

    def _profile_from_element(self, node: ET.Element, token: str) -> StreamProfile:
        enc = _first(node, "VideoEncoderConfiguration")
        h264 = _first(enc, "H264")
        audio_enc = _first(node, "AudioEncoderConfiguration")
        width = int(_number(_text(_first(enc, "Resolution"), "Width")))
        height = int(_number(_text(_first(enc, "Resolution"), "Height")))
        fps = _number(_text(_first(enc, "RateControl"), "FrameRateLimit"))
        if fps <= 0:
            fps = _number(_text(_first(enc, "RateControl"), "FrameRate"))
        return StreamProfile(
            token=token,
            name=_text(node, "Name"),
            encoding=_text(enc, "Encoding"),
            width=width,
            height=height,
            fps=fps,
            gop=int(_number(_text(h264, "GovLength"))),
            bitrate_kbps=int(_number(_text(_first(enc, "RateControl"), "BitrateLimit"))),
            h264_profile=_text(h264, "H264Profile"),
            quality=_number(_text(enc, "Quality")),
            audio=_text(audio_enc, "Encoding"),
            params_from="profile",
        )

    def _read_encoder_configs(self) -> Dict[str, StreamProfile]:
        """GetVideoEncoderConfigurations；不支持时返回空字典（调用方回退 Profile 内嵌）。"""
        body = "<trt:GetVideoEncoderConfigurations/>"
        try:
            root = self._post(
                self.media_url,
                NS_TRT + "/GetVideoEncoderConfigurations",
                body,
                tolerate_fault=True,
            )
        except OnvifError as exc:
            log.info("GetVideoEncoderConfigurations 不可用：%s", exc)
            return {}

        result: Dict[str, StreamProfile] = {}
        for node in _all(root, "Configurations"):
            token = node.get("token") or ""
            if not token:
                continue
            h264 = _first(node, "H264")
            resolution = _first(node, "Resolution")
            rate = _first(node, "RateControl")
            result[token] = StreamProfile(
                token=token,
                name=_text(node, "Name"),
                encoding=_text(node, "Encoding"),
                width=int(_number(_text(resolution, "Width"))),
                height=int(_number(_text(resolution, "Height"))),
                fps=_number(_text(rate, "FrameRateLimit")),
                gop=int(_number(_text(h264, "GovLength"))),
                bitrate_kbps=int(_number(_text(rate, "BitrateLimit"))),
                h264_profile=_text(h264, "H264Profile"),
                quality=_number(_text(node, "Quality")),
                params_from="encoder",
            )
        return result

    def get_stream_uri(self, profile_token: str) -> str:
        body = (
            "<trt:GetStreamUri>"
            "<trt:StreamSetup>"
            f"<tt:Stream>RTP-Unicast</tt:Stream>"
            f"<tt:Transport><tt:Protocol>RTSP</tt:Protocol></tt:Transport>"
            "</trt:StreamSetup>"
            f"<trt:ProfileToken>{_escape(profile_token)}</trt:ProfileToken>"
            "</trt:GetStreamUri>"
        )
        root = self._post(self.media_url, NS_TRT + "/GetStreamUri", body)
        uri = _text(_first(root, "StreamUri"), "Uri") or _text(root, "Uri")
        if not uri:
            raise OnvifError("设备未返回 RTSP 地址（GetStreamUri 无 Uri 字段）")
        return self._with_credentials(uri)

    def _with_credentials(self, uri: str) -> str:
        """GetStreamUri 一般不带账号密码，这里补上（密码里的 @ : / 必须转义）。"""
        try:
            parts = urlsplit(uri)
        except ValueError:
            return uri
        if "@" in parts.netloc:
            return uri
        user = quote(self.username, safe="")
        pwd = quote(self.password, safe="")
        netloc = f"{user}:{pwd}@{parts.netloc}"
        return urlunsplit((parts.scheme or "rtsp", netloc, parts.path, parts.query, parts.fragment))

    # ------------------------------------------------------------------ 工具
    def profile_by_token(self, token: str) -> Optional[StreamProfile]:
        for profile in self.profiles:
            if profile.token == token:
                return profile
        return self.profiles[0] if self.profiles else None

    def device_time_text(self) -> str:
        try:
            body = "<tds:GetSystemDateAndTime/>"
            root = self._post(
                self.device_url, NS_TDS + "/GetSystemDateAndTime", body, secure=False
            )
            utc = _first(root, "UTCDateTime")
            if utc is None:
                return ""
            parts = [
                _text(utc, "Year"),
                _text(utc, "Month").zfill(2),
                _text(utc, "Day").zfill(2),
            ]
            clock = [
                _text(utc, "Hour").zfill(2),
                _text(utc, "Minute").zfill(2),
                _text(utc, "Second").zfill(2),
            ]
            return f"{'-'.join(parts)} {'-'.join(clock)} UTC"
        except OnvifError:
            return ""


def ping_rtt(host: str, port: int, timeout: float = 2.0) -> float:
    """到相机服务端口的 TCP 建连耗时（ms），失败返回 -1。"""
    if not host or not port:
        return -1.0
    started = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return (time.perf_counter() - started) * 1000.0
    except OSError:
        return -1.0


_IP_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")


def looks_like_ip(text: str) -> bool:
    return bool(_IP_RE.match((text or "").strip()))
