"""通用控件：状态胶囊、参数卡、设备卡片、可折叠分组、视频显示区、迷你曲线。

沿用「NDI 扫描连接拉流显示模拟器」的控件实现，去掉 NDI 相关逻辑，
把源卡片换成 ONVIF 设备卡片，并补上可折叠分组与 sparkline。
"""

from __future__ import annotations

import time
from collections import deque
from typing import Deque, List, Optional

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.models import DeviceInfo

from . import theme


# ---------------------------------------------------------------- 字体工具
def mono_font(pixel: int, bold: bool = False) -> QFont:
    font = QFont()
    font.setFamilies(theme.MONO_FAMILIES)
    font.setPixelSize(pixel)
    font.setBold(bold)
    return font


def ui_font(pixel: int, bold: bool = False) -> QFont:
    font = QFont()
    font.setFamilies(theme.UI_FAMILIES)
    font.setPixelSize(pixel)
    font.setBold(bold)
    return font


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


# ---------------------------------------------------------------- 状态胶囊
class Pill(QLabel):
    """右上角状态胶囊：idle / live / busy / err。"""

    def __init__(self, text: str = "未连接", state: str = "idle", parent=None) -> None:
        super().__init__(text, parent)
        self.setObjectName("Pill")
        self.setProperty("state", state)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_state(self, state: str, text: Optional[str] = None) -> None:
        if text is not None:
            self.setText(text)
        if self.property("state") != state:
            self.setProperty("state", state)
            _repolish(self)


# ---------------------------------------------------------------- 参数卡
class MetricCard(QFrame):
    """侧边栏的一张小参数卡：名称 + 数值 + 单位/说明。"""

    def __init__(self, name: str, hint: str = "", mono: bool = True, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("MetricCard")
        self.setProperty("state", "idle")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(46)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(9, 4, 9, 5)
        layout.setSpacing(0)

        self._name = QLabel(name)
        self._name.setObjectName("MetricName")
        self._value = QLabel("—")
        self._value.setObjectName("MetricValue")
        self._value.setFont(mono_font(14, bold=True) if mono else ui_font(13, bold=True))
        self._hint = QLabel(hint)
        self._hint.setObjectName("MetricHint")
        self._hint.setVisible(bool(hint))

        layout.addWidget(self._name)
        layout.addWidget(self._value)
        layout.addWidget(self._hint)

    def set_value(self, value: str, state: str = "idle", hint: Optional[str] = None) -> None:
        if self._value.text() != value:
            self._value.setText(value)
        if hint is not None and self._hint.text() != hint:
            self._hint.setText(hint)
            self._hint.setVisible(bool(hint))
        if self.property("state") != state:
            self.setProperty("state", state)
            _repolish(self)


# ---------------------------------------------------------------- 可折叠分组
class Section(QFrame):
    """标题 + 内容区，可折叠。标题行左侧有一根主色竖条。"""

    def __init__(self, title: str, parent=None) -> None:
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(7)

        self._head = QFrame()
        self._head.setCursor(Qt.CursorShape.PointingHandCursor)
        head_layout = QHBoxLayout(self._head)
        head_layout.setContentsMargins(0, 0, 0, 0)
        head_layout.setSpacing(7)

        bar = QFrame()
        bar.setFixedSize(3, 12)
        bar.setStyleSheet(f"background: {theme.ACCENT}; border-radius: 1px;")

        self._title = QLabel(title.upper())
        self._title.setObjectName("SectionTitle")
        self._meta = QLabel("")
        self._meta.setObjectName("SectionCount")
        self._meta.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self._arrow = QLabel("▾")
        self._arrow.setStyleSheet(f"color: {theme.DIM}; font-size: 11px;")

        head_layout.addWidget(bar)
        head_layout.addWidget(self._title)
        head_layout.addStretch(1)
        head_layout.addWidget(self._meta)
        head_layout.addWidget(self._arrow)

        self.body = QWidget()
        self.body.setObjectName("SectionBody")
        self._body_layout = QVBoxLayout(self.body)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(7)

        outer.addWidget(self._head)
        outer.addWidget(self.body)

        self._head.mousePressEvent = self._toggle  # type: ignore[method-assign]

    def add(self, widget: QWidget) -> None:
        self._body_layout.addWidget(widget)

    def add_layout(self, layout) -> None:
        self._body_layout.addLayout(layout)

    def set_meta(self, text: str) -> None:
        self._meta.setText(text)

    def _toggle(self, event) -> None:  # noqa: ANN001
        self.body.setVisible(not self.body.isVisible())
        self._arrow.setText("▸" if not self.body.isVisible() else "▾")


# ---------------------------------------------------------------- 设备卡片
class DeviceCard(QFrame):
    """设备列表中的一行。"""

    clicked = Signal(object)        # DeviceInfo
    doubleClicked = Signal(object)  # DeviceInfo

    def __init__(self, info: DeviceInfo, active: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.info = info
        self.setObjectName("SourceCard")
        self.setProperty("state", "active" if active else "idle")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"{info.display_name}\n{info.xaddr or info.ip}")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 7, 10, 7)
        layout.setSpacing(9)

        self._dot = QLabel()
        self._dot.setObjectName("Dot")
        self._dot.setFixedSize(8, 8)
        self._dot.setProperty("state", "live" if active else "idle")

        text_box = QVBoxLayout()
        text_box.setContentsMargins(0, 0, 0, 0)
        text_box.setSpacing(1)

        self._name = QLabel(info.display_name)
        self._name.setObjectName("SourceName")
        self._name.setFont(ui_font(12, bold=True))
        self._name.setMinimumWidth(0)
        self._name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        detail = info.address if info.port else info.ip
        if info.origin == "manual":
            detail = f"手动添加 · {detail}"
        elif info.hardware and info.display_name != info.hardware:
            detail = f"{detail} · {info.hardware}"
        self._subtitle = detail
        self._sub = QLabel(detail)
        self._sub.setObjectName("SourceUrl")
        self._sub.setMinimumWidth(0)
        self._sub.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        text_box.addWidget(self._name)
        text_box.addWidget(self._sub)

        self._tag = QLabel("已选" if active else "")
        self._tag.setObjectName("SourceNote")

        layout.addWidget(self._dot)
        layout.addLayout(text_box, 1)
        layout.addWidget(self._tag)

    def set_active(self, active: bool) -> None:
        self.setProperty("state", "active" if active else "idle")
        self._dot.setProperty("state", "live" if active else "idle")
        self._tag.setText("已选" if active else "")
        _repolish(self)
        _repolish(self._dot)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.info)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.doubleClicked.emit(self.info)
        super().mouseDoubleClickEvent(event)


