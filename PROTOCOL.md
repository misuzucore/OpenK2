# WITRN K2 USB HID Protocol Specification (v1.1)

Documented from clean-room analysis of `WITRN_PC_V1.0.4` and verified against a live `WITRN.K2` (`VID 0x0716`, `PID 0x5060`, firmware `v5.2`).

## 1. USB HID Transport

- **Vendor ID (VID):** `0x0716`
- **Product ID (PID):** `0x5060` (`WITRN.K2`)
- **Report Size:** 64-byte payload (65 bytes on Windows HID with leading Report ID `0x00`)
- **Streaming Rate:** 100 Hz (10.0 ms interval)

## 2. Packet Stream Multiplexing

The K2 HID endpoint multiplexes two 64-byte packet types distinguished by byte `0`:

1. **`0xFF, 0x55` (`pkt[8] == 0x1A`) — Normal 100 Hz Live Telemetry Frame**
2. **`0xFE` — Live USB-PD Wire Sniffer Frame**

### 2.1 Live Telemetry Frame (`0xFF 0x55`, 64 Bytes, Little-Endian)

| Offset | Size | Type | Description |
|--------|------|------|-------------|
| `0x00` | 2 | `uint8[2]` | Header magic: `0xFF, 0x55` |
| `0x02` | 6 | `uint8[6]` | Frame header / sequence counters |
| `0x08` | 1 | `uint8` | Packet type: `0x1A` = Live Telemetry |
| `0x09` | 1 | `uint8` | Payload length (`0x34` = 52 bytes) |
| `0x0E` (14) | 4 | `float32` | Device accumulated capacity (**Ah**) |
| `0x12` (18) | 4 | `float32` | Device accumulated energy (**Wh**) |
| `0x16` (22) | 4 | `uint32` | Device recording / accumulation time (**seconds**) |
| `0x1A` (26) | 4 | `uint32` | Device power-on uptime (**seconds**) |
| `0x1E` (30) | 4 | `float32` | USB **D+** voltage (**V**) |
| `0x22` (34) | 4 | `float32` | USB **D-** voltage (**V**) |
| `0x26` (38) | 4 | `float32` | **Internal MCU / board temperature (°C)** |
| `0x2A` (42) | 4 | `float32` | **External NTC temperature probe (°C)** (`-100.0` when disconnected) |
| `0x2E` (46) | 4 | `float32` | **VBUS Voltage (V)** (`0..64.0 V`) |
| `0x32` (50) | 4 | `float32` | **Current (A)** (`±32.0 A`) |
| `0x36` (54) | 1 | `uint8` | Active data group index (`byte + 1`) |
| `0x37` (55) | 1 | `uint8` | **USB Type-C `CC1` voltage** (`byte / 10.0` V) |
| `0x38` (56) | 1 | `uint8` | **USB Type-C `CC2` voltage** (`byte / 10.0` V) |
| `0x39..0x3D` | 5 | `uint8[5]` | Status / calibration flags |
| `0x3E` (62) | 1 | `uint8` | **Checksum 1:** `sum(pkt[8:62]) & 0xFF` |
| `0x3F` (63) | 1 | `uint8` | **Checksum 2:** `sum(pkt[0:62]) & 0xFF` |

### 2.2 USB-PD Sniffer Frame (`0xFE`, 64 Bytes)

| Offset | Size | Type | Description |
|--------|------|------|-------------|
| `0x00` | 1 | `uint8` | Magic byte `0xFE` (`254`) |
| `0x01` | 1 | `uint8` | `N + 1`, where `N` is the raw USB-PD message byte count |
| `0x02` | 1 | `uint8` | SOP token (`0xE0`=SOP, `0xC0`=SOP', `0xA0`=SOP'', `0x80`=SOP'_DBG, `0x60`=SOP''_DBG) |
| `0x03..` | `N` | `bytes` | Raw USB-IF Power Delivery wire bytes (`uint16 LE` Message Header + optional Extended Header + `uint32 LE` Data Objects) |

OpenK2 decodes `Source_Capabilities`, `EPR_Source_Capabilities` (Fixed, Battery, Variable, SPR PPS, EPR AVS PDOs), `Request` / `EPR_Request` RDO contracts, `PS_RDY` / `Accept`, and `SOP'` E-Marker `Discover Identity` Cable VDOs.

## 3. Read-Only Device Info Query (`0x0A`)

OpenK2 strictly restricts host-to-device commands to read-only opcode `0x0A`:
- `0x08004000` (1 byte): Firmware version `(b >> 4).(b & 0x0F)`
- `0x080030FA` (6 bytes): Hardware 6-digit serial number

*Note on High-Speed 2 MHz Switching Ripple:* The K2's internal 2 MHz switching-ripple screen mode is rendered locally on the STM32 TFT display and is not exposed as a HID command in firmware `v5.x`. OpenK2 performs real-time 100 Hz AC-coupled (`ΔV` in `mV`, `ΔI` in `mA`) dynamic ripple & Hanning-windowed FFT (`0–50 Hz`) analysis on the PC.
