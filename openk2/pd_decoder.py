"""Clean-room USB Power Delivery (PD 2.0 / 3.0 / 3.1 EPR) packet decoder for WITRN K2.

Decodes 64-byte K2 PD sniffer HID frames (leading byte 0xFE) according to the
public USB-IF USB Power Delivery Specification Rev 3.1, extracting:
- Source_Capabilities & EPR_Source_Capabilities (Fixed, Battery, Variable, SPR PPS, EPR AVS PDOs)
- Request & EPR_Request RDOs (active negotiated gear index, requested voltage/current)
- Control handshakes (GoodCRC, Accept, Reject, PS_RDY, Soft_Reset, etc.)
- Structured VDM Discover Identity ACK (E-Marker cable voltage/current/speed rating)
"""

from __future__ import annotations

import struct
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Optional

PD_PACKET_MAGIC = 0xFE

SOP_TYPES: Dict[int, str] = {
    0xE0: "SOP",
    0xC0: "SOP'",
    0xA0: "SOP''",
    0x80: "SOP'_DBG",
    0x60: "SOP''_DBG",
}

CTRL_MSG_NAMES: Dict[int, str] = {
    0x01: "GoodCRC",
    0x02: "GotoMin",
    0x03: "Accept",
    0x04: "Reject",
    0x05: "Ping",
    0x06: "PS_RDY",
    0x07: "Get_Source_Cap",
    0x08: "Get_Sink_Cap",
    0x09: "DR_Swap",
    0x0A: "PR_Swap",
    0x0B: "VCONN_Swap",
    0x0C: "Wait",
    0x0D: "Soft_Reset",
    0x0E: "Data_Reset",
    0x0F: "Data_Reset_Complete",
    0x10: "Not_Supported",
    0x11: "Get_Source_Cap_Ext",
    0x12: "Get_Status",
    0x13: "FR_Swap",
    0x14: "Get_PPS_Status",
    0x15: "Get_Country_Codes",
    0x16: "Get_Sink_Cap_Ext",
    0x17: "Get_Source_Info",
    0x18: "Revision",
}

DATA_MSG_NAMES: Dict[int, str] = {
    0x01: "Source_Capabilities",
    0x02: "Request",
    0x03: "BIST",
    0x04: "Sink_Capabilities",
    0x05: "Battery_Status",
    0x06: "Alert",
    0x07: "Get_Country_Info",
    0x08: "Enter_USB",
    0x09: "EPR_Request",
    0x0A: "EPR_Mode",
    0x0B: "Source_Info",
    0x0C: "Revision",
    0x0F: "Vendor_Defined",
}

EXT_MSG_NAMES: Dict[int, str] = {
    0x01: "Source_Cap_Extended",
    0x02: "Status",
    0x03: "Get_Battery_Cap",
    0x04: "Get_Battery_Status",
    0x05: "Battery_Capabilities",
    0x06: "Get_Manufacturer_Info",
    0x07: "Manufacturer_Info",
    0x08: "Security_Request",
    0x09: "Security_Response",
    0x0A: "Firmware_Update_Req",
    0x0B: "Firmware_Update_Resp",
    0x0C: "PPS_Status",
    0x0D: "Country_Info",
    0x0E: "Country_Codes",
    0x0F: "Sink_Cap_Extended",
    0x10: "Extended_Control",
    0x11: "EPR_Source_Capabilities",
    0x12: "EPR_Sink_Capabilities",
    0x1E: "Vendor_Defined_Extended",
}

KNOWN_SVIDS: Dict[int, str] = {
    0xFF00: "USB-PD SID",
    0xFF01: "DisplayPort AltMode",
    0x8087: "Thunderbolt / Intel",
    0x2717: "Xiaomi MiCharge",
    0x12D1: "Huawei FastCharge",
    0x04E8: "Samsung",
    0x05AC: "Apple",
    0x22D9: "OPPO / SUPERVOOC",
    0x2D95: " Vivo",
}


@dataclass(slots=True)
class PdoGear:
    index: int            # 1-based PDO position
    kind: str             # 'Fixed', 'PPS', 'EPR AVS', 'Variable', 'Battery'
    min_v: float
    max_v: float
    max_i: Optional[float]
    max_power_w: float
    voltage_str: str
    current_str: str
    raw_u32: int

    @property
    def summary(self) -> str:
        return f"PDO#{self.index} [{self.kind}] {self.voltage_str} · {self.current_str} ({self.max_power_w:.1f}W)"