# ---------------------------------------------------------------- 键值行
class KeyRow(QWidget):
    """InfoBox 里的一行：左键右值，值可省略。"""

    def __init__(self, key: str, value: str = "—", mono: bool = False, parent=None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 1, 0, 1)
        layout.setSpacing(8)

        self._key = QLabel(key)
        self._key.setObjectName("InfoKey")
        self._key.setFixedWidth(74)

        self._value = QLabel(value)
        self._value.setObjectName("InfoValue")
        self._value.setFont(mono_font(11) if mono else ui_font(11))
        self._value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._value.setMinimumWidth(0)
        self._value.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._value.setToolTip(value)

        layout.addWidget(self._key)
        layout.addWidget(self._value, 1)

    def set_value(self, text: str, color: Optional[str] = None) -> None:
        text = text or "—"
        if self._value.text() != text:
            self._value.setText(text)
            self._value.setToolTip(text)
        self._value.setStyleSheet(f"color: {color};" if color else "")


# ---------------------------------------------------------------- 视频区
class VideoView(QWidget):
    """视频显示：等比 letterbox + 无信号占位 + HUD 叠加。"""

    doubleClicked = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(480, 270)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

        self._image: Optional[QImage] = None
        self._title = "未连接相机"
        self._subtitle = "在左侧选择一台 ONVIF 设备，然后点击「连接」开始拉流"
        self._source_text = ""
        self._spec_text = ""
        self._foot_text = ""
        self._live = False
        self._state = "idle"
        self._smooth = True
        self._fit = True
        self._flash = ""
        self.paint_ms = 0.0

        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.setInterval(1800)
        self._flash_timer.timeout.connect(self._clear_flash)

    # -------------------------------------------------------------- 数据接口
    def set_frame(self, image: QImage) -> None:
        self._image = image
        self._title = ""
        self._subtitle = ""
        self.update()

    def clear(self, title: str, subtitle: str = "") -> None:
        self._image = None
        self._title = title
        self._subtitle = subtitle
        self._source_text = ""
        self._spec_text = ""
        self._foot_text = ""
        self._live = False
        self.update()

    def set_overlay(self, source: str, spec: str, foot: str = "", live: bool = False) -> None:
        self._source_text = source
        self._spec_text = spec
        self._foot_text = foot
        self._live = live
        self.update()

    def set_state(self, state: str) -> None:
        if state != self._state:
            self._state = state
            self.update()

    def flash(self, text: str) -> None:
        self._flash = text
        if text:
            self._flash_timer.start()
        else:
            self._flash_timer.stop()
        self.update()

    def _clear_flash(self) -> None:
        self._flash = ""
        self.update()

    def set_smooth(self, smooth: bool) -> None:
        self._smooth = bool(smooth)
        self.update()

    def set_fit(self, fit: bool) -> None:
        self._fit = bool(fit)
        self.update()

    # -------------------------------------------------------------- 事件
    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.doubleClicked.emit()
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        menu = QMenu(self)
        fit_action = menu.addAction("适应窗口")
        fit_action.setCheckable(True)
        fit_action.setChecked(self._fit)
        full_action = menu.addAction("原始像素 (1:1)")
        full_action.setCheckable(True)
        full_action.setChecked(not self._fit)
        menu.addSeparator()
        smooth_action = menu.addAction("平滑缩放")
        smooth_action.setCheckable(True)
        smooth_action.setChecked(self._smooth)

        chosen = menu.exec(event.globalPos())
        if chosen is fit_action:
            self.set_fit(True)
        elif chosen is full_action:
            self.set_fit(False)
        elif chosen is smooth_action:
            self.set_smooth(smooth_action.isChecked())

    # -------------------------------------------------------------- 绘制
    def paintEvent(self, event) -> None:  # noqa: N802
        started = time.perf_counter()
        painter = QPainter(self)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing, True
        )
        outer = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(outer, 11, 11)
        painter.fillPath(path, QColor(theme.STAGE_BG))
        painter.setClipPath(path)

        if self._image is not None and not self._image.isNull():
            target = self._target_rect(self._image.size())
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self._smooth)
            painter.drawImage(target, self._image)
        else:
            self._paint_placeholder(painter)

        if self._state == "stalled" and self._image is not None:
            painter.fillPath(path, QColor(5, 8, 12, 150))
            painter.setPen(QColor(theme.WARN))
            painter.setFont(ui_font(20, bold=True))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "无信号")
            painter.setPen(QColor(theme.MUTED))
            painter.setFont(ui_font(12))
            painter.drawText(
                self.rect().adjusted(0, 46, 0, 0),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                "正在等待画面数据…",
            )

        self._paint_hud(painter)
        if self._flash:
            self._paint_flash(painter)
        painter.end()
        self.paint_ms = self.paint_ms * 0.85 + (time.perf_counter() - started) * 1000 * 0.15

    def _target_rect(self, size: QSize) -> QRectF:
        view = QRectF(self.rect())
        if not self._fit:
            target = QRectF(0, 0, size.width(), size.height())
            target.moveCenter(view.center())
            return target
        scale = min(view.width() / size.width(), view.height() / size.height())
        width = max(1.0, size.width() * scale)
        height = max(1.0, size.height() * scale)
        target = QRectF(0, 0, width, height)
        target.moveCenter(view.center())
        return target

    def _paint_placeholder(self, painter: QPainter) -> None:
        rect = QRectF(self.rect()).adjusted(28, 28, -28, -28)
        pen = QPen(QColor("#243040"), 1.4, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        box = QPainterPath()
        box.addRoundedRect(rect, 12, 12)
        painter.drawPath(box)

        center = rect.center()
        radius = 34.0
        painter.setPen(QPen(QColor("#2c3a4b"), 2.0))
        painter.setBrush(QColor("#0d131c"))
        painter.drawEllipse(center, radius, radius)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.MUTED))
        triangle = QPainterPath()
        triangle.moveTo(center.x() - 9, center.y() - 13)
        triangle.lineTo(center.x() + 15, center.y())
        triangle.lineTo(center.x() - 9, center.y() + 13)
        triangle.closeSubpath()
        painter.drawPath(triangle)

        if self._title:
            painter.setPen(QColor(theme.TEXT_DIM))
            painter.setFont(ui_font(16, bold=True))
            painter.drawText(
                QRectF(rect.left(), center.y() + radius + 18, rect.width(), 26),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                self._title,
            )
        if self._subtitle:
            painter.setPen(QColor(theme.DIM))
            painter.setFont(ui_font(12))
            painter.drawText(
                QRectF(rect.left(), center.y() + radius + 48, rect.width(), 40),
                Qt.AlignmentFlag.AlignHCenter
                | Qt.AlignmentFlag.AlignTop
                | Qt.TextFlag.TextWordWrap,
                self._subtitle,
            )

    def _chip(
        self,
        painter: QPainter,
        anchor: QRectF,
        text: str,
        align_right: bool = False,
        dot_color: Optional[QColor] = None,
    ) -> None:
        font = ui_font(11)
        metrics = QFontMetricsF(font)
        text_width = metrics.horizontalAdvance(text)
        dot_space = 14.0 if dot_color else 0.0
        width = text_width + 20 + dot_space
        height = 24.0
        x = anchor.right() - width if align_right else anchor.left()
        rect = QRectF(x, anchor.top(), width, height)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(8, 12, 18, 205))
        painter.drawRoundedRect(rect, 12, 12)
        painter.setPen(QPen(QColor(255, 255, 255, 26), 1))
        painter.drawRoundedRect(rect, 12, 12)

        text_x = rect.left() + 10
        if dot_color is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(dot_color)
            painter.drawEllipse(QPointF(rect.left() + 13, rect.center().y()), 3.2, 3.2)
            text_x += dot_space
        painter.setPen(QColor(theme.TEXT_DIM))
        painter.setFont(font)
        painter.drawText(
            QRectF(text_x, rect.top(), text_width + 2, height),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            text,
        )

    def _paint_hud(self, painter: QPainter) -> None:
        if not self._source_text and not self._spec_text and not self._foot_text:
            return
        margin = 12.0
        top = QRectF(margin, margin, self.width() - margin * 2, 24)
        bottom = QRectF(margin, self.height() - margin - 24, self.width() - margin * 2, 24)
        if self._source_text:
            self._chip(
                painter,
                top,
                self._source_text,
                dot_color=QColor(theme.OK if self._live else theme.DIM),
            )
        if self._spec_text:
            self._chip(painter, top, self._spec_text, align_right=True)
        if self._foot_text:
            self._chip(painter, bottom, self._foot_text)

    def _paint_flash(self, painter: QPainter) -> None:
        font = ui_font(12, bold=True)
        metrics = QFontMetricsF(font)
        width = metrics.horizontalAdvance(self._flash) + 28
        rect = QRectF(self.width() - width - 14, self.height() - 52, width, 30)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(31, 111, 235, 225))
        painter.drawRoundedRect(rect, 15, 15)
        painter.setPen(QColor("#ffffff"))
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._flash)


