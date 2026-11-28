"""OpenK2 v1.3 Native Desktop GUI (PyQt6 + PyQtGraph).

Features:
- 7-card Digital Multimeter HUD (VBUS, Current, Power/Impedance, Protocol & Gear, AC Ripple, Temp, Energy)
- Jitter-free fixed-width tabular connection badge (no 100Hz/99Hz horizontal layout bounce)
- Dual Oscilloscope Modes:
  1. Multi-axis synchronized V / I / W / D± / CC1/CC2 / Temp waveform + Minimap + T1/T2 Cursors
  2. Dedicated AC-Coupled Ripple Oscilloscope (ΔV mV / ΔI mA + ±Vpp/2 envelope) && Hanning FFT Spectrum
- Dual-Mode Charging Handshake & Gear Panel (100Hz Stage Tracker + Raw 0xFE USB-PD 3.1 Decoder)
- Two-Stage Smart Trigger Engine (Standby Auto-Start on Load + Pre-Armed Auto-Stop + Live Countdown + One-Click Presets)
- Interactive Publication-Grade Chart Drawing & Export Studio (1080P/2K/4K PNG/JPG + Clipboard + Auto-Save)
"""

from __future__ import annotations

import bisect
import csv
import datetime
import math
import os
import sys
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QAction, QColor, QFont, QIcon, QKeySequence, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from .chart_exporter import ChartExportOptions, ChartStudioDialog, render_report_qimage
from .pd_decoder import PdProtocolTracker
from .recorder import (
    RangeStats,
    SessionRecorder,
    TriggerConfig,
    format_duration_witrn,
    format_hms,
)
from .stage_tracker import ChargingStageTracker
from .worker import HidAcquisitionWorker

pg.setConfigOptions(antialias=False, useOpenGL=False)

CHANNEL_COLORS: Dict[str, str] = {
    "v": "#10B981",      # Emerald Voltage
    "i": "#F43F5E",      # Coral Current
    "p": "#38BDF8",      # Sky Power
    "dp": "#A78BFA",     # Violet D+
    "dm": "#FBBF24",     # Amber D-
    "cc1": "#2DD4BF",    # Teal CC1
    "cc2": "#818CF8",    # Indigo CC2
    "t_in": "#FB923C",   # Orange Internal Temp
    "t_ntc": "#EC4899",  # Pink External NTC Temp
}


def build_app_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor("#0F172A"))
    p.setPen(pg.mkPen("#10B981", width=3))
    p.drawRoundedRect(4, 4, 56, 56, 14, 14)
    f = QFont("Segoe UI", 18, QFont.Weight.Bold)
    p.setFont(f)
    p.setPen(QColor("#10B981"))
    p.drawText(pix.rect().adjusted(0, -6, 0, -6), Qt.AlignmentFlag.AlignCenter, "K2")
    f2 = QFont("Consolas", 8, QFont.Weight.Bold)
    p.setFont(f2)
    p.setPen(QColor("#38BDF8"))
    p.drawText(pix.rect().adjusted(0, 26, 0, 0), Qt.AlignmentFlag.AlignCenter, "OPEN")
    p.end()
    return QIcon(pix)


DARK_QSS = """
QMainWindow, QDialog, QWidget {
    background-color: #0B1120;
    color: #E2E8F0;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}
QFrame#TopBar {
    background-color: #111827;
    border-bottom: 1px solid #1E293B;
}
QFrame#MetricCard, QFrame#RippleBanner, QFrame#TriggerStatusCard {
    background-color: #111827;
    border: 1px solid #1E293B;
    border-radius: 8px;
}
QPushButton {
    background-color: #1E293B;
    color: #F1F5F9;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 5px 10px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #293548;
    border-color: #475569;
}
QPushButton:pressed {
    background-color: #0F172A;
}
QPushButton:disabled {
    background-color: #0F172A;
    color: #475569;
    border-color: #1E293B;
}
QPushButton:checked {
    background-color: #059669;
    border-color: #10B981;
    color: #FFFFFF;
}
QPushButton#ModeSwitchBtn {
    padding: 6px 14px;
    font-size: 13px;
}
QPushButton#ModeSwitchBtn:checked {
    background-color: #0284C7;
    border-color: #38BDF8;
    color: #FFFFFF;
}
QPushButton#StudioBtn {
    background-color: #0F3A5D;
    border: 1px solid #38BDF8;
    color: #E0F2FE;
}
QPushButton#StudioBtn:hover {
    background-color: #0284C7;
    color: #FFFFFF;
}
QPushButton#StepperBtn {
    padding: 2px 0px;
    font-family: "Consolas", monospace;
    font-size: 14px;
    font-weight: bold;
}
QPushButton#PresetBtn {
    background-color: #132036;
    border: 1px solid #294366;
    color: #BAE6FD;
    padding: 4px 6px;
    font-size: 12px;
}
QPushButton#PresetBtn:hover {
    background-color: #1E3A5F;
    border-color: #38BDF8;
}
QComboBox, QDoubleSpinBox, QLineEdit {
    background-color: #1E293B;
    color: #F1F5F9;
    border: 1px solid #334155;
    border-radius: 5px;
    padding: 4px 8px;
}
QComboBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {
    border: 1px solid #38BDF8;
}
QProgressBar {
    background-color: #0F172A;
    border: 1px solid #1E293B;
    border-radius: 4px;
    text-align: center;
    color: #F8FAFC;
    font-size: 11px;
    font-weight: bold;
}
QProgressBar::chunk {
    background-color: #F59E0B;
    border-radius: 3px;
}
QTabWidget::pane {
    border: 1px solid #1E293B;
    background-color: #111827;
    border-radius: 6px;
}
QTabBar::tab {
    background-color: #0F172A;
    color: #94A3B8;
    padding: 7px 10px;
    border: 1px solid #1E293B;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    margin-right: 2px;
}
QTabBar::tab:selected {
    background-color: #111827;
    color: #38BDF8;
    font-weight: bold;
}
QGroupBox {
    border: 1px solid #1E293B;
    border-radius: 6px;
    margin-top: 8px;
    padding-top: 10px;
    font-weight: bold;
    color: #CBD5E1;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
}
QTableWidget {
    background-color: #0F172A;
    alternate-background-color: #131C2E;
    gridline-color: #1E293B;
    border: 1px solid #1E293B;
    color: #E2E8F0;
}
QHeaderView::section {
    background-color: #1E293B;
    color: #CBD5E1;
    border: none;
    padding: 4px;
    font-weight: bold;
}
QPlainTextEdit {
    background-color: #090D16;
    color: #A7F3D0;
    border: 1px solid #1E293B;
    border-radius: 6px;
    font-family: "Consolas", "Cascadia Mono", monospace;
    font-size: 12px;
}
"""

LIGHT_QSS = """
QMainWindow, QDialog, QWidget {
    background-color: #F8FAFC;
    color: #0F172A;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}
QFrame#TopBar {
    background-color: #FFFFFF;
    border-bottom: 1px solid #E2E8F0;
}
QFrame#MetricCard, QFrame#RippleBanner, QFrame#TriggerStatusCard {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 8px;
}
QPushButton {
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 5px 10px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #F1F5F9;
}
QPushButton:disabled {
    background-color: #F1F5F9;
    color: #94A3B8;
}
QPushButton:checked {
    background-color: #059669;
    border-color: #047857;
    color: #FFFFFF;
}
QPushButton#ModeSwitchBtn:checked {
    background-color: #0284C7;
    border-color: #0369A1;
    color: #FFFFFF;
}
QPushButton#StudioBtn {
    background-color: #E0F2FE;
    border: 1px solid #0284C7;
    color: #0369A1;
}
QPushButton#StudioBtn:hover {
    background-color: #0284C7;
    color: #FFFFFF;
}
QPushButton#StepperBtn {
    padding: 2px 0px;
    font-family: "Consolas", monospace;
    font-size: 14px;
    font-weight: bold;
}
QPushButton#PresetBtn {
    background-color: #F0F9FF;
    border: 1px solid #BAE6FD;
    color: #0369A1;
    padding: 4px 6px;
    font-size: 12px;
}
QComboBox, QDoubleSpinBox, QLineEdit {
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 5px;
    padding: 4px 8px;
}
QProgressBar {
    background-color: #E2E8F0;
    border: 1px solid #CBD5E1;
    border-radius: 4px;
    text-align: center;
    color: #0F172A;
    font-size: 11px;
    font-weight: bold;
}
QProgressBar::chunk {
    background-color: #0284C7;
    border-radius: 3px;
}
QTabWidget::pane {
    border: 1px solid #CBD5E1;
    background-color: #FFFFFF;
    border-radius: 6px;
}
QTabBar::tab {
    background-color: #E2E8F0;
    color: #475569;
    padding: 7px 10px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    margin-right: 2px;
}
QTabBar::tab:selected {
    background-color: #FFFFFF;
    color: #0284C7;
    font-weight: bold;
}
QGroupBox {
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    margin-top: 8px;
    padding-top: 10px;
    font-weight: bold;
    color: #334155;
}
QTableWidget {
    background-color: #FFFFFF;
    alternate-background-color: #F8FAFC;
    gridline-color: #E2E8F0;
    border: 1px solid #CBD5E1;
    color: #0F172A;
}
QHeaderView::section {
    background-color: #F1F5F9;
    color: #334155;
    border: none;
    padding: 4px;
    font-weight: bold;
}
QPlainTextEdit {
    background-color: #F1F5F9;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    font-family: "Consolas", monospace;
    font-size: 12px;
}
"""


def _make_stepper_spinbox(
    min_val: float,
    max_val: float,
    decimals: int,
    step: float,
    default_val: float,
    suffix: str,
    on_change: Callable[[], None],
) -> Tuple[QDoubleSpinBox, QWidget]:
    """Create a clean QDoubleSpinBox with crisp '-' and '+' stepper buttons (no ugly unstyled native arrows)."""
    wrap = QWidget()
    hl = QHBoxLayout(wrap)
    hl.setContentsMargins(0, 0, 0, 0)
    hl.setSpacing(4)

    spn = QDoubleSpinBox()
    spn.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
    spn.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    spn.setRange(min_val, max_val)
    spn.setDecimals(decimals)
    spn.setSingleStep(step)
    spn.setSuffix(suffix)
    spn.setValue(default_val)
    spn.setStyleSheet("font-family: 'Consolas', 'Microsoft YaHei UI'; font-weight: bold;")
    spn.valueChanged.connect(lambda _v: on_change())

    btn_minus = QPushButton("−")
    btn_minus.setObjectName("StepperBtn")
    btn_minus.setFixedSize(26, 26)
    btn_minus.clicked.connect(spn.stepDown)

    btn_plus = QPushButton("+")
    btn_plus.setObjectName("StepperBtn")
    btn_plus.setFixedSize(26, 26)
    btn_plus.clicked.connect(spn.stepUp)

    hl.addWidget(spn, stretch=1)
    hl.addWidget(btn_minus)
    hl.addWidget(btn_plus)
    return spn, wrap


class MetricCard(QFrame):
    def __init__(self, title: str, accent_hex: str, value_font_px: int = 23):
        super().__init__()
        self.setObjectName("MetricCard")
        self.accent_hex = accent_hex

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 7, 10, 7)
        lay.setSpacing(2)

        top = QHBoxLayout()
        self.lbl_title = QLabel(title)
        self.lbl_title.setStyleSheet("color: #94A3B8; font-size: 11px; font-weight: 600;")
        self.lbl_badge = QLabel("")
        self.lbl_badge.setStyleSheet(
            f"color: {accent_hex}; font-size: 11px; font-weight: bold;"
        )
        top.addWidget(self.lbl_title)
        top.addStretch()
        top.addWidget(self.lbl_badge)
        lay.addLayout(top)

        self.lbl_value = QLabel("--")
        self.lbl_value.setStyleSheet(
            f"color: {accent_hex}; font-family: 'Consolas', 'Bahnschrift', 'Microsoft YaHei UI', monospace; "
            f"font-size: {value_font_px}px; font-weight: bold;"
        )
        lay.addWidget(self.lbl_value)

        self.lbl_sub = QLabel("")
        self.lbl_sub.setStyleSheet("color: #64748B; font-size: 11px;")
        lay.addWidget(self.lbl_sub)


