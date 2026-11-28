"""Clean-room WITRN K2 (and compatible WITRN series) USB HID protocol parser.

100% read-only hardware interface: parses live 64-byte telemetry packets (including
VBUS, Current, D+/D-, CC1/CC2, Internal & NTC Temperatures), estimates active
charging protocol + voltage gear, and builds read-only (0x0A) metadata queries.
"""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

WITRN_VID = 0x0716
K2_PID = 0x5060

PACKET_HEADER = b"\xff\x55"
PACKET_TYPE_TELEMETRY = 0x1A
CMD_READ_MEMORY = 0x0A  # Strictly read-only

MAX_VALID_VOLTAGE = 64.0
MAX_VALID_CURRENT = 32.0
NTC_DISCONNECTED_THRESHOLD = -50.0


@dataclass(frozen=True)
class DeviceSpec:
    model: str
    product_name: str
    vid: int
    pid: int
    fw_addr: int
    sn_addr: int


DEVICE_SPECS_BY_PID: Dict[int, DeviceSpec] = {
    0x5060: DeviceSpec("K2", "WITRN.K2", 0x0716, 0x5060, 0x08004000, 0x080030FA),
    0x5045: DeviceSpec("A2", "WITRN.A2", 0x0716, 0x5045, 0x08004800, 0x08003CFA),
    0x5050: DeviceSpec("A2L", "WITRN.A2L", 0x0716, 0x5050, 0x08004800, 0x08003CFA),
    0x5058: DeviceSpec("A2C", "WITRN.A2C", 0x0716, 0x5058, 0x08004800, 0x08003CFA),
    0x5044: DeviceSpec("U3", "WITRN.U3", 0x0716, 0x5044, 0x08004800, 0x080038FA),
    0x5054: DeviceSpec("U3L", "WITRN.U3L", 0x0716, 0x5054, 0x08004800, 0x080038FA),
    0x5053: DeviceSpec("C4", "WITRN.C4", 0x0716, 0x5053, 0x08004800, 0x080038FA),
}

_SN_DIGIT_MAP: Dict[int, str] = {
    0xF0: "0",
    0xC8: "1",
    0x8E: "2",
    0x80: "3",
    0x44: "4",
    0xFD: "5",
    0x73: "6",
    0x7E: "7",
    0x0B: "8",
    0x29: "9",
}

STANDARD_VOLTAGE_RAILS: Tuple[Tuple[int, float, float], ...] = (
    (5, 4.45, 5.55),
    (9, 8.30, 9.65),
    (12, 11.30, 12.75),
    (15, 14.30, 15.75),
    (20, 18.80, 21.00),
    (28, 26.50, 29.20),
    (36, 34.50, 37.50),
    (48, 46.00, 49.80),
)


@dataclass(slots=True)
class TelemetryFrame:
    timestamp: float
    voltage_v: float
    current_a: float
    power_w: float
    resistance_ohm: Optional[float]
    dp_v: float
    dm_v: float
    cc1_v: float              # USB Type-C CC1 voltage (V), offset +55
    cc2_v: float              # USB Type-C CC2 voltage (V), offset +56
    temp_internal_c: float    # On-board/MCU temperature (°C), offset +38
    temp_ntc_c: Optional[float]  # External NTC temperature (°C), offset +42
    meter_ah: float
    meter_wh: float
    meter_rec_time_s: int
    meter_uptime_s: int
    group: int
    protocol_hint: str        # Detected protocol family
    gear_hint: str            # Detected voltage gear / rail (e.g. '9V 快充挡' / 'PPS 8.64V 挡')
    nominal_rail_v: Optional[int]  # 5, 9, 12, 15, 20, 28, 36, 48, or None if PPS/idle
    cc_rp_hint: str           # Type-C Rp current advertisement hint
    checksum_ok: bool
    raw_hex: str = ""

    def to_dict(self, include_raw: bool = False) -> dict:
        d = {
            "ts": round(self.timestamp, 4),
            "v": round(self.voltage_v, 5),
            "i": round(self.current_a, 5),
            "p": round(self.power_w, 5),
            "r": round(self.resistance_ohm, 3) if self.resistance_ohm is not None else None,
            "dp": round(self.dp_v, 4),
            "dm": round(self.dm_v, 4),
            "cc1": round(self.cc1_v, 2),
            "cc2": round(self.cc2_v, 2),
            "t_in": round(self.temp_internal_c, 2),
            "t_ntc": round(self.temp_ntc_c, 2) if self.temp_ntc_c is not None else None,
            "m_ah": round(self.meter_ah, 6),
            "m_wh": round(self.meter_wh, 6),
            "m_rec_s": self.meter_rec_time_s,
            "m_up_s": self.meter_uptime_s,
            "grp": self.group,
            "proto": self.protocol_hint,
            "gear": self.gear_hint,
            "rail": self.nominal_rail_v,
            "cc_rp": self.cc_rp_hint,
            "cs_ok": self.checksum_ok,
        }
        if include_raw:
            d["raw"] = self.raw_hex
        return d


