"""暗色主题：配色常量 + 全局 QSS。

沿用同目录下「相机协议侧边栏获取参数工具」的配色，保持几套上位机观感一致。
Qt 样式表不支持 letter-spacing，字距/字重在代码里用 QFont 处理。
"""

from __future__ import annotations

# ---------------------------------------------------------------- 配色
BG = "#0f131a"
PANEL = "#141a23"
INPUT = "#10161f"
CARD = "#161d28"
CARD_HOVER = "#18202c"
BORDER = "#222c3a"
BORDER_HI = "#2f4055"
TEXT = "#e7edf5"
TEXT_DIM = "#b6c4d4"
MUTED = "#7f8ea3"
DIM = "#5d6b7d"
ACCENT = "#4cc2ff"
PRIMARY = "#1f6feb"
OK = "#3ddc97"
WARN = "#f2b03d"
ERR = "#ff6b6b"
STAGE_BG = "#070a0f"
HEADER_BG = "#111721"

MONO_FAMILIES = ["Cascadia Mono", "JetBrains Mono", "Consolas", "DejaVu Sans Mono"]
UI_FAMILIES = ["Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "PingFang SC"]

STYLE_SHEET = f"""
* {{
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 13px;
    color: {TEXT};
    outline: none;
}}
QMainWindow, QWidget#Root, QDialog {{
    background: {BG};
}}
QWidget {{
    background: transparent;
}}

/* ---------------- 顶部 ---------------- */
QFrame#Header {{
    background: {HEADER_BG};
    border-bottom: 1px solid #1a2230;
}}
QLabel#AppTitle {{
    color: {TEXT};
    font-size: 18px;
    font-weight: 600;
}}
QLabel#AppSub {{
    color: {DIM};
    font-size: 10px;
}}
QLabel#SectionTitle {{
    color: {MUTED};
    font-size: 11px;
    font-weight: 700;
}}
QLabel#SectionCount {{
    color: {DIM};
    font-size: 11px;
}}
QLabel#FieldLabel {{
    color: {TEXT_DIM};
    font-size: 12px;
}}
QLabel#Hint {{
    color: {DIM};
    font-size: 11px;
}}
QLabel#SourceName {{
    color: {TEXT};
    font-size: 13px;
    font-weight: 600;
}}
QLabel#SourceUrl {{
    color: {DIM};
    font-size: 10px;
}}
QLabel#SourceNote {{
    color: {ACCENT};
    font-size: 10px;
}}
QFrame#Divider {{
    background: #1d2634;
    max-height: 1px;
    border: none;
}}

/* ---------------- 胶囊 ---------------- */
QLabel#Pill {{
    border-radius: 11px;
    padding: 4px 12px;
    font-size: 11px;
    font-weight: 600;
    background: #1a2130;
    border: 1px solid {BORDER};
    color: {MUTED};
}}
QLabel#Pill[state="live"] {{
    background: rgba(61, 220, 151, 0.10);
    border: 1px solid rgba(61, 220, 151, 0.40);
    color: {OK};
}}
QLabel#Pill[state="busy"] {{
    background: rgba(242, 176, 61, 0.10);
    border: 1px solid rgba(242, 176, 61, 0.40);
    color: {WARN};
}}
QLabel#Pill[state="err"] {{
    background: rgba(255, 107, 107, 0.10);
    border: 1px solid rgba(255, 107, 107, 0.40);
    color: {ERR};
}}

/* ---------------- 面板 ---------------- */
QFrame#Panel {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 12px;
}}
QFrame#Stage {{
    background: transparent;
    border: 1px solid {BORDER};
    border-radius: 12px;
}}
QFrame#InfoBox {{
    background: rgba(255, 255, 255, 0.018);
    border: 1px solid #1d2634;
    border-radius: 9px;
}}
QFrame#MetricCard {{
    background: {CARD};
    border: 1px solid {BORDER};
    border-radius: 9px;
}}
QFrame#MetricCard[state="ok"] {{
    border: 1px solid rgba(76, 194, 255, 0.22);
}}
QFrame#MetricCard[state="warn"] {{
    border: 1px solid rgba(242, 176, 61, 0.30);
}}
QFrame#MetricCard[state="err"] {{
    border: 1px solid rgba(255, 107, 107, 0.30);
}}
QLabel#MetricName {{
    color: {MUTED};
    font-size: 10px;
}}
QLabel#MetricValue {{
    color: {TEXT};
}}
QLabel#MetricHint {{
    color: {DIM};
    font-size: 9px;
}}

/* ---------------- 源卡片 ---------------- */
QFrame#SourceCard {{
    background: {CARD};
    border: 1px solid {BORDER};
    border-radius: 9px;
}}
QFrame#SourceCard:hover {{
    background: {CARD_HOVER};
    border: 1px solid {BORDER_HI};
}}
QFrame#SourceCard[state="active"] {{
    background: rgba(31, 111, 235, 0.14);
    border: 1px solid rgba(76, 194, 255, 0.55);
}}
QLabel#Dot {{
    border-radius: 4px;
    background: #2c3a4b;
}}
QLabel#Dot[state="live"] {{
    background: {OK};
}}
QLabel#Dot[state="idle"] {{
    background: #34435a;
}}
QLabel#Dot[state="err"] {{
    background: {ERR};
}}

/* ---------------- 按钮 ---------------- */
QPushButton {{
    background: #1d2733;
    border: 1px solid #2b3746;
    border-radius: 7px;
    padding: 6px 12px;
    color: #cfdae7;
    font-size: 12px;
}}
QPushButton:hover {{
    background: #243141;
    border-color: #3a4c62;
}}
QPushButton:pressed {{
    background: #19222e;
}}
QPushButton:disabled {{
    color: #4d5b6b;
    border-color: #212a36;
    background: #151b24;
}}
QPushButton#Ghost {{
    background: transparent;
    border: 1px solid {BORDER};
    color: {MUTED};
}}
QPushButton#Ghost:hover {{
    color: {TEXT};
    border-color: {BORDER_HI};
    background: #1a2230;
}}
QPushButton#Ghost:checked {{
    color: {ACCENT};
    border-color: rgba(76, 194, 255, 0.55);
    background: rgba(76, 194, 255, 0.10);
}}
QPushButton#Link {{
    background: transparent;
    border: none;
    color: {ACCENT};
    padding: 2px 4px;
    font-size: 11px;
}}
QPushButton#Link:hover {{
    color: #7fd6ff;
}}

/* ---------------- 滚动区 ---------------- */
QScrollArea {{
    background: transparent;
    border: none;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 9px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: #2a3644;
    border-radius: 4px;
    min-height: 26px;
}}
QScrollBar::handle:vertical:hover {{
    background: #37485c;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 9px;
}}
QScrollBar::handle:horizontal {{
    background: #2a3644;
    border-radius: 4px;
    min-width: 26px;
}}

/* ---------------- 日志 ---------------- */
QFrame#LogPanel {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 12px;
}}
QPlainTextEdit#LogView {{
    background: #0c1118;
    border: 1px solid #1e2733;
    border-radius: 8px;
    padding: 5px;
    color: #9fb0c4;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 11px;
    selection-background-color: #1d3a52;
}}

QToolTip {{
    background: #1a2230;
    color: {TEXT};
    border: 1px solid {BORDER_HI};
    padding: 5px 8px;
    border-radius: 6px;
}}
"""


# ---------------- 补充：输入控件 / 列表 / 分隔条 ----------------
STYLE_SHEET += f"""
QComboBox {{
    background: {INPUT};
    border: 1px solid {BORDER};
    border-radius: 7px;
    padding: 5px 8px;
    color: {TEXT};
    font-size: 12px;
    min-height: 18px;
}}
QComboBox:hover {{
    border-color: {BORDER_HI};
}}
QComboBox:focus {{
    border-color: rgba(76, 194, 255, 0.55);
}}
QComboBox::drop-down {{
    border: none;
    width: 18px;
}}
QComboBox QAbstractItemView {{
    background: {CARD};
    border: 1px solid {BORDER_HI};
    border-radius: 7px;
    padding: 3px;
    color: {TEXT};
    selection-background-color: rgba(76, 194, 255, 0.18);
    outline: none;
}}
QLineEdit {{
    background: {INPUT};
    border: 1px solid {BORDER};
    border-radius: 7px;
    padding: 5px 8px;
    color: {TEXT};
    font-size: 12px;
    selection-background-color: #1d3a52;
}}
QLineEdit:focus {{
    border-color: rgba(76, 194, 255, 0.55);
}}
QLineEdit:disabled {{
    color: {DIM};
}}
QLineEdit#Mono {{
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 11px;
}}
QListWidget {{
    background: transparent;
    border: none;
    outline: none;
}}
QListWidget::item {{
    background: transparent;
    border: none;
    padding: 0px;
    margin: 0px 0px 5px 0px;
}}
QListWidget::item:selected {{
    background: transparent;
}}
QSplitter::handle {{
    background: transparent;
}}
QSplitter::handle:horizontal {{
    width: 10px;
}}
QStatusBar {{
    background: {HEADER_BG};
    border-top: 1px solid #1a2230;
    color: {MUTED};
    font-size: 11px;
}}
QStatusBar QLabel {{
    color: {MUTED};
    font-size: 11px;
}}
QLabel#InfoKey {{
    color: {MUTED};
    font-size: 11px;
}}
QLabel#InfoValue {{
    color: {TEXT_DIM};
    font-size: 11px;
}}
QFrame#KeyRow {{
    background: transparent;
    border: none;
    border-radius: 5px;
}}
QLabel#SectionBody {{
    background: transparent;
}}
QPushButton#Primary {{
    background: {PRIMARY};
    border: 1px solid #3d86f5;
    color: #ffffff;
    font-weight: 600;
}}
QPushButton#Primary:hover {{
    background: #2a7cf0;
}}
QPushButton#Primary:disabled {{
    background: #1c2a3d;
    border-color: #24344a;
    color: #5b6b7e;
}}
QPushButton#Danger {{
    background: rgba(255, 107, 107, 0.12);
    border: 1px solid rgba(255, 107, 107, 0.42);
    color: {ERR};
    font-weight: 600;
}}
QPushButton#Danger:hover {{
    background: rgba(255, 107, 107, 0.2);
}}
QCheckBox {{
    color: {TEXT_DIM};
    font-size: 11px;
    spacing: 6px;
}}
QCheckBox::indicator {{
    width: 13px;
    height: 13px;
    border: 1px solid {BORDER_HI};
    border-radius: 3px;
    background: {INPUT};
}}
QCheckBox::indicator:checked {{
    background: {ACCENT};
    border-color: {ACCENT};
}}
"""


def apply(app) -> None:
    """给 QApplication 套上全局样式。"""
    app.setStyleSheet(STYLE_SHEET)
