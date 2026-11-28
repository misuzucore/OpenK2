# OpenK2 — 维简 WITRN K2 开源纯本地桌面软件

**Language / 语言:** **[English](README.md)** | **简体中文**

[![Release](https://img.shields.io/badge/Release-v1.3.0-10B981?style=flat-square)](https://github.com/misuzucore/OpenK2/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-0EA5E9?style=flat-square)](https://github.com/misuzucore/OpenK2/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-F59E0B?style=flat-square)](LICENSE)
[![Offline](https://img.shields.io/badge/Privacy-纯本地零联网%20%C2%B7%20只读安全-8B5CF6?style=flat-square)](PROTOCOL.md)

`OpenK2` 是针对 **WITRN K2** 从零编写的开源、免驱、**纯本地零联网、只读安全模式**的原生桌面端上位机软件（MIT 协议）。

---

## ✨ 核心功能亮点 (v1.3.0)

1. **🖼 高清评测报告图绘制导出工坊 (`Chart Studio`)**
   - 点击顶部栏 **「🖼 制图导出」**（或按快捷键 `P`）即可打开交互式图像绘制与导出工坊；
   - 支持自定义**主标题、充电头/线材/手机测试备注**，切换 **🌙 极夜黑金 / ☀ 纯白论文公众号 / 📘 深海蓝仪器风** 三套配色主题；
   - 支持 **同图多轴评测海报模式**、**上下分栏独立坐标模式** 以及 **交流纹波与 FFT 频谱报告图模式**，自动绘制曲线渐变阴影、**`★ 峰值功率` 气泡标注**、**`⚡ 快充切挡` 竖线** 与底部 **8 项核心统计汇总卡片**；
   - 支持 **1080P / 2K (`2560×1440`) / 4K (`3840×2160`)** 超清无损 PNG/JPG 导出及**一键复制到系统剪贴板**。

2. **⚙ 智能两段式自动触发（上电自动开录 + 空载防误触停录）**
   - **一键场景预设**：内置「📱 手机充满自停」「⚡ 快充涓流截止」「🔋 放电低压保护」「⏱ 30分钟定时测」四个快捷按钮；
   - **阶段① 上电自动开录**：开启后自动过滤插上手机前的 `0V / 0A` 空载基线，检测到电流跨过门限瞬间自动从 `00:00:00` 开始计时；
   - **阶段② 智能防误触停录**：电流/功率/电压低于阈值规则内置**上电预激活保护**——未插手机空载 `0V / 0A` 时绝不误触发暂停，必须先检测到真实充电负载后才进入停录监控，配有实时倒计时进度条与「停录自动保存 2K 报告图」联动。

3. **⚡ 快充握手协议、100Hz 挡位自动追踪与 USB-PD 3.1 抓包解码**
   - 常规联机模式下自动 100Hz 追踪并汇总本次充电经历的所有电压挡位阶段（`5V → 9V → PPS → 20V...`）与切挡流水；
   - 开启表端 `0xFE` PD 抓包时自动切换显示充电头全部原生 `Source_Capabilities` PDO 广播、受电端 `RDO` 请求与 `E-Marker` 线材规格（`60W / 100W / 240W EPR`）。

4. **🌊 交流纹波与 FFT 频谱示波器 + 零抖动顶栏**
   - 独立去直流交流耦合（AC-Coupled）`ΔV (mV)` / `ΔI (mA)` 纹波示波与 Hanning 窗 `0–50 Hz` FFT 频谱分析；
   - 顶栏连接速率采用 EMA 死区稳频与固定等宽数字排版，彻底消除 `100 Hz / 99 Hz` 左右晃动。

5. **🔒 纯本地离线 & 只读安全模式**
   - 无任何网络请求、无本地端口监听、不写注册表，仅做只读遥测采集，不向设备发送任何 Flash 擦写或配置修改指令。

---

## 🚀 快速开始

### 方式一：下载免安装便携版 EXE（推荐）
1. 前往 **[GitHub Releases](https://github.com/misuzucore/OpenK2/releases/latest)** 下载 `OpenK2_v1.3.0_Win64_Portable.zip`。
2. 完整解压后双击 **`OpenK2.exe`** 即可直接运行（无需安装 Python 或任何额外驱动）。

### 方式二：从源码运行
```powershell
git clone https://github.com/misuzucore/OpenK2.git
cd OpenK2
pip install -r requirements.txt
python openk2_app.py
```

---

## ⌨️ 快捷键一览

| 按键 | 功能说明 |
|------|----------|
| `Space` | 暂停 / 继续曲线记录 |
| `P` | 打开 **「🖼 制图导出工坊 (Chart Studio)」** |
| `W` | 在 **「实时功率曲线」** 与 **「纹波与频谱示波器」** 之间一键切换 |
| `M` | 开启 / 关闭 **双游标区间容量能量精测** |
| `R` | 自适应全览完整时间轴 |

---

## 📄 协议文档与开源许可

- 64 字节 USB HID 通信协议说明：[PROTOCOL.md](PROTOCOL.md)
- 本项目基于 [MIT License](LICENSE) 开源，仅供个人技术学习与交流研究。