def verify_packet_checksum(packet: bytes) -> bool:
    """Verify the two-byte trailing checksum of a 64-byte WITRN HID report."""
    if len(packet) < 64:
        return False
    cs1 = sum(packet[8:62]) & 0xFF
    cs2 = sum(packet[0:62]) & 0xFF
    return packet[62] == cs1 and packet[63] == cs2


def classify_voltage_gear(vbus: float, current_a: float) -> Tuple[str, Optional[int]]:
    """Map live VBUS voltage to standard fixed rail (5/9/12/15/20/28/36/48V) or dynamic PPS/SCP gear."""
    if vbus < 1.0:
        return "待机无输出", None

    for nom_v, lo, hi in STANDARD_VOLTAGE_RAILS:
        if lo <= vbus <= hi:
            if nom_v == 5:
                return "5V 标准挡", 5
            if nom_v >= 28:
                return f"{nom_v}V EPR 高压挡", nom_v
            return f"{nom_v}V 快充挡", nom_v

    # Non-standard intermediate voltage -> PPS / SCP / UFCS / AVS dynamic step
    if 3.2 <= vbus < 4.45:
        return f"低压直充挡 ({vbus:.2f}V)", None
    if vbus > 21.0:
        return f"EPR AVS 调压挡 ({vbus:.2f}V)", None
    return f"PPS/动态调压挡 ({vbus:.2f}V)", None


def detect_cc_rp_advertisement(vbus: float, cc1: float, cc2: float) -> str:
    """Estimate Type-C Source Rp current capability from active CC line voltage."""
    if vbus < 1.0:
        return "CC 未供电"
    active_cc = cc1 if (0.15 <= cc1 <= 2.45) else (cc2 if (0.15 <= cc2 <= 2.45) else max(cc1, cc2))
    if 1.31 <= active_cc <= 2.25:
        return f"Type-C Rp 3.0A ({active_cc:.1f}V)"
    if 0.70 <= active_cc < 1.31:
        return f"Type-C Rp 1.5A ({active_cc:.1f}V)"
    if 0.25 <= active_cc < 0.70:
        return f"Type-C 默认 0.5/0.9A ({active_cc:.1f}V)"
    return f"CC1:{cc1:.1f}V / CC2:{cc2:.1f}V"


def detect_protocol_and_gear(
    vbus: float, current_a: float, dp: float, dm: float, cc1: float, cc2: float
) -> Tuple[str, str, Optional[int], str]:
    """Infer charging protocol family, voltage gear label, nominal rail, and CC Rp hint."""
    gear_str, rail_v = classify_voltage_gear(vbus, current_a)
    cc_rp = detect_cc_rp_advertisement(vbus, cc1, cc2)

    if vbus < 1.0:
        return "未握手 (No VBUS)", gear_str, None, cc_rp

    has_active_cc = (0.20 <= cc1 <= 2.35) or (0.20 <= cc2 <= 2.35)

    # Low-voltage direct charge (SCP / VOOC: 3.3V..4.45V at high current)
    if 3.2 <= vbus < 4.45:
        if dp >= 0.4 or dm >= 0.4:
            return "SCP / 低压直充", gear_str, None, cc_rp
        return "USB-PD PPS (低压)", gear_str, None, cc_rp

    # Standard ~5V band
    if 4.45 <= vbus <= 5.55:
        if 2.4 <= dp <= 3.0 and 2.4 <= dm <= 3.0:
            return "Apple 2.4A", gear_str, 5, cc_rp
        if 1.8 <= dp <= 2.3 and 2.4 <= dm <= 3.0:
            return "Apple 2.1A", gear_str, 5, cc_rp
        if 2.4 <= dp <= 3.0 and 1.8 <= dm <= 2.3:
            return "Apple 1.0A", gear_str, 5, cc_rp
        if 1.0 <= dp <= 1.5 and 1.0 <= dm <= 1.5:
            return "Samsung 2.0A", gear_str, 5, cc_rp
        if 0.4 <= dp <= 1.6 and abs(dp - dm) < 0.25 and dm >= 0.4:
            return "BC1.2 DCP 1.5A", gear_str, 5, cc_rp
        if has_active_cc and dp < 0.4 and dm < 0.4:
            return "USB-C / PD 5V", gear_str, 5, cc_rp
        return "USB 5V", gear_str, 5, cc_rp

    # High-voltage / PPS fast charging (> 5.55V)
    if 2.9 <= dp <= 3.6 and 0.35 <= dm <= 0.95:
        return ("QC 2.0" if rail_v == 9 else "QC 2.0 / 3.0"), gear_str, rail_v, cc_rp
    if 0.35 <= dp <= 0.95 and 0.35 <= dm <= 0.95:
        if rail_v == 12:
            return "QC 2.0 (12V)", gear_str, rail_v, cc_rp
        if rail_v == 9:
            return "AFC / FCP (9V)", gear_str, rail_v, cc_rp
        return "QC / FCP / SCP", gear_str, rail_v, cc_rp
    if 2.9 <= dp <= 3.6 and 2.9 <= dm <= 3.6:
        return "QC 2.0 (20V)", gear_str, rail_v, cc_rp
    if 0.35 <= dp <= 0.95 and 2.9 <= dm <= 3.6:
        return "QC 3.0 连续调压", gear_str, rail_v, cc_rp

    # D+/D- idle (< 0.4V) or Type-C CC active -> USB Power Delivery (Fixed or PPS or EPR)
    if vbus >= 26.0:
        proto = "USB-PD 3.1 EPR" if rail_v else "USB-PD 3.1 AVS"
        return proto, gear_str, rail_v, cc_rp
    if rail_v is None:
        return "USB-PD PPS / UFCS", gear_str, None, cc_rp
    return f"USB-PD ({rail_v}V)", gear_str, rail_v, cc_rp