# ---------------------------------------------------------------- 迷你曲线
class Sparkline(QFrame):
    """60 秒 fps / 带宽双线。数据由外部 push。"""

    def __init__(self, capacity: int = 60, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("MetricCard")
        self.setMinimumHeight(56)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._capacity = capacity
        self._fps: Deque[float] = deque(maxlen=capacity)
        self._mbit: Deque[float] = deque(maxlen=capacity)
        self._fps_max = 30.0

    def push(self, fps: float, mbit: float) -> None:
        self._fps.append(max(0.0, fps))
        self._mbit.append(max(0.0, mbit))
        self._fps_max = max(30.0, max(self._fps) if self._fps else 30.0)
        self.update()

    def clear(self) -> None:
        self._fps.clear()
        self._mbit.clear()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(9, 7, -9, -13)
        painter.setPen(QPen(QColor(theme.BORDER), 1))
        painter.drawLine(
            QPointF(rect.left(), rect.bottom()), QPointF(rect.right(), rect.bottom())
        )

        if len(self._fps) >= 2:
            self._polyline(painter, rect, list(self._fps), self._fps_max, theme.ACCENT)
        if len(self._mbit) >= 2:
            peak = max(1.0, max(self._mbit))
            self._polyline(painter, rect, list(self._mbit), peak, "#3ddc97", alpha=110)

        painter.setPen(QColor(theme.DIM))
        painter.setFont(ui_font(9))
        painter.drawText(
            QRectF(rect.left(), rect.bottom() + 1, rect.width(), 12),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            "60s · 蓝=帧率  绿=解码带宽",
        )
        painter.end()

    @staticmethod
    def _polyline(
        painter: QPainter, rect: QRectF, values: List[float], peak: float, color: str, alpha: int = 220
    ) -> None:
        peak = max(1e-6, peak)
        step = rect.width() / max(1, len(values) - 1)
        path = QPainterPath()
        for index, value in enumerate(values):
            x = rect.left() + index * step
            y = rect.bottom() - min(1.0, value / peak) * rect.height()
            if index == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)
        pen = QColor(color)
        pen.setAlpha(alpha)
        painter.setPen(QPen(pen, 1.5))
        painter.drawPath(path)


# ---------------------------------------------------------------- 图标
def make_logo(size: int = 28) -> QPixmap:
    """深色圆角方块 + 渐变，中间画一只镜头。"""
    ratio = 2
    pixmap = QPixmap(size * ratio, size * ratio)
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    rect = QRectF(0, 0, size, size)
    path = QPainterPath()
    path.addRoundedRect(rect, size * 0.26, size * 0.26)

    gradient = QLinearGradient(0, 0, size, size)
    gradient.setColorAt(0.0, QColor("#1f6feb"))
    gradient.setColorAt(1.0, QColor("#4cc2ff"))
    painter.fillPath(path, gradient)

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#0b1017"))
    center = QPointF(size * 0.5, size * 0.5)
    painter.drawEllipse(center, size * 0.23, size * 0.23)
    painter.setBrush(QColor("#9fe0ff"))
    painter.drawEllipse(center, size * 0.10, size * 0.10)
    painter.end()
    return pixmap


def make_app_icon() -> QPixmap:
    return make_logo(64)
