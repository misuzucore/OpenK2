# OpenK2 — Open-Source Local Desktop Suite for WITRN K2

**Language / 语言:** **English** | **[简体中文](README_zh-CN.md)**

[![Release](https://img.shields.io/badge/Release-v1.3.0-10B981?style=flat-square)](https://github.com/misuzucore/OpenK2/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-0EA5E9?style=flat-square)](https://github.com/misuzucore/OpenK2/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-F59E0B?style=flat-square)](LICENSE)
[![Offline](https://img.shields.io/badge/Privacy-100%25%20Offline%20%26%20Read--Only-8B5CF6?style=flat-square)](PROTOCOL.md)

`OpenK2` is a clean-room, driver-free, **100% offline and read-only** native desktop oscilloscope & telemetry suite built for the **WITRN K2** USB power meter (MIT License).

---

## ✨ Key Features (v1.3.0)

1. **🖼 Built-in 4K Chart Export Studio (`Chart Studio`)**
   - Click **`🖼 制图导出`** in the top bar (or press `P`) to launch the interactive report renderer;
   - Customize report titles, charger/cable/device notes, and switch between **🌙 Midnight Dark**, **☀ Clean Paper Light**, and **📘 Instrument Blueprint** themes;
   - Supports **Multi-Axis Poster Overlay**, **Stacked Independent Panels**, and **AC Ripple & FFT Spectrum Report** layouts with gradient area fills, **`★ Peak Power` callout pins**, **`⚡ Gear Stage` transition markers**, and an **8-metric summary footer**;
   - Export lossless **1080P / 2K (`2560×1440`) / 4K (`3840×2160`)** PNG/JPG images or copy directly to the clipboard in one click.

2. **⚙ Two-Stage Smart Trigger (Auto-Start on Load + Pre-Armed Auto-Stop)**
   - **One-Click Scene Presets:** Built-in presets for *Phone Full Auto-Stop*, *Trickle Power Cut-off*, *Discharge Low-Voltage Protection*, and *30-Minute Timed Test*;
   - **Stage ① Auto-Start:** Filters out unloaded `0V / 0A` baseline before a device is plugged in and starts timing from `00:00:00` automatically once load current crosses the threshold;
   - **Stage ② Pre-Armed Guard:** Below-threshold stop rules wait until real charging load is detected before arming, preventing false pauses during `0V / 0A` standby, with a live countdown progress bar and optional auto-export of 2K report charts upon completion.

3. **⚡ Fast-Charge Protocol, 100 Hz Gear Stage Tracker & USB-PD 3.1 Decoder**
   - Automatically tracks and summarizes every voltage stage (`5V → 9V → PPS → 20V...`) and transition timeline at `100 Hz` in standard meter mode;
   - Automatically decodes full native `Source_Capabilities` PDOs, active `RDO` requests, `PPS` 20mV steps, and `SOP'` E-Marker cable specs (`60W / 100W / 240W EPR`) when `0xFE` PD sniffer mode is enabled on the meter.

4. **🌊 AC-Coupled Ripple & FFT Spectrum Oscilloscope**
   - Dedicated `ΔV (mV)` / `ΔI (mA)` AC-coupled waveform scope with `±Vpp/2` peak envelope lines and **Hanning-windowed FFT spectrum analysis (`0–50 Hz`)**;
   - Stabilized tabular top-bar packet rate indicator (`100 Hz` deadband + fixed-width layout) for zero UI jitter.

5. **🔒 100% Local Offline & Read-Only Safety**
   - Zero outbound network requests, zero telemetry, zero local web servers, and strictly read-only USB HID acquisition (never sends Flash write or erase opcodes).

---

## 🚀 Quick Start

### Option 1: Portable Windows Executable (Recommended)
1. Download `OpenK2_v1.3.0_Win64_Portable.zip` from **[GitHub Releases](https://github.com/misuzucore/OpenK2/releases/latest)**.
2. Extract the full folder and run **`OpenK2.exe`** (no Python or external USB drivers required).

### Option 2: Run from Python Source
```powershell
git clone https://github.com/misuzucore/OpenK2.git
cd OpenK2
pip install -r requirements.txt
python openk2_app.py
```

---

## ⌨️ Keyboard Shortcuts

| Key | Action |
|-----|--------|
| `Space` | Pause / Resume curve recording |
| `P` | Open **Chart Export Studio** (1080P / 2K / 4K report generator) |
| `W` | Switch between **Main V/I/W Waveform** and **AC Ripple & FFT Scope** |
| `M` | Toggle **Dual-Cursor Range Measurement** (`mAh / mWh / Δt`) |
| `R` | Fit full session timeline |

---

## 📄 Documentation & License

- USB HID 64-byte packet specification: [PROTOCOL.md](PROTOCOL.md)
- Released under the [MIT License](LICENSE) for personal learning, research, and open-source interoperability.
