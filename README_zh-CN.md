# OpenK2 — 维简 WITRN K2 开源纯本地桌面软件

**Language / 语言:** **[English](README.md)** | **简体中文**

[![Release](https://img.shields.io/badge/Release-v1.3.0-10B981?style=flat-square)](https://github.com/misuzucore/OpenK2/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-0EA5E9?style=flat-square)](https://github.com/misuzucore/OpenK2/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-F59E0B?style=flat-square)](LICENSE)
[![Offline](https://img.shields.io/badge/Privacy-纯本地零联网%20%C2%B7%20只读安全-8B5CF6?style=flat-square)](PROTOCOL.md)

`OpenK2` 是针对 **WITRN K2** 从零编写的开源、免驱、**纯本地零联网、只读安全模式**的原生桌面端上位机软件（MIT 协议）。

![OpenK2 软件主界面分区导览](docs/images/01_ui_annotated_guide.png)

---

## 🧭 软件界面分区说明

| 区域 | 模块名称 | 功能详解 |
|:----:|----------|----------|
| **①** | **稳频连接与只读安全栏** | 免驱自动识别 `WITRN K2`（`VID 0x0716 / PID 0x5060`），采用固定等宽与 EMA 死区稳频显示 `100 Hz` 实时帧率（消除数字跳变晃动），全程保持只读 HID 采集。 |
| **②** | **七合一实时数字仪表盘** | 同屏实时展示 5 位高精度 `总线电压 VBUS`、`负载电流`、`实时功率与等效阻抗`、`快充握手协议与挡位`、`交流纹波 Vpp 与纯净度评级`、`机内/NTC 温度` 及 `累计容量 mAh / 能量 Wh`。 |
| **③** | **双示波器模式切换栏** | 一键（或按 `W` 键）在 **「📈 实时功率曲线示波」** 与 **「🌊 纹波与频谱示波器」** 之间无缝切换。 |
| **④** | **100Hz 多轴同步示波区** | 支持 `V / I / W / D+ / D- / CC1 / CC2 / 温度` 多通道独立勾选、分栏或叠加布局、鼠标十字准星瞬时读数、`🎯 双游标区间积分测量` 以及底部全程缩略导航轴。 |
| **⑤** | **右侧多功能工作台** | 集成 `⚡ 协议与挡位`（100Hz 升压切挡自动追踪 + `0xFE` 原生 PDO/RDO 解码）、`📊 统计与测量`、`⚙ 采样与智能触发`、`🔍 设备信息与 64 字节原始帧透视`。 |
| **⑥** | **录制控制与制图导出栏** | 支持暂停/继续、清零、双游标、导入历史 `.csv/.db`（兼容原厂导出格式）、导出 `.csv/.db`、后台防断电直写 SQLite，以及一键打开 **`🖼 制图导出工坊`**。 |

---

## ✨ 核心功能实拍详解

### 1. 🌊 交流耦合纹波与 FFT 频谱示波器
按下快捷键 `W` 进入独立交流纹波视图，实时分离直流基准并绘制毫伏级 `ΔV (mV)` / `ΔI (mA)` 动态纹波波形、`±Vpp/2` 峰谷包络线、8 项纹波指标评估栏与 **Hanning 窗 `0–50 Hz` FFT 频谱图**（自动锁定主纹波频率峰值；底层独立 100Hz 环形缓存，不受长时降频记录影响）：

![交流耦合纹波与 FFT 频谱示波器](docs/images/02_ripple_fft_scope.png)

### 2. ⚙ 两段式智能触发（上电自动开录 + 空载防误触停录）
专为手机 `0–100%` 全程充电测试与放电老化设计：
- **4 项一键场景预设**：「📱 手机充满自停」「⚡ 快充涓流截止」「🔋 放电低压保护」「⏱ 30分钟定时测」点击即配好参数；
- **阶段① 上电自动开录**：自动过滤插上受电设备前的 `0V / 0A` 空载直线段，检测到电流跨过门限瞬间自动从 `00:00:00` 计时；
- **阶段② 空载防误触保护**：「低于阈值停录」规则内置上电预激活机制——未插手机空载时保持 `🟡 待机等待上电` 绝不误暂停，待真实充电跌入涓流后启动实时倒计时进度条，并可联动自动保存 2K 评测报告图：

![两段式智能触发状态对比](docs/images/03_smart_trigger.png)

### 3. 🖼 内置 4K 制图导出工坊（`Chart Studio`）
点击右上角 **`🖼 制图导出`**（或按 `P` 键），无需修图软件即可交互式定制报告标题、充电器/线材备注，自由切换 **🌙 极夜黑金 / ☀ 纯白论文公众号 / 📘 深海蓝仪器风** 三套配色，自动绘制渐变阴影、**`★ 峰值功率` 定位气泡**、**`⚡ 快充切挡` 竖线**与底部 **8 项核心指标汇总面板**，支持 **1080P / 2K / 4K** 无损导出或一键复制到剪贴板：

![交互式制图导出工坊](docs/images/04_chart_studio.png)

![直出深色与浅色超清报告海报](docs/images/05_exported_posters.png)

---

## 🚀 快速开始

### 方式一：下载免安装便携版 EXE（推荐）
1. **GitHub 直连下载**：前往 **[GitHub Releases](https://github.com/misuzucore/OpenK2/releases/latest)** 下载 `OpenK2_v1.3.0_Win64_Portable.zip`。
2. **国内百度网盘分流**：`https://pan.baidu.com/s/1e77rpQTyGSLRNTDKTzVuMw?pwd=0721`（提取码：`0721`）。
3. 完整解压压缩包后双击 **`OpenK2.exe`** 即可直接运行（无需安装 Python 或任何额外驱动）。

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