@dataclass(slots=True)
class RdoContract:
    pdo_index: int
    pdo_kind: str
    req_voltage_v: Optional[float]
    req_current_a: float
    max_current_a: float
    mismatch: bool = False
    raw_u32: int = 0

    @property
    def summary(self) -> str:
        if self.req_voltage_v is not None:
            return f"PDO#{self.pdo_index} ({self.pdo_kind}) 请求 {self.req_voltage_v:.2f}V / {self.req_current_a:.2f}A"
        return f"PDO#{self.pdo_index} ({self.pdo_kind}) 请求 {self.req_current_a:.2f}A (Max {self.max_current_a:.2f}A)"


@dataclass(slots=True)
class PdEventRecord:
    timestamp: float
    rel_s: float
    sop: str
    role: str
    spec_rev: str
    msg_name: str
    msg_id: int
    detail: str
    raw_hex: str


def decode_single_pdo(index: int, raw_u32: int) -> Optional[PdoGear]:
    """Decode one 32-bit Power Data Object per USB-PD R3.1 section 6.4.1."""
    if raw_u32 == 0:
        return None
    pdo_type = (raw_u32 >> 30) & 0x3

    if pdo_type == 0:  # Fixed Supply
        v = ((raw_u32 >> 10) & 0x3FF) * 0.05
        i = (raw_u32 & 0x3FF) * 0.01
        kind = "EPR Fixed" if v > 20.5 else "Fixed"
        return PdoGear(
            index=index,
            kind=kind,
            min_v=v,
            max_v=v,
            max_i=i,
            max_power_w=v * i,
            voltage_str=f"{v:.2f}V" if (v % 1) else f"{v:.0f}V",
            current_str=f"{i:.2f}A",
            raw_u32=raw_u32,
        )

    if pdo_type == 1:  # Battery
        max_v = ((raw_u32 >> 20) & 0x3FF) * 0.05
        min_v = ((raw_u32 >> 10) & 0x3FF) * 0.05
        max_p = (raw_u32 & 0x3FF) * 0.25
        return PdoGear(
            index=index,
            kind="Battery",
            min_v=min_v,
            max_v=max_v,
            max_i=None,
            max_power_w=max_p,
            voltage_str=f"{min_v:.1f}–{max_v:.1f}V",
            current_str=f"{max_p:.1f}W",
            raw_u32=raw_u32,
        )

    if pdo_type == 2:  # Variable
        max_v = ((raw_u32 >> 20) & 0x3FF) * 0.05
        min_v = ((raw_u32 >> 10) & 0x3FF) * 0.05
        max_i = (raw_u32 & 0x3FF) * 0.01
        return PdoGear(
            index=index,
            kind="Variable",
            min_v=min_v,
            max_v=max_v,
            max_i=max_i,
            max_power_w=max_v * max_i,
            voltage_str=f"{min_v:.1f}–{max_v:.1f}V",
            current_str=f"{max_i:.2f}A",
            raw_u32=raw_u32,
        )

    # pdo_type == 3: Augmented PDO (APDO)
    apdo_sub = (raw_u32 >> 28) & 0x3
    if apdo_sub == 0:  # SPR PPS
        max_v = ((raw_u32 >> 17) & 0xFF) * 0.1
        min_v = ((raw_u32 >> 8) & 0xFF) * 0.1
        max_i = (raw_u32 & 0x7F) * 0.05
        return PdoGear(
            index=index,
            kind="PPS",
            min_v=min_v,
            max_v=max_v,
            max_i=max_i,
            max_power_w=max_v * max_i,
            voltage_str=f"{min_v:.1f}–{max_v:.1f}V",
            current_str=f"{max_i:.2f}A",
            raw_u32=raw_u32,
        )

    if apdo_sub == 1:  # EPR AVS
        max_v = ((raw_u32 >> 17) & 0x1FF) * 0.1
        min_v = ((raw_u32 >> 8) & 0xFF) * 0.1
        pdp_w = float(raw_u32 & 0xFF)
        est_i = (pdp_w / max_v) if max_v > 0 else None
        return PdoGear(
            index=index,
            kind="EPR AVS",
            min_v=min_v,
            max_v=max_v,
            max_i=est_i,
            max_power_w=pdp_w,
            voltage_str=f"{min_v:.1f}–{max_v:.1f}V",
            current_str=f"PDP {pdp_w:.0f}W",
            raw_u32=raw_u32,
        )

    return PdoGear(
        index=index,
        kind="APDO",
        min_v=0.0,
        max_v=0.0,
        max_i=0.0,
        max_power_w=0.0,
        voltage_str=f"0x{raw_u32:08X}",
        current_str="--",
        raw_u32=raw_u32,
    )