class OpenK2MainWindow(QMainWindow):
    def __init__(self, base_dir: str):
        super().__init__()
        self.base_dir = base_dir
        self.data_dir = os.path.join(base_dir, "data")
        os.makedirs(self.data_dir, exist_ok=True)

        self.dark_mode = True
        self.stacked_layout_mode = True
        self.cursor_enabled = False
        self.abs_current_mode = False
        self.follow_window_s: Optional[float] = 30.0
        self.ripple_window_s: float = 2.0

        self.recorder = SessionRecorder()
        self.pd_tracker = PdProtocolTracker()
        self.stage_tracker = ChargingStageTracker()
        self.worker = HidAcquisitionWorker(self.recorder, self.pd_tracker, self.stage_tracker)

        self._last_timeline_counter: int = -1
        self._updating_trig_widgets: bool = False

        self.setWindowTitle(f"OpenK2 v{__version__} — WITRN K2 开源上位机 (快充协议挡位 · 交流纹波频谱 · 制图工坊 · 零联网只读)")
        self.setWindowIcon(build_app_icon())
        self.resize(1560, 920)

        self._build_ui()
        self._apply_theme()
        self._setup_shortcuts()

        self.worker.start()

        self.ui_timer = QTimer(self)
        self.ui_timer.timeout.connect(self._on_ui_tick)
        self.ui_timer.start(33)

        self.stats_timer = QTimer(self)
        self.stats_timer.timeout.connect(self._on_stats_tick)
        self.stats_timer.start(200)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        top_bar = QFrame()
        top_bar.setObjectName("TopBar")
        tb_lay = QHBoxLayout(top_bar)
        tb_lay.setContentsMargins(12, 7, 12, 7)
        tb_lay.setSpacing(6)

        # Fixed-width + tabular monospace connection label: ZERO horizontal jitter between 100 Hz and 99 Hz!
        self.lbl_conn_dot = QLabel("● 设备未连接 (等待插入)")
        self.lbl_conn_dot.setFixedWidth(258)
        self.lbl_conn_dot.setStyleSheet(
            "color: #EF4444; font-family: 'Consolas', 'Microsoft YaHei UI', monospace; font-weight: bold;"
        )
        tb_lay.addWidget(self.lbl_conn_dot)

        self.cmb_devices = QComboBox()
        self.cmb_devices.setMinimumWidth(210)
        self.cmb_devices.currentIndexChanged.connect(self._on_device_combo_changed)
        tb_lay.addWidget(self.cmb_devices)

        btn_rescan = QPushButton("刷新")
        btn_rescan.setToolTip("重新枚举 USB HID 电流表")
        btn_rescan.clicked.connect(self.worker.request_rescan)
        tb_lay.addWidget(btn_rescan)

        self.lbl_privacy = QLabel("🔒 零联网 · 只读HID")
        self.lbl_privacy.setStyleSheet(
            "background-color: rgba(16, 185, 129, 0.14); color: #10B981; "
            "border: 1px solid rgba(16, 185, 129, 0.35); border-radius: 5px; padding: 3px 8px; font-size: 12px;"
        )
        tb_lay.addWidget(self.lbl_privacy)

        tb_lay.addStretch()

        self.btn_pause = QPushButton("⏸ 暂停记录")
        self.btn_pause.setCheckable(True)
        self.btn_pause.clicked.connect(self._on_toggle_pause)
        tb_lay.addWidget(self.btn_pause)

        self.btn_return_live = QPushButton("⬅ 返回实时监测")
        self.btn_return_live.setVisible(False)
        self.btn_return_live.setStyleSheet("background-color: #0284C7; color: white;")
        self.btn_return_live.clicked.connect(self._on_reset_session)
        tb_lay.addWidget(self.btn_return_live)

        btn_reset = QPushButton("↺ 清零重置")
        btn_reset.clicked.connect(self._on_reset_session)
        tb_lay.addWidget(btn_reset)

        self.btn_cursor = QPushButton("🎯 双游标")
        self.btn_cursor.setCheckable(True)
        self.btn_cursor.clicked.connect(self._on_toggle_cursor)
        tb_lay.addWidget(self.btn_cursor)

        btn_import = QPushButton("📂 导入")
        btn_import.setToolTip("导入 OpenK2 或原厂 WITRN 的 CSV / SQLite 曲线文件")
        btn_import.clicked.connect(self._on_import_file)
        tb_lay.addWidget(btn_import)

        btn_exp_csv = QPushButton("💾 CSV")
        btn_exp_csv.setToolTip("导出全程 CSV 数据表")
        btn_exp_csv.clicked.connect(lambda: self._on_export("csv", range_only=False))
        tb_lay.addWidget(btn_exp_csv)

        btn_exp_db = QPushButton("🗄 DB")
        btn_exp_db.setToolTip("导出全程 SQLite 数据库")
        btn_exp_db.clicked.connect(lambda: self._on_export("db", range_only=False))
        tb_lay.addWidget(btn_exp_db)

        self.btn_studio = QPushButton("🖼 制图导出")
        self.btn_studio.setObjectName("StudioBtn")
        self.btn_studio.setToolTip("打开高清评测曲线与纹波报告图绘制导出工坊 (快捷键 P)")
        self.btn_studio.clicked.connect(self._on_open_chart_studio)
        tb_lay.addWidget(self.btn_studio)

        btn_snap = QPushButton("📷 快照")
        btn_snap.setToolTip("快速保存当前波形区域原始截图")
        btn_snap.clicked.connect(self._on_export_png)
        tb_lay.addWidget(btn_snap)

        self.btn_theme = QPushButton("☀ 浅色")
        self.btn_theme.clicked.connect(self._on_toggle_theme)
        tb_lay.addWidget(self.btn_theme)

        root.addWidget(top_bar)

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(10, 8, 10, 8)
        body_lay.setSpacing(8)

        hud_grid = QGridLayout()
        hud_grid.setSpacing(7)

        self.card_v = MetricCard("总线电压 VBUS", CHANNEL_COLORS["v"], 23)
        self.card_i = MetricCard("负载电流 Current", CHANNEL_COLORS["i"], 23)
        self.card_p = MetricCard("实时功率 Power", CHANNEL_COLORS["p"], 23)
        self.card_proto = MetricCard("握手协议与挡位", "#A78BFA", 18)
        self.card_ripple = MetricCard("交流纹波 Ripple", "#2DD4BF", 21)
        self.card_temp = MetricCard("温度 (机内 / NTC)", CHANNEL_COLORS["t_in"], 21)
        self.card_energy = MetricCard("累计容量与能量", "#F59E0B", 21)

        all_cards = (
            self.card_v,
            self.card_i,
            self.card_p,
            self.card_proto,
            self.card_ripple,
            self.card_temp,
            self.card_energy,
        )
        for col, card in enumerate(all_cards):
            hud_grid.addWidget(card, 0, col)
            hud_grid.setColumnStretch(col, 1)

        body_lay.addLayout(hud_grid)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        left_container = QWidget()
        left_lay = QVBoxLayout(left_container)
        left_lay.setContentsMargins(0, 0, 4, 0)
        left_lay.setSpacing(6)

        mode_bar = QHBoxLayout()
        mode_bar.setSpacing(8)

        self.btn_mode_wave = QPushButton("📈 实时功率曲线 (V / I / W 示波)")
        self.btn_mode_wave.setObjectName("ModeSwitchBtn")
        self.btn_mode_wave.setCheckable(True)
        self.btn_mode_wave.setChecked(True)
        self.btn_mode_wave.clicked.connect(lambda: self._switch_scope_page(0))
        mode_bar.addWidget(self.btn_mode_wave)

        self.btn_mode_ripple = QPushButton("🌊 纹波与频谱示波器 (AC Ripple && FFT)")
        self.btn_mode_ripple.setObjectName("ModeSwitchBtn")
        self.btn_mode_ripple.setCheckable(True)
        self.btn_mode_ripple.clicked.connect(lambda: self._switch_scope_page(1))
        mode_bar.addWidget(self.btn_mode_ripple)

        mode_bar.addStretch()
        lbl_shortcut_hint = QLabel("快捷键: [Space] 暂停  [W] 切纹波视图  [M] 双游标  [P] 制图工坊  [R] 全览")
        lbl_shortcut_hint.setStyleSheet("color: #64748B; font-size: 11px;")
        mode_bar.addWidget(lbl_shortcut_hint)
        left_lay.addLayout(mode_bar)

        self.scope_stack = QStackedWidget()
        self._build_page_main_waveform()
        self._build_page_ripple_scope()
        left_lay.addWidget(self.scope_stack, stretch=1)

        splitter.addWidget(left_container)

        self.tabs = QTabWidget()
        self.tabs.setMinimumWidth(440)
        self.tabs.setMaximumWidth(540)
        self.tabs.currentChanged.connect(self._on_tab_changed)

        self._build_tab_protocol_pdo()
        self._build_tab_stats()
        self._build_tab_triggers()
        self._build_tab_device_raw()

        splitter.addWidget(self.tabs)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)

        body_lay.addWidget(splitter, stretch=1)
        root.addWidget(body, stretch=1)

        self._init_plots()
        self._init_ripple_plots()

    def _build_page_main_waveform(self) -> None:
        page = QWidget()
        plot_lay = QVBoxLayout(page)
        plot_lay.setContentsMargins(0, 0, 0, 0)
        plot_lay.setSpacing(6)

        ch_bar = QHBoxLayout()
        ch_bar.setSpacing(8)

        self.chk_channels: Dict[str, QCheckBox] = {}
        ch_defs = [
            ("v", "电压 V", True),
            ("i", "电流 A", True),
            ("p", "功率 W", True),
            ("dp", "D+", False),
            ("dm", "D-", False),
            ("cc1", "CC1", False),
            ("cc2", "CC2", False),
            ("t_in", "机内°C", False),
            ("t_ntc", "NTC°C", False),
        ]
        for key, label, default_on in ch_defs:
            cb = QCheckBox(label)
            cb.setChecked(default_on)
            cb.setStyleSheet(f"color: {CHANNEL_COLORS[key]}; font-weight: bold;")
            cb.stateChanged.connect(self._rebuild_plot_curves)
            self.chk_channels[key] = cb
            ch_bar.addWidget(cb)

        self.chk_abs_i = QCheckBox("|I|")
        self.chk_abs_i.setToolTip("电流取绝对值显示")
        self.chk_abs_i.toggled.connect(self._on_abs_i_toggled)
        ch_bar.addWidget(self.chk_abs_i)

        ch_bar.addStretch()

        ch_bar.addWidget(QLabel("布局:"))
        self.cmb_layout = QComboBox()
        self.cmb_layout.addItems(["分栏多轴 (推荐)", "单图叠加"])
        self.cmb_layout.currentIndexChanged.connect(self._on_layout_mode_changed)
        ch_bar.addWidget(self.cmb_layout)

        ch_bar.addWidget(QLabel("时间窗:"))
        self.cmb_window = QComboBox()
        self.cmb_window.addItems(["最近 10 秒", "最近 30 秒", "最近 1 分钟", "最近 5 分钟", "全部全程", "手动缩放"])
        self.cmb_window.setCurrentIndex(1)
        self.cmb_window.currentIndexChanged.connect(self._on_window_combo_changed)
        ch_bar.addWidget(self.cmb_window)

        btn_fit = QPushButton("全览")
        btn_fit.clicked.connect(self._fit_full_view)
        ch_bar.addWidget(btn_fit)

        plot_lay.addLayout(ch_bar)

        self.graph_win = pg.GraphicsLayoutWidget()
        self.graph_win.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        plot_lay.addWidget(self.graph_win, stretch=1)

        self.lbl_hover = QLabel("滚轮缩放时间轴 · 左键拖拽平移 · 点击右上角「🖼 制图导出」可生成带统计卡片的 2K/4K 高清评测报告图。")
        self.lbl_hover.setStyleSheet("color: #94A3B8; font-family: 'Consolas', 'Microsoft YaHei UI'; font-size: 12px;")
        plot_lay.addWidget(self.lbl_hover)

        self.scope_stack.addWidget(page)

    def _build_page_ripple_scope(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        ctrl = QHBoxLayout()
        ctrl.setSpacing(10)

        ctrl.addWidget(QLabel("分析窗口:"))
        self.cmb_rip_win = QComboBox()
        self.cmb_rip_win.addItems([
            "最近 1.0 秒 (100点)",
            "最近 2.0 秒 (200点 · 推荐)",
            "最近 5.0 秒 (500点)",
            "最近 10.0 秒 (1000点)",
        ])
        self.cmb_rip_win.setCurrentIndex(1)
        self.cmb_rip_win.currentIndexChanged.connect(self._on_ripple_win_changed)
        ctrl.addWidget(self.cmb_rip_win)

        self.chk_rip_v = QCheckBox("ΔV 电压交流纹波 (mV)")
        self.chk_rip_v.setChecked(True)
        self.chk_rip_v.setStyleSheet("color: #2DD4BF; font-weight: bold;")
        ctrl.addWidget(self.chk_rip_v)

        self.chk_rip_i = QCheckBox("ΔI 电流交流纹波 (mA)")
        self.chk_rip_i.setChecked(True)
        self.chk_rip_i.setStyleSheet("color: #F43F5E; font-weight: bold;")
        ctrl.addWidget(self.chk_rip_i)

        self.chk_rip_env = QCheckBox("±Vpp/2 峰谷包络线")
        self.chk_rip_env.setChecked(True)
        self.chk_rip_env.setStyleSheet("color: #FBBF24; font-weight: bold;")
        ctrl.addWidget(self.chk_rip_env)

        ctrl.addStretch()

        self.btn_rip_freeze = QPushButton("⏸ 锁定纹波波形 (Hold)")
        self.btn_rip_freeze.setCheckable(True)
        self.btn_rip_freeze.toggled.connect(self._on_toggle_ripple_freeze)
        ctrl.addWidget(self.btn_rip_freeze)

        btn_rip_report = QPushButton("🖼 导出纹波报告图")
        btn_rip_report.setObjectName("StudioBtn")
        btn_rip_report.clicked.connect(lambda: self._on_open_chart_studio(force_scope="ripple"))
        ctrl.addWidget(btn_rip_report)

        lay.addLayout(ctrl)

        banner = QFrame()
        banner.setObjectName("RippleBanner")
        bl = QGridLayout(banner)
        bl.setContentsMargins(12, 6, 12, 6)
        bl.setSpacing(12)

        self.lbl_rip_metrics: Dict[str, QLabel] = {}
        rip_items = [
            ("vdc", "直流基准 V_DC", "#E2E8F0"),
            ("vpp", "电压纹波峰峰值 Vpp", "#2DD4BF"),
            ("vrms", "电压纹波有效值 Vrms", "#38BDF8"),
            ("pct", "纹波系数 (Vpp/Vdc)", "#A78BFA"),
            ("ipp", "电流纹波 Ipp / Irms", "#F43F5E"),
            ("ppp", "功率波动 Ppp", "#FBBF24"),
            ("freq", "主纹波频率 (FFT)", "#FB923C"),
            ("grade", "供电纯净度评估", "#10B981"),
        ]
        for col, (key, title, col_hex) in enumerate(rip_items):
            cell = QVBoxLayout()
            cell.setSpacing(1)
            lt = QLabel(title)
            lt.setStyleSheet("color: #94A3B8; font-size: 11px;")
            lv = QLabel("--")
            lv.setStyleSheet(f"color: {col_hex}; font-family: 'Consolas', 'Microsoft YaHei UI'; font-size: 15px; font-weight: bold;")
            cell.addWidget(lt)
            cell.addWidget(lv)
            bl.addLayout(cell, 0, col)
            self.lbl_rip_metrics[key] = lv

        lay.addWidget(banner)

        self.ripple_graph = pg.GraphicsLayoutWidget()
        self.ripple_graph.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        lay.addWidget(self.ripple_graph, stretch=1)

        lbl_rip_note = QLabel(
            "说明：基于 USB HID 100Hz 高精度采样流进行去直流交流耦合（AC-Coupled）与 Hanning 窗 FFT 频谱分析，精确反映动态负载波动、PPS 步进调整及 0–50Hz 低频电源纹波（表端 2MHz 开关频率示波因硬件固件未开放 HID 接口，仅限机身屏幕显示）。"
        )
        lbl_rip_note.setStyleSheet("color: #64748B; font-size: 11px;")
        lbl_rip_note.setWordWrap(True)
        lay.addWidget(lbl_rip_note)

        self.scope_stack.addWidget(page)

    def _build_tab_protocol_pdo(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(9, 9, 9, 9)
        lay.setSpacing(8)

        grp_rail = QGroupBox("当前快充握手协议与挡位状态")
        rl = QVBoxLayout(grp_rail)
        rl.setSpacing(6)

        rail_strip = QHBoxLayout()
        rail_strip.setSpacing(4)
        self.lbl_rail_pills: Dict[str, QLabel] = {}
        for key, txt in [
            ("5", "5V"),
            ("9", "9V"),
            ("12", "12V"),
            ("15", "15V"),
            ("20", "20V"),
            ("EPR", "28V+ EPR"),
            ("PPS", "PPS/动态"),
        ]:
            pill = QLabel(txt)
            pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pill.setStyleSheet(
                "background-color: #0F172A; color: #64748B; border: 1px solid #1E293B; "
                "border-radius: 4px; padding: 3px 5px; font-family: 'Consolas'; font-weight: bold; font-size: 11px;"
            )
            rail_strip.addWidget(pill, stretch=1)
            self.lbl_rail_pills[key] = pill
        rl.addLayout(rail_strip)

        info_grid = QGridLayout()
        info_grid.setSpacing(4)
        self.lbl_proto_fields: Dict[str, QLabel] = {}
        for r_idx, (k, label) in enumerate([
            ("proto", "握手协议:"),
            ("gear", "当前挡位:"),
            ("pins", "信号电平:"),
            ("cc_emark", "CC / 线材:"),
        ]):
            lt = QLabel(label)
            lt.setStyleSheet("color: #94A3B8; font-size: 12px;")
            lv = QLabel("--")
            lv.setWordWrap(True)
            lv.setStyleSheet("font-family: 'Consolas', 'Microsoft YaHei UI'; font-weight: bold; font-size: 12px;")
            info_grid.addWidget(lt, r_idx, 0)
            info_grid.addWidget(lv, r_idx, 1)
            info_grid.setColumnStretch(1, 1)
            self.lbl_proto_fields[k] = lv
        rl.addLayout(info_grid)
        lay.addWidget(grp_rail)

        self.grp_pdo = QGroupBox("本次充电触发挡位记录 (自动追踪) / PDO 广播列表")
        pl = QVBoxLayout(self.grp_pdo)
        pl.setContentsMargins(6, 8, 6, 6)
        self.tbl_pdos = QTableWidget(0, 5)
        self.tbl_pdos.setHorizontalHeaderLabels(["阶段/挡位", "协议/类型", "电压范围", "峰值电流", "峰值功率/状态"])
        self.tbl_pdos.verticalHeader().setVisible(False)
        self.tbl_pdos.setAlternatingRowColors(True)
        self.tbl_pdos.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_pdos.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        ph = self.tbl_pdos.horizontalHeader()
        ph.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        ph.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        ph.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        ph.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        ph.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.tbl_pdos.setMaximumHeight(200)
        pl.addWidget(self.tbl_pdos)

        self.lbl_pdo_hint = QLabel("插入受电设备后自动追踪并记录所有经历的快充挡位阶段；开启表端 PD 抓包则直接显示充电头全部原生 PDO 广播。")
        self.lbl_pdo_hint.setWordWrap(True)
        self.lbl_pdo_hint.setStyleSheet("color: #64748B; font-size: 11px;")
        pl.addWidget(self.lbl_pdo_hint)
        lay.addWidget(self.grp_pdo)

        grp_pdlog = QGroupBox("快充握手与挡位切换实时流水")
        ll = QVBoxLayout(grp_pdlog)
        ll.setContentsMargins(6, 8, 6, 6)

        self.tbl_pd_events = QTableWidget(0, 4)
        self.tbl_pd_events.setHorizontalHeaderLabels(["时间(s)", "来源", "事件/报文", "握手与调压详情"])
        self.tbl_pd_events.verticalHeader().setVisible(False)
        self.tbl_pd_events.setAlternatingRowColors(True)
        self.tbl_pd_events.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        eh = self.tbl_pd_events.horizontalHeader()
        eh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        eh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        eh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        eh.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        ll.addWidget(self.tbl_pd_events, stretch=1)

        pd_btns = QHBoxLayout()
        btn_pdo_help = QPushButton("❓ 原生PDO抓包说明")
        btn_pdo_help.clicked.connect(self._show_pdo_guide)
        btn_clr_pd = QPushButton("清空流水")
        btn_clr_pd.clicked.connect(self._on_clear_pd_log)
        btn_exp_pd = QPushButton("导出流水 CSV")
        btn_exp_pd.clicked.connect(self._on_export_pd_csv)
        pd_btns.addWidget(btn_pdo_help)
        pd_btns.addWidget(btn_clr_pd)
        pd_btns.addWidget(btn_exp_pd)
        ll.addLayout(pd_btns)
        lay.addWidget(grp_pdlog, stretch=1)

        self.tabs.addTab(tab, "⚡ 协议与挡位")

    def _show_pdo_guide(self) -> None:
        QMessageBox.information(
            self,
            "WITRN K2 快充挡位与原生 PDO 抓包说明",
            "WITRN K2 固件在 USB HID 口下共有两种工作模式：\n\n"
            "1.【常规曲线联机模式（默认即插即用）】\n"
            "• 当 K2 停留在常规 P1/P2/P3 主界面时，固件仅发送 100Hz 电压/电流/D+/D-/CC1/CC2 遥测帧，不发送底层 0xFE 原始 PD 帧。\n"
            "• 在此模式下，OpenK2 会自动实时监测并汇总「本次充电实际触发的所有挡位阶段（5V / 9V / 15V / 20V / PPS 动态调压）」及每一次升压/切挡流水！\n"
            "• 小技巧：此时在 K2 电表 P1 主界面短按机身「OK」键，也可直接在表屏弹出充电头快速 PDO/RDO 列表。\n\n"
            "2.【底层 0xFE 原生 PD 报文抓包模式】\n"
            "• 若需在电脑端抓取充电头广播的全部原生 Source_Capabilities PDO 列表与 RDO 请求报文，请在 K2 机身进入菜单开启「PD联机 / PD抓包」实验功能后重新插拔手机，OpenK2 会自动切换展示全部原生 PDO 挡位与报文细节。",
        )

    def _build_tab_stats(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        self.lbl_session_banner = QLabel("实时采集中 · 采样率 100 Hz")
        self.lbl_session_banner.setStyleSheet("color: #10B981; font-weight: bold;")
        lay.addWidget(self.lbl_session_banner)

        self.tbl_stats = QTableWidget(15, 3)
        self.tbl_stats.setHorizontalHeaderLabels(["统计指标", "全程 (All)", "游标区间 (Range)"])
        self.tbl_stats.verticalHeader().setVisible(False)
        self.tbl_stats.setAlternatingRowColors(True)
        self.tbl_stats.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_stats.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        hdr = self.tbl_stats.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)

        row_titles = [
            "采样点数",
            "持续时间",
            "点数占比",
            "累计容量 (Ah)",
            "累计容量 (mAh)",
            "累计能量 (Wh)",
            "累计能量 (mWh)",
            "电压平均值 (V)",
            "电压最大/最小 (V)",
            "电流平均值 (A)",
            "电流最大/最小 (A)",
            "功率平均值 (W)",
            "功率最大/最小 (W)",
            "最高机内温度 (°C)",
            "表内分组累计",
        ]
        for r, name in enumerate(row_titles):
            it0 = QTableWidgetItem(name)
            it1 = QTableWidgetItem("--")
            it2 = QTableWidgetItem("--")
            it1.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            it2.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tbl_stats.setItem(r, 0, it0)
            self.tbl_stats.setItem(r, 1, it1)
            self.tbl_stats.setItem(r, 2, it2)
            self.tbl_stats.setRowHeight(r, 27)

        lay.addWidget(self.tbl_stats, stretch=1)

        rng_btns = QHBoxLayout()
        btn_rng_csv = QPushButton("导出区间 CSV")
        btn_rng_csv.clicked.connect(lambda: self._on_export("csv", range_only=True))
        btn_rng_db = QPushButton("导出区间 DB")
        btn_rng_db.clicked.connect(lambda: self._on_export("db", range_only=True))
        btn_rng_img = QPushButton("🖼 绘制区间报告图")
        btn_rng_img.setObjectName("StudioBtn")
        btn_rng_img.clicked.connect(lambda: self._on_open_chart_studio(force_scope="range"))
        rng_btns.addWidget(btn_rng_csv)
        rng_btns.addWidget(btn_rng_db)
        rng_btns.addWidget(btn_rng_img)
        lay.addLayout(rng_btns)

        self.tabs.addTab(tab, "📊 统计与测量")

    def _build_tab_triggers(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(9, 9, 9, 9)
        lay.setSpacing(9)

        # 1. Sampling & Storage Rate
        grp_rate = QGroupBox("1. 曲线记录速率与防断电直写")
        gl1 = QVBoxLayout(grp_rate)
        gl1.setSpacing(6)
        hl_r = QHBoxLayout()
        hl_r.addWidget(QLabel("曲线记录频率:"))
        self.cmb_rate = QComboBox()
        self.cmb_rate.addItems([
            "100 Hz (10ms 极速原始)",
            "50 Hz (20ms)",
            "20 Hz (50ms)",
            "10 Hz (100ms)",
            "5 Hz (200ms)",
            "1 Hz (1s 长时老化)",
        ])
        self.cmb_rate.currentIndexChanged.connect(self._on_rate_changed)
        hl_r.addWidget(self.cmb_rate, stretch=1)
        gl1.addLayout(hl_r)

        self.btn_bg_sqlite = QPushButton("▶ 开启后台实时落盘保存 (.db)")
        self.btn_bg_sqlite.setCheckable(True)
        self.btn_bg_sqlite.clicked.connect(self._on_toggle_bg_sqlite)
        gl1.addWidget(self.btn_bg_sqlite)

        self.lbl_bg_path = QLabel("注：容量积分与纹波频谱始终保持 100Hz 满速运行。")
        self.lbl_bg_path.setWordWrap(True)
        self.lbl_bg_path.setStyleSheet("color: #64748B; font-size: 11px;")
        gl1.addWidget(self.lbl_bg_path)
        lay.addWidget(grp_rate)

        # 2. Smart Two-Stage Trigger (Auto-Start + Pre-Armed Auto-Stop)
        grp_trig = QGroupBox("2. 智能两段式自动触发 (上电开录 + 防误触停录)")
        gl2 = QVBoxLayout(grp_trig)
        gl2.setSpacing(7)

        lbl_preset = QLabel("⚡ 一键场景预设 (点击即配好参数并自动过滤空载):")
        lbl_preset.setStyleSheet("color: #94A3B8; font-size: 11px;")
        gl2.addWidget(lbl_preset)

        preset_grid = QGridLayout()
        preset_grid.setSpacing(5)
        presets = [
            ("📱 手机充满自停", "phone_full"),
            ("⚡ 快充涓流截止", "power_low"),
            ("🔋 放电低压保护", "discharge_cut"),
            ("⏱ 30分钟定时测", "timer_30m"),
        ]
        for idx, (p_title, p_code) in enumerate(presets):
            bp = QPushButton(p_title)
            bp.setObjectName("PresetBtn")
            bp.clicked.connect(lambda _c=False, code=p_code: self._apply_trigger_preset(code))
            preset_grid.addWidget(bp, idx // 2, idx % 2)
        gl2.addLayout(preset_grid)

        # Stage 1: Auto-start gate
        self.chk_auto_start = QCheckBox("阶段①：等待插上负载自动从 00:00 开录 (过滤空载)")
        self.chk_auto_start.toggled.connect(self._sync_trigger_config)
        gl2.addWidget(self.chk_auto_start)

        hl_start = QHBoxLayout()
        hl_start.addWidget(QLabel("启动门限电流:"))
        self.spn_start_curr, wrap_start = _make_stepper_spinbox(
            0.005, 20.0, 3, 0.020, 0.080, " A", self._sync_trigger_config
        )
        hl_start.addWidget(wrap_start, stretch=1)
        gl2.addLayout(hl_start)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet("color: #1E293B;")
        gl2.addWidget(sep)

        # Stage 2: Armed Auto-stop
        self.chk_trig_enable = QCheckBox("阶段②：启用自动停录条件 (内置空载防误触保护)")
        self.chk_trig_enable.toggled.connect(self._sync_trigger_config)
        gl2.addWidget(self.chk_trig_enable)

        grid_t = QGridLayout()
        grid_t.setSpacing(6)
        grid_t.addWidget(QLabel("停录条件:"), 0, 0)
        self.cmb_trig_metric = QComboBox()
        self.cmb_trig_metric.addItem("电流 |I| 低于等于 (充满自停)", "current_below")
        self.cmb_trig_metric.addItem("功率 P 低于等于 (涓流自停)", "power_below")
        self.cmb_trig_metric.addItem("电压 V 低于等于 (放电截止)", "voltage_below")
        self.cmb_trig_metric.addItem("电压 V 高于等于 (过压停录)", "voltage_above")
        self.cmb_trig_metric.addItem("电流 |I| 高于等于 (过流停录)", "current_above")
        self.cmb_trig_metric.addItem("录制时长达到 (定时停录)", "duration_reach")
        self.cmb_trig_metric.currentIndexChanged.connect(self._on_trig_metric_changed)
        grid_t.addWidget(self.cmb_trig_metric, 0, 1)

        self.lbl_trig_val_title = QLabel("停录阈值:")
        grid_t.addWidget(self.lbl_trig_val_title, 1, 0)
        self.spn_trig_val, wrap_val = _make_stepper_spinbox(
            0.0, 500.0, 3, 0.020, 0.080, " A", self._sync_trigger_config
        )
        grid_t.addWidget(wrap_val, 1, 1)

        self.lbl_trig_hold_title = QLabel("持续满足:")
        grid_t.addWidget(self.lbl_trig_hold_title, 2, 0)
        self.spn_trig_hold, self.wrap_trig_hold = _make_stepper_spinbox(
            0.5, 3600.0, 1, 1.0, 10.0, " 秒", self._sync_trigger_config
        )
        grid_t.addWidget(self.wrap_trig_hold, 2, 1)
        gl2.addLayout(grid_t)

        self.chk_trig_autosave_img = QCheckBox("触发自动停录时，自动保存 2K 评测报告曲线图")
        self.chk_trig_autosave_img.toggled.connect(self._sync_trigger_config)
        gl2.addWidget(self.chk_trig_autosave_img)

        # Live Trigger State & Countdown Card
        trig_card = QFrame()
        trig_card.setObjectName("TriggerStatusCard")
        tc_lay = QVBoxLayout(trig_card)
        tc_lay.setContentsMargins(9, 8, 9, 8)
        tc_lay.setSpacing(6)

        self.lbl_trig_live = QLabel("⚪ 自动停录未启用")
        self.lbl_trig_live.setWordWrap(True)
        self.lbl_trig_live.setStyleSheet("color: #94A3B8; font-size: 12px; font-weight: bold;")
        tc_lay.addWidget(self.lbl_trig_live)

        self.prg_trig = QProgressBar()
        self.prg_trig.setRange(0, 100)
        self.prg_trig.setValue(0)
        self.prg_trig.setFixedHeight(15)
        self.prg_trig.setVisible(False)
        tc_lay.addWidget(self.prg_trig)

        act_row = QHBoxLayout()
        act_row.setSpacing(6)
        self.btn_trig_rearm = QPushButton("↺ 清零并重新待命")
        self.btn_trig_rearm.clicked.connect(self._on_reset_session)
        self.btn_trig_force = QPushButton("⚡ 立即强制激活监控")
        self.btn_trig_force.setToolTip("跳过等待负载上电保护，立即对当前数值开始停录倒计时")
        self.btn_trig_force.setEnabled(False)
        self.btn_trig_force.clicked.connect(self._on_force_arm_trigger)
        act_row.addWidget(self.btn_trig_rearm)
        act_row.addWidget(self.btn_trig_force)
        tc_lay.addLayout(act_row)

        gl2.addWidget(trig_card)
        lay.addWidget(grp_trig)

        lay.addStretch()
        self.tabs.addTab(tab, "⚙ 采样与触发")

    def _build_tab_device_raw(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        grp_hw = QGroupBox("硬件设备与通信状态")
        fl = QGridLayout(grp_hw)
        self.lbl_hw_fields: Dict[str, QLabel] = {}
        hw_keys = [
            ("model", "设备型号:"),
            ("vidpid", "VID / PID:"),
            ("fw", "固件版本:"),
            ("sn", "硬件序列号:"),
            ("usb_sn", "USB描述符SN:"),
            ("fps", "HID包率 / 校验:"),
        ]
        for idx, (k, title) in enumerate(hw_keys):
            t_lbl = QLabel(title)
            t_lbl.setStyleSheet("color: #94A3B8;")
            v_lbl = QLabel("--")
            v_lbl.setStyleSheet("font-family: 'Consolas'; font-weight: bold;")
            fl.addWidget(t_lbl, idx, 0)
            fl.addWidget(v_lbl, idx, 1)
            self.lbl_hw_fields[k] = v_lbl
        lay.addWidget(grp_hw)

        grp_raw = QGroupBox("64字节 HID 原始报文实时透视 (0xFF 0x55)")
        rl = QVBoxLayout(grp_raw)
        self.txt_raw_hex = QPlainTextEdit()
        self.txt_raw_hex.setReadOnly(True)
        self.txt_raw_hex.setPlaceholderText("切换到此标签页时自动捕获并解析最新 64 字节 HID 原始报文...")
        rl.addWidget(self.txt_raw_hex, stretch=1)
        lay.addWidget(grp_raw, stretch=1)

        self.tabs.addTab(tab, "🔍 设备与原始帧")

    def _init_plots(self) -> None:
        self.graph_win.clear()
        bg = "#090D16" if self.dark_mode else "#FFFFFF"
        fg = "#94A3B8" if self.dark_mode else "#334155"
        self.graph_win.setBackground(bg)

        self.plots: List[pg.PlotItem] = []
        self.curves: Dict[str, pg.PlotDataItem] = {}

        if self.stacked_layout_mode:
            p_vi = self.graph_win.addPlot(row=0, col=0)
            p_vi.setLabel("left", "电压 / 电流", units="V / A", color=fg)
            self.graph_win.nextRow()

            p_pw = self.graph_win.addPlot(row=1, col=0)
            p_pw.setLabel("left", "功率", units="W", color=fg)
            p_pw.setXLink(p_vi)
            self.graph_win.nextRow()

            any_aux = any(
                self.chk_channels[k].isChecked() for k in ("dp", "dm", "cc1", "cc2", "t_in", "t_ntc")
            )
            if any_aux:
                p_aux = self.graph_win.addPlot(row=2, col=0)
                p_aux.setLabel("left", "D± / CC / 温度", color=fg)
                p_aux.setXLink(p_vi)
                self.graph_win.nextRow()
                self.plots = [p_vi, p_pw, p_aux]
                minimap_row = 3
            else:
                self.plots = [p_vi, p_pw]
                minimap_row = 2

            self.main_plot = p_vi
            self.plots[-1].setLabel("bottom", "时间 (s)", color=fg)
        else:
            p_all = self.graph_win.addPlot(row=0, col=0)
            p_all.setLabel("left", "幅值", color=fg)
            p_all.setLabel("bottom", "时间 (s)", color=fg)
            self.graph_win.nextRow()
            self.plots = [p_all]
            self.main_plot = p_all
            minimap_row = 1

        for p in self.plots:
            p.showGrid(x=True, y=True, alpha=0.18)
            p.setDownsampling(auto=True, mode="peak")
            p.setClipToView(True)
            p.addLegend(offset=(10, 8))
            p.vb.sigRangeChangedManually.connect(self._on_user_manual_zoom)

        self.minimap_plot = self.graph_win.addPlot(row=minimap_row, col=0)
        self.minimap_plot.setMaximumHeight(74)
        self.minimap_plot.hideAxis("left")
        self.minimap_plot.showGrid(x=True, y=False, alpha=0.12)
        self.minimap_curve_v = self.minimap_plot.plot(pen=pg.mkPen(CHANNEL_COLORS["v"], width=1.2))
        self.minimap_curve_i = self.minimap_plot.plot(pen=pg.mkPen(CHANNEL_COLORS["i"], width=1.2))

        self.cursor_region = pg.LinearRegionItem(
            values=[0.0, 5.0],
            brush=pg.mkBrush(56, 189, 248, 35),
            pen=pg.mkPen("#38BDF8", width=1.8),
        )
        self.cursor_region.setVisible(self.cursor_enabled)
        self.cursor_region.sigRegionChanged.connect(self._on_cursor_moved)
        self.main_plot.addItem(self.cursor_region)

        self.vline_hover = pg.InfiniteLine(
            angle=90, movable=False, pen=pg.mkPen("#64748B", width=1, style=Qt.PenStyle.DashLine)
        )
        self.main_plot.addItem(self.vline_hover, ignoreBounds=True)
        self._mouse_proxy = pg.SignalProxy(
            self.main_plot.scene().sigMouseMoved, rateLimit=45, slot=self._on_mouse_moved
        )

        self._create_channel_curves()

    def _init_ripple_plots(self) -> None:
        self.ripple_graph.clear()
        bg = "#090D16" if self.dark_mode else "#FFFFFF"
        fg = "#94A3B8" if self.dark_mode else "#334155"
        self.ripple_graph.setBackground(bg)

        self.rip_time_plot = self.ripple_graph.addPlot(row=0, col=0, title="交流耦合纹波波形 (AC-Coupled ΔV / ΔI)")
        self.rip_time_plot.setLabel("left", "交流分量幅值", units="mV / mA", color=fg)
        self.rip_time_plot.setLabel("bottom", "窗口相对时间 (s)", color=fg)
        self.rip_time_plot.showGrid(x=True, y=True, alpha=0.22)
        self.rip_time_plot.addLegend(offset=(10, 8))

        self.rip_zero_line = pg.InfiniteLine(angle=0, pos=0.0, pen=pg.mkPen("#475569", width=1))
        self.rip_env_hi = pg.InfiniteLine(
            angle=0, pos=0.0, pen=pg.mkPen("#FBBF24", width=1.2, style=Qt.PenStyle.DashLine)
        )
        self.rip_env_lo = pg.InfiniteLine(
            angle=0, pos=0.0, pen=pg.mkPen("#FBBF24", width=1.2, style=Qt.PenStyle.DashLine)
        )
        self.rip_time_plot.addItem(self.rip_zero_line)
        self.rip_time_plot.addItem(self.rip_env_hi)
        self.rip_time_plot.addItem(self.rip_env_lo)

        self.rip_curve_dv = self.rip_time_plot.plot(name="ΔV 电压纹波 (mV)", pen=pg.mkPen("#2DD4BF", width=1.9))
        self.rip_curve_di = self.rip_time_plot.plot(name="ΔI 电流纹波 (mA)", pen=pg.mkPen("#F43F5E", width=1.5))

        self.ripple_graph.nextRow()

        self.rip_fft_plot = self.ripple_graph.addPlot(row=1, col=0, title="电压纹波 FFT 频谱分析 (0 – 50 Hz)")
        self.rip_fft_plot.setLabel("left", "频谱幅值 (mV)", color=fg)
        self.rip_fft_plot.setLabel("bottom", "频率 Frequency (Hz)", color=fg)
        self.rip_fft_plot.showGrid(x=True, y=True, alpha=0.22)
        self.rip_fft_curve = self.rip_fft_plot.plot(
            pen=pg.mkPen("#38BDF8", width=1.8),
            fillLevel=0.0,
            brush=pg.mkBrush(56, 189, 248, 45),
        )
        self.rip_fft_peak = pg.ScatterPlotItem(size=9, brush=pg.mkBrush("#FB923C"), pen=pg.mkPen("#FFFFFF", width=1))
        self.rip_fft_plot.addItem(self.rip_fft_peak)

    def _create_channel_curves(self) -> None:
        for c in self.curves.values():
            c.clear()
        self.curves.clear()

        if self.stacked_layout_mode:
            p_vi = self.plots[0]
            p_pw = self.plots[1]
            p_aux = self.plots[2] if len(self.plots) > 2 else p_vi
            target_map = {
                "v": p_vi,
                "i": p_vi,
                "p": p_pw,
                "dp": p_aux,
                "dm": p_aux,
                "cc1": p_aux,
                "cc2": p_aux,
                "t_in": p_aux,
                "t_ntc": p_aux,
            }
        else:
            target_map = {k: self.main_plot for k in CHANNEL_COLORS}

        names = {
            "v": "电压 V",
            "i": "电流 A",
            "p": "功率 W",
            "dp": "D+ (V)",
            "dm": "D- (V)",
            "cc1": "CC1 (V)",
            "cc2": "CC2 (V)",
            "t_in": "机内温度 °C",
            "t_ntc": "外置NTC °C",
        }
        for key, cb in self.chk_channels.items():
            if cb.isChecked():
                self.curves[key] = target_map[key].plot(name=names[key], pen=pg.mkPen(CHANNEL_COLORS[key], width=1.8))

    def _rebuild_plot_curves(self) -> None:
        self._init_plots()
        self._refresh_waveforms()

    def _setup_shortcuts(self) -> None:
        act_pause = QAction(self)
        act_pause.setShortcut(QKeySequence(Qt.Key.Key_Space))
        act_pause.triggered.connect(self.btn_pause.click)
        self.addAction(act_pause)

        act_cursor = QAction(self)
        act_cursor.setShortcut(QKeySequence("M"))
        act_cursor.triggered.connect(self.btn_cursor.click)
        self.addAction(act_cursor)

        act_fit = QAction(self)
        act_fit.setShortcut(QKeySequence("R"))
        act_fit.triggered.connect(self._fit_full_view)
        self.addAction(act_fit)

        act_rip = QAction(self)
        act_rip.setShortcut(QKeySequence("W"))
        act_rip.triggered.connect(lambda: self._switch_scope_page(1 if self.scope_stack.currentIndex() == 0 else 0))
        self.addAction(act_rip)

        act_studio = QAction(self)
        act_studio.setShortcut(QKeySequence("P"))
        act_studio.triggered.connect(lambda: self._on_open_chart_studio())
        self.addAction(act_studio)

    def _switch_scope_page(self, page_idx: int) -> None:
        self.scope_stack.setCurrentIndex(page_idx)
        self.btn_mode_wave.setChecked(page_idx == 0)
        self.btn_mode_ripple.setChecked(page_idx == 1)

    def _on_ripple_win_changed(self, idx: int) -> None:
        self.ripple_window_s = {0: 1.0, 1: 2.0, 2: 5.0, 3: 10.0}.get(idx, 2.0)

    def _on_toggle_ripple_freeze(self, frozen: bool) -> None:
        with self.recorder.lock:
            self.recorder.ripple_frozen = frozen
        self.btn_rip_freeze.setText("▶ 恢复实时纹波" if frozen else "⏸ 锁定纹波波形 (Hold)")

    def _apply_theme(self) -> None:
        self.setStyleSheet(DARK_QSS if self.dark_mode else LIGHT_QSS)
        self.btn_theme.setText("☀ 浅色" if self.dark_mode else "🌙 深色")
        self._init_plots()
        self._init_ripple_plots()

    def _on_toggle_theme(self) -> None:
        self.dark_mode = not self.dark_mode
        self._apply_theme()

    def _on_layout_mode_changed(self, idx: int) -> None:
        self.stacked_layout_mode = (idx == 0)
        self._init_plots()
        self._refresh_waveforms()

    def _on_abs_i_toggled(self, checked: bool) -> None:
        self.abs_current_mode = checked
        self._refresh_waveforms()

    def _on_window_combo_changed(self, idx: int) -> None:
        mapping = {0: 10.0, 1: 30.0, 2: 60.0, 3: 300.0, 4: None, 5: -1.0}
        self.follow_window_s = mapping.get(idx, 30.0)
        if self.follow_window_s is None:
            self._fit_full_view()

    def _on_user_manual_zoom(self) -> None:
        if self.cmb_window.currentIndex() != 5:
            self.cmb_window.blockSignals(True)
            self.cmb_window.setCurrentIndex(5)
            self.cmb_window.blockSignals(False)
            self.follow_window_s = -1.0

    def _fit_full_view(self) -> None:
        self.cmb_window.blockSignals(True)
        self.cmb_window.setCurrentIndex(4)
        self.cmb_window.blockSignals(False)
        self.follow_window_s = None
        for p in self.plots:
            p.enableAutoRange()

    def _on_toggle_pause(self, checked: bool) -> None:
        self.recorder.set_paused(checked)
        self.btn_pause.setText("▶ 继续记录" if checked else "⏸ 暂停记录")

    def _on_reset_session(self) -> None:
        self.recorder.reset()
        self.pd_tracker.reset()
        self.stage_tracker.reset()
        self._last_timeline_counter = -1
        self.btn_pause.blockSignals(True)
        self.btn_pause.setChecked(False)
        self.btn_pause.setText("⏸ 暂停记录")
        self.btn_pause.blockSignals(False)
        self.btn_return_live.setVisible(False)
        self.btn_bg_sqlite.setChecked(False)
        self.btn_bg_sqlite.setText("▶ 开启后台实时落盘保存 (.db)")
        self.btn_rip_freeze.setChecked(False)
        self._refresh_waveforms()
        self._update_protocol_tab(None, force_table=True)
        self._on_stats_tick()

    def _on_toggle_cursor(self, checked: bool) -> None:
        if checked and self.scope_stack.currentIndex() != 0:
            self._switch_scope_page(0)
        self.cursor_enabled = checked
        self.cursor_region.setVisible(checked)
        if checked:
            vr = self.main_plot.viewRange()[0]
            span = max(0.5, vr[1] - vr[0])
            self.cursor_region.setRegion([vr[0] + span * 0.25, vr[0] + span * 0.75])
        self._on_stats_tick()

    def _on_cursor_moved(self) -> None:
        if self.cursor_enabled:
            self._on_stats_tick()

    def _on_rate_changed(self, idx: int) -> None:
        hz_list = [100, 50, 20, 10, 5, 1]
        self.recorder.set_rate_hz(hz_list[idx])

    def _on_trig_metric_changed(self, _idx: int = 0) -> None:
        metric = self.cmb_trig_metric.currentData()
        self._updating_trig_widgets = True
        try:
            if metric in ("current_below", "current_above"):
                self.spn_trig_val.setDecimals(3)
                self.spn_trig_val.setSingleStep(0.020 if metric == "current_below" else 0.100)
                self.spn_trig_val.setSuffix(" A")
            elif metric == "power_below":
                self.spn_trig_val.setDecimals(2)
                self.spn_trig_val.setSingleStep(0.20)
                self.spn_trig_val.setSuffix(" W")
            elif metric in ("voltage_below", "voltage_above"):
                self.spn_trig_val.setDecimals(2)
                self.spn_trig_val.setSingleStep(0.10)
                self.spn_trig_val.setSuffix(" V")
            elif metric == "duration_reach":
                self.spn_trig_val.setDecimals(1)
                self.spn_trig_val.setSingleStep(5.0)
                self.spn_trig_val.setSuffix(" 分钟")
                if self.spn_trig_val.value() < 1.0:
                    self.spn_trig_val.setValue(30.0)

            is_dur = (metric == "duration_reach")
            self.lbl_trig_hold_title.setVisible(not is_dur)
            self.wrap_trig_hold.setVisible(not is_dur)
            self.lbl_trig_val_title.setText("目标时长:" if is_dur else "停录阈值:")
        finally:
            self._updating_trig_widgets = False
        self._sync_trigger_config()

    def _apply_trigger_preset(self, code: str) -> None:
        self._updating_trig_widgets = True
        try:
            if code == "phone_full":
                self.chk_auto_start.setChecked(True)
                self.spn_start_curr.setValue(0.080)
                self.chk_trig_enable.setChecked(True)
                self.cmb_trig_metric.setCurrentIndex(0)  # current_below
                self.spn_trig_val.setDecimals(3)
                self.spn_trig_val.setSingleStep(0.020)
                self.spn_trig_val.setSuffix(" A")
                self.spn_trig_val.setValue(0.080)
                self.spn_trig_hold.setValue(12.0)
            elif code == "power_low":
                self.chk_auto_start.setChecked(True)
                self.spn_start_curr.setValue(0.100)
                self.chk_trig_enable.setChecked(True)
                self.cmb_trig_metric.setCurrentIndex(1)  # power_below
                self.spn_trig_val.setDecimals(2)
                self.spn_trig_val.setSingleStep(0.20)
                self.spn_trig_val.setSuffix(" W")
                self.spn_trig_val.setValue(1.50)
                self.spn_trig_hold.setValue(10.0)
            elif code == "discharge_cut":
                self.chk_auto_start.setChecked(True)
                self.spn_start_curr.setValue(0.050)
                self.chk_trig_enable.setChecked(True)
                self.cmb_trig_metric.setCurrentIndex(2)  # voltage_below
                self.spn_trig_val.setDecimals(2)
                self.spn_trig_val.setSingleStep(0.10)
                self.spn_trig_val.setSuffix(" V")
                self.spn_trig_val.setValue(3.20)
                self.spn_trig_hold.setValue(3.0)
            elif code == "timer_30m":
                self.chk_auto_start.setChecked(True)
                self.spn_start_curr.setValue(0.080)
                self.chk_trig_enable.setChecked(True)
                self.cmb_trig_metric.setCurrentIndex(5)  # duration_reach
                self.spn_trig_val.setDecimals(1)
                self.spn_trig_val.setSingleStep(5.0)
                self.spn_trig_val.setSuffix(" 分钟")
                self.spn_trig_val.setValue(30.0)

            is_dur = (self.cmb_trig_metric.currentData() == "duration_reach")
            self.lbl_trig_hold_title.setVisible(not is_dur)
            self.wrap_trig_hold.setVisible(not is_dur)
            self.lbl_trig_val_title.setText("目标时长:" if is_dur else "停录阈值:")
        finally:
            self._updating_trig_widgets = False

        self._sync_trigger_config()
        # Ensure pause toggle UI matches recorder if preset cleared idle buffer
        if not self.recorder.paused and self.btn_pause.isChecked():
            self.btn_pause.blockSignals(True)
            self.btn_pause.setChecked(False)
            self.btn_pause.setText("⏸ 暂停记录")
            self.btn_pause.blockSignals(False)
        self._refresh_waveforms()
        self._on_stats_tick()

    def _sync_trigger_config(self) -> None:
        if self._updating_trig_widgets:
            return
        cfg = TriggerConfig(
            auto_start=self.chk_auto_start.isChecked(),
            start_current_a=self.spn_start_curr.value(),
            enabled=self.chk_trig_enable.isChecked(),
            metric=self.cmb_trig_metric.currentData(),
            threshold=self.spn_trig_val.value(),
            hold_seconds=self.spn_trig_hold.value(),
            auto_save_image=self.chk_trig_autosave_img.isChecked(),
        )
        self.recorder.update_trigger_config(cfg)
        self._refresh_trigger_status_ui()

    def _on_force_arm_trigger(self) -> None:
        self.recorder.force_arm_stop_trigger()
        self._refresh_trigger_status_ui()

    def _refresh_trigger_status_ui(self) -> None:
        trig_st = self.recorder.consume_trigger_state()
        color_by_code = {
            "off": "#64748B",
            "wait_start": "#FBBF24",
            "wait_arm": "#FBBF24",
            "monitoring": "#10B981",
            "counting": "#FB923C",
            "triggered": "#38BDF8",
        }
        col = color_by_code.get(trig_st.code, "#94A3B8")
        self.lbl_trig_live.setText(trig_st.text)
        self.lbl_trig_live.setStyleSheet(f"color: {col}; font-size: 12px; font-weight: bold;")

        show_bar = trig_st.code in ("counting", "triggered")
        self.prg_trig.setVisible(show_bar)
        if show_bar:
            self.prg_trig.setValue(int(round(trig_st.progress * 100.0)))

        self.btn_trig_force.setEnabled(trig_st.code in ("wait_arm", "wait_start") and self.chk_trig_enable.isChecked())

        # Optional automatic 2K report image export upon auto-stop!
        if trig_st.just_triggered and self.recorder.trigger.auto_save_image:
            saved_path = self._auto_export_report_image()
            if saved_path:
                self.lbl_trig_live.setText(f"{trig_st.text}\n🖼 已自动保存 2K 报告图: {os.path.basename(saved_path)}")

    def _auto_export_report_image(self) -> Optional[str]:
        try:
            snap = self.worker.snapshot()
            dev = snap["device"]
            dev_lbl = f"{dev.display_name} {dev.firmware_version}".strip() if dev else "WITRN.K2"
            opts = ChartExportOptions(
                title="WITRN K2 自动触发停录测试报告",
                subtitle=f"触发条件: {self.recorder.auto_paused_reason}",
                scope_mode="all",
                style_mode="poster",
                theme="dark" if self.dark_mode else "light",
                width=2560,
                height=1440,
                device_label=dev_lbl,
            )
            img = render_report_qimage(self.recorder, self.stage_tracker, opts)
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            out_path = os.path.join(self.data_dir, f"OpenK2_AutoReport_{ts}.png")
            if img.save(out_path, "PNG"):
                return out_path
        except Exception:
            pass
        return None

    def _on_open_chart_studio(self, force_scope: Optional[str] = None) -> None:
        snap = self.worker.snapshot()
        dev = snap["device"]
        dev_lbl = "WITRN.K2"
        if dev is not None:
            fw = f" {dev.firmware_version}" if dev.firmware_version else ""
            sn = f" [SN:{dev.hardware_sn}]" if dev.hardware_sn else ""
            dev_lbl = f"{dev.display_name}{fw}{sn}"

        if self.cursor_enabled:
            rgn = self.cursor_region.getRegion()
            t0, t1 = float(rgn[0]), float(rgn[1])
        else:
            vr = self.main_plot.viewRange()[0]
            t0, t1 = float(vr[0]), float(vr[1])

        if force_scope is not None:
            scope = force_scope
        elif self.scope_stack.currentIndex() == 1:
            scope = "ripple"
        elif self.cursor_enabled:
            scope = "range"
        else:
            scope = "all"

        default_opts = ChartExportOptions(
            title="WITRN K2 快充与纹波监测测试报告" if scope == "ripple" else "WITRN K2 快充全程监测测试报告",
            scope_mode=scope,
            style_mode="poster",
            theme="dark" if self.dark_mode else "light",
            width=2560,
            height=1440,
            show_v=self.chk_channels["v"].isChecked(),
            show_i=self.chk_channels["i"].isChecked(),
            show_p=self.chk_channels["p"].isChecked(),
            show_dpdm=self.chk_channels["dp"].isChecked() or self.chk_channels["dm"].isChecked(),
            show_cc=self.chk_channels["cc1"].isChecked() or self.chk_channels["cc2"].isChecked(),
            show_temp=True,
            abs_current=True,
            t_start=t0,
            t_end=t1,
            device_label=dev_lbl,
        )
        dlg = ChartStudioDialog(self, self.recorder, self.stage_tracker, self.data_dir, default_opts)
        dlg.exec()

    def _on_toggle_bg_sqlite(self, checked: bool) -> None:
        if checked:
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            path = os.path.join(self.data_dir, f"K2_BG_{ts}.db")
            try:
                self.recorder.start_background_sqlite(path)
                self.btn_bg_sqlite.setText("⏹ 停止后台自动落盘")
                self.lbl_bg_path.setText(f"正在实时写入: {path}")
            except Exception as exc:
                self.btn_bg_sqlite.setChecked(False)
                QMessageBox.warning(self, "后台保存失败", str(exc))
        else:
            self.recorder.stop_background_sqlite()
            self.btn_bg_sqlite.setText("▶ 开启后台实时落盘保存 (.db)")
            self.lbl_bg_path.setText(f"已停止后台写入。目录: {self.data_dir}")

    def _on_tab_changed(self, idx: int) -> None:
        self.worker.capture_raw_hex = (idx == 3)

    def _on_device_combo_changed(self, idx: int) -> None:
        path = self.cmb_devices.itemData(idx)
        if path:
            self.worker.select_device(path)

    def _on_mouse_moved(self, evt) -> None:
        pos = evt[0]
        if not self.main_plot.sceneBoundingRect().contains(pos):
            return
        mouse_pt = self.main_plot.vb.mapSceneToView(pos)
        x = mouse_pt.x()
        self.vline_hover.setPos(x)

        with self.recorder.lock:
            n = len(self.recorder.t)
            if n == 0:
                return
            idx = min(n - 1, max(0, bisect.bisect_left(self.recorder.t, x)))
            t_v = self.recorder.t[idx]
            v_v = self.recorder.v[idx]
            i_v = self.recorder.i[idx]
            p_v = self.recorder.p[idx]
            dp_v = self.recorder.dp[idx]
            dm_v = self.recorder.dm[idx]
            cc1_v = self.recorder.cc1[idx]
            cc2_v = self.recorder.cc2[idx]
            tin_v = self.recorder.t_in[idx]

        self.lbl_hover.setText(
            f"[光标瞬时值] t={format_duration_witrn(t_v)} ({t_v:.3f}s) | "
            f"V={v_v:.5f}V | I={i_v:+.5f}A | P={p_v:.5f}W | "
            f"D+={dp_v:.2f}V D-={dm_v:.2f}V CC1={cc1_v:.1f}V CC2={cc2_v:.1f}V | 机内={tin_v:.1f}°C"
        )

    def _on_ui_tick(self) -> None:
        snap = self.worker.snapshot()

        devs = snap["devices"]
        cur_paths = [self.cmb_devices.itemData(i) for i in range(self.cmb_devices.count())]
        new_paths = [d.path for d in devs]
        if cur_paths != new_paths:
            self.cmb_devices.blockSignals(True)
            self.cmb_devices.clear()
            for d in devs:
                fw = f" {d.firmware_version}" if d.firmware_version else ""
                sn = f" [SN:{d.hardware_sn}]" if d.hardware_sn else ""
                self.cmb_devices.addItem(f"{d.display_name}{fw}{sn}", d.path)
            if not devs:
                self.cmb_devices.addItem("未检测到 WITRN USB 电流表", "")
            self.cmb_devices.blockSignals(False)

        dev = snap["device"]
        if snap["connected"] and dev is not None:
            hz = snap["packet_rate_hz"]
            fw_txt = f"·{dev.firmware_version}" if dev.firmware_version else ""
            # Fixed 3-char monospace rate field + fixed QLabel width -> zero layout jitter!
            self.lbl_conn_dot.setText(f"● 已连接 {dev.display_name}{fw_txt} ({hz:3.0f} Hz)")
            self.lbl_conn_dot.setStyleSheet(
                "color: #10B981; font-family: 'Consolas', 'Microsoft YaHei UI', monospace; font-weight: bold;"
            )
        else:
            self.lbl_conn_dot.setText("● 设备未连接 (等待插入 HID 口)")
            self.lbl_conn_dot.setStyleSheet(
                "color: #EF4444; font-family: 'Consolas', 'Microsoft YaHei UI', monospace; font-weight: bold;"
            )

        if self.recorder.paused and not self.btn_pause.isChecked() and not self.recorder.offline_mode:
            self.btn_pause.blockSignals(True)
            self.btn_pause.setChecked(True)
            self.btn_pause.setText("▶ 继续记录")
            self.btn_pause.blockSignals(False)

        frame = snap["latest_frame"]
        pd_snap = self.pd_tracker.snapshot()
        rdo = pd_snap["active_rdo"]

        if frame is not None and not self.recorder.offline_mode:
            self.card_v.lbl_value.setText(f"{frame.voltage_v:.5f} V")
            self.card_v.lbl_badge.setText(f"Group #{frame.group}")

            dir_arrow = "← 正向" if frame.current_a >= 0 else "→ 反向"
            i_disp = abs(frame.current_a) if self.abs_current_mode else frame.current_a
            self.card_i.lbl_value.setText(
                f"{i_disp:+.5f} A" if not self.abs_current_mode else f"{i_disp:.5f} A"
            )
            self.card_i.lbl_badge.setText(dir_arrow)

            self.card_p.lbl_value.setText(f"{frame.power_w:.5f} W")
            r_str = (
                f"等效阻抗: {frame.resistance_ohm:.2f} Ω"
                if frame.resistance_ohm is not None
                else "等效阻抗: ∞ Ω (空载)"
            )
            self.card_p.lbl_sub.setText(r_str)

            if rdo is not None and frame.voltage_v >= 1.0:
                p_badge = pd_snap["pd_revision"] or "USB-PD"
                if rdo.req_voltage_v is not None:
                    gear_main = f"PDO#{rdo.pdo_index} {rdo.req_voltage_v:.2f}V/{rdo.req_current_a:.2f}A"
                else:
                    gear_main = f"PDO#{rdo.pdo_index} · {frame.gear_hint}"
                self.card_proto.lbl_badge.setText(p_badge)
                self.card_proto.lbl_value.setText(gear_main)
            else:
                self.card_proto.lbl_badge.setText(frame.protocol_hint)
                self.card_proto.lbl_value.setText(frame.gear_hint)

            self.card_proto.lbl_sub.setText(
                f"D+:{frame.dp_v:.2f} D-:{frame.dm_v:.2f} | CC:{frame.cc1_v:.1f}/{frame.cc2_v:.1f}V"
            )

            ntc_str = f"{frame.temp_ntc_c:.1f}°C" if frame.temp_ntc_c is not None else "未接入"
            self.card_temp.lbl_value.setText(f"{frame.temp_internal_c:.1f} °C")
            self.card_temp.lbl_badge.setText(f"NTC:{ntc_str}")
            self.card_temp.lbl_sub.setText(f"表内开机: {format_hms(frame.meter_uptime_s)}")

        with self.recorder.lock:
            n_pts = len(self.recorder.t)
            dur_s = (self.recorder.t[-1] - self.recorder.t[0]) if n_pts > 1 else 0.0
            s_ah = self.recorder.session_ah
            s_wh = self.recorder.session_wh
            v_min = 0.0 if math.isinf(self.recorder.v_min) else self.recorder.v_min
            v_max = self.recorder.v_max
            i_min = 0.0 if math.isinf(self.recorder.i_min) else self.recorder.i_min
            i_max = self.recorder.i_max

        self.card_v.lbl_sub.setText(f"峰 {v_max:.4f}V · 谷 {v_min:.4f}V")
        self.card_i.lbl_sub.setText(f"峰 {i_max:.4f}A · 谷 {i_min:.4f}A")
        self.card_energy.lbl_value.setText(f"{s_wh:.4f} Wh")
        self.card_energy.lbl_badge.setText(f"{s_ah * 1000.0:.2f} mAh")
        self.card_energy.lbl_sub.setText(f"时长 {format_hms(dur_s)} · {n_pts:,} 点")

        if self.scope_stack.currentIndex() == 0:
            self._refresh_waveforms()
        else:
            self._refresh_ripple_scope()

    def _refresh_waveforms(self) -> None:
        with self.recorder.lock:
            n = len(self.recorder.t)
            if n == 0:
                for c in self.curves.values():
                    c.clear()
                self.minimap_curve_v.clear()
                self.minimap_curve_i.clear()
                return

            t_arr = np.frombuffer(self.recorder.t, dtype=np.float64).copy()
            v_arr = np.frombuffer(self.recorder.v, dtype=np.float64).copy()
            i_raw = np.frombuffer(self.recorder.i, dtype=np.float64).copy()
            i_arr = np.abs(i_raw) if self.abs_current_mode else i_raw
            data_np: Dict[str, np.ndarray] = {"v": v_arr, "i": i_arr}

            for opt_key, buf_attr in (
                ("p", "p"),
                ("dp", "dp"),
                ("dm", "dm"),
                ("cc1", "cc1"),
                ("cc2", "cc2"),
                ("t_in", "t_in"),
                ("t_ntc", "t_ntc"),
            ):
                if opt_key in self.curves:
                    data_np[opt_key] = np.frombuffer(getattr(self.recorder, buf_attr), dtype=np.float64).copy()

        for key, curve in self.curves.items():
            if key in data_np:
                curve.setData(t_arr, data_np[key])

        step = max(1, n // 1000)
        self.minimap_curve_v.setData(t_arr[::step], v_arr[::step])
        self.minimap_curve_i.setData(t_arr[::step], i_arr[::step])

        if not self.recorder.offline_mode and not self.recorder.paused:
            if self.follow_window_s is not None and self.follow_window_s > 0:
                t_max = float(t_arr[-1])
                t_min = max(0.0, t_max - self.follow_window_s)
                self.main_plot.blockSignals(True)
                self.main_plot.setXRange(t_min, max(t_min + 1.0, t_max), padding=0.01)
                self.main_plot.blockSignals(False)

    def _refresh_ripple_scope(self, update_hud_only: bool = False) -> None:
        rip = self.recorder.compute_ripple(window_s=self.ripple_window_s)
        if not rip.valid:
            return

        self.card_ripple.lbl_value.setText(f"{rip.v_pp_mv:.2f} mVpp")
        self.card_ripple.lbl_badge.setText(rip.grade_label.split()[0])
        self.card_ripple.lbl_badge.setStyleSheet(
            f"color: {rip.grade_color}; font-size: 11px; font-weight: bold;"
        )
        self.card_ripple.lbl_sub.setText(
            f"RMS:{rip.v_rms_mv:.2f}mV · {rip.ripple_pct:.2f}% · Ipp:{rip.i_pp_ma:.1f}mA"
        )

        if update_hud_only:
            return

        self.lbl_rip_metrics["vdc"].setText(f"{rip.v_dc:.4f} V")
        self.lbl_rip_metrics["vpp"].setText(f"{rip.v_pp_mv:.2f} mV")
        self.lbl_rip_metrics["vrms"].setText(f"{rip.v_rms_mv:.2f} mV")
        self.lbl_rip_metrics["pct"].setText(f"{rip.ripple_pct:.3f} %")
        self.lbl_rip_metrics["ipp"].setText(f"{rip.i_pp_ma:.1f} / {rip.i_rms_ma:.1f} mA")
        self.lbl_rip_metrics["ppp"].setText(f"{rip.p_pp_mw:.2f} mW")
        self.lbl_rip_metrics["freq"].setText(f"{rip.dom_freq_hz:.1f} Hz ({rip.dom_amp_mv:.2f}mV)")
        self.lbl_rip_metrics["grade"].setText(rip.grade_label)
        self.lbl_rip_metrics["grade"].setStyleSheet(
            f"color: {rip.grade_color}; font-family: 'Consolas', 'Microsoft YaHei UI'; font-size: 15px; font-weight: bold;"
        )

        if self.chk_rip_v.isChecked():
            self.rip_curve_dv.setData(rip.t_rel, rip.dv_mv)
        else:
            self.rip_curve_dv.clear()

        if self.chk_rip_i.isChecked():
            self.rip_curve_di.setData(rip.t_rel, rip.di_ma)
        else:
            self.rip_curve_di.clear()

        show_env = self.chk_rip_env.isChecked() and self.chk_rip_v.isChecked()
        self.rip_env_hi.setVisible(show_env)
        self.rip_env_lo.setVisible(show_env)
        if show_env and len(rip.dv_mv) > 0:
            self.rip_env_hi.setPos(float(np.max(rip.dv_mv)))
            self.rip_env_lo.setPos(float(np.min(rip.dv_mv)))

        self.rip_fft_curve.setData(rip.fft_freqs_hz, rip.fft_mag_mv)
        if rip.dom_freq_hz > 0:
            self.rip_fft_peak.setData([rip.dom_freq_hz], [rip.dom_amp_mv])
        else:
            self.rip_fft_peak.clear()

    def _update_protocol_tab(self, frame, force_table: bool = False) -> None:
        pd_snap = self.pd_tracker.snapshot()
        st_snap = self.stage_tracker.snapshot()
        rdo = pd_snap["active_rdo"]

        active_pill_key: Optional[str] = None
        if frame is not None and frame.voltage_v >= 1.0:
            if rdo is not None and rdo.pdo_kind in ("PPS", "EPR AVS"):
                active_pill_key = "PPS"
            elif frame.nominal_rail_v in (5, 9, 12, 15, 20):
                active_pill_key = str(frame.nominal_rail_v)
            elif frame.nominal_rail_v is not None and frame.nominal_rail_v >= 28:
                active_pill_key = "EPR"
            else:
                active_pill_key = "PPS"

        idle_bg = "#0F172A" if self.dark_mode else "#F1F5F9"
        idle_bd = "#1E293B" if self.dark_mode else "#CBD5E1"
        for k, pill in self.lbl_rail_pills.items():
            if k == active_pill_key:
                pill.setStyleSheet(
                    "background-color: #059669; color: #FFFFFF; border: 1px solid #10B981; "
                    "border-radius: 4px; padding: 3px 5px; font-family: 'Consolas'; font-weight: bold; font-size: 11px;"
                )
            else:
                pill.setStyleSheet(
                    f"background-color: {idle_bg}; color: #64748B; border: 1px solid {idle_bd}; "
                    "border-radius: 4px; padding: 3px 5px; font-family: 'Consolas'; font-weight: bold; font-size: 11px;"
                )

        if frame is not None:
            if pd_snap["pd_revision"]:
                rdy = " · 已就绪(PS_RDY)" if pd_snap["ps_ready"] else ""
                svid_extra = f" · {pd_snap['vendor_svid']}" if pd_snap["vendor_svid"] else ""
                self.lbl_proto_fields["proto"].setText(f"{pd_snap['pd_revision']}{rdy}{svid_extra}")
            else:
                self.lbl_proto_fields["proto"].setText(frame.protocol_hint)

            if rdo is not None:
                self.lbl_proto_fields["gear"].setText(
                    f"{rdo.summary}  [实测 {frame.voltage_v:.2f}V / {abs(frame.current_a):.2f}A]"
                )
            else:
                self.lbl_proto_fields["gear"].setText(
                    f"{frame.gear_hint}  [实测 {frame.voltage_v:.3f}V / {abs(frame.current_a):.3f}A]"
                )

            self.lbl_proto_fields["pins"].setText(
                f"D+={frame.dp_v:.3f}V  D-={frame.dm_v:.3f}V  |  CC1={frame.cc1_v:.1f}V  CC2={frame.cc2_v:.1f}V"
            )
            cc_em = frame.cc_rp_hint
            if pd_snap["emark_info"]:
                cc_em += f"  |  {pd_snap['emark_info']}"
            self.lbl_proto_fields["cc_emark"].setText(cc_em)

        pdos = pd_snap["pdos"]
        stages = st_snap["stages"]

        if pdos:
            self.grp_pdo.setTitle("充电头原生 PDO 广播挡位列表 (0xFE 抓包已激活)")
            self.tbl_pdos.setHorizontalHeaderLabels(["挡位", "类型", "电压范围", "最大电流", "上限功率/状态"])
            active_idx = rdo.pdo_index if rdo is not None else -1
            self.tbl_pdos.setRowCount(len(pdos))
            for row, g in enumerate(pdos):
                is_act = (g.index == active_idx)
                status = "✅ 当前握手挡位" if is_act else f"{g.max_power_w:.1f} W"
                cells = [f"PDO #{g.index}", g.kind, g.voltage_str, g.current_str, status]
                for col, txt in enumerate(cells):
                    it = QTableWidgetItem(txt)
                    if is_act:
                        it.setForeground(QColor("#10B981"))
                        fnt = it.font()
                        fnt.setBold(True)
                        it.setFont(fnt)
                    self.tbl_pdos.setItem(row, col, it)
                self.tbl_pdos.setRowHeight(row, 25)
            self.lbl_pdo_hint.setText(
                f"已通过 0xFE 抓包流捕获充电头 {len(pdos)} 个原生 PDO 挡位（共接收 {pd_snap['total_pd_packets']} 帧 PD 报文）。"
            )
        else:
            self.grp_pdo.setTitle("本次充电实测触发挡位阶段 (100Hz 自动追踪)")
            self.tbl_pdos.setHorizontalHeaderLabels(["阶段", "触发挡位", "识别协议", "实测电压区间", "峰值功率 / 状态"])
            self.tbl_pdos.setRowCount(len(stages))
            for row, st in enumerate(stages):
                v_span = (
                    f"{st.v_min:.2f}V"
                    if abs(st.v_max - st.v_min) < 0.08
                    else f"{st.v_min:.2f}–{st.v_max:.2f}V"
                )
                state_str = (
                    f"✅ 当前 ({st.p_peak:.1f}W · {st.duration_s:.0f}s)"
                    if st.active
                    else f"峰值 {st.p_peak:.1f}W ({st.i_peak:.2f}A · {st.duration_s:.0f}s)"
                )
                cells = [f"#{st.stage_id}", st.gear_title, st.protocol, v_span, state_str]
                for col, txt in enumerate(cells):
                    it = QTableWidgetItem(txt)
                    if st.active:
                        it.setForeground(QColor("#10B981"))
                        fnt = it.font()
                        fnt.setBold(True)
                        it.setFont(fnt)
                    self.tbl_pdos.setItem(row, col, it)
                self.tbl_pdos.setRowHeight(row, 25)

            if stages:
                self.lbl_pdo_hint.setText(
                    f"常规模式下已自动记录 {len(stages)} 个快充挡位阶段（点击下方「❓ 原生PDO抓包说明」了解如何开启表端底层 PDO 广播抓取）。"
                )
            else:
                self.lbl_pdo_hint.setText(
                    "当前无 VBUS 供电。插上充电器与受电设备后，此处将自动追踪并记录所有经历的快充协议与挡位阶段！"
                )

        if force_table or st_snap["update_counter"] != self._last_timeline_counter:
            self._last_timeline_counter = st_snap["update_counter"]
            timeline = st_snap["timeline"]
            self.tbl_pd_events.setRowCount(len(timeline))
            color_map = {
                "attach": "#38BDF8",
                "fast": "#10B981",
                "switch": "#FBBF24",
                "pd": "#A78BFA",
                "detach": "#EF4444",
            }
            for row, ev in enumerate(reversed(timeline)):
                vals = [f"{ev.rel_s:.2f}", ev.source, ev.event_type, ev.detail]
                fg_hex = color_map.get(ev.highlight)
                for col, txt in enumerate(vals):
                    it = QTableWidgetItem(txt)
                    if fg_hex and col in (2, 3):
                        it.setForeground(QColor(fg_hex))
                    self.tbl_pd_events.setItem(row, col, it)
                self.tbl_pd_events.setRowHeight(row, 24)

    def _on_clear_pd_log(self) -> None:
        self.pd_tracker.reset()
        self.stage_tracker.reset()
        self._last_timeline_counter = -1
        self._update_protocol_tab(self.worker.snapshot()["latest_frame"], force_table=True)

    def _on_export_pd_csv(self) -> None:
        st_snap = self.stage_tracker.snapshot()
        timeline = st_snap["timeline"]
        if not timeline:
            QMessageBox.information(self, "提示", "当前没有快充握手或挡位切换流水记录可导出。")
            return
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        default_path = os.path.join(self.data_dir, f"K2_Handshake_Log_{ts}.csv")
        path, _ = QFileDialog.getSaveFileName(self, "导出握手与挡位流水", default_path, "CSV 文件 (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(["RelTime(s)", "Source", "EventType", "Detail"])
                for ev in timeline:
                    w.writerow([f"{ev.rel_s:.3f}", ev.source, ev.event_type, ev.detail])
            QMessageBox.information(self, "导出成功", f"已导出 {len(timeline)} 条握手与挡位流水记录至：\n{path}")
        except Exception as exc:
            QMessageBox.critical(self, "导出失败", str(exc))

    def _on_stats_tick(self) -> None:
        snap = self.worker.snapshot()
        lf = snap["latest_frame"]

        if self.scope_stack.currentIndex() == 0:
            self._refresh_ripple_scope(update_hud_only=True)

        self._update_protocol_tab(lf)
        self._refresh_trigger_status_ui()

        hz_approx = round(100 / self.recorder.decimate_every)
        if self.recorder.offline_mode:
            self.lbl_session_banner.setText(f"📂 离线回放文件: {self.recorder.offline_source}")
            self.lbl_session_banner.setStyleSheet("color: #38BDF8; font-weight: bold;")
        elif self.recorder.auto_paused_reason:
            self.lbl_session_banner.setText(f"✅ 已自动停录: {self.recorder.auto_paused_reason}")
            self.lbl_session_banner.setStyleSheet("color: #38BDF8; font-weight: bold;")
        elif self.recorder.paused:
            self.lbl_session_banner.setText("⏸ 已暂停记录 (按 Space 继续)")
            self.lbl_session_banner.setStyleSheet("color: #F59E0B; font-weight: bold;")
        elif self.recorder.waiting_for_load:
            self.lbl_session_banner.setText(
                f"🟡 待机预备中 · 等待负载 ≥ {self.recorder.trigger.start_current_a:.3f}A 自动开录"
            )
            self.lbl_session_banner.setStyleSheet("color: #FBBF24; font-weight: bold;")
        else:
            bg = " · 后台DB落盘中" if self.recorder.background_db_path else ""
            self.lbl_session_banner.setText(f"● 实时记录中 · 频率 {hz_approx} Hz{bg}")
            self.lbl_session_banner.setStyleSheet("color: #10B981; font-weight: bold;")

        if self.cursor_enabled:
            rgn = self.cursor_region.getRegion()
            t0, t1 = float(rgn[0]), float(rgn[1])
        else:
            vr = self.main_plot.viewRange()[0]
            t0, t1 = float(vr[0]), float(vr[1])

        all_st, rng_st = self.recorder.compute_stats(t0, t1)

        def _fill_col(col: int, st: RangeStats) -> None:
            vals = [
                f"{st.count:,}",
                format_duration_witrn(st.duration_s),
                f"{st.ratio_pct:.1f}%",
                f"{st.ah:.6f}",
                f"{st.ah * 1000.0:.2f}",
                f"{st.wh:.6f}",
                f"{st.wh * 1000.0:.2f}",
                f"{st.v_avg:.5f}",
                f"{st.v_max:.4f} / {st.v_min:.4f}",
                f"{st.i_avg:.5f}",
                f"{st.i_max:.4f} / {st.i_min:.4f}",
                f"{st.p_avg:.5f}",
                f"{st.p_max:.4f} / {st.p_min:.4f}",
                f"{st.t_max:.1f}",
                f"{lf.meter_ah:.5f}Ah / {lf.meter_wh:.5f}Wh" if lf else "--",
            ]
            for r, v in enumerate(vals):
                item = self.tbl_stats.item(r, col)
                if item is not None:
                    item.setText(v)

        _fill_col(1, all_st)
        _fill_col(2, rng_st)

        dev = snap["device"]
        if dev is not None:
            self.lbl_hw_fields["model"].setText(dev.display_name)
            self.lbl_hw_fields["vidpid"].setText(f"0x{dev.vid:04X} : 0x{dev.pid:04X}")
            self.lbl_hw_fields["fw"].setText(dev.firmware_version or "--")
            self.lbl_hw_fields["sn"].setText(dev.hardware_sn or "--")
            self.lbl_hw_fields["usb_sn"].setText(dev.usb_serial or "--")
            self.lbl_hw_fields["fps"].setText(
                f"{snap['packet_rate_hz']:.1f} Hz  (OK: {snap['packets_ok']:,} / BadCS: {snap['packets_bad_cs']})"
            )

        if self.tabs.currentIndex() == 3 and lf is not None and lf.raw_hex:
            hx = lf.raw_hex
            lines = [
                " ".join(hx[i : i + 2].upper() for i in range(row, min(row + 32, len(hx)), 2))
                for row in range(0, len(hx), 32)
            ]
            decoded = (
                f"=== 64-Byte HID Input Report ===\n"
                f"[00..15] {lines[0]}\n"
                f"[16..31] {lines[1]}\n"
                f"[32..47] {lines[2]}\n"
                f"[48..63] {lines[3]}\n\n"
                f"--- 字段解析 (Little-Endian) ---\n"
                f"  Header [0..1]   : 0xFF 0x55  | Type [8]: 0x1A | Len [9]: 0x34\n"
                f"  Meter Ah/Wh     : {lf.meter_ah:.6f} Ah / {lf.meter_wh:.6f} Wh\n"
                f"  RecTime / Uptime: {lf.meter_rec_time_s}s / {lf.meter_uptime_s}s\n"
                f"  D+ / D- [30,34] : {lf.dp_v:.4f} V / {lf.dm_v:.4f} V\n"
                f"  CC1 / CC2 [55]  : {lf.cc1_v:.1f} V / {lf.cc2_v:.1f} V ({lf.cc_rp_hint})\n"
                f"  Temp In / NTC   : {lf.temp_internal_c:.2f} °C / {lf.temp_ntc_c if lf.temp_ntc_c is not None else 'N/A'}\n"
                f"  VBUS / Current  : {lf.voltage_v:.5f} V / {lf.current_a:+.5f} A\n"
                f"  Protocol & Gear : {lf.protocol_hint} · {lf.gear_hint}\n"
                f"  Group [54]      : #{lf.group} | Checksum [62,63]: {'PASS ✓' if lf.checksum_ok else 'FAIL ✗'}"
            )
            self.txt_raw_hex.setPlainText(decoded)

    def _on_export(self, fmt: str, range_only: bool = False) -> None:
        with self.recorder.lock:
            if len(self.recorder.t) == 0:
                QMessageBox.information(self, "提示", "当前没有可保存的数据。")
                return

        t0, t1 = (None, None)
        suffix = "ALL"
        if range_only:
            if self.cursor_enabled:
                rgn = self.cursor_region.getRegion()
                t0, t1 = float(rgn[0]), float(rgn[1])
            else:
                vr = self.main_plot.viewRange()[0]
                t0, t1 = float(vr[0]), float(vr[1])
            suffix = "RANGE"

        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        if fmt == "csv":
            default_path = os.path.join(self.data_dir, f"K2_{suffix}_{ts}.csv")
            file_filter = "CSV 文件 (*.csv)"
        else:
            default_path = os.path.join(self.data_dir, f"K2_{suffix}_{ts}.db")
            file_filter = "SQLite 数据库 (*.db *.sqlite)"

        path, _ = QFileDialog.getSaveFileName(self, "导出记录数据", default_path, file_filter)
        if not path:
            return
        try:
            rows = self.recorder.export_csv(path, t0, t1) if fmt == "csv" else self.recorder.export_sqlite(path, t0, t1)
            QMessageBox.information(self, "导出成功", f"已成功导出 {rows:,} 条采样点至：\n{path}")
        except Exception as exc:
            QMessageBox.critical(self, "导出失败", str(exc))

    def _on_export_png(self) -> None:
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        mode_tag = "Ripple" if self.scope_stack.currentIndex() == 1 else "Waveform"
        default_path = os.path.join(self.data_dir, f"K2_{mode_tag}_{ts}.png")
        path, _ = QFileDialog.getSaveFileName(self, "保存波形原始快照", default_path, "PNG 图片 (*.png)")
        if not path:
            return
        try:
            target_widget = self.ripple_graph if self.scope_stack.currentIndex() == 1 else self.graph_win
            target_widget.grab().save(path, "PNG")
            QMessageBox.information(self, "快照已保存", f"图像已保存至：\n{path}")
        except Exception as exc:
            QMessageBox.critical(self, "快照失败", str(exc))

    def _on_import_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "导入曲线文件 (支持 OpenK2 与原厂 WITRN CSV/SQLite)",
            self.data_dir,
            "曲线数据文件 (*.csv *.db *.sqlite *.sqlite3);;所有文件 (*.*)",
        )
        if not path:
            return
        try:
            count = self.recorder.import_file(path)
            self.btn_return_live.setVisible(True)
            self.btn_pause.setChecked(True)
            self.btn_pause.setText("▶ 继续记录")
            self._refresh_waveforms()
            self._fit_full_view()
            self._on_stats_tick()
            QMessageBox.information(self, "导入成功", f"成功载入 {count:,} 条历史数据点！")
        except Exception as exc:
            QMessageBox.critical(self, "导入失败", f"无法解析该文件：\n{exc}")

    def closeEvent(self, event) -> None:
        self.ui_timer.stop()
        self.stats_timer.stop()
        self.worker.stop()
        self.recorder.stop_background_sqlite()
        super().closeEvent(event)


def run_app(base_dir: Optional[str] = None) -> int:
    if base_dir is None:
        if getattr(sys, "frozen", False):
            base_dir = os.path.dirname(os.path.abspath(sys.executable))
        else:
            base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    app = QApplication(sys.argv)
    app.setApplicationName("OpenK2")
    app.setOrganizationName("OpenK2")
    win = OpenK2MainWindow(base_dir=base_dir)
    win.show()
    return app.exec()
