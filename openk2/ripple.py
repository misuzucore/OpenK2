"""AC-coupled voltage/current ripple waveform and Hanning-windowed FFT spectrum analyzer."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Tuple

import numpy as np


@dataclass(slots=True)
class RippleSnapshot:
    valid: bool = False
    sample_count: int = 0
    window_s: float = 0.0
    sample_rate_hz: float = 0.0

    v_dc: float = 0.0
    i_dc: float = 0.0
    v_pp_mv: float = 0.0
    v_rms_mv: float = 0.0
    ripple_pct: float = 0.0
    i_pp_ma: float = 0.0
    i_rms_ma: float = 0.0
    p_pp_mw: float = 0.0

    dom_freq_hz: float = 0.0
    dom_amp_mv: float = 0.0
    grade_label: str = "等待数据"
    grade_color: str = "#64748B"

    t_rel: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=np.float64))
    dv_mv: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=np.float64))
    di_ma: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=np.float64))
    fft_freqs_hz: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=np.float64))
    fft_mag_mv: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=np.float64))


def evaluate_ripple_grade(v_dc: float, v_pp_mv: float) -> Tuple[str, str]:
    """Classify VBUS output ripple purity according to standard power supply guidelines."""
    if v_dc < 1.0:
        return "待机 / 无VBUS", "#64748B"
    if v_pp_mv < 20.0:
        return "极佳 (<20mV)", "#10B981"
    if v_pp_mv < 50.0:
        return "优秀 (20–50mV)", "#22C55E"
    if v_pp_mv < 120.0:
        return "良好 (50–120mV)", "#EAB308"
    if v_pp_mv < 200.0:
        return "一般 (120–200mV)", "#F97316"
    return "偏高 (≥200mV)", "#EF4444"


def analyze_ripple_window(
    t_arr: np.ndarray,
    v_arr: np.ndarray,
    i_arr: np.ndarray,
    p_arr: np.ndarray,
    window_s: float = 2.0,
) -> RippleSnapshot:
    """Compute AC-coupled ΔV (mV), ΔI (mA), Vpp, Vrms, Ripple %, and Hanning FFT spectrum."""
    n_total = len(t_arr)
    if n_total < 8:
        return RippleSnapshot()

    t_end = float(t_arr[-1])
    t_start = max(float(t_arr[0]), t_end - max(0.5, window_s))
    idx0 = int(np.searchsorted(t_arr, t_start, side="left"))

    t_seg = t_arr[idx0:]
    v_seg = v_arr[idx0:]
    i_seg = i_arr[idx0:]
    p_seg = p_arr[idx0:]

    if len(t_seg) < 16:
        take = min(n_total, 200)
        t_seg = t_arr[-take:]
        v_seg = v_arr[-take:]
        i_seg = i_arr[-take:]
        p_seg = p_arr[-take:]

    # Keep only the latest continuous segment if there was a pause gap
    dt = np.diff(t_seg)
    med_dt = float(np.median(dt)) if len(dt) > 0 else 0.01
    gap_thresh = max(0.5, med_dt * 4.0)
    gaps = np.where(dt > gap_thresh)[0]
    if len(gaps) > 0:
        cut = int(gaps[-1]) + 1
        t_seg = t_seg[cut:]
        v_seg = v_seg[cut:]
        i_seg = i_seg[cut:]
        p_seg = p_seg[cut:]

    m = len(t_seg)
    if m < 8:
        return RippleSnapshot()

    span = float(t_seg[-1] - t_seg[0])
    if span <= 1e-4:
        return RippleSnapshot()

    fs = (m - 1) / span
    t_zeroed = t_seg - t_seg[0]

    v_dc = float(np.mean(v_seg))
    i_dc = float(np.mean(i_seg))

    dv_mv = (v_seg - v_dc) * 1000.0
    di_ma = (i_seg - i_dc) * 1000.0

    v_pp_mv = float(np.max(dv_mv) - np.min(dv_mv))
    v_rms_mv = float(np.sqrt(np.mean(dv_mv * dv_mv)))
    ripple_pct = (v_pp_mv / (abs(v_dc) * 1000.0) * 100.0) if abs(v_dc) >= 0.5 else 0.0

    i_pp_ma = float(np.max(di_ma) - np.min(di_ma))
    i_rms_ma = float(np.sqrt(np.mean(di_ma * di_ma)))
    p_pp_mw = float((np.max(p_seg) - np.min(p_seg)) * 1000.0)

    # Hanning-windowed single-sided amplitude FFT (in mV)
    win = np.hanning(m)
    win_sum = float(np.sum(win))
    scale = (2.0 / win_sum) if win_sum > 0 else (2.0 / m)
    fft_vals = np.fft.rfft(dv_mv * win)
    fft_mag = np.abs(fft_vals) * scale
    fft_freqs = np.fft.rfftfreq(m, d=1.0 / fs)
    if len(fft_mag) > 0:
        fft_mag[0] = 0.0  # Suppress residual DC bin

    dom_freq = 0.0
    dom_amp = 0.0
    if len(fft_mag) > 1:
        pk = int(np.argmax(fft_mag[1:]) + 1)
        dom_freq = float(fft_freqs[pk])
        dom_amp = float(fft_mag[pk])

    grade_lbl, grade_col = evaluate_ripple_grade(v_dc, v_pp_mv)

    return RippleSnapshot(
        valid=True,
        sample_count=m,
        window_s=span,
        sample_rate_hz=fs,
        v_dc=v_dc,
        i_dc=i_dc,
        v_pp_mv=v_pp_mv,
        v_rms_mv=v_rms_mv,
        ripple_pct=ripple_pct,
        i_pp_ma=i_pp_ma,
        i_rms_ma=i_rms_ma,
        p_pp_mw=p_pp_mw,
        dom_freq_hz=dom_freq,
        dom_amp_mv=dom_amp,
        grade_label=grade_lbl,
        grade_color=grade_col,
        t_rel=t_zeroed,
        dv_mv=dv_mv,
        di_ma=di_ma,
        fft_freqs_hz=fft_freqs,
        fft_mag_mv=fft_mag,
    )