def decode_rdo(rdo_u32: int, pdo_map: Dict[int, PdoGear], explicit_pdo: Optional[PdoGear] = None) -> RdoContract:
    """Decode a 32-bit Request Data Object against the advertised Source_Capabilities PDO map."""
    obj_pos = (rdo_u32 >> 28) & 0xF
    mismatch = bool((rdo_u32 >> 26) & 1)
    target = explicit_pdo or pdo_map.get(obj_pos)

    if target is not None and target.kind == "PPS":
        req_v = ((rdo_u32 >> 9) & 0xFFF) * 0.02
        req_i = (rdo_u32 & 0x7F) * 0.05
        return RdoContract(
            pdo_index=obj_pos,
            pdo_kind="PPS",
            req_voltage_v=req_v,
            req_current_a=req_i,
            max_current_a=target.max_i or req_i,
            mismatch=mismatch,
            raw_u32=rdo_u32,
        )

    if target is not None and target.kind == "EPR AVS":
        req_v = ((rdo_u32 >> 9) & 0xFFF) * 0.025
        req_i = (rdo_u32 & 0x7F) * 0.05
        return RdoContract(
            pdo_index=obj_pos,
            pdo_kind="EPR AVS",
            req_voltage_v=req_v,
            req_current_a=req_i,
            max_current_a=target.max_i or req_i,
            mismatch=mismatch,
            raw_u32=rdo_u32,
        )

    # Fixed / Variable RDO
    op_i = ((rdo_u32 >> 10) & 0x3FF) * 0.01
    max_i = (rdo_u32 & 0x3FF) * 0.01
    req_v = target.max_v if target is not None else None
    kind = target.kind if target is not None else "Fixed"
    return RdoContract(
        pdo_index=obj_pos,
        pdo_kind=kind,
        req_voltage_v=req_v,
        req_current_a=op_i,
        max_current_a=max_i,
        mismatch=mismatch,
        raw_u32=rdo_u32,
    )


def _decode_emark_vdm(sop: str, dobjs: List[int]) -> Optional[str]:
    """Decode Structured VDM Discover Identity ACK from an E-Marker cable (SOP')."""
    if not dobjs:
        return None
    vdm_hdr = dobjs[0]
    svid = (vdm_hdr >> 16) & 0xFFFF
    is_structured = bool((vdm_hdr >> 15) & 1)
    if not is_structured:
        svid_name = KNOWN_SVIDS.get(svid, f"SVID 0x{svid:04X}")
        return f"Unstructured VDM ({svid_name})"

    cmd_type = (vdm_hdr >> 6) & 0x3  # 0=REQ, 1=ACK, 2=NAK, 3=BUSY
    cmd = vdm_hdr & 0x1F
    svid_name = KNOWN_SVIDS.get(svid, f"0x{svid:04X}")
    ct_str = {0: "REQ", 1: "ACK", 2: "NAK", 3: "BUSY"}.get(cmd_type, "")

    if svid == 0xFF00 and cmd == 1 and cmd_type == 1 and sop in ("SOP'", "SOP''") and len(dobjs) >= 5:
        cable_vdo = dobjs[4]
        v_code = (cable_vdo >> 9) & 0x3
        v_str = {0: "20V", 1: "30V", 2: "40V", 3: "50V(EPR)"}.get(v_code, "20V")
        i_code = (cable_vdo >> 5) & 0x3
        i_str = {1: "3A", 2: "5A"}.get(i_code, "3A")
        spd_code = cable_vdo & 0x7
        spd_str = {
            0: "USB2.0",
            1: "USB3.1 Gen1",
            2: "USB3.2 Gen2",
            3: "USB2.0 (Billboard)",
            4: "USB4 Gen3 (40G)",
            5: "USB4 Gen4 (80G)",
        }.get(spd_code, f"Speed#{spd_code}")
        watt = 240 if (v_code == 3 and i_code == 2) else (100 if i_code == 2 else 60)
        return f"E-Marker 线材: {v_str} / {i_str} ({watt}W) · {spd_str}"

    cmd_names = {1: "Discover_Identity", 2: "Discover_SVIDs", 3: "Discover_Modes", 4: "Enter_Mode", 6: "Attention"}
    cname = cmd_names.get(cmd, f"CMD#{cmd}")
    return f"VDM {svid_name} {cname} ({ct_str})"


