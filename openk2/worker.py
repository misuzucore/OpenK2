"""Background 100 Hz USB HID acquisition worker with hotplug auto-reconnect,
dual-stream decoding, and EMA + deadband stabilized rate reporting.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Deque, List, Optional

from .hid_win import HidDeviceInfo, WinHidDevice, enumerate_witrn_devices
from .pd_decoder import PD_PACKET_MAGIC, PdProtocolTracker
from .protocol import TelemetryFrame, parse_telemetry_packet
from .recorder import SessionRecorder
from .stage_tracker import ChargingStageTracker


class HidAcquisitionWorker:
    """Dedicated acquisition thread feeding SessionRecorder, ChargingStageTracker, and PdProtocolTracker."""

    def __init__(
        self,
        recorder: SessionRecorder,
        pd_tracker: Optional[PdProtocolTracker] = None,
        stage_tracker: Optional[ChargingStageTracker] = None,
    ):
        self.recorder = recorder
        self.pd_tracker = pd_tracker or PdProtocolTracker()
        self.stage_tracker = stage_tracker or ChargingStageTracker()
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self.devices: List[HidDeviceInfo] = []
        self.active_device: Optional[HidDeviceInfo] = None
        self.preferred_path: Optional[str] = None
        self.connected: bool = False
        self.last_error: str = ""

        self.latest_frame: Optional[TelemetryFrame] = None
        self.capture_raw_hex: bool = False
        self.packet_rate_hz: float = 0.0
        self._ema_rate_hz: float = 0.0
        self.packets_ok: int = 0
        self.packets_bad_cs: int = 0

        self._rate_window: Deque[float] = deque(maxlen=200)
        self._rescan_requested = threading.Event()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="OpenK2-HID", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def select_device(self, path: Optional[str]) -> None:
        with self._lock:
            if self.preferred_path != path:
                self.preferred_path = path
                self._rescan_requested.set()

    def request_rescan(self) -> None:
        self._rescan_requested.set()

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "connected": self.connected,
                "device": self.active_device,
                "devices": list(self.devices),
                "latest_frame": self.latest_frame,
                "packet_rate_hz": self.packet_rate_hz,
                "packets_ok": self.packets_ok,
                "packets_bad_cs": self.packets_bad_cs,
                "last_error": self.last_error,
            }

    def _update_rate_locked(self, ts: float) -> None:
        self._rate_window.append(ts)
        if len(self._rate_window) >= 10:
            span = self._rate_window[-1] - self._rate_window[0]
            if span > 0.05:
                inst = (len(self._rate_window) - 1) / span
                if self._ema_rate_hz <= 0.1:
                    self._ema_rate_hz = inst
                else:
                    self._ema_rate_hz = 0.85 * self._ema_rate_hz + 0.15 * inst
                # Snap normal Windows 1ms USB scheduling jitter around 100 Hz cleanly to 100.0
                if 98.4 <= self._ema_rate_hz <= 101.6:
                    self.packet_rate_hz = 100.0
                else:
                    self.packet_rate_hz = self._ema_rate_hz

    def _run_loop(self) -> None:
        last_scan_ts = 0.0
        while not self._stop_event.is_set():
            now = time.time()
            if not self.connected or (now - last_scan_ts) >= 2.0 or self._rescan_requested.is_set():
                self._rescan_requested.clear()
                last_scan_ts = now
                try:
                    found = enumerate_witrn_devices()
                except Exception as exc:
                    found = []
                    with self._lock:
                        self.last_error = str(exc)

                with self._lock:
                    self.devices = found
                    pref = self.preferred_path

                target: Optional[HidDeviceInfo] = None
                if pref:
                    for d in found:
                        if d.path == pref:
                            target = d
                            break
                if target is None and found:
                    target = found[0]

                if target is None:
                    with self._lock:
                        self.connected = False
                        self.active_device = None
                        self.packet_rate_hz = 0.0
                        self._ema_rate_hz = 0.0
                    self._stop_event.wait(0.5)
                    continue

                self._stream_from_device(target)
            else:
                self._stop_event.wait(0.2)

    def _stream_from_device(self, info: HidDeviceInfo) -> None:
        dev = WinHidDevice(info)
        try:
            dev.open()
            dev.populate_metadata()
            with self._lock:
                self.active_device = dev.info
                self.connected = True
                self.last_error = ""
                self._rate_window.clear()
                self._ema_rate_hz = 100.0
                self.packet_rate_hz = 100.0

            consecutive_timeouts = 0
            while not self._stop_event.is_set():
                if self._rescan_requested.is_set():
                    break

                raw = dev.read(timeout_ms=100)
                if raw is None:
                    consecutive_timeouts += 1
                    if consecutive_timeouts >= 15:
                        break
                    continue

                consecutive_timeouts = 0
                ts = time.time()

                if len(raw) >= 4 and raw[0] == PD_PACKET_MAGIC:
                    ev = self.pd_tracker.ingest_pd_packet(raw, timestamp=ts)
                    if ev is not None:
                        self.stage_tracker.record_pd_event(ev.sop, ev.msg_name, ev.detail, timestamp=ts)
                    with self._lock:
                        self._update_rate_locked(ts)
                    continue

                frame = parse_telemetry_packet(
                    raw, timestamp=ts, include_raw=self.capture_raw_hex
                )
                if frame is None:
                    continue

                if frame.checksum_ok:
                    self.recorder.ingest(frame)
                    self.stage_tracker.ingest_frame(frame)

                with self._lock:
                    if frame.checksum_ok:
                        self.packets_ok += 1
                    else:
                        self.packets_bad_cs += 1
                    self.latest_frame = frame
                    self._update_rate_locked(ts)

        except Exception as exc:
            with self._lock:
                self.last_error = str(exc)
        finally:
            dev.close()
            with self._lock:
                self.connected = False
                self.packet_rate_hz = 0.0
                self._ema_rate_hz = 0.0
