"""Publication & Review-Grade Charging Report Chart Renderer + Interactive Studio Dialog.

Renders crisp anti-aliased 1080P / 2K / 4K report images via QPainter with:
- Custom title, device/charger notes, timestamp, and hardware badge
- Poster Multi-Axis Overlay mode OR Stacked Synchronized Panels mode (plus AC Ripple & FFT mode!)
- Optional translucent curve area gradient fills, Peak Power callout pin, and Gear Stage transition lines
- Bottom telemetry summary card (Duration, Wh/mWh, mAh/Ah, Peak/Avg V/I/W, Ripple Vpp, Max Temp, Gears)
- Interactive preview dialog with One-Click Copy to Clipboard & Save PNG/JPG.
"""

from __future__ import annotations

import bisect
import datetime
import math
import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from .recorder import SessionRecorder, format_hms
from .stage_tracker import ChargingStageTracker


@dataclass
class ChartExportOptions:
    title: str = "WITRN K2 快充全程监测测试报告"
    subtitle: str = ""
    scope_mode: str = "all"           # 'all', 'range', 'ripple'
    style_mode: str = "poster"        # 'poster' (同图多轴评测海报) or 'stacked' (分栏独立坐标)
    theme: str = "dark"               # 'dark', 'light', 'blueprint'
    width: int = 2560
    height: int = 1440

    show_v: bool = True
    show_i: bool = True
    show_p: bool = True
    show_dpdm: bool = False
    show_cc: bool = False
    show_temp: bool = True
    abs_current: bool = True

    fill_gradient: bool = True
    annotate_peaks: bool = True
    annotate_stages: bool = True
    show_summary_footer: bool = True

    t_start: Optional[float] = None
    t_end: Optional[float] = None
    device_label: str = "WITRN.K2"


THEMES: Dict[str, Dict[str, str]] = {
    "dark": {
        "bg": "#0B1120",
        "card": "#111827",
        "plot_bg": "#090D16",
        "border": "#1E293B",
        "grid": "#1E293B",
        "text_main": "#F8FAFC",
        "text_sub": "#94A3B8",
        "v": "#10B981",
        "i": "#F43F5E",
        "p": "#38BDF8",
        "dp": "#A78BFA",
        "dm": "#FBBF24",
        "cc": "#2DD4BF",
        "temp": "#FB923C",
        "accent": "#10B981",
    },
    "light": {
        "bg": "#F8FAFC",
        "card": "#FFFFFF",
        "plot_bg": "#FFFFFF",
        "border": "#CBD5E1",
        "grid": "#E2E8F0",
        "text_main": "#0F172A",
        "text_sub": "#475569",
        "v": "#059669",
        "i": "#E11D48",
        "p": "#0284C7",
        "dp": "#7C3AED",
        "dm": "#D97706",
        "cc": "#0D9488",
        "temp": "#EA580C",
        "accent": "#0284C7",
    },
    "blueprint": {
        "bg": "#081A2D",
        "card": "#0C2540",
        "plot_bg": "#071526",
        "border": "#1B4268",
        "grid": "#143556",
        "text_main": "#F0F9FF",
        "text_sub": "#7DD3FC",
        "v": "#34D399",
        "i": "#FB7185",
        "p": "#38BDF8",
        "dp": "#C084FC",
        "dm": "#FACC15",
        "cc": "#2DD4BF",
        "temp": "#FB923C",
        "accent": "#38BDF8",
    },
}


def _nice_ceil(val: float) -> float:
    if val <= 0 or not math.isfinite(val):
        return 1.0
    exp = math.floor(math.log10(val))
    frac = val / (10 ** exp)
    for step in (1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0):
        if frac <= step * 0.98:
            return step * (10 ** exp)
    return 10.0 * (10 ** exp)


