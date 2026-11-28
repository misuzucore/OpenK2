"""Real-time electrical handshake & charging gear stage tracker.

Automatically tracks every charging stage (5V -> PPS -> 9V -> 15V -> 20V -> 28V, etc.),
protocol negotiation, peak power/current per stage, and voltage transition events
directly from the 100 Hz telemetry stream — so users get complete handshake & gear
visibility even when K2 is in normal meter mode (without 0xFE PD sniffer mode enabled).
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Deque, List, Optional

from .protocol import TelemetryFrame


@dataclass(slots=True)
class ChargingStage:
    stage_id: int
    gear_key: str           # Canonical key e.g. '5V', '9V', '12V', '15V', '20V', '28V', 'PPS'
    gear_title: str         # Display label e.g. '9V 快充挡', 'PPS/动态调压挡'
    protocol: str           # e.g. 'USB-PD (9V)', 'USB-PD PPS / UFCS'
    v_min: float
    v_max: float
    i_peak: float
    p_peak: float
    start_rel_s: float
    duration_s: float = 0.0
    active: bool = True


@dataclass(slots=True)
class HandshakeTimelineEvent:
    rel_s: float
    source: str             # '电参识别' or 'PD抓包(SOP)'
    event_type: str         # '🔌 供电接入', '⚡ 快充升压', '🔄 挡位切换', '📈 PPS调压', '⏏ 供电断开', or PD msg
    detail: str
    highlight: str = "info"  # 'attach', 'fast', 'switch', 'pd', 'detach'


def _canonical_gear_key(frame: TelemetryFrame) -> str:
    if frame.voltage_v < 1.0:
        return "IDLE"
    if frame.nominal_rail_v is not None:
        return f"{frame.nominal_rail_v}V"
    if frame.voltage_v < 4.45:
        return "SCP_LOW"
    if frame.voltage_v > 21.0:
        return "EPR_AVS"
    return "PPS"


class ChargingStageTracker:
    """Debounced state machine tracking charging stages and handshake transitions at 100 Hz."""

    DEBOUNCE_SECONDS = 0.25  # Require 250 ms stability before committing a gear change

    def __init__(self, max_events: int = 300):
        self.lock = threading.RLock()
        self.reset()
        self._max_events = max_events

    def reset(self) -> None:
        with self.lock:
            self._t0: Optional[float] = None
            self._last_ts: Optional[float] = None
            self._current_key: str = "IDLE"
            self._candidate_key: Optional[str] = None
            self._candidate_since: float = 0.0
            self._last_pps_log_v: Optional[float] = None
            self._last_pps_log_ts: float = 0.0

            self.stages: List[ChargingStage] = []
            self.timeline: Deque[HandshakeTimelineEvent] = deque(maxlen=300)
            self.update_counter: int = 0

    def ingest_frame(self, frame: TelemetryFrame) -> None:
        with self.lock:
            now = frame.timestamp
            if self._t0 is None:
                self._t0 = now
                self._last_ts = now

            dt = max(0.0, min(1.0, now - (self._last_ts or now)))
            self._last_ts = now
            rel_s = max(0.0, now - self._t0)

            new_key = _canonical_gear_key(frame)
            abs_i = abs(frame.current_a)

            # Update active stage metrics continuously when staying in the same gear
            if new_key == self._current_key:
                self._candidate_key = None
                if new_key != "IDLE" and self.stages and self.stages[-1].active:
                    st = self.stages[-1]
                    st.duration_s += dt
                    if frame.voltage_v < st.v_min:
                        st.v_min = frame.voltage_v
                    if frame.voltage_v > st.v_max:
                        st.v_max = frame.voltage_v
                    if abs_i > st.i_peak:
                        st.i_peak = abs_i
                    if frame.power_w > st.p_peak:
                        st.p_peak = frame.power_w
                    if frame.protocol_hint and "No VBUS" not in frame.protocol_hint:
                        st.protocol = frame.protocol_hint

                    # Log notable PPS / AVS dynamic voltage steps (>= 0.65V shift, at most once per 2s)
                    if new_key in ("PPS", "EPR_AVS", "SCP_LOW"):
                        if self._last_pps_log_v is None:
                            self._last_pps_log_v = frame.voltage_v
                            self._last_pps_log_ts = now
                        elif abs(frame.voltage_v - self._last_pps_log_v) >= 0.65 and (now - self._last_pps_log_ts) >= 2.0:
                            old_v = self._last_pps_log_v
                            self._last_pps_log_v = frame.voltage_v
                            self._last_pps_log_ts = now
                            self._add_event_locked(
                                rel_s,
                                "电参识别",
                                "📈 动态调压",
                                f"{old_v:.2f}V → {frame.voltage_v:.2f}V  ({abs_i:.2f}A / {frame.power_w:.1f}W)",
                                "fast",
                            )
                return

            # Debounce gear transitions (250 ms) to ignore plug bounce / ADC slew mid-points
            if self._candidate_key != new_key:
                self._candidate_key = new_key
                self._candidate_since = now
                return

            if (now - self._candidate_since) < self.DEBOUNCE_SECONDS:
                return

            # Commit transition: self._current_key -> new_key
            prev_key = self._current_key
            prev_stage = self.stages[-1] if (self.stages and self.stages[-1].active) else None
            if prev_stage is not None:
                prev_stage.active = False

            self._current_key = new_key
            self._candidate_key = None

            if new_key == "IDLE":
                self._last_pps_log_v = None
                self._add_event_locked(
                    rel_s,
                    "电参识别",
                    "⏏ 供电断开",
                    f"VBUS 掉电归零 (上一挡位: {prev_stage.gear_title if prev_stage else prev_key})",
                    "detach",
                )
                return

            # Create new active stage
            title = (
                "PPS 动态调压挡"
                if new_key == "PPS"
                else ("EPR AVS 调压挡" if new_key == "EPR_AVS" else frame.gear_hint)
            )
            new_stage = ChargingStage(
                stage_id=len(self.stages) + 1,
                gear_key=new_key,
                gear_title=title,
                protocol=frame.protocol_hint,
                v_min=frame.voltage_v,
                v_max=frame.voltage_v,
                i_peak=abs_i,
                p_peak=frame.power_w,
                start_rel_s=rel_s,
                duration_s=self.DEBOUNCE_SECONDS,
                active=True,
            )
            self.stages.append(new_stage)
            self._last_pps_log_v = frame.voltage_v if new_key in ("PPS", "EPR_AVS", "SCP_LOW") else None
            self._last_pps_log_ts = now

            if prev_key == "IDLE":
                self._add_event_locked(
                    rel_s,
                    "电参识别",
                    "🔌 供电接入",
                    f"进入 {title} · {frame.protocol_hint} ({frame.voltage_v:.2f}V / {abs_i:.2f}A · {frame.cc_rp_hint})",
                    "attach",
                )
            else:
                prev_v = prev_stage.v_max if prev_stage else 5.0
                ev_name = "⚡ 快充升压" if frame.voltage_v > prev_v + 0.8 else "🔄 挡位切换"
                hl = "fast" if ev_name == "⚡ 快充升压" else "switch"
                prev_lbl = prev_stage.gear_title if prev_stage else prev_key
                self._add_event_locked(
                    rel_s,
                    "电参识别",
                    ev_name,
                    f"{prev_lbl} → {title} · {frame.protocol_hint} ({frame.voltage_v:.2f}V / {abs_i:.2f}A, {frame.power_w:.1f}W)",
                    hl,
                )

    def record_pd_event(self, sop: str, msg_name: str, detail: str, timestamp: Optional[float] = None) -> None:
        with self.lock:
            now = time.time() if timestamp is None else timestamp
            if self._t0 is None:
                self._t0 = now
            rel_s = max(0.0, now - self._t0)
            self._add_event_locked(rel_s, f"PD({sop})", msg_name, detail, "pd")

    def _add_event_locked(self, rel_s: float, source: str, event_type: str, detail: str, highlight: str) -> None:
        self.timeline.append(
            HandshakeTimelineEvent(
                rel_s=rel_s,
                source=source,
                event_type=event_type,
                detail=detail,
                highlight=highlight,
            )
        )
        self.update_counter += 1

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "stages": [
                    ChargingStage(
                        stage_id=s.stage_id,
                        gear_key=s.gear_key,
                        gear_title=s.gear_title,
                        protocol=s.protocol,
                        v_min=s.v_min,
                        v_max=s.v_max,
                        i_peak=s.i_peak,
                        p_peak=s.p_peak,
                        start_rel_s=s.start_rel_s,
                        duration_s=s.duration_s,
                        active=s.active,
                    )
                    for s in self.stages
                ],
                "timeline": list(self.timeline),
                "update_counter": self.update_counter,
            }
