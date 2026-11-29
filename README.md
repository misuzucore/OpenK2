# OpenK2 — Open-Source Local Desktop Suite for WITRN K2

**Language / 语言:** **English** | **[简体中文](README_zh-CN.md)**

[![Release](https://img.shields.io/badge/Release-v1.3.0-10B981?style=flat-square)](https://github.com/misuzucore/OpenK2/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-0EA5E9?style=flat-square)](https://github.com/misuzucore/OpenK2/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-F59E0B?style=flat-square)](LICENSE)
[![Offline](https://img.shields.io/badge/Privacy-100%25%20Offline%20%26%20Read--Only-8B5CF6?style=flat-square)](PROTOCOL.md)

`OpenK2` is a clean-room, driver-free, **100% offline and read-only** native desktop oscilloscope & telemetry suite built for the **WITRN K2** USB power meter (MIT License).

![OpenK2 Interface Architecture Guide](docs/images/01_ui_annotated_guide.png)

---

## 🧭 Interface Architecture Guide

| Zone | Module | Description |
|:----:|--------|-------------|
| **①** | **Connection & Privacy Bar** | Auto-detects `WITRN K2` over native Windows HID (`VID 0x0716 / PID 0x5060`), displays stabilized `100 Hz` packet rate without layout jitter, and enforces **Read-Only HID** mode. |
| **②** | **7-Card Digital Multimeter HUD** | Real-time 5-decimal `VBUS`, `Current`, `Power / Impedance`, active `Fast-Charge Protocol & Gear`, `AC Ripple Vpp / Purity Grade`, `Internal / NTC Temp`, and accumulated `mAh / Wh`. |
| **③** | **Oscilloscope Mode Switcher** | One-click toggle (or press `W`) between the **Multi-Axis V/I/W Oscilloscope** and the dedicated **AC-Coupled Ripple & FFT Spectrum Analyzer**. |
| **④** | **100 Hz Multi-Axis Waveform** | Synchronized `V / I / W / D+ / D- / CC1 / CC2 / Temp` plots, `T1/T2` dual-cursor range integration (`mAh / mWh / Δt`), hover crosshair readout, and a full-session minimap. |
| **⑤** | **Multi-Tab Inspector Panel** | Houses `⚡ Protocol & Gears` (100 Hz stage tracker + raw `0xFE` USB-PD 3.1 decoder), `📊 Range Statistics`, `⚙ Sampling & Smart Triggers`, and `🔍 Device Info & 64B Raw Hex`. |
| **⑥** | **Session & Studio Toolbar** | Pause/Resume, Reset, Dual Cursors, Import `.csv/.db` (compatible with official WITRN exports), Export `.csv/.db`, and **`🖼 Chart Studio`** (`1080P / 2K / 4K` report generator). |

---

## ✨ Visual Feature Walkthrough

### 1. 🌊 AC-Coupled Ripple & Hanning FFT Spectrum Scope
Switch to the dedicated ripple oscilloscope (`W`) to inspect millivolt-level dynamic load ripple (`ΔV` in `mV`, `ΔI` in `mA`), `±Vpp/2` peak-to-peak envelopes, power supply purity grading, and `0–50 Hz` Hanning-windowed FFT dominant frequency peaks—backed by an independent `100 Hz` ring buffer even during `1 Hz` long-term logging.

![AC-Coupled Ripple & FFT Spectrum Scope](docs/images/02_ripple_fft_scope.png)

### 2. ⚙ Two-Stage Smart Trigger (Auto-Start + Pre-Armed Guard)
Designed specifically for unattended full-charge and battery discharge curves:
- **One-Click Scene Presets:** *Phone Full Auto-Stop*, *Trickle Power Cut-off*, *Discharge Low-Voltage Protection*, and *30-Minute Timed Test*.
- **Stage ① Auto-Start:** Ignores unloaded `0V / 0A` baseline before plugging in a phone and starts recording from `00:00:00` automatically once current crosses the threshold.
- **Stage ② Pre-Armed Guard:** Below-threshold stop rules wait until real charging load is detected before arming—eliminating false pauses during `0V / 0A` standby—with a live countdown bar and optional auto-export of 2K report images.

![Two-Stage Smart Trigger Comparison](docs/images/03_smart_trigger.png)

### 3. 🖼 Built-in 4K Chart Export Studio (`Chart Studio`)
Press `P` or click **`🖼 制图导出`** to render publication-ready charging or ripple reports with custom titles/notes, **🌙 Midnight Dark / ☀ Clean Paper Light / 📘 Instrument Blueprint** themes, automatic **`★ Peak Power` callout pins**, **`⚡ Gear Stage` transition lines**, and an **8-metric summary card**:

![Interactive Chart Export Studio](docs/images/04_chart_studio.png)

![Exported 2K/4K Report Posters](docs/images/05_exported_posters.png)

---

## 🚀 Quick Start

### Option 1: Portable Windows Executable (Recommended)
1. Download `OpenK2_v1.3.0_Win64_Portable.zip` from **[GitHub Releases](https://github.com/misuzucore/OpenK2/releases/latest)** (or Baidu Netdisk mirror for CN users: `https://pan.baidu.com/s/1e77rpQTyGSLRNTDKTzVuMw?pwd=0721`, code: `0721`).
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
| `P` | Open **Chart Export Studio** (`1080P / 2K / 4K` report generator) |
| `W` | Switch between **Main V/I/W Waveform** and **AC Ripple & FFT Scope** |
| `M` | Toggle **Dual-Cursor Range Measurement** (`mAh / mWh / Δt`) |
| `R` | Fit full session timeline |

---

## 📄 Documentation & License

- USB HID 64-byte packet specification: [PROTOCOL.md](PROTOCOL.md)
- Released under the [MIT License](LICENSE) for personal learning, research, and open-source interoperability.