def _decimate_minmax(x: np.ndarray, y: np.ndarray, max_buckets: int = 1800) -> Tuple[np.ndarray, np.ndarray]:
    """Peak-preserving min-max decimation so narrow spikes never vanish in exported images."""
    n = len(x)
    if n <= max_buckets * 2 or max_buckets <= 0:
        return x, y
    step = max(1, n // max_buckets)
    out_x = []
    out_y = []
    for k in range(0, n, step):
        seg_x = x[k : k + step]
        seg_y = y[k : k + step]
        finite = np.isfinite(seg_y)
        if not np.any(finite):
            continue
        seg_x = seg_x[finite]
        seg_y = seg_y[finite]
        imin = int(np.argmin(seg_y))
        imax = int(np.argmax(seg_y))
        if imin <= imax:
            out_x.append(float(seg_x[imin]))
            out_y.append(float(seg_y[imin]))
            if imax != imin:
                out_x.append(float(seg_x[imax]))
                out_y.append(float(seg_y[imax]))
        else:
            out_x.append(float(seg_x[imax]))
            out_y.append(float(seg_y[imax]))
            out_x.append(float(seg_x[imin]))
            out_y.append(float(seg_y[imin]))
    return np.array(out_x, dtype=np.float64), np.array(out_y, dtype=np.float64)


def _draw_series(
    painter: QPainter,
    rect: QRectF,
    x: np.ndarray,
    y: np.ndarray,
    x_min: float,
    x_max: float,
    y_min: float,
    y_max: float,
    color_hex: str,
    line_width: float,
    fill_alpha: int = 0,
) -> None:
    if len(x) < 2 or x_max <= x_min or y_max <= y_min:
        return
    xd, yd = _decimate_minmax(x, y, max_buckets=max(900, int(rect.width())))
    if len(xd) < 2:
        return

    w = rect.width()
    h = rect.height()
    left = rect.left()
    bottom = rect.bottom()

    px = left + ((xd - x_min) / (x_max - x_min)) * w
    py = bottom - ((np.clip(yd, y_min, y_max) - y_min) / (y_max - y_min)) * h

    path = QPainterPath()
    path.moveTo(float(px[0]), float(py[0]))
    for idx in range(1, len(px)):
        path.lineTo(float(px[idx]), float(py[idx]))

    if fill_alpha > 0:
        fill_path = QPainterPath(path)
        fill_path.lineTo(float(px[-1]), float(bottom))
        fill_path.lineTo(float(px[0]), float(bottom))
        fill_path.closeSubpath()
        grad = QLinearGradient(0, rect.top(), 0, rect.bottom())
        c_top = QColor(color_hex)
        c_top.setAlpha(fill_alpha)
        c_bot = QColor(color_hex)
        c_bot.setAlpha(3)
        grad.setColorAt(0.0, c_top)
        grad.setColorAt(1.0, c_bot)
        painter.fillPath(fill_path, QBrush(grad))

    pen = QPen(QColor(color_hex), line_width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.drawPath(path)


def render_report_qimage(
    recorder: SessionRecorder,
    stage_tracker: ChargingStageTracker,
    opts: ChartExportOptions,
) -> QImage:
    """Render a complete high-resolution charging or ripple report QImage."""
    W = max(960, opts.width)
    H = max(540, opts.height)
    sc = W / 1920.0
    pal = THEMES.get(opts.theme, THEMES["dark"])

    img = QImage(W, H, QImage.Format.Format_ARGB32)
    img.fill(QColor(pal["bg"]))

    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    pad = int(28 * sc)

    # 1. Header Card
    hdr_h = int(92 * sc)
    hdr_rect = QRectF(pad, pad, W - 2 * pad, hdr_h)
    p.setBrush(QColor(pal["card"]))
    p.setPen(QPen(QColor(pal["border"]), max(1.0, 1.5 * sc)))
    p.drawRoundedRect(hdr_rect, 12 * sc, 12 * sc)

    f_title = QFont("Microsoft YaHei UI", max(10, int(20 * sc)), QFont.Weight.Bold)
    p.setFont(f_title)
    p.setPen(QColor(pal["text_main"]))
    title_str = opts.title.strip() or "WITRN K2 快充全程监测测试报告"
    p.drawText(
        hdr_rect.adjusted(22 * sc, 12 * sc, -360 * sc, -38 * sc),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        title_str,
    )

    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    sub_parts = [f"生成时间: {now_str}", f"测量设备: {opts.device_label}"]
    if opts.subtitle.strip():
        sub_parts.insert(0, f"测试备注: {opts.subtitle.strip()}")
    f_sub = QFont("Microsoft YaHei UI", max(8, int(11 * sc)))
    p.setFont(f_sub)
    p.setPen(QColor(pal["text_sub"]))
    p.drawText(
        hdr_rect.adjusted(22 * sc, 50 * sc, -360 * sc, -10 * sc),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        "   |   ".join(sub_parts),
    )

    # Top-right Brand Badge
    f_badge = QFont("Consolas", max(8, int(12 * sc)), QFont.Weight.Bold)
    p.setFont(f_badge)
    p.setPen(QColor(pal["accent"]))
    p.drawText(
        hdr_rect.adjusted(W - 420 * sc, 16 * sc, -22 * sc, -42 * sc),
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        f"OpenK2 v{__version__} · Pure Local Lab",
    )
    p.setFont(f_sub)
    p.setPen(QColor(pal["text_sub"]))
    mode_tag = "交流纹波与FFT频谱报告" if opts.scope_mode == "ripple" else "高精度电压/电流/功率曲线报告"
    p.drawText(
        hdr_rect.adjusted(W - 420 * sc, 48 * sc, -22 * sc, -12 * sc),
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        mode_tag,
    )

    # Layout vertical regions
    footer_h = int(146 * sc) if opts.show_summary_footer else 0
    plot_top = hdr_rect.bottom() + int(16 * sc)
    plot_bottom = H - pad - (footer_h + int(16 * sc) if footer_h else 0)
    plot_card = QRectF(pad, plot_top, W - 2 * pad, max(180 * sc, plot_bottom - plot_top))

    p.setBrush(QColor(pal["plot_bg"]))
    p.setPen(QPen(QColor(pal["border"]), max(1.0, 1.5 * sc)))
    p.drawRoundedRect(plot_card, 12 * sc, 12 * sc)

    rip_snap = recorder.compute_ripple(window_s=2.0)

    if opts.scope_mode == "ripple":
        _render_ripple_canvas(p, plot_card, rip_snap, pal, sc)
        all_st, rng_st = recorder.compute_stats(None, None)
        used_st = all_st
    else:
        used_st = _render_time_series_canvas(p, plot_card, recorder, stage_tracker, opts, pal, sc)

    # 3. Bottom Summary KPI Dashboard Card
    if opts.show_summary_footer:
        foot_rect = QRectF(pad, H - pad - footer_h, W - 2 * pad, footer_h)
        p.setBrush(QColor(pal["card"]))
        p.setPen(QPen(QColor(pal["border"]), max(1.0, 1.5 * sc)))
        p.drawRoundedRect(foot_rect, 12 * sc, 12 * sc)

        st_snap = stage_tracker.snapshot()
        stages = st_snap["stages"]
        gears_str = " → ".join(s.gear_key for s in stages[:6]) if stages else "未记录切挡"

        kpis = [
            ("总记录时长", format_hms(used_st.duration_s), f"共 {used_st.count:,} 个采样点", pal["text_main"]),
            ("累计充入能量", f"{used_st.wh:.4f} Wh", f"{used_st.wh * 1000.0:.1f} mWh", "#F59E0B"),
            ("累计充入容量", f"{used_st.ah * 1000.0:.1f} mAh", f"{used_st.ah:.5f} Ah", "#F59E0B"),
            ("峰值 / 平均功率", f"{used_st.p_max:.2f} W", f"全程均功: {used_st.p_avg:.2f} W", pal["p"]),
            ("最高 / 平均电压", f"{used_st.v_max:.3f} V", f"平均电压: {used_st.v_avg:.3f} V", pal["v"]),
            ("峰值 / 平均电流", f"{used_st.i_max:.3f} A", f"平均电流: {used_st.i_avg:.3f} A", pal["i"]),
            (
                "实时交流纹波",
                f"{rip_snap.v_pp_mv:.1f} mVpp" if rip_snap.valid else "--",
                f"RMS {rip_snap.v_rms_mv:.2f}mV · {rip_snap.grade_label}" if rip_snap.valid else "无纹波样本",
                pal["cc"],
            ),
            ("最高机内温度 / 挡位", f"{used_st.t_max:.1f} °C", f"挡位轨迹: {gears_str}", pal["temp"]),
        ]

        cols = 4
        rows = 2
        cw = foot_rect.width() / cols
        ch = foot_rect.height() / rows

        f_k_title = QFont("Microsoft YaHei UI", max(7, int(10 * sc)))
        f_k_val = QFont("Consolas", max(9, int(15 * sc)), QFont.Weight.Bold)
        f_k_sub = QFont("Microsoft YaHei UI", max(7, int(9.5 * sc)))

        for idx, (kt, kv, ks, kcol) in enumerate(kpis):
            r = idx // cols
            c = idx % cols
            cell = QRectF(foot_rect.left() + c * cw, foot_rect.top() + r * ch, cw, ch)
            if c > 0:
                p.setPen(QPen(QColor(pal["border"]), 1.0 * sc))
                p.drawLine(QPointF(cell.left(), cell.top() + 10 * sc), QPointF(cell.left(), cell.bottom() - 10 * sc))
            if r > 0:
                p.setPen(QPen(QColor(pal["border"]), 1.0 * sc))
                p.drawLine(QPointF(cell.left() + 14 * sc, cell.top()), QPointF(cell.right() - 14 * sc, cell.top()))

            p.setFont(f_k_title)
            p.setPen(QColor(pal["text_sub"]))
            p.drawText(cell.adjusted(16 * sc, 7 * sc, -10 * sc, -44 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, kt)

            p.setFont(f_k_val)
            p.setPen(QColor(kcol))
            p.drawText(cell.adjusted(16 * sc, 24 * sc, -10 * sc, -20 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, kv)

            p.setFont(f_k_sub)
            p.setPen(QColor(pal["text_sub"]))
            p.drawText(cell.adjusted(16 * sc, 48 * sc, -10 * sc, -4 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, ks)

    p.end()
    return img


def _render_time_series_canvas(
    p: QPainter,
    card: QRectF,
    recorder: SessionRecorder,
    stage_tracker: ChargingStageTracker,
    opts: ChartExportOptions,
    pal: Dict[str, str],
    sc: float,
):
    with recorder.lock:
        n = len(recorder.t)
        if n == 0:
            f_empty = QFont("Microsoft YaHei UI", max(11, int(16 * sc)))
            p.setFont(f_empty)
            p.setPen(QColor(pal["text_sub"]))
            p.drawText(card, Qt.AlignmentFlag.AlignCenter, "当前暂无曲线记录数据（请先连接设备采集或导入历史文件）")
            _, st = recorder.compute_stats(None, None)
            return st

        t_all = np.frombuffer(recorder.t, dtype=np.float64).copy()
        if opts.scope_mode == "range" and opts.t_start is not None and opts.t_end is not None:
            lo, hi = (opts.t_start, opts.t_end) if opts.t_start <= opts.t_end else (opts.t_end, opts.t_start)
            i0 = int(np.searchsorted(t_all, lo, side="left"))
            i1 = int(np.searchsorted(t_all, hi, side="right"))
            if i1 - i0 < 2:
                i0, i1 = 0, n
            _, range_st = recorder.compute_stats(lo, hi)
        else:
            i0, i1 = 0, n
            range_st, _ = recorder.compute_stats(None, None)

        t_arr = t_all[i0:i1]
        v_arr = np.frombuffer(recorder.v, dtype=np.float64)[i0:i1].copy()
        i_raw = np.frombuffer(recorder.i, dtype=np.float64)[i0:i1].copy()
        i_arr = np.abs(i_raw) if opts.abs_current else i_raw
        p_arr = np.frombuffer(recorder.p, dtype=np.float64)[i0:i1].copy()
        dp_arr = np.frombuffer(recorder.dp, dtype=np.float64)[i0:i1].copy()
        dm_arr = np.frombuffer(recorder.dm, dtype=np.float64)[i0:i1].copy()
        cc1_arr = np.frombuffer(recorder.cc1, dtype=np.float64)[i0:i1].copy()
        cc2_arr = np.frombuffer(recorder.cc2, dtype=np.float64)[i0:i1].copy()
        tin_arr = np.frombuffer(recorder.t_in, dtype=np.float64)[i0:i1].copy()

    t_min = float(t_arr[0])
    t_max = max(t_min + 0.1, float(t_arr[-1]))

    # Legend bar at top of plot card
    leg_y = card.top() + int(14 * sc)
    leg_x = card.left() + int(84 * sc)
    f_leg = QFont("Microsoft YaHei UI", max(8, int(11 * sc)), QFont.Weight.Bold)
    p.setFont(f_leg)

    active_legends = []
    if opts.show_v:
        active_legends.append(("电压 V", pal["v"]))
    if opts.show_i:
        active_legends.append(("电流 |A|" if opts.abs_current else "电流 A", pal["i"]))
    if opts.show_p:
        active_legends.append(("功率 W", pal["p"]))
    if opts.show_dpdm:
        active_legends.append(("D+ (V)", pal["dp"]))
        active_legends.append(("D- (V)", pal["dm"]))
    if opts.show_cc:
        active_legends.append(("CC1/CC2 (V)", pal["cc"]))
    if opts.show_temp:
        active_legends.append(("机内温度 °C", pal["temp"]))

    cx = leg_x
    for lbl, col_hex in active_legends:
        p.setPen(QPen(QColor(col_hex), 3.2 * sc))
        p.drawLine(QPointF(cx, leg_y + 8 * sc), QPointF(cx + 22 * sc, leg_y + 8 * sc))
        p.setPen(QColor(col_hex))
        p.drawText(QRectF(cx + 28 * sc, leg_y - 4 * sc, 140 * sc, 24 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, lbl)
        cx += int(128 * sc)

    inner = QRectF(
        card.left() + int(86 * sc),
        card.top() + int(46 * sc),
        card.width() - int(172 * sc),
        card.height() - int(92 * sc),
    )

    v_ceil = _nice_ceil(max(5.0, float(np.max(v_arr)) * 1.12))
    i_min_bound = 0.0 if opts.abs_current else min(0.0, float(np.min(i_arr)) * 1.15)
    i_ceil = _nice_ceil(max(1.0, float(np.max(np.abs(i_arr))) * 1.18))
    p_ceil = _nice_ceil(max(5.0, float(np.max(p_arr)) * 1.15))
    t_ceil = _nice_ceil(max(40.0, float(np.max(tin_arr)) * 1.15))

    f_axis = QFont("Consolas", max(7, int(9.5 * sc)))
    p.setFont(f_axis)

    if opts.style_mode == "stacked":
        # Two stacked synchronized panels: Top (V & I), Bottom (Power & Temp)
        gap = int(22 * sc)
        h_top = (inner.height() - gap) * 0.54
        r_top = QRectF(inner.left(), inner.top(), inner.width(), h_top)
        r_bot = QRectF(inner.left(), r_top.bottom() + gap, inner.width(), inner.height() - h_top - gap)

        _draw_grid_and_y_scales(p, r_top, pal, sc, f"{v_ceil:.0f}V", "0V", pal["v"], f"{i_ceil:.1f}A", f"{i_min_bound:.1f}A", pal["i"])
        _draw_grid_and_y_scales(p, r_bot, pal, sc, f"{p_ceil:.0f}W", "0W", pal["p"], f"{t_ceil:.0f}°C" if opts.show_temp else "", "0°C" if opts.show_temp else "", pal["temp"])

        fill_a = 42 if opts.fill_gradient else 0
        if opts.show_v:
            _draw_series(p, r_top, t_arr, v_arr, t_min, t_max, 0.0, v_ceil, pal["v"], 2.3 * sc, fill_a // 2)
        if opts.show_i:
            _draw_series(p, r_top, t_arr, i_arr, t_min, t_max, i_min_bound, i_ceil, pal["i"], 2.1 * sc, fill_a // 2)
        if opts.show_dpdm:
            _draw_series(p, r_top, t_arr, dp_arr, t_min, t_max, 0.0, v_ceil, pal["dp"], 1.5 * sc, 0)
            _draw_series(p, r_top, t_arr, dm_arr, t_min, t_max, 0.0, v_ceil, pal["dm"], 1.5 * sc, 0)
        if opts.show_p:
            _draw_series(p, r_bot, t_arr, p_arr, t_min, t_max, 0.0, p_ceil, pal["p"], 2.4 * sc, fill_a)
        if opts.show_temp:
            _draw_series(p, r_bot, t_arr, tin_arr, t_min, t_max, 0.0, t_ceil, pal["temp"], 1.8 * sc, 0)

        p_plot_ref = r_bot
    else:
        # Poster Multi-Axis Overlay Mode (Reviewer Favorite!)
        _draw_grid_and_y_scales(
            p, inner, pal, sc,
            f"{v_ceil:.0f}V / {i_ceil:.1f}A", "0", pal["v"],
            f"{p_ceil:.0f}W" + (f" / {t_ceil:.0f}°C" if opts.show_temp else ""), "0", pal["p"],
        )
        fill_a = 48 if opts.fill_gradient else 0
        if opts.show_p:
            _draw_series(p, inner, t_arr, p_arr, t_min, t_max, 0.0, p_ceil, pal["p"], 2.5 * sc, fill_a)
        if opts.show_v:
            _draw_series(p, inner, t_arr, v_arr, t_min, t_max, 0.0, v_ceil, pal["v"], 2.4 * sc, fill_a // 3)
        if opts.show_i:
            _draw_series(p, inner, t_arr, i_arr, t_min, t_max, i_min_bound, i_ceil, pal["i"], 2.2 * sc, 0)
        if opts.show_dpdm:
            _draw_series(p, inner, t_arr, dp_arr, t_min, t_max, 0.0, 5.0, pal["dp"], 1.5 * sc, 0)
            _draw_series(p, inner, t_arr, dm_arr, t_min, t_max, 0.0, 5.0, pal["dm"], 1.5 * sc, 0)
        if opts.show_cc:
            _draw_series(p, inner, t_arr, cc1_arr, t_min, t_max, 0.0, 5.0, pal["cc"], 1.5 * sc, 0)
            _draw_series(p, inner, t_arr, cc2_arr, t_min, t_max, 0.0, 5.0, pal["cc"], 1.5 * sc, 0)
        if opts.show_temp:
            _draw_series(p, inner, t_arr, tin_arr, t_min, t_max, 0.0, t_ceil, pal["temp"], 1.8 * sc, 0)

        p_plot_ref = inner

    # Time X-axis ticks along inner.bottom()
    p.setFont(f_axis)
    p.setPen(QColor(pal["text_sub"]))
    n_xticks = 8
    for k in range(n_xticks + 1):
        frac = k / n_xticks
        tx = inner.left() + frac * inner.width()
        tv = t_min + frac * (t_max - t_min)
        lbl_t = format_hms(tv) if (t_max - t_min) >= 60.0 else f"{tv:.1f}s"
        p.drawText(
            QRectF(tx - 48 * sc, inner.bottom() + 6 * sc, 96 * sc, 24 * sc),
            Qt.AlignmentFlag.AlignCenter,
            lbl_t,
        )

    # Optional Stage Transition Lines
    if opts.annotate_stages:
        stages = stage_tracker.snapshot()["stages"]
        pen_st = QPen(QColor("#FBBF24"), 1.2 * sc, Qt.PenStyle.DashLine)
        f_st = QFont("Microsoft YaHei UI", max(7, int(9 * sc)), QFont.Weight.Bold)
        for st in stages[:8]:
            if t_min <= st.start_rel_s <= t_max:
                sx = inner.left() + ((st.start_rel_s - t_min) / (t_max - t_min)) * inner.width()
                p.setPen(pen_st)
                p.drawLine(QPointF(sx, inner.top()), QPointF(sx, inner.bottom()))
                p.setFont(f_st)
                p.setPen(QColor("#FBBF24"))
                p.drawText(
                    QRectF(sx + 4 * sc, inner.top() + 4 * sc, 150 * sc, 20 * sc),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    f"⚡ {st.gear_key}",
                )

    # Optional Peak Power Callout Pin
    if opts.annotate_peaks and opts.show_p and len(p_arr) > 0:
        pk_idx = int(np.argmax(p_arr))
        pk_p = float(p_arr[pk_idx])
        pk_t = float(t_arr[pk_idx])
        if pk_p > 0.05:
            px = p_plot_ref.left() + ((pk_t - t_min) / (t_max - t_min)) * p_plot_ref.width()
            py = p_plot_ref.bottom() - (pk_p / p_ceil) * p_plot_ref.height()
            p.setBrush(QColor(pal["p"]))
            p.setPen(QPen(QColor("#FFFFFF"), 1.5 * sc))
            p.drawEllipse(QPointF(px, py), 5.0 * sc, 5.0 * sc)

            tag_txt = f"★ 峰值 {pk_p:.2f}W ({v_arr[pk_idx]:.2f}V/{abs(i_raw[pk_idx]):.2f}A)"
            f_pk = QFont("Microsoft YaHei UI", max(7, int(9.5 * sc)), QFont.Weight.Bold)
            p.setFont(f_pk)
            box_w = 240 * sc
            bx = min(p_plot_ref.right() - box_w - 6 * sc, max(p_plot_ref.left() + 6 * sc, px - box_w / 2))
            by = max(p_plot_ref.top() + 6 * sc, py - 32 * sc)
            tag_rect = QRectF(bx, by, box_w, 24 * sc)
            bg_c = QColor(pal["card"])
            bg_c.setAlpha(225)
            p.setBrush(bg_c)
            p.setPen(QPen(QColor(pal["p"]), 1.2 * sc))
            p.drawRoundedRect(tag_rect, 5 * sc, 5 * sc)
            p.setPen(QColor(pal["text_main"]))
            p.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, tag_txt)

    return range_st


def _draw_grid_and_y_scales(
    p: QPainter,
    rect: QRectF,
    pal: Dict[str, str],
    sc: float,
    left_top_lbl: str,
    left_bot_lbl: str,
    left_col: str,
    right_top_lbl: str,
    right_bot_lbl: str,
    right_col: str,
) -> None:
    p.setPen(QPen(QColor(pal["border"]), 1.2 * sc))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRect(rect)

    grid_pen = QPen(QColor(pal["grid"]), 1.0 * sc, Qt.PenStyle.DotLine)
    p.setPen(grid_pen)
    for k in range(1, 5):
        gy = rect.top() + (k / 5.0) * rect.height()
        p.drawLine(QPointF(rect.left(), gy), QPointF(rect.right(), gy))
    for k in range(1, 8):
        gx = rect.left() + (k / 8.0) * rect.width()
        p.drawLine(QPointF(gx, rect.top()), QPointF(gx, rect.bottom()))

    f_ax = QFont("Consolas", max(7, int(9.5 * sc)), QFont.Weight.Bold)
    p.setFont(f_ax)
    p.setPen(QColor(left_col))
    p.drawText(QRectF(rect.left() - 82 * sc, rect.top() - 6 * sc, 76 * sc, 20 * sc), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, left_top_lbl)
    p.drawText(QRectF(rect.left() - 82 * sc, rect.bottom() - 14 * sc, 76 * sc, 20 * sc), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, left_bot_lbl)

    if right_top_lbl:
        p.setPen(QColor(right_col))
        p.drawText(QRectF(rect.right() + 6 * sc, rect.top() - 6 * sc, 80 * sc, 20 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, right_top_lbl)
        p.drawText(QRectF(rect.right() + 6 * sc, rect.bottom() - 14 * sc, 80 * sc, 20 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, right_bot_lbl)


def _render_ripple_canvas(p: QPainter, card: QRectF, rip, pal: Dict[str, str], sc: float) -> None:
    if not rip.valid or len(rip.t_rel) < 4:
        f_empty = QFont("Microsoft YaHei UI", max(11, int(16 * sc)))
        p.setFont(f_empty)
        p.setPen(QColor(pal["text_sub"]))
        p.drawText(card, Qt.AlignmentFlag.AlignCenter, "当前暂无足够纹波采样点")
        return

    inner = QRectF(
        card.left() + int(86 * sc),
        card.top() + int(42 * sc),
        card.width() - int(172 * sc),
        card.height() - int(82 * sc),
    )
    gap = int(42 * sc)
    h_top = (inner.height() - gap) * 0.54
    r_top = QRectF(inner.left(), inner.top(), inner.width(), h_top)
    r_bot = QRectF(inner.left(), r_top.bottom() + gap, inner.width(), inner.height() - h_top - gap)

    f_sec = QFont("Microsoft YaHei UI", max(8, int(10.5 * sc)), QFont.Weight.Bold)
    p.setFont(f_sec)
    p.setPen(QColor(pal["text_main"]))
    p.drawText(
        QRectF(r_top.left(), r_top.top() - 26 * sc, r_top.width(), 22 * sc),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        f"▲ 交流耦合纹波波形 ΔV (mV) / ΔI (mA)   [Vpp = {rip.v_pp_mv:.2f} mV · Vrms = {rip.v_rms_mv:.2f} mV · {rip.grade_label}]",
    )
    p.drawText(
        QRectF(r_bot.left(), r_bot.top() - 26 * sc, r_bot.width(), 22 * sc),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        f"▲ 电压纹波 Hanning FFT 频谱分布   [主频峰值 = {rip.dom_freq_hz:.2f} Hz ({rip.dom_amp_mv:.2f} mV)]",
    )

    lim_mv = max(2.0, _nice_ceil(max(float(np.max(np.abs(rip.dv_mv))), float(np.max(np.abs(rip.di_ma)))) * 1.25))
    _draw_grid_and_y_scales(
        p, r_top, pal, sc,
        f"+{lim_mv:.1f}mV", f"-{lim_mv:.1f}mV", pal["cc"],
        f"+{lim_mv:.1f}mA", f"-{lim_mv:.1f}mA", pal["i"],
    )
    _draw_series(p, r_top, rip.t_rel, rip.dv_mv, 0.0, max(0.1, float(rip.t_rel[-1])), -lim_mv, lim_mv, pal["cc"], 2.2 * sc, 30)
    _draw_series(p, r_top, rip.t_rel, rip.di_ma, 0.0, max(0.1, float(rip.t_rel[-1])), -lim_mv, lim_mv, pal["i"], 1.6 * sc, 0)

    fft_max = max(0.5, _nice_ceil(float(np.max(rip.fft_mag_mv)) * 1.25)) if len(rip.fft_mag_mv) else 1.0
    f_max = float(rip.fft_freqs_hz[-1]) if len(rip.fft_freqs_hz) else 50.0
    _draw_grid_and_y_scales(p, r_bot, pal, sc, f"{fft_max:.2f}mV", "0mV", pal["p"], f"Peak {rip.dom_freq_hz:.1f}Hz", "0Hz", pal["temp"])
    _draw_series(p, r_bot, rip.fft_freqs_hz, rip.fft_mag_mv, 0.0, max(1.0, f_max), 0.0, fft_max, pal["p"], 2.2 * sc, 55)


class ChartStudioDialog(QDialog):
    """Interactive Report Image Drawing & Export Studio with live preview."""

    def __init__(
        self,
        parent: QWidget,
        recorder: SessionRecorder,
        stage_tracker: ChargingStageTracker,
        data_dir: str,
        default_opts: ChartExportOptions,
    ):
        super().__init__(parent)
        self.recorder = recorder
        self.stage_tracker = stage_tracker
        self.data_dir = data_dir
        self.opts = default_opts
        self._preview_img: Optional[QImage] = None

        self.setWindowTitle("🖼 充电曲线与纹波图像绘制导出工坊 (Chart Studio)")
        self.resize(1180, 720)
        self._build_ui()
        self._refresh_preview()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)

        # Left: Live Scaled Image Preview Frame
        prev_box = QFrame()
        prev_box.setStyleSheet("border: 1px solid #334155; border-radius: 8px; background-color: #070B14;")
        pv_lay = QVBoxLayout(prev_box)
        pv_lay.setContentsMargins(8, 8, 8, 8)
        self.lbl_preview = QLabel("正在生成预览...")
        self.lbl_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.lbl_preview.setMinimumSize(640, 380)
        pv_lay.addWidget(self.lbl_preview)
        root.addWidget(prev_box, stretch=3)

        # Right: Controls Panel
        ctrl = QWidget()
        ctrl.setFixedWidth(350)
        cl = QVBoxLayout(ctrl)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(10)

        grp_txt = QGroupBox("1. 图像标题与测试备注")
        gt = QVBoxLayout(grp_txt)
        gt.addWidget(QLabel("报告主标题:"))
        self.edt_title = QLineEdit(self.opts.title)
        self.edt_title.textChanged.connect(self._on_ctrl_changed)
        gt.addWidget(self.edt_title)

        gt.addWidget(QLabel("副标题 / 测试设备线材备注 (可选):"))
        self.edt_sub = QLineEdit(self.opts.subtitle)
        self.edt_sub.setPlaceholderText("例如：小米90W充电头 + 原装6A线 · 手机0-100%")
        self.edt_sub.textChanged.connect(self._on_ctrl_changed)
        gt.addWidget(self.edt_sub)
        cl.addWidget(grp_txt)

        grp_style = QGroupBox("2. 绘制内容、主题与分辨率")
        gs = QGridLayout(grp_style)
        gs.addWidget(QLabel("数据内容:"), 0, 0)
        self.cmb_scope = QComboBox()
        self.cmb_scope.addItem("全程完整记录曲线", "all")
        self.cmb_scope.addItem("当前视图 / 双游标区间", "range")
        self.cmb_scope.addItem("交流纹波与 FFT 频谱图", "ripple")
        if self.opts.scope_mode == "ripple":
            self.cmb_scope.setCurrentIndex(2)
        elif self.opts.scope_mode == "range":
            self.cmb_scope.setCurrentIndex(1)
        self.cmb_scope.currentIndexChanged.connect(self._on_ctrl_changed)
        gs.addWidget(self.cmb_scope, 0, 1)

        gs.addWidget(QLabel("坐标排版:"), 1, 0)
        self.cmb_style = QComboBox()
        self.cmb_style.addItem("同图多轴评测海报 (推荐)", "poster")
        self.cmb_style.addItem("上下分栏独立坐标", "stacked")
        self.cmb_style.currentIndexChanged.connect(self._on_ctrl_changed)
        gs.addWidget(self.cmb_style, 1, 1)

        gs.addWidget(QLabel("配色主题:"), 2, 0)
        self.cmb_theme = QComboBox()
        self.cmb_theme.addItem("🌙 极夜黑金实验室 (Dark)", "dark")
        self.cmb_theme.addItem("☀ 纯白清爽论文/公众号 (Light)", "light")
        self.cmb_theme.addItem("📘 深海蓝仪器风 (Blueprint)", "blueprint")
        if self.opts.theme == "light":
            self.cmb_theme.setCurrentIndex(1)
        self.cmb_theme.currentIndexChanged.connect(self._on_ctrl_changed)
        gs.addWidget(self.cmb_theme, 2, 1)

        gs.addWidget(QLabel("导出分辨率:"), 3, 0)
        self.cmb_res = QComboBox()
        self.cmb_res.addItem("1920 × 1080 (1080P 高清)", (1920, 1080))
        self.cmb_res.addItem("2560 × 1440 (2K 超清推荐)", (2560, 1440))
        self.cmb_res.addItem("3840 × 2160 (4K 印刷原画)", (3840, 2160))
        self.cmb_res.setCurrentIndex(1)
        self.cmb_res.currentIndexChanged.connect(self._on_ctrl_changed)
        gs.addWidget(self.cmb_res, 3, 1)
        cl.addWidget(grp_style)

        grp_ch = QGroupBox("3. 曲线通道与标注开关")
        gc = QGridLayout(grp_ch)
        self.cb_v = QCheckBox("电压 V")
        self.cb_v.setChecked(self.opts.show_v)
        self.cb_i = QCheckBox("电流 A")
        self.cb_i.setChecked(self.opts.show_i)
        self.cb_p = QCheckBox("功率 W")
        self.cb_p.setChecked(self.opts.show_p)
        self.cb_temp = QCheckBox("机内温度 °C")
        self.cb_temp.setChecked(self.opts.show_temp)
        self.cb_dpdm = QCheckBox("D+ / D-")
        self.cb_dpdm.setChecked(self.opts.show_dpdm)
        self.cb_cc = QCheckBox("CC1 / CC2")
        self.cb_cc.setChecked(self.opts.show_cc)

        self.cb_fill = QCheckBox("曲线下方渐变阴影填充")
        self.cb_fill.setChecked(True)
        self.cb_peaks = QCheckBox("自动标注峰值功率点 (★ Peak)")
        self.cb_peaks.setChecked(True)
        self.cb_stages = QCheckBox("标注快充挡位切换竖线")
        self.cb_stages.setChecked(True)
        self.cb_footer = QCheckBox("底部附带 8 项汇总数据面板")
        self.cb_footer.setChecked(True)

        for idx, cb in enumerate((self.cb_v, self.cb_i, self.cb_p, self.cb_temp, self.cb_dpdm, self.cb_cc)):
            cb.toggled.connect(self._on_ctrl_changed)
            gc.addWidget(cb, idx // 2, idx % 2)

        for idx, cb in enumerate((self.cb_fill, self.cb_peaks, self.cb_stages, self.cb_footer), start=3):
            cb.toggled.connect(self._on_ctrl_changed)
            gc.addWidget(cb, idx, 0, 1, 2)

        cl.addWidget(grp_ch)
        cl.addStretch()

        btn_copy = QPushButton("📋 一键复制高清图到剪贴板")
        btn_copy.setMinimumHeight(36)
        btn_copy.clicked.connect(self._on_copy_clipboard)
        cl.addWidget(btn_copy)

        btn_save = QPushButton("💾 导出保存图像文件 (PNG / JPG)")
        btn_save.setMinimumHeight(40)
        btn_save.setStyleSheet("background-color: #059669; border-color: #10B981; color: white; font-size: 14px;")
        btn_save.clicked.connect(self._on_save_file)
        cl.addWidget(btn_save)

        root.addWidget(ctrl)

    def _sync_opts(self) -> ChartExportOptions:
        res_w, res_h = self.cmb_res.currentData()
        self.opts.title = self.edt_title.text()
        self.opts.subtitle = self.edt_sub.text()
        self.opts.scope_mode = self.cmb_scope.currentData()
        self.opts.style_mode = self.cmb_style.currentData()
        self.opts.theme = self.cmb_theme.currentData()
        self.opts.width = res_w
        self.opts.height = res_h
        self.opts.show_v = self.cb_v.isChecked()
        self.opts.show_i = self.cb_i.isChecked()
        self.opts.show_p = self.cb_p.isChecked()
        self.opts.show_temp = self.cb_temp.isChecked()
        self.opts.show_dpdm = self.cb_dpdm.isChecked()
        self.opts.show_cc = self.cb_cc.isChecked()
        self.opts.fill_gradient = self.cb_fill.isChecked()
        self.opts.annotate_peaks = self.cb_peaks.isChecked()
        self.opts.annotate_stages = self.cb_stages.isChecked()
        self.opts.show_summary_footer = self.cb_footer.isChecked()
        return self.opts

    def _on_ctrl_changed(self) -> None:
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        opts = self._sync_opts()
        # Render preview at 1280x720 for snappy live responsiveness
        prev_opts = ChartExportOptions(**{**opts.__dict__, "width": 1280, "height": 720})
        self._preview_img = render_report_qimage(self.recorder, self.stage_tracker, prev_opts)
        pix = QPixmap.fromImage(self._preview_img)
        scaled = pix.scaled(
            self.lbl_preview.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.lbl_preview.setPixmap(scaled)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._preview_img is not None:
            pix = QPixmap.fromImage(self._preview_img)
            self.lbl_preview.setPixmap(
                pix.scaled(
                    self.lbl_preview.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def _render_full_res(self) -> QImage:
        opts = self._sync_opts()
        return render_report_qimage(self.recorder, self.stage_tracker, opts)

    def _on_copy_clipboard(self) -> None:
        img = self._render_full_res()
        QApplication.clipboard().setImage(img)
        QMessageBox.information(self, "已复制", f"已将 {img.width()}×{img.height()} 高清报告图像复制到系统剪贴板，可直接 Ctrl+V 粘贴！")

    def _on_save_file(self) -> None:
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        tag = "RippleReport" if self.opts.scope_mode == "ripple" else "ChargeReport"
        default_path = os.path.join(self.data_dir, f"OpenK2_{tag}_{ts}.png")
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出高清报告图像",
            default_path,
            "PNG 无损图像 (*.png);;JPEG 图像 (*.jpg *.jpeg)",
        )
        if not path:
            return
        img = self._render_full_res()
        fmt = "JPG" if path.lower().endswith((".jpg", ".jpeg")) else "PNG"
        if img.save(path, fmt, 95):
            QMessageBox.information(self, "导出成功", f"高清报告图像 ({img.width()}×{img.height()}) 已保存至：\n{path}")
        else:
            QMessageBox.critical(self, "导出失败", f"无法写入图像文件：\n{path}")
