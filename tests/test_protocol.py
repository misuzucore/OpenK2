"""Unit tests for OpenK2 v1.3 protocol parser, CC1/CC2, USB-PD 3.1 PDO/RDO decoder,
ChargingStageTracker, AC ripple + FFT analyzer, Smart 2-Stage Trigger Engine,
Rate Deadband Stabilizer, and Publication-Grade Chart Exporter.
"""

import math
import os
import struct
import sys
import tempfile
import unittest

import numpy as np
from PyQt6.QtWidgets import QApplication

from openk2.chart_exporter import ChartExportOptions, render_report_qimage
from openk2.pd_decoder import PD_PACKET_MAGIC, PdProtocolTracker
from openk2.protocol import (
    parse_telemetry_packet,
    verify_packet_checksum,
)
from openk2.recorder import (
    SessionRecorder,
    TriggerConfig,
    format_duration_witrn,
    parse_duration_str,
)
from openk2.ripple import analyze_ripple_window
from openk2.stage_tracker import ChargingStageTracker
from openk2.worker import HidAcquisitionWorker

LIVE_SAMPLE_HEX = (
    "ff55f289a07d055c1a3400005000a1fc5e39f6488b3a09000000f2030000"
    "63ea1f3f6f20013f0000c8410000c8c20000000000000000001e1e0880060020ca17"
)

_APP = QApplication.instance() or QApplication(sys.argv)


def _make_pd_hid_pkt(sop_byte: int, hdr: int, dobjs: list[int]) -> bytes:
    raw_pd = struct.pack(f"<H{len(dobjs)}I", hdr, *dobjs)
    buf = bytearray(64)
    buf[0] = PD_PACKET_MAGIC
    buf[1] = len(raw_pd) + 1
    buf[2] = sop_byte
    buf[3 : 3 + len(raw_pd)] = raw_pd
    return bytes(buf)


def _make_frame(ts: float, v: float, i: float):
    pkt = bytearray.fromhex(LIVE_SAMPLE_HEX)
    struct.pack_into("<ff", pkt, 46, v, i)
    pkt[62] = sum(pkt[8:62]) & 0xFF
    pkt[63] = sum(pkt[0:62]) & 0xFF
    return parse_telemetry_packet(bytes(pkt), timestamp=ts)