class PdProtocolTracker:
    """Stateful thread-safe tracker for live USB-PD capabilities, active RDO contract, and packet log."""

    def __init__(self, max_events: int = 300):
        self.lock = threading.RLock()
        self.start_ts: float = time.time()
        self.pd_revision: str = ""
        self.pdos: Dict[int, PdoGear] = {}
        self.active_rdo: Optional[RdoContract] = None
        self.ps_ready: bool = False
        self.emark_info: str = ""
        self.vendor_svid: str = ""
        self.pps_live_status: str = ""
        self.events: Deque[PdEventRecord] = deque(maxlen=max_events)
        self.total_pd_packets: int = 0

        # Extended chunk reassembly buffer
        self._ext_buf = bytearray()
        self._ext_msg_type: int = 0
        self._ext_expected_len: int = 0

    def reset(self) -> None:
        with self.lock:
            self.start_ts = time.time()
            self.pd_revision = ""
            self.pdos.clear()
            self.active_rdo = None
            self.ps_ready = False
            self.emark_info = ""
            self.vendor_svid = ""
            self.pps_live_status = ""
            self.events.clear()
            self.total_pd_packets = 0
            self._ext_buf.clear()

    def ingest_pd_packet(self, packet: bytes, timestamp: Optional[float] = None) -> Optional[PdEventRecord]:
        """Parse a 64-byte WITRN 0xFE USB-PD HID report and update session state."""
        if len(packet) == 65 and packet[0] == 0x00:
            packet = packet[1:]
        if len(packet) < 64 or packet[0] != PD_PACKET_MAGIC:
            return None

        msg_len_plus1 = packet[1]
        if msg_len_plus1 < 3 or (msg_len_plus1 + 2) > 64:
            return None

        sop = SOP_TYPES.get(packet[2], f"SOP(0x{packet[2]:02X})")
        raw_pd = bytes(packet[3 : msg_len_plus1 + 2])
        if len(raw_pd) < 2:
            return None

        ts = time.time() if timestamp is None else timestamp
        hdr = struct.unpack_from("<H", raw_pd, 0)[0]
        is_ext = bool((hdr >> 15) & 1)
        ndobj = (hdr >> 12) & 0x7
        msg_id = (hdr >> 9) & 0x7
        pwr_bit = (hdr >> 8) & 1
        rev_bits = (hdr >> 6) & 0x3
        msg_type = hdr & 0x1F

        if sop == "SOP":
            role = "Source(充电器)" if pwr_bit else "Sink(受电端)"
        else:
            role = "Cable(线材)" if pwr_bit else "Initiator"

        spec_rev = {0: "PD 1.0", 1: "PD 2.0", 2: "PD 3.0", 3: "PD 3.1"}.get(rev_bits, "PD 3.0")

        with self.lock:
            self.total_pd_packets += 1
            if not self.events:
                self.start_ts = ts
            rel_s = max(0.0, ts - self.start_ts)

            detail = ""
            if is_ext:
                msg_name = EXT_MSG_NAMES.get(msg_type, f"ExtMsg_0x{msg_type:02X}")
                if len(raw_pd) >= 4:
                    ext_hdr = struct.unpack_from("<H", raw_pd, 2)[0]
                    data_size = ext_hdr & 0x1FF
                    chunked = bool((ext_hdr >> 15) & 1)
                    chunk_num = (ext_hdr >> 11) & 0xF
                    req_chunk = bool((ext_hdr >> 10) & 1)
                    ext_body = raw_pd[4:]

                    if req_chunk:
                        detail = f"请求分片 #{chunk_num}"
                    else:
                        if chunked and chunk_num == 0:
                            self._ext_buf = bytearray(ext_body)
                            self._ext_msg_type = msg_type
                            self._ext_expected_len = data_size
                        elif chunked and msg_type == self._ext_msg_type:
                            self._ext_buf.extend(ext_body)
                        else:
                            self._ext_buf = bytearray(ext_body)
                            self._ext_msg_type = msg_type
                            self._ext_expected_len = data_size

                        full = bytes(self._ext_buf[: self._ext_expected_len]) if self._ext_expected_len else bytes(self._ext_buf)
                        if msg_type == 0x11 and len(full) >= 4 and len(self._ext_buf) >= self._ext_expected_len:
                            # EPR_Source_Capabilities
                            cnt = len(full) // 4
                            parsed_gears = []
                            for k in range(cnt):
                                u32 = struct.unpack_from("<I", full, k * 4)[0]
                                g = decode_single_pdo(k + 1, u32)
                                if g is not None:
                                    self.pdos[k + 1] = g
                                    parsed_gears.append(g)
                            self.pd_revision = "PD 3.1 EPR"
                            max_w = max((g.max_power_w for g in parsed_gears), default=0.0)
                            detail = f"广播 {len(parsed_gears)} 个 EPR/SPR 挡位 (最高 {max_w:.0f}W)"
                        elif msg_type == 0x0C and len(full) >= 3:
                            ov = struct.unpack_from("<H", full, 0)[0] * 0.02
                            oi = full[2] * 0.05
                            self.pps_live_status = f"PPS状态 {ov:.2f}V / {oi:.2f}A"
                            detail = self.pps_live_status
                        else:
                            detail = f"分片 #{chunk_num} ({len(ext_body)}/{data_size}B)"

            elif ndobj == 0:
                msg_name = CTRL_MSG_NAMES.get(msg_type, f"Ctrl_0x{msg_type:02X}")
                if msg_type == 0x01:
                    # Skip flooding UI log with GoodCRC acks
                    return None
                if msg_type == 0x06:  # PS_RDY
                    self.ps_ready = True
                    detail = "电源就绪 (握手供电生效)"
                elif msg_type == 0x03:
                    detail = "充电器接受请求 (Accept)"
                elif msg_type == 0x04:
                    detail = "充电器拒绝请求 (Reject)"
                elif msg_type == 0x0D:
                    self.ps_ready = False
                    detail = "协议软复位 (Soft_Reset)"

            else:
                msg_name = DATA_MSG_NAMES.get(msg_type, f"Data_0x{msg_type:02X}")
                avail_objs = min(ndobj, (len(raw_pd) - 2) // 4)
                dobjs = [struct.unpack_from("<I", raw_pd, 2 + 4 * k)[0] for k in range(avail_objs)]

                if msg_type == 0x01:  # Source_Capabilities
                    self.pdos.clear()
                    for k, u32 in enumerate(dobjs, 1):
                        g = decode_single_pdo(k, u32)
                        if g is not None:
                            self.pdos[k] = g
                    # Check EPR bit on Fixed PDO #1
                    epr_bit = bool((dobjs[0] >> 23) & 1) if dobjs else False
                    self.pd_revision = "PD 3.1 (EPR支持)" if epr_bit else spec_rev
                    max_w = max((g.max_power_w for g in self.pdos.values()), default=0.0)
                    detail = f"广播 {len(self.pdos)} 个挡位 (最高 {max_w:.0f}W)"

                elif msg_type == 0x02 and dobjs:  # Request
                    self.active_rdo = decode_rdo(dobjs[0], self.pdos)
                    self.ps_ready = False
                    if not self.pd_revision:
                        self.pd_revision = spec_rev
                    detail = self.active_rdo.summary

                elif msg_type == 0x09 and dobjs:  # EPR_Request
                    exp_pdo = None
                    if len(dobjs) >= 2:
                        pos = (dobjs[0] >> 28) & 0xF
                        exp_pdo = decode_single_pdo(pos, dobjs[1])
                        if exp_pdo is not None:
                            self.pdos[pos] = exp_pdo
                    self.active_rdo = decode_rdo(dobjs[0], self.pdos, explicit_pdo=exp_pdo)
                    self.pd_revision = "PD 3.1 EPR"
                    detail = self.active_rdo.summary

                elif msg_type == 0x0F and dobjs:  # Vendor_Defined
                    vdm_desc = _decode_emark_vdm(sop, dobjs)
                    if vdm_desc:
                        detail = vdm_desc
                        if vdm_desc.startswith("E-Marker"):
                            self.emark_info = vdm_desc
                        svid = (dobjs[0] >> 16) & 0xFFFF
                        if svid not in (0xFF00, 0xFF01):
                            self.vendor_svid = KNOWN_SVIDS.get(svid, f"私有SVID 0x{svid:04X}")

                else:
                    detail = " ".join(f"0x{x:08X}" for x in dobjs)

            rec = PdEventRecord(
                timestamp=ts,
                rel_s=rel_s,
                sop=sop,
                role=role,
                spec_rev=self.pd_revision or spec_rev,
                msg_name=msg_name,
                msg_id=msg_id,
                detail=detail,
                raw_hex=raw_pd.hex().upper(),
            )
            self.events.append(rec)
            return rec

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "pd_revision": self.pd_revision,
                "pdos": [self.pdos[k] for k in sorted(self.pdos.keys())],
                "active_rdo": self.active_rdo,
                "ps_ready": self.ps_ready,
                "emark_info": self.emark_info,
                "vendor_svid": self.vendor_svid,
                "pps_live_status": self.pps_live_status,
                "events": list(self.events),
                "total_pd_packets": self.total_pd_packets,
            }