def parse_telemetry_packet(
    packet: bytes,
    timestamp: Optional[float] = None,
    include_raw: bool = False,
) -> Optional[TelemetryFrame]:
    """Parse a 64-byte (or 65-byte with leading Report ID 0x00) live telemetry packet."""
    if len(packet) == 65 and packet[0] == 0x00:
        packet = packet[1:]
    if len(packet) < 64:
        return None
    if packet[0:2] != PACKET_HEADER or packet[8] != PACKET_TYPE_TELEMETRY:
        return None

    cs_ok = verify_packet_checksum(packet)

    (
        meter_ah,
        meter_wh,
        rec_time_s,
        uptime_s,
        dp_v,
        dm_v,
        temp_in_c,
        temp_ntc_raw,
        voltage_v,
        current_a,
    ) = struct.unpack_from("<ffIIffffff", packet, 14)

    if not (0.0 <= voltage_v <= MAX_VALID_VOLTAGE) or not (abs(current_a) <= MAX_VALID_CURRENT):
        return None

    abs_i = abs(current_a)
    power_w = abs_i * voltage_v
    resistance_ohm = (voltage_v / abs_i) if (abs_i >= 0.001 and voltage_v >= 0.05) else None
    temp_ntc_c = None if temp_ntc_raw < NTC_DISCONNECTED_THRESHOLD else temp_ntc_raw
    group = packet[54] + 1
    cc1_v = packet[55] / 10.0
    cc2_v = packet[56] / 10.0

    proto, gear, rail_v, cc_rp = detect_protocol_and_gear(
        voltage_v, current_a, dp_v, dm_v, cc1_v, cc2_v
    )

    return TelemetryFrame(
        timestamp=time.time() if timestamp is None else timestamp,
        voltage_v=voltage_v,
        current_a=current_a,
        power_w=power_w,
        resistance_ohm=resistance_ohm,
        dp_v=dp_v,
        dm_v=dm_v,
        cc1_v=cc1_v,
        cc2_v=cc2_v,
        temp_internal_c=temp_in_c,
        temp_ntc_c=temp_ntc_c,
        meter_ah=meter_ah,
        meter_wh=meter_wh,
        meter_rec_time_s=rec_time_s,
        meter_uptime_s=uptime_s,
        group=group,
        protocol_hint=proto,
        gear_hint=gear,
        nominal_rail_v=rail_v,
        cc_rp_hint=cc_rp,
        checksum_ok=cs_ok,
        raw_hex=packet[:64].hex() if include_raw else "",
    )


def build_flash_read_cmd(address: int, length: int) -> bytes:
    """Build a 65-byte HID output report for read-only memory query (opcode 0x0A)."""
    if not (1 <= length <= 48):
        raise ValueError(f"Read length must be 1..48, got {length}")
    buf = bytearray(65)
    buf[0] = 0x00
    buf[1] = 0xFF
    buf[2] = 0x55
    buf[3] = 0x00
    buf[4] = 0x00
    buf[5] = 0x01
    buf[6] = 0x00
    buf[7] = 0x00
    buf[8] = 0x00
    buf[9] = CMD_READ_MEMORY
    buf[10] = 0x05
    struct.pack_into("<I", buf, 11, address & 0xFFFFFFFF)
    buf[15] = length & 0xFF
    buf[63] = sum(buf[9:63]) & 0xFF
    buf[64] = sum(buf[1:63]) & 0xFF
    return bytes(buf)


def parse_flash_read_response(packet: bytes, expected_length: int) -> Optional[bytes]:
    if len(packet) == 65 and packet[0] == 0x00:
        packet = packet[1:]
    if len(packet) < 10 + expected_length:
        return None
    if packet[0:2] != PACKET_HEADER:
        return None
    if packet[8] != CMD_READ_MEMORY or packet[9] != expected_length:
        return None
    return bytes(packet[10 : 10 + expected_length])


def decode_firmware_version(raw1: bytes) -> str:
    if not raw1:
        return "Unknown"
    b = raw1[0]
    return f"v{(b >> 4) & 0x0F}.{b & 0x0F}"


def decode_sn_bytes(raw6: bytes) -> str:
    if len(raw6) != 6:
        return raw6.hex().upper()
    chars = []
    for b in reversed(raw6):
        ch = _SN_DIGIT_MAP.get(b)
        if ch is None:
            return raw6.hex().upper()
        chars.append(ch)
    return "".join(chars)
