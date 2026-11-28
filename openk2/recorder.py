"""High-performance session recorder, 100 Hz ripple ring buffer, two-stage smart
trigger engine (auto-start on load + armed auto-stop with countdown), and
WITRN-compatible CSV / SQLite exporter & importer.
"""

from __future__ import annotations

import bisect
import csv
import math
import os
import re
import sqlite3
import threading
import time
from array import array
from collections import deque
from dataclasses import dataclass
from typing import Deque, List, Optional, Tuple

import numpy as np

from .protocol import TelemetryFrame
from .ripple import RippleSnapshot, analyze_ripple_window


def format_duration_witrn(seconds: float) -> str:
    if seconds < 0:
        seconds = 0.0
    total_ms = int(round(seconds * 1000.0))
    ms = total_ms % 1000
    total_s = total_ms // 1000
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    total_h = total_m // 60
    h = total_h % 24
    d = total_h // 24
    return f"{d}.{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def format_hms(seconds: float) -> str:
    if seconds < 0 or math.isnan(seconds):
        return "00:00:00"
    total_s = int(seconds)
    s = total_s % 60
    m = (total_s // 60) % 60
    h = total_s // 3600
    return f"{h:02d}:{m:02d}:{s:02d}"


_TIME_RE = re.compile(r"^(?:(\d+)\.)?(\d+):(\d+):(\d+)(?:\.(\d+))?$")


def parse_duration_str(text: str) -> Optional[float]:
    t = text.strip().strip('"').lstrip("=")
    if not t:
        return None
    try:
        return float(t)
    except ValueError:
        pass
    m = _TIME_RE.match(t)
    if not m:
        return None
    d = int(m.group(1) or 0)
    hh = int(m.group(2))
    mm = int(m.group(3))
    ss = int(m.group(4))
    frac_str = m.group(5) or "0"
    frac = int(frac_str) / (10 ** len(frac_str))
    return ((d * 24 + hh) * 3600) + mm * 60 + ss + frac


@dataclass
class TriggerConfig:
    # Stage 1: Optional Auto-Start when load is plugged in
    auto_start: bool = False
    start_current_a: float = 0.050

    # Stage 2: Auto-Stop / Auto-Pause condition
    enabled: bool = False
    metric: str = "current_below"  # 'current_below', 'power_below', 'voltage_below', 'voltage_above', 'current_above', 'duration_reach'
    threshold: float = 0.080
    hold_seconds: float = 10.0

    # Optional action on auto-stop
    auto_save_image: bool = False


@dataclass
class TriggerLiveState:
    code: str = "off"          # 'off', 'wait_start', 'wait_arm', 'monitoring', 'counting', 'triggered'
    text: str = "未启用自动触发"
    progress: float = 0.0      # 0.0 .. 1.0 countdown progress
    just_triggered: bool = False


@dataclass
class RangeStats:
    count: int = 0
    duration_s: float = 0.0
    ratio_pct: float = 100.0
    ah: float = 0.0
    wh: float = 0.0
    v_min: float = 0.0
    v_max: float = 0.0
    v_avg: float = 0.0
    i_min: float = 0.0
    i_max: float = 0.0
    i_avg: float = 0.0
    p_min: float = 0.0
    p_max: float = 0.0
    p_avg: float = 0.0
    t_max: float = 0.0


class SessionRecorder:
    """Thread-safe columnar time-series store with smart 2-stage trigger engine."""

    def __init__(self, max_points: int = 1_000_000, ripple_max_frames: int = 1200):
        self.lock = threading.RLock()
        self.max_points = max_points
        self.ripple_max_frames = ripple_max_frames

        self.recording: bool = True
        self.paused: bool = False
        self.waiting_for_load: bool = False
        self.ripple_frozen: bool = False
        self.offline_mode: bool = False
        self.offline_source: str = ""

        self.decimate_every: int = 1
        self._frame_counter: int = 0

        self.trigger = TriggerConfig()
        self._stop_armed: bool = False
        self._arm_qualify_since: Optional[float] = None
        self._trigger_since: Optional[float] = None
        self.auto_paused_reason: str = ""
        self._just_auto_stopped: bool = False
        self._live_trig_state = TriggerLiveState()

        self._bg_db_path: Optional[str] = None
        self._bg_conn: Optional[sqlite3.Connection] = None
        self._bg_pending: List[Tuple] = []
        self._bg_last_flush: float = 0.0

        self._init_buffers()

    def _init_buffers(self) -> None:
        self.t = array("d")
        self.v = array("d")
        self.i = array("d")
        self.p = array("d")
        self.dp = array("d")
        self.dm = array("d")
        self.cc1 = array("d")
        self.cc2 = array("d")
        self.t_in = array("d")
        self.t_ntc = array("d")

        self._rip_t: Deque[float] = deque(maxlen=self.ripple_max_frames)
        self._rip_v: Deque[float] = deque(maxlen=self.ripple_max_frames)
        self._rip_i: Deque[float] = deque(maxlen=self.ripple_max_frames)
        self._rip_p: Deque[float] = deque(maxlen=self.ripple_max_frames)
        self._rip_t0: Optional[float] = None

        self._start_ts: Optional[float] = None
        self._last_ts: Optional[float] = None
        self._pause_started_ts: Optional[float] = None
        self._paused_total_s: float = 0.0

        self.session_ah: float = 0.0
        self.session_wh: float = 0.0
        self.v_min: float = math.inf
        self.v_max: float = 0.0
        self.v_sum: float = 0.0
        self.i_min: float = math.inf
        self.i_max: float = 0.0
        self.i_sum: float = 0.0
        self.p_min: float = math.inf
        self.p_max: float = 0.0
        self.p_sum: float = 0.0
        self.t_max: float = -math.inf

    def _reset_trigger_runtime_locked(self) -> None:
        is_below_rule = self.trigger.metric in ("current_below", "power_below", "voltage_below")
        # Below-threshold rules MUST wait until real load exceeds threshold before arming!
        self._stop_armed = not is_below_rule
        self._arm_qualify_since = None
        self._trigger_since = None
        self.auto_paused_reason = ""
        self._just_auto_stopped = False
        self._refresh_idle_trigger_status_locked()

    def _refresh_idle_trigger_status_locked(self) -> None:
        if self.waiting_for_load:
            self._live_trig_state = TriggerLiveState(
                code="wait_start",
                text=f"🟡 待机预备：等待负载电流 ≥ {self.trigger.start_current_a:.3f} A 自动开录",
                progress=0.0,
            )
        elif not self.trigger.enabled:
            self._live_trig_state = TriggerLiveState(code="off", text="⚪ 自动停录未启用", progress=0.0)
        elif not self._stop_armed:
            self._live_trig_state = TriggerLiveState(
                code="wait_arm",
                text="🟡 已就绪防误触：等待充电负载接入跨越阈值后自动激活监控",
                progress=0.0,
            )
        else:
            self._live_trig_state = TriggerLiveState(code="monitoring", text="🟢 正在监控触发条件...", progress=0.0)

    def update_trigger_config(self, cfg: TriggerConfig) -> None:
        with self.lock:
            prev_auto_start = self.trigger.auto_start
            prev_metric = self.trigger.metric
            prev_enabled = self.trigger.enabled
            prev_th = self.trigger.threshold
            self.trigger = cfg

            idle_only = (len(self.t) == 0) or (
                not self.offline_mode
                and self.v_max < 2.0
                and self.i_max < max(0.05, cfg.start_current_a)
            )
            # If user turns on auto_start while idle (0V/0A noise only), clear idle noise and enter standby
            if cfg.auto_start and not prev_auto_start and idle_only:
                self._init_buffers()
                self._frame_counter = 0
                self.paused = False
                self.waiting_for_load = True
            elif cfg.auto_start and len(self.t) == 0 and not self.paused:
                self.waiting_for_load = True
            elif not cfg.auto_start and self.waiting_for_load:
                self.waiting_for_load = False

            if (
                cfg.auto_start != prev_auto_start
                or cfg.enabled != prev_enabled
                or cfg.metric != prev_metric
                or abs(cfg.threshold - prev_th) > 1e-6
            ):
                self._reset_trigger_runtime_locked()
            else:
                self._refresh_idle_trigger_status_locked()

    def force_arm_stop_trigger(self) -> None:
        """Allow manual immediate arming if the user wants below-threshold countdown right now."""
        with self.lock:
            self.waiting_for_load = False
            self._stop_armed = True
            self._trigger_since = None
            self._live_trig_state = TriggerLiveState(code="monitoring", text="🟢 已手动强制激活监控", progress=0.0)

    def reset(self) -> None:
        with self.lock:
            self.stop_background_sqlite()
            self._init_buffers()
            self._frame_counter = 0
            self.offline_mode = False
            self.offline_source = ""
            self.recording = True
            self.paused = False
            self.ripple_frozen = False
            self.waiting_for_load = bool(self.trigger.auto_start)
            self._reset_trigger_runtime_locked()

    def set_paused(self, paused: bool) -> None:
        with self.lock:
            if self.offline_mode:
                return
            now = time.time()
            if paused and not self.paused:
                self.paused = True
                self._pause_started_ts = now
            elif not paused and self.paused:
                if self._pause_started_ts is not None:
                    self._paused_total_s += max(0.0, now - self._pause_started_ts)
                self._pause_started_ts = None
                self._last_ts = None
                self.paused = False
                # Re-arm cleanly so clicking Resume never insta-pauses 1s later on idle 0A!
                self._reset_trigger_runtime_locked()

    def consume_trigger_state(self) -> TriggerLiveState:
        with self.lock:
            st = TriggerLiveState(
                code=self._live_trig_state.code,
                text=self._live_trig_state.text,
                progress=self._live_trig_state.progress,
                just_triggered=self._just_auto_stopped,
            )
            self._just_auto_stopped = False
            return st

    def set_rate_hz(self, hz: int) -> None:
        with self.lock:
            hz = max(1, min(100, int(hz)))
            self.decimate_every = max(1, round(100 / hz))

    def ingest_ripple_sample(self, frame: TelemetryFrame) -> None:
        with self.lock:
            if self.offline_mode or self.ripple_frozen:
                return
            if self._rip_t0 is None:
                self._rip_t0 = frame.timestamp
            rel = max(0.0, frame.timestamp - self._rip_t0)
            if self._rip_t and rel <= self._rip_t[-1]:
                rel = self._rip_t[-1] + 0.001
            self._rip_t.append(rel)
            self._rip_v.append(frame.voltage_v)
            self._rip_i.append(frame.current_a)
            self._rip_p.append(frame.power_w)

    def compute_ripple(self, window_s: float = 2.0) -> RippleSnapshot:
        with self.lock:
            if self.offline_mode:
                if len(self.t) < 8:
                    return RippleSnapshot()
                t_arr = np.frombuffer(self.t, dtype=np.float64).copy()
                v_arr = np.frombuffer(self.v, dtype=np.float64).copy()
                i_arr = np.frombuffer(self.i, dtype=np.float64).copy()
                p_arr = np.frombuffer(self.p, dtype=np.float64).copy()
            else:
                if len(self._rip_t) < 8:
                    return RippleSnapshot()
                t_arr = np.array(self._rip_t, dtype=np.float64)
                v_arr = np.array(self._rip_v, dtype=np.float64)
                i_arr = np.array(self._rip_i, dtype=np.float64)
                p_arr = np.array(self._rip_p, dtype=np.float64)

        return analyze_ripple_window(t_arr, v_arr, i_arr, p_arr, window_s=window_s)

    def start_background_sqlite(self, db_path: str) -> None:
        with self.lock:
            self.stop_background_sqlite()
            os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
            conn = sqlite3.connect(db_path, check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT)")
            conn.execute(
                'CREATE TABLE IF NOT EXISTS records ('
                'id INTEGER PRIMARY KEY AUTOINCREMENT, '
                '"Time(D.hh:mm:ss.ms)" TEXT, '
                '"Voltage(V)" TEXT, '
                '"Current(A)" TEXT, '
                '"Power(W)" TEXT, '
                '"D+(V)" TEXT, '
                '"D-(V)" TEXT, '
                '"CC1(V)" TEXT, '
                '"CC2(V)" TEXT, '
                '"Temp_Internal(C)" TEXT, '
                '"Temp_NTC(C)" TEXT)'
            )
            conn.execute("INSERT OR REPLACE INTO metadata (key, value) VALUES ('SUM', '0')")
            conn.execute("INSERT OR REPLACE INTO metadata (key, value) VALUES ('TotalTime', '0.00:00:00.000')")
            conn.commit()
            self._bg_db_path = db_path
            self._bg_conn = conn
            self._bg_pending.clear()
            self._bg_last_flush = time.time()

    def stop_background_sqlite(self) -> None:
        with self.lock:
            if self._bg_conn is not None:
                try:
                    self._flush_bg_sqlite_locked()
                    self._bg_conn.close()
                except Exception:
                    pass
                self._bg_conn = None
                self._bg_db_path = None
                self._bg_pending.clear()

    @property
    def background_db_path(self) -> Optional[str]:
        return self._bg_db_path

    def _flush_bg_sqlite_locked(self) -> None:
        if self._bg_conn is None or not self._bg_pending:
            return
        self._bg_conn.executemany(
            'INSERT INTO records ("Time(D.hh:mm:ss.ms)", "Voltage(V)", "Current(A)", '
            '"Power(W)", "D+(V)", "D-(V)", "CC1(V)", "CC2(V)", "Temp_Internal(C)", "Temp_NTC(C)") '
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            self._bg_pending,
        )
        n_total = len(self.t)
        last_t = self.t[-1] if n_total else 0.0
        self._bg_conn.execute("UPDATE metadata SET value=? WHERE key='SUM'", (str(n_total),))
        self._bg_conn.execute(
            "UPDATE metadata SET value=? WHERE key='TotalTime'", (format_duration_witrn(last_t),)
        )
        self._bg_conn.commit()
        self._bg_pending.clear()
        self._bg_last_flush = time.time()

    def _evaluate_trigger_locked(self, frame: TelemetryFrame, rel_t: float) -> bool:
        """Evaluate Stage 2 Auto-Stop condition. Returns True if recording should auto-pause now."""
        if not self.trigger.enabled:
            self._live_trig_state = TriggerLiveState(code="off", text="⚪ 自动停录未启用", progress=0.0)
            return False

        now = frame.timestamp
        abs_i = abs(frame.current_a)
        m = self.trigger.metric
        th = self.trigger.threshold
        hold_s = max(0.1, self.trigger.hold_seconds)

        # Arming guard for "below threshold" conditions so 0V/0A idle never false-triggers!
        if not self._stop_armed:
            qualifies = False
            if m == "current_below":
                qualifies = (frame.voltage_v >= 2.5) and (abs_i > max(th * 1.10, th + 0.015))
                wait_msg = f"🟡 待命防误触：等待充电电流先高于 {max(th * 1.10, th + 0.015):.3f}A 后激活停录监控 (当前 {abs_i:.3f}A)"
            elif m == "power_below":
                qualifies = (frame.voltage_v >= 2.5) and (frame.power_w > max(th * 1.10, th + 0.10))
                wait_msg = f"🟡 待命防误触：等待功率先高于 {max(th * 1.10, th + 0.10):.2f}W 后激活停录监控 (当前 {frame.power_w:.2f}W)"
            elif m == "voltage_below":
                qualifies = frame.voltage_v > (th + 0.25)
                wait_msg = f"🟡 待命防误触：等待电压先高于 {th + 0.25:.2f}V 后激活停录监控 (当前 {frame.voltage_v:.2f}V)"
            else:
                qualifies = True
                wait_msg = ""

            if qualifies:
                if self._arm_qualify_since is None:
                    self._arm_qualify_since = now
                elif (now - self._arm_qualify_since) >= 0.4:
                    self._stop_armed = True
                    self._arm_qualify_since = None
            else:
                self._arm_qualify_since = None

            if not self._stop_armed:
                self._live_trig_state = TriggerLiveState(code="wait_arm", text=wait_msg, progress=0.0)
                return False

        # Armed! Evaluate live stop condition
        cond_met = False
        desc = ""
        if m == "current_below":
            cond_met = abs_i <= th
            desc = f"电流 |I| ≤ {th:.3f}A"
            mon_txt = f"🟢 监控中：当前 {abs_i:.3f}A (低于 {th:.3f}A 持续 {hold_s:.1f}s 将自动停录)"
        elif m == "power_below":
            cond_met = frame.power_w <= th
            desc = f"功率 P ≤ {th:.2f}W"
            mon_txt = f"🟢 监控中：当前 {frame.power_w:.2f}W (低于 {th:.2f}W 持续 {hold_s:.1f}s 将自动停录)"
        elif m == "voltage_below":
            cond_met = frame.voltage_v <= th
            desc = f"电压 V ≤ {th:.2f}V"
            mon_txt = f"🟢 监控中：当前 {frame.voltage_v:.2f}V (低于 {th:.2f}V 持续 {hold_s:.1f}s 将自动停录)"
        elif m == "voltage_above":
            cond_met = frame.voltage_v >= th
            desc = f"电压 V ≥ {th:.2f}V"
            mon_txt = f"🟢 监控中：当前 {frame.voltage_v:.2f}V (高于 {th:.2f}V 持续 {hold_s:.1f}s 将自动停录)"
        elif m == "current_above":
            cond_met = abs_i >= th
            desc = f"电流 |I| ≥ {th:.3f}A"
            mon_txt = f"🟢 监控中：当前 {abs_i:.3f}A (高于 {th:.3f}A 持续 {hold_s:.1f}s 将自动停录)"
        elif m == "duration_reach":
            target_s = max(1.0, th * 60.0)
            prog = min(1.0, rel_t / target_s)
            if rel_t >= target_s:
                self.paused = True
                self._pause_started_ts = now
                self.auto_paused_reason = f"定时录制已满 {th:.1f} 分钟"
                self._just_auto_stopped = True
                self._live_trig_state = TriggerLiveState(
                    code="triggered",
                    text=f"✅ 已完成定时录制：{th:.1f} 分钟",
                    progress=1.0,
                )
                self._flush_bg_sqlite_locked()
                return True
            self._live_trig_state = TriggerLiveState(
                code="counting",
                text=f"🟢 定时录制中：{format_hms(rel_t)} / {format_hms(target_s)} ({prog*100:.0f}%)",
                progress=prog,
            )
            return False
        else:
            mon_txt = "🟢 监控中"

        if cond_met:
            if self._trigger_since is None:
                self._trigger_since = now
            elapsed_hold = max(0.0, now - self._trigger_since)
            prog = min(1.0, elapsed_hold / hold_s)
            if elapsed_hold >= hold_s:
                self.paused = True
                self._pause_started_ts = now
                self.auto_paused_reason = f"{desc} 持续 {hold_s:.1f}s"
                self._just_auto_stopped = True
                self._live_trig_state = TriggerLiveState(
                    code="triggered",
                    text=f"✅ 已自动停录：{self.auto_paused_reason}",
                    progress=1.0,
                )
                self._flush_bg_sqlite_locked()
                return True
            self._live_trig_state = TriggerLiveState(
                code="counting",
                text=f"🟠 满足停录条件 ({desc})，倒计时 {elapsed_hold:.1f}s / {hold_s:.1f}s...",
                progress=prog,
            )
        else:
            self._trigger_since = None
            self._live_trig_state = TriggerLiveState(code="monitoring", text=mon_txt, progress=0.0)

        return False

    def ingest(self, frame: TelemetryFrame) -> None:
        """Ingest a 100 Hz live telemetry frame."""
        with self.lock:
            self.ingest_ripple_sample(frame)

            if self.offline_mode or not self.recording or self.paused:
                return

            now = frame.timestamp
            abs_i = abs(frame.current_a)

            # Stage 1: Wait for load auto-start gate
            if self.waiting_for_load:
                if frame.voltage_v >= 2.5 and abs_i >= self.trigger.start_current_a:
                    self.waiting_for_load = False
                    self._start_ts = now
                    self._last_ts = now
                    self._paused_total_s = 0.0
                else:
                    self._live_trig_state = TriggerLiveState(
                        code="wait_start",
                        text=f"🟡 待机等待上电：当前 {abs_i:.3f}A < 启动阈值 {self.trigger.start_current_a:.3f}A (暂不计入时长)",
                        progress=0.0,
                    )
                    return

            if self._start_ts is None:
                self._start_ts = now
                self._last_ts = now

            dt = max(0.0, min(1.0, now - (self._last_ts or now)))
            self._last_ts = now
            if dt > 0:
                self.session_ah += (abs_i * dt) / 3600.0
                self.session_wh += (frame.power_w * dt) / 3600.0

            rel_t = max(0.0, now - self._start_ts - self._paused_total_s)

            # Stage 2: Evaluate smart auto-stop trigger
            if self._evaluate_trigger_locked(frame, rel_t):
                return

            self._frame_counter += 1
            if (self._frame_counter % self.decimate_every) != 0:
                return

            if self.t and rel_t <= self.t[-1]:
                rel_t = self.t[-1] + 0.001

            if len(self.t) >= self.max_points:
                drop = self.max_points // 10
                for arr in (self.t, self.v, self.i, self.p, self.dp, self.dm, self.cc1, self.cc2, self.t_in, self.t_ntc):
                    del arr[:drop]

            ntc_val = frame.temp_ntc_c if frame.temp_ntc_c is not None else math.nan
            self.t.append(rel_t)
            self.v.append(frame.voltage_v)
            self.i.append(frame.current_a)
            self.p.append(frame.power_w)
            self.dp.append(frame.dp_v)
            self.dm.append(frame.dm_v)
            self.cc1.append(frame.cc1_v)
            self.cc2.append(frame.cc2_v)
            self.t_in.append(frame.temp_internal_c)
            self.t_ntc.append(ntc_val)

            if frame.voltage_v < self.v_min:
                self.v_min = frame.voltage_v
            if frame.voltage_v > self.v_max:
                self.v_max = frame.voltage_v
            self.v_sum += frame.voltage_v

            if abs_i < self.i_min:
                self.i_min = abs_i
            if abs_i > self.i_max:
                self.i_max = abs_i
            self.i_sum += abs_i

            if frame.power_w < self.p_min:
                self.p_min = frame.power_w
            if frame.power_w > self.p_max:
                self.p_max = frame.power_w
            self.p_sum += frame.power_w

            if frame.temp_internal_c > self.t_max:
                self.t_max = frame.temp_internal_c

            if self._bg_conn is not None:
                self._bg_pending.append(
                    (
                        format_duration_witrn(rel_t),
                        f"{frame.voltage_v:.5f}",
                        f"{frame.current_a:.5f}",
                        f"{frame.power_w:.5f}",
                        f"{frame.dp_v:.4f}",
                        f"{frame.dm_v:.4f}",
                        f"{frame.cc1_v:.2f}",
                        f"{frame.cc2_v:.2f}",
                        f"{frame.temp_internal_c:.2f}",
                        "" if math.isnan(ntc_val) else f"{ntc_val:.2f}",
                    )
                )
                if (now - self._bg_last_flush) >= 1.0 or len(self._bg_pending) >= 200:
                    self._flush_bg_sqlite_locked()

    def compute_stats(self, t_start: Optional[float] = None, t_end: Optional[float] = None) -> Tuple[RangeStats, RangeStats]:
        with self.lock:
            n = len(self.t)
            if n == 0:
                return RangeStats(), RangeStats()

            total_dur = self.t[-1] - self.t[0] if n > 1 else 0.0
            all_st = RangeStats(
                count=n,
                duration_s=total_dur,
                ratio_pct=100.0,
                ah=self.session_ah,
                wh=self.session_wh,
                v_min=0.0 if math.isinf(self.v_min) else self.v_min,
                v_max=self.v_max,
                v_avg=self.v_sum / n,
                i_min=0.0 if math.isinf(self.i_min) else self.i_min,
                i_max=self.i_max,
                i_avg=self.i_sum / n,
                p_min=0.0 if math.isinf(self.p_min) else self.p_min,
                p_max=self.p_max,
                p_avg=self.p_sum / n,
                t_max=0.0 if math.isinf(self.t_max) else self.t_max,
            )

            if t_start is None or t_end is None:
                return all_st, all_st

            lo, hi = (t_start, t_end) if t_start <= t_end else (t_end, t_start)
            i0 = bisect.bisect_left(self.t, lo)
            i1 = bisect.bisect_right(self.t, hi)
            cnt = i1 - i0
            if cnt <= 0:
                return all_st, RangeStats()

            v_slice = self.v[i0:i1]
            i_abs_slice = [abs(x) for x in self.i[i0:i1]]
            p_slice = self.p[i0:i1]
            t_slice = self.t[i0:i1]
            tin_slice = self.t_in[i0:i1]

            r_dur = t_slice[-1] - t_slice[0] if cnt > 1 else 0.0
            r_ah = 0.0
            r_wh = 0.0
            for k in range(cnt - 1):
                dt = max(0.0, t_slice[k + 1] - t_slice[k])
                if dt <= 5.0:
                    r_ah += 0.5 * (i_abs_slice[k] + i_abs_slice[k + 1]) * dt / 3600.0
                    r_wh += 0.5 * (p_slice[k] + p_slice[k + 1]) * dt / 3600.0

            ratio = (cnt / n * 100.0) if n > 0 else 0.0
            rng_st = RangeStats(
                count=cnt,
                duration_s=r_dur,
                ratio_pct=ratio,
                ah=r_ah,
                wh=r_wh,
                v_min=min(v_slice),
                v_max=max(v_slice),
                v_avg=sum(v_slice) / cnt,
                i_min=min(i_abs_slice),
                i_max=max(i_abs_slice),
                i_avg=sum(i_abs_slice) / cnt,
                p_min=min(p_slice),
                p_max=max(p_slice),
                p_avg=sum(p_slice) / cnt,
                t_max=max(tin_slice) if tin_slice else 0.0,
            )
            return all_st, rng_st

    def export_csv(self, file_path: str, t_start: Optional[float] = None, t_end: Optional[float] = None) -> int:
        with self.lock:
            indices = self._slice_indices_locked(t_start, t_end)
            os.makedirs(os.path.dirname(os.path.abspath(file_path)), exist_ok=True)
            with open(file_path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow([
                    "Time(D.hh:mm:ss.ms)",
                    "Time_s",
                    "Voltage(V)",
                    "Current(A)",
                    "Power(W)",
                    "D+(V)",
                    "D-(V)",
                    "CC1(V)",
                    "CC2(V)",
                    "Temp_Internal(C)",
                    "Temp_NTC(C)",
                ])
                for idx in indices:
                    ntc = self.t_ntc[idx]
                    w.writerow([
                        format_duration_witrn(self.t[idx]),
                        f"{self.t[idx]:.3f}",
                        f"{self.v[idx]:.5f}",
                        f"{self.i[idx]:.5f}",
                        f"{self.p[idx]:.5f}",
                        f"{self.dp[idx]:.4f}",
                        f"{self.dm[idx]:.4f}",
                        f"{self.cc1[idx]:.2f}",
                        f"{self.cc2[idx]:.2f}",
                        f"{self.t_in[idx]:.2f}",
                        "" if math.isnan(ntc) else f"{ntc:.2f}",
                    ])
            return len(indices)

    def export_sqlite(self, file_path: str, t_start: Optional[float] = None, t_end: Optional[float] = None) -> int:
        with self.lock:
            indices = self._slice_indices_locked(t_start, t_end)
            os.makedirs(os.path.dirname(os.path.abspath(file_path)), exist_ok=True)
            if os.path.exists(file_path):
                os.remove(file_path)
            conn = sqlite3.connect(file_path)
            try:
                conn.execute("CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT)")
                conn.execute(
                    'CREATE TABLE records ('
                    'id INTEGER PRIMARY KEY AUTOINCREMENT, '
                    '"Time(D.hh:mm:ss.ms)" TEXT, '
                    '"Voltage(V)" TEXT, '
                    '"Current(A)" TEXT, '
                    '"Power(W)" TEXT, '
                    '"D+(V)" TEXT, '
                    '"D-(V)" TEXT, '
                    '"CC1(V)" TEXT, '
                    '"CC2(V)" TEXT, '
                    '"Temp_Internal(C)" TEXT, '
                    '"Temp_NTC(C)" TEXT)'
                )
                rows = []
                t0 = self.t[indices[0]] if indices else 0.0
                for idx in indices:
                    ntc = self.t_ntc[idx]
                    rel = self.t[idx] - t0
                    rows.append((
                        format_duration_witrn(rel),
                        f"{self.v[idx]:.5f}",
                        f"{self.i[idx]:.5f}",
                        f"{self.p[idx]:.5f}",
                        f"{self.dp[idx]:.4f}",
                        f"{self.dm[idx]:.4f}",
                        f"{self.cc1[idx]:.2f}",
                        f"{self.cc2[idx]:.2f}",
                        f"{self.t_in[idx]:.2f}",
                        "" if math.isnan(ntc) else f"{ntc:.2f}",
                    ))
                conn.executemany(
                    'INSERT INTO records ("Time(D.hh:mm:ss.ms)", "Voltage(V)", "Current(A)", '
                    '"Power(W)", "D+(V)", "D-(V)", "CC1(V)", "CC2(V)", "Temp_Internal(C)", "Temp_NTC(C)") '
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    rows,
                )
                dur = (self.t[indices[-1]] - t0) if len(indices) > 1 else 0.0
                conn.execute("INSERT INTO metadata (key, value) VALUES ('SUM', ?)", (str(len(rows)),))
                conn.execute(
                    "INSERT INTO metadata (key, value) VALUES ('TotalTime', ?)",
                    (format_duration_witrn(dur),),
                )
                conn.commit()
                return len(rows)
            finally:
                conn.close()

    def import_file(self, file_path: str) -> int:
        ext = os.path.splitext(file_path)[1].lower()
        if ext in (".db", ".sqlite", ".sqlite3"):
            rows = self._read_sqlite_rows(file_path)
        else:
            rows = self._read_csv_rows(file_path)

        with self.lock:
            self.stop_background_sqlite()
            self._init_buffers()
            self.offline_mode = True
            self.offline_source = os.path.basename(file_path)
            self.paused = True
            self.waiting_for_load = False

            for t_val, v_val, i_val, p_val, dp_val, dm_val, cc1_val, cc2_val, tin_val, ntc_val in rows:
                self.t.append(t_val)
                self.v.append(v_val)
                self.i.append(i_val)
                self.p.append(p_val)
                self.dp.append(dp_val)
                self.dm.append(dm_val)
                self.cc1.append(cc1_val)
                self.cc2.append(cc2_val)
                self.t_in.append(tin_val)
                self.t_ntc.append(ntc_val)

                abs_i = abs(i_val)
                if v_val < self.v_min:
                    self.v_min = v_val
                if v_val > self.v_max:
                    self.v_max = v_val
                self.v_sum += v_val
                if abs_i < self.i_min:
                    self.i_min = abs_i
                if abs_i > self.i_max:
                    self.i_max = abs_i
                self.i_sum += abs_i
                if p_val < self.p_min:
                    self.p_min = p_val
                if p_val > self.p_max:
                    self.p_max = p_val
                self.p_sum += p_val
                if tin_val > self.t_max:
                    self.t_max = tin_val

            for k in range(len(self.t) - 1):
                dt = max(0.0, self.t[k + 1] - self.t[k])
                if dt <= 60.0:
                    self.session_ah += 0.5 * (abs(self.i[k]) + abs(self.i[k + 1])) * dt / 3600.0
                    self.session_wh += 0.5 * (self.p[k] + self.p[k + 1]) * dt / 3600.0

            return len(self.t)

    def _slice_indices_locked(self, t_start: Optional[float], t_end: Optional[float]) -> range:
        n = len(self.t)
        if t_start is None or t_end is None or n == 0:
            return range(0, n)
        lo, hi = (t_start, t_end) if t_start <= t_end else (t_end, t_start)
        i0 = bisect.bisect_left(self.t, lo)
        i1 = bisect.bisect_right(self.t, hi)
        return range(i0, i1)

    @staticmethod
    def _find_col(headers: List[str], candidates: Tuple[str, ...]) -> Optional[int]:
        lowered = [h.strip().lower() for h in headers]
        for c in candidates:
            cl = c.lower()
            for idx, h in enumerate(lowered):
                if h == cl or cl in h:
                    return idx
        return None

    @classmethod
    def _parse_table_rows(cls, headers: List[str], raw_rows):
        it_s = cls._find_col(headers, ("time_s",))
        it_str = cls._find_col(headers, ("time(d.hh:mm:ss", "time", "时间"))
        iv = cls._find_col(headers, ("voltage", "电压"))
        ii = cls._find_col(headers, ("current", "电流"))
        ip = cls._find_col(headers, ("power", "功率"))
        idp = cls._find_col(headers, ("d+",))
        idm = cls._find_col(headers, ("d-",))
        icc1 = cls._find_col(headers, ("cc1",))
        icc2 = cls._find_col(headers, ("cc2",))
        itin = cls._find_col(headers, ("temp_internal", "温度", "temp"))
        intc = cls._find_col(headers, ("temp_ntc", "ntc"))

        if iv is None or ii is None:
            raise ValueError(f"Missing required Voltage/Current columns in: {headers}")

        parsed = []
        fallback_t = 0.0
        for r in raw_rows:
            if not r or len(r) <= max(iv, ii):
                continue
            try:
                v_val = float(r[iv])
                i_val = float(r[ii])
            except (ValueError, TypeError):
                continue
            p_val = abs(i_val) * v_val
            if ip is not None and ip < len(r):
                try:
                    p_val = float(r[ip])
                except (ValueError, TypeError):
                    pass

            t_val = None
            if it_s is not None and it_s < len(r) and str(r[it_s]).strip():
                t_val = parse_duration_str(str(r[it_s]))
            if t_val is None and it_str is not None and it_str < len(r):
                t_val = parse_duration_str(str(r[it_str]))
            if t_val is None:
                t_val = fallback_t
            fallback_t = t_val + 0.01

            def _opt_float(col_idx: Optional[int], default: float = 0.0) -> float:
                if col_idx is None or col_idx >= len(r):
                    return default
                s = str(r[col_idx]).strip()
                if not s:
                    return default
                try:
                    return float(s)
                except ValueError:
                    return default

            dp_val = _opt_float(idp, 0.0)
            dm_val = _opt_float(idm, 0.0)
            cc1_val = _opt_float(icc1, 0.0)
            cc2_val = _opt_float(icc2, 0.0)
            tin_val = _opt_float(itin, 0.0)
            ntc_val = _opt_float(intc, math.nan) if intc is not None and intc != itin else math.nan
            parsed.append((t_val, v_val, i_val, p_val, dp_val, dm_val, cc1_val, cc2_val, tin_val, ntc_val))
        return parsed

    @classmethod
    def _read_csv_rows(cls, file_path: str):
        for enc in ("utf-8-sig", "gb18030", "latin1"):
            try:
                with open(file_path, "r", encoding=enc, newline="") as f:
                    all_rows = list(csv.reader(f))
                    header_idx = 0
                    for idx, row in enumerate(all_rows[:15]):
                        joined = ",".join(row).lower()
                        if "voltage" in joined or "电压" in joined:
                            header_idx = idx
                            break
                    if header_idx >= len(all_rows):
                        return []
                    return cls._parse_table_rows(all_rows[header_idx], all_rows[header_idx + 1 :])
            except UnicodeDecodeError:
                continue
        raise ValueError("Unable to decode CSV file")

    @classmethod
    def _read_sqlite_rows(cls, file_path: str):
        conn = sqlite3.connect(file_path)
        try:
            cur = conn.execute("SELECT * FROM records ORDER BY id ASC")
            headers = [d[0] for d in cur.description]
            return cls._parse_table_rows(headers, cur)
        finally:
            conn.close()