class TestOpenK2V13(unittest.TestCase):
    def test_checksum_cc_and_live_packet_parse(self):
        pkt = bytes.fromhex(LIVE_SAMPLE_HEX)
        self.assertTrue(verify_packet_checksum(pkt))
        frame = parse_telemetry_packet(pkt, timestamp=1000.0, include_raw=True)
        self.assertIsNotNone(frame)
        self.assertAlmostEqual(frame.cc1_v, 3.0, places=2)
        self.assertAlmostEqual(frame.cc2_v, 3.0, places=2)

    def test_usb_pd_source_caps_pps_and_rdo(self):
        tracker = PdProtocolTracker()
        pdo1 = (100 << 10) | 300
        pdo2 = (400 << 10) | 500
        pdo3 = (3 << 30) | (210 << 17) | (33 << 8) | 100
        hdr_src = (3 << 12) | (1 << 8) | (2 << 6) | 0x01
        tracker.ingest_pd_packet(_make_pd_hid_pkt(0xE0, hdr_src, [pdo1, pdo2, pdo3]), timestamp=10.0)

        rdo_pps = (3 << 28) | (470 << 9) | 60
        hdr_req = (1 << 12) | (0 << 8) | (2 << 6) | 0x02
        tracker.ingest_pd_packet(_make_pd_hid_pkt(0xE0, hdr_req, [rdo_pps]), timestamp=10.05)

        hdr_psrdy = (0 << 12) | (1 << 8) | (2 << 6) | 0x06
        tracker.ingest_pd_packet(_make_pd_hid_pkt(0xE0, hdr_psrdy, []), timestamp=10.10)

        snap2 = tracker.snapshot()
        self.assertTrue(snap2["ps_ready"])
        self.assertEqual(snap2["active_rdo"].pdo_index, 3)
        self.assertAlmostEqual(snap2["active_rdo"].req_voltage_v, 9.40, places=2)

    def test_charging_stage_tracker_normal_mode(self):
        st = ChargingStageTracker()
        for k in range(10):
            st.ingest_frame(_make_frame(0.0 + k * 0.05, 0.0, 0.0))
        for k in range(10):
            st.ingest_frame(_make_frame(1.0 + k * 0.05, 5.02, -0.45))
        for k in range(20):
            st.ingest_frame(_make_frame(2.0 + k * 0.05, 17.60, -1.40))
        for k in range(10):
            st.ingest_frame(_make_frame(4.5 + k * 0.05, 18.58, -1.52))
        for k in range(15):
            st.ingest_frame(_make_frame(6.0 + k * 0.05, 8.98, -0.12))

        snap = st.snapshot()
        self.assertEqual(len(snap["stages"]), 3)
        self.assertEqual(snap["stages"][0].gear_key, "5V")
        self.assertEqual(snap["stages"][1].gear_key, "PPS")
        self.assertEqual(snap["stages"][2].gear_key, "9V")

    def test_smart_trigger_no_false_pause_on_idle_0a(self):
        """Regression test for user-reported bug: enabling current_below <= 0.5A at 0V/0A must NOT false-pause!"""
        rec = SessionRecorder()
        # User already has 2s of idle 0V/0A noise, then enables current_below <= 0.500A, hold=1.0s
        for k in range(20):
            rec.ingest(_make_frame(k * 0.1, 0.0, 0.0))

        rec.update_trigger_config(
            TriggerConfig(
                auto_start=False,
                enabled=True,
                metric="current_below",
                threshold=0.500,
                hold_seconds=1.0,
            )
        )
        # Feed 4.0 more seconds of 0V/0A -> must remain unpaused in 'wait_arm'!
        for k in range(20, 60):
            rec.ingest(_make_frame(k * 0.1, 0.0, 0.0))
        self.assertFalse(rec.paused)
        self.assertEqual(rec.consume_trigger_state().code, "wait_arm")

        # Now plug in phone drawing 9V / -1.5A for 0.6s -> arms the trigger!
        for k in range(60, 67):
            rec.ingest(_make_frame(k * 0.1, 9.0, -1.50))
        self.assertFalse(rec.paused)
        self.assertEqual(rec.consume_trigger_state().code, "monitoring")

        # Phone finishes charging, drops to 9V / -0.05A:
        # At +0.5s it should be 'counting' (progress ~0.5), NOT paused yet
        for k in range(67, 73):
            rec.ingest(_make_frame(k * 0.1, 9.0, -0.05))
        st_mid = rec.consume_trigger_state()
        self.assertFalse(rec.paused)
        self.assertEqual(st_mid.code, "counting")
        self.assertGreater(st_mid.progress, 0.3)

        # Hold past 1.0s -> auto-pauses cleanly and emits just_triggered=True!
        for k in range(73, 80):
            rec.ingest(_make_frame(k * 0.1, 9.0, -0.05))
        self.assertTrue(rec.paused)
        st_done = rec.consume_trigger_state()
        self.assertEqual(st_done.code, "triggered")
        self.assertTrue(st_done.just_triggered)

    def test_auto_start_clears_initial_idle_noise_and_starts_at_load(self):
        rec = SessionRecorder()
        for k in range(15):
            rec.ingest(_make_frame(k * 0.1, 0.0, 0.001))
        self.assertEqual(len(rec.t), 15)

        rec.update_trigger_config(
            TriggerConfig(auto_start=True, start_current_a=0.080, enabled=True, metric="current_below", threshold=0.080, hold_seconds=5.0)
        )
        # Initial unloaded noise cleared & entered standby!
        self.assertEqual(len(rec.t), 0)
        self.assertTrue(rec.waiting_for_load)

        # Unloaded frames do not advance timer
        for k in range(20, 30):
            rec.ingest(_make_frame(k * 0.1, 0.0, 0.0))
        self.assertEqual(len(rec.t), 0)

        # Plug in load -> starts at t=0.0s!
        rec.ingest(_make_frame(5.0, 5.1, -0.50))
        rec.ingest(_make_frame(5.1, 5.1, -0.52))
        self.assertFalse(rec.waiting_for_load)
        self.assertEqual(len(rec.t), 2)
        self.assertAlmostEqual(rec.t[0], 0.0, places=3)

    def test_rate_deadband_no_99_100_jitter(self):
        w = HidAcquisitionWorker(SessionRecorder())
        # Simulate slight Windows 1ms USB scheduling jitter around 10.05ms (~99.5 Hz)
        t = 1000.0
        for k in range(50):
            t += 0.0101 if (k % 3 == 0) else 0.0100
            w._update_rate_locked(t)
        self.assertEqual(w.packet_rate_hz, 100.0)

    def test_chart_exporter_poster_stacked_and_ripple(self):
        rec = SessionRecorder()
        st = ChargingStageTracker()
        for k in range(200):
            ts = k * 0.01
            v = 5.0 if k < 40 else (18.2 + 0.02 * math.sin(k * 0.5) if k < 150 else 9.0)
            i = -0.5 if k < 40 else (-1.6 if k < 150 else -0.2)
            fr = _make_frame(ts, v, i)
            rec.ingest(fr)
            st.ingest_frame(fr)

        for style in ("poster", "stacked"):
            img = render_report_qimage(
                rec,
                st,
                ChartExportOptions(title="单元测试快充报告", subtitle="90W GaN 测试", style_mode=style, theme="dark", width=2560, height=1440),
            )
            self.assertFalse(img.isNull())
            self.assertEqual(img.width(), 2560)
            self.assertEqual(img.height(), 1440)

        rip_img = render_report_qimage(
            rec,
            st,
            ChartExportOptions(title="单元测试纹波报告", scope_mode="ripple", theme="light", width=1920, height=1080),
        )
        self.assertFalse(rip_img.isNull())
        self.assertEqual(rip_img.width(), 1920)

    def test_ac_ripple_and_fft_accuracy(self):
        fs = 100.0
        t = np.arange(0, 2.0, 1.0 / fs)
        v = 20.0 + 0.030 * np.sin(2.0 * math.pi * 12.5 * t)
        i = 2.0 + 0.010 * np.cos(2.0 * math.pi * 12.5 * t)
        p = v * i
        rip = analyze_ripple_window(t, v, i, p, window_s=2.0)
        self.assertTrue(rip.valid)
        self.assertAlmostEqual(rip.v_pp_mv, 60.0, delta=1.5)
        self.assertAlmostEqual(rip.dom_freq_hz, 12.5, delta=0.6)

    def test_recorder_roundtrip_csv_and_sqlite(self):
        rec = SessionRecorder()
        for k in range(15):
            rec.ingest(_make_frame(100.0 + k * 0.01, 9.05, 2.0))

        with tempfile.TemporaryDirectory() as td:
            csv_p = os.path.join(td, "test.csv")
            db_p = os.path.join(td, "test.db")
            self.assertEqual(rec.export_csv(csv_p), 15)
            self.assertEqual(rec.export_sqlite(db_p), 15)
            self.assertEqual(SessionRecorder().import_file(csv_p), 15)
            self.assertEqual(SessionRecorder().import_file(db_p), 15)

        t_str = format_duration_witrn(3723.456)
        self.assertAlmostEqual(parse_duration_str(t_str), 3723.456, places=3)


if __name__ == "__main__":
    unittest.main()
