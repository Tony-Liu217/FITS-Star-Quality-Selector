# FITS 星点筛选器 · FITS Star Quality Selector

[![Release](https://img.shields.io/github/v/release/Tony-Liu217/FITS-Star-Quality-Selector?color=087e8b)](https://github.com/Tony-Liu217/FITS-Star-Quality-Selector/releases)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/Platform-Windows%20x64-lightgrey.svg)](https://github.com/Tony-Liu217/FITS-Star-Quality-Selector/releases)

面向 DWARF 3 及各类天文摄影 FITS 素材的批量星点质量评估、文件名标记与自动分类工具。
A Windows x64 tool for fast astrophotography FITS star-quality measurement (FWHM, eccentricity, star count), filename tagging, and rule-based frame sorting.

---

## English Quick Start

**FITS Star Quality Selector** batch-measures raw astrophotography `.fits/.fit/.fts` light frames on CPU (no Python or GPU required), writes `F` (median FWHM in pixels), `E` (median eccentricity), and `N` (valid fitted stars) into each filename (`FQ_F002.26_E0.42_N0200__...`) plus a detailed CSV report, and sorts frames into subfolders using custom `F / E / N / Temperature` rules.

1. Download either `*_WithQuickLook_Bundle.zip` (**recommended all-in-one**: main app ZIP + QuickLook 4.6.0 system installer + QuickDelete 1.3.1 FITS plugin + install guide) or `*_Standalone.zip` (main app only) from [the latest release](https://github.com/Tony-Liu217/FITS-Star-Quality-Selector/releases/latest) and extract it.
2. Double-click `FITS星点筛选器.exe` and select your light-frame folder (originals are never deleted; all renames and moves are reversible).
3. Click **开始分析并标记** to measure and tag all frames, then configure rules under **分类规则** (for DWARF 3 TELE 60s frames, filtering out `E ≥ 0.85` and `F ≥ 3.60` is a practical starting point), preview, and sort.
4. Open the sorted folders in Windows File Explorer and pair with [QuickLook](https://github.com/QL-Win/QuickLook) + [QuickLook.Plugin.FitsViewer-QuickDelete](https://github.com/Tony-Liu217/QuickLook.Plugin.FitsViewer-QuickDelete) (`Space` to preview, `←/→` to browse, `Delete` to remove bad frames right inside the preview).

---

## 为什么做这个工具

用 **DWARF 3** 智能望远镜通宵拍深空时，单晚轻松产出几百张 60 秒单帧 FITS。叠图前如果靠人眼逐张在软件里打开检查拖线、风振、失焦或薄云肥星，非常耗时且容易漏掉边界帧。

这个小工具把筛片拆成两步：**程序先按多维星点指标完成量化打分与自动分拣，再由人眼只复核可疑分组**。虽然开发初衷是解决 DWARF 3 的筛片痛点，但底层采用标准 Astropy + SEP + 二维椭圆高斯 PSF 拟合，同样适用于其他智能望远镜、ZWO / QHY 等黑白或彩色拜耳阵列（RGGB / BGGR / GRBG / GBRG）相机拍摄的 FITS 文件。

---

## 功能亮点

- **多维星点量化**：在原始像素坐标系下做背景估计、光源检测与椭圆二维 Gaussian PSF 拟合，自动输出帧级 **FWHM（F）**、**离心率（E）**、**有效测量星数（N）**，CSV 报告还包含长短轴 FWHM、HFR、检测候选总数、背景噪声、滤镜、曝光与相机信息。
- **文件名直观标记**：自动添加可读前缀（如 `FQ_F002.26_E0.42_N0200__原文件名.fits`），在资源管理器里按文件名排序就能一眼定位最锐或最差的帧。
- **灵活的自定义分类**：支持按 `F`、`E`、`N` 和文件名末尾温度（如 `_13C`）设置任意开/闭区间规则；提供 **优先级分类（首条命中）** 和 **组合分类（按指标逐层嵌套目录）** 两种模式，目录名随阈值自动更新，也可自定义。
- **多核 CPU 并行，免环境配置**：独立 Windows x64 便携 EXE，不依赖 Python、GPU 或 CUDA；自动按本机逻辑核心数和可用内存调度并发进程。
- **只读分析、永不删片、完整撤销**：测量阶段只读 FITS 内容；改名和分类移动均写入校验日志，支持一键「撤销最近一次分类」和「恢复本层原文件名」。

---

## 界面截图

| 1. 分析设置（默认 200 星 / 均衡自动并发） | 2. 测量结果表（点击列标题按 F / E / N 排序） |
| :---: | :---: |
| ![分析设置界面](docs/images/01_analysis_settings.png) | ![测量结果表](docs/images/02_results_table.png) |

| 3. 分类规则（支持自动目录名与优先级/组合模式） | 4. 分类预览（执行移动前逐张核对去向） |
| :---: | :---: |
| ![分类规则界面](docs/images/03_sort_rules.png) | ![分类去向预览](docs/images/04_sort_preview.png) |

<details>
<summary>点击展开：5. 运行日志（显示单帧指标、报告路径与整批总耗时）</summary>

![运行日志界面](docs/images/05_run_log.png)

</details>

---

## 下载与安装

1. 前往 [GitHub 最新发行版](https://github.com/Tony-Liu217/FITS-Star-Quality-Selector/releases/latest)，按需二选一下载：
   - **完整套装版（推荐新手）**：`FITS-Star-Quality-Selector_v2.11_win64_WithQuickLook_Bundle.zip` —— 内含纯主程序 ZIP + QuickLook 4.6.0 官方系统安装版（支持开机自启）+ 魔改 FITS 预览插件 `QuickDelete 1.3.1` + 简洁纯安装指南 PDF + 开源协议声明。
   - **纯主程序版**：`FITS-Star-Quality-Selector_v2.11_win64_Standalone.zip` —— 仅含 `FITS星点筛选器.exe`、安装指南 PDF 与必要开源协议声明（适合已装好 QuickLook 或只需主程序的用户）。
2. 解压到任意本地目录，按包内《安装指南.pdf》步骤操作（纯主程序双击 `FITS星点筛选器.exe` 即可运行，无需安装 Python）。

所有发行文件与主程序的 SHA-256 校验值见 Release 附件 `SHA256SUMS.txt` 及包内 `开源协议与版权声明/开源协议与免责声明.txt`。

**首次运行提示**：
- 单文件便携 EXE 启动时需要先将运行时解压到系统临时目录，首次打开窗口可能需要等待数秒。
- 因未购买商业代码签名证书，Windows SmartScreen 可能会弹出「Windows 已保护你的电脑」提示；确认 SHA256 一致后，点击「更多信息」→「仍要运行」即可。

---

## 三分钟上手

1. **选择目录**：打开程序，点击「选择文件夹…」选中待筛选的亮场目录（也可直接将文件夹拖到 EXE 图标上打开）。程序只扫描当前目录这一层，不递归子目录。
2. **分析并标记**：保持默认设置（每张最多测量 200 颗星、均衡自动），点击「**开始分析并标记**」。若只想生成 CSV 报告不改文件名，可点击「只统计，不改名」。
3. **查看分布**：分析完成后自动切到「结果与日志」，点击 `F · 像素`、`E`、`N` 列标题排序，观察本批素材的整体水平，或点击「打开最新报告」用表格软件查看完整 CSV。
4. **配置分类规则**：切到「分类规则」，按本批素材分布添加或修改 `E / F / N` 规则。
5. **先预览、再执行**：点击「**预览分类**」核对每张照片的目标子目录，确认无误后点击「**执行分类**」。
6. **人工复核**：打开生成的分类子文件夹，配合下方推荐的 QuickLook 插件一键复核并清理坏帧。

添加分类规则时，切换指标会预填对应的上限。离心率 E 为 `0.8`，有效星点数 N 为 `150`，星点大小 F 为 `3.4`。下限默认留空，上限默认不含边界。自动目录名使用 Windows 支持的比较符号，例如 `E_＜0.80` 和 `E_≥0.80`。已保存的阈值和自定义目录名会继续沿用。

---

## 指标说明

标记文件名格式示例：

```text
FQ_F002.26_E0.42_N0200__M 45_60s60_Astro_20261113-233630573_13C.fits
```

| 指标 / 状态 | 含义 | 使用说明 |
| --- | --- | --- |
| **F** | 帧内有效星点 FWHM 中位数（原始图像像素） | 越小星点越紧锐；拉长星点有时几何平均 F 仍不大，需结合 E 与长轴宽度一起看 |
| **E** | 帧内有效星点离心率中位数（0–1） | 0 最圆，越接近 1 越细长；拖线、风振或导星跳动时 E 会明显飙升 |
| **N** | 通过质量检查并成功拟合的有效样本星数 | 受「每张最多测量星数」上限（默认 200，可调至 5000）限制；过云、低透明度或严重失焦时会明显下降 |
| `FQ_REVIEW_Nxxxx__` | 可靠有效星点不足或无有效信号 | 不赋予伪造数值，也不会参与常规质量分类规则，需人工查看 |
| `FQ_ERROR__` | 文件读取或测量失败 | 保留原文件并在 CSV 备注原因 |
| `DEFERRED` | 资源受限、文件变动或子进程异常，需重试 | 不代表照片画质差，排除占用后可重新运行 |

> 分类规则读取的是文件名中的 **两位小数** `F`、`E` 与整数 `N`；完整高精度数据以及长短轴 FWHM、HFR、检测候选总数等保存在目录内的 `FITS质量报告/*.csv` 中。

---

## 实战案例：DWARF 3 · M45 · 60s × 126 帧

以下为一套真实的 DWARF 3 实拍素材完整分析与分拣实测，所有数据和图片均来自该批次运行结果。

### 1. 素材与运行概览

| 项目 | 参数 |
| --- | --- |
| 拍摄设备 | DWARF 3（TELE 长焦镜头，焦距 150 mm，像元 2.0 µm） |
| 图像规格 | 3856 × 2180，16-bit 原始 FITS，拜耳阵列 `RGGB` |
| 拍摄目标与参数 | M 45（昴星团），单帧 60 s，Gain 60，Astro 滤镜，赤道仪模式（EQ） |
| 素材规模与时段 | 共 **126 帧**（约 2.0 GB），2026-11-13 `21:37`–`23:54`，传感器温度 12–13 °C |
| 分析配置与耗时 | 每张上限 200 星，均衡自动模式（24 逻辑处理器），整批耗时 **21.4 秒** |

### 2. 实测指标统计（126 帧全部 `OK`）

| 指标 | 最小值 | 中位数 | 均值 | 最大值 |
| --- | :---: | :---: | :---: | :---: |
| **F（FWHM，像素）** | 2.26 | 2.58 | 2.73 | 4.60 |
| **E（离心率）** | 0.38 | 0.54 | 0.58 | 0.94 |
| **N（有效拟合星数）** | 200 | 200 | 200 | 200 |
| **HFR（半光通量半径，像素，CSV）** | 1.07 | 1.26 | — | 2.88 |
| **检测候选总数（CSV）** | 1,645 | 2,208.5 | — | 2,287 |

### 3. 整夜指标时序变化

![M45 126帧星点质量时序图](docs/images/metrics_timeline.png)

从时序图可以看到，整晚大部分时间跟踪稳定（`F` 集中在 `2.3–3.0 px`，`E` 集中在 `0.40–0.75`），但在 `21:37–21:38`、`22:02`、`22:21–22:27` 和 `22:58` 几个时间点出现了明显的跟踪抖动或星点肥大尖峰，同时 CSV 中的「检测候选总数」也同步从 ~2,250 跌落至 1,645。

### 4. 按指标分类实战

本批采用作者常用的 DWARF 3 TELE 阈值：**保留 `F < 3.60` 且 `E < 0.85`**，在「分类规则」中使用 **优先级分类（首条命中）** 配置两条规则：

1. `0.85 ≤ E ≤ 1` → `E_大于等于0.85`
2. `3.6 ≤ F` → `F_大于等于3.60`

#### 案例一：按 E 值筛出拖线与跟踪跳动（`E ≥ 0.85`）

- 本批共检出 **8 帧** `E ≥ 0.85`（`E = 0.85–0.94`），自动移入 `E_大于等于0.85/`。
- 其中 6 帧同时满足 `F ≥ 3.60`（最严重一帧 `21:38` 达到 `F = 4.60, E = 0.94`，长轴 FWHM 高达 `8.01 px`、短轴 `2.66 px`，星点明显拉成横线）。
- 另外 2 帧（`21:37` 的 `F = 3.19, E = 0.85` 和 `22:27` 的 `F = 3.59, E = 0.85`）的 `F` 并未达到 3.60，但因拖线触发了 `E ≥ 0.85` 而被及时截出——这正说明**不能只看 F，必须联合 E 筛选**。

#### 案例二：按 F 值筛出星点肥大 / 软焦帧（`F ≥ 3.60`）

- 本批共有 **7 帧** `F ≥ 3.60`；在 `E ≥ 0.85` 优先接走 6 帧明显拖线后，剩余 **1 帧** `FQ_F003.62_E0.83_N0200__M 45_60s60_Astro_20261113-225831460_13C.fits`（`F = 3.62, E = 0.83`，长轴 `4.89 px` / 短轴 `2.68 px`）自动进入 `F_大于等于3.60/`。
- 实际拍摄中，遇到对焦漂移、薄云散射或视宁度突然变差时，星点会整体变胖而未必拉长，这类坏帧就会由 `F` 规则精准兜底。

#### 案例三：按 N 值识别过云与透明度骤降（原理与用法）

- 本批 M 45 位于恒星非常密集的天区，每帧检测到 1,645–2,287 个候选星点，因此所有 126 帧都轻松达到默认上限 `N = 200`（本批未额外添加 N 规则）。
- 当拍摄**星点稀疏天区**（如星系）、遇到**厚云遮挡**导致大量恒星消失，或将「每张最多测量星数」提高到 `2000` 时，过云帧和低透明度帧的 `N` 会明显跌落（甚至进入 `FQ_REVIEW`）。此时可增加如 `N < 100`（上限 200 时）或 `N < 1000`（上限 2000 时）规则，将过云废片单独分出。

#### 案例四：组合分类——按多指标逐层嵌套（目录示意）

> 注：本批实测执行的是上面的「优先级分类」；若想同时区分「仅 E 超标」「仅 F 超标」「E 和 F 双超标」，可将分类方式切换为 **组合分类（按指标逐层）**，例如将 `F ≥ 3.60` 排在 `E ≥ 0.85` 之前，会生成如下嵌套目录结构（示意）：

```text
M45_DWARF3_TELE_60s/
├─ F_大于等于3.60/
│  ├─ E_大于等于0.85/   # F 与 E 双超标（严重拖线且肥大）
│  └─ E_未命中/         # 仅 F 超标（肥大/失焦但拖线未达 0.85）
└─ F_未命中/
   └─ E_大于等于0.85/   # 仅 E 超标（星点不算大但拉长明显）
```

### 5. 实际分类后的目录结构与星点实拍对比

本次 126 帧执行分类后的真实目录结构：

```text
M45_DWARF3_TELE_60s/
├─ E_大于等于0.85/          # 8 帧（拖线 / 跟踪异常，待优先复核清理）
├─ F_大于等于3.60/          # 1 帧（星点偏肥，待复核）
├─ FITS质量报告/            # 1 份完整 CSV 指标报告
├─ .fits_quality_history.jsonl   # 改名记录（用于恢复原文件名）
├─ .fits_sort_history.jsonl      # 分类移动记录（用于一键撤销分类）
└─ FQ_F002.26_E0.42_...fits      # 117 帧留在根目录（92.9%，良片）
```

下面是从本批 4 类代表帧中截取的**同一坐标区域**（280×280 超像素，2× 放大），直观对比指标与真实星点形态：

![四类代表帧星点对比](docs/images/case_crops.png)

### 6. 阈值参考与注意事项

- **DWARF 3 TELE（60s）经验参考**：作者实拍通常保留 **`F < 3.6` 且 `E < 0.85`**，可有效滤除大多数脱线、风振、轻微失焦以及过云星点肥大的坏帧。
- **切勿跨设备生搬硬套**：不同焦距、像元大小、采样率、滤镜以及不同夜晚的视宁度，都会改变 `F` 的绝对像素值和 `E` 的基线。建议先看本批素材的中位数与时序波动，再定当晚的 `F / E / N` 阈值；且**仅在同一批次、相同「每张最多测量星数」设置下横向比较**。

---

## 配合 QuickLook 快速人工复核（强烈推荐）

全自动阈值筛片很难 100% 替代人眼——比如飞机/卫星轨迹、偶发局部雾气，或者刚好卡在阈值边缘的帧，最好快速过一眼再决定去留。

如果把上百张 FITS 全载入 Siril / PixInsight 的 Blink 窗口逐帧检查，加载慢、占内存，还容易迷失在好坏混杂的列表里。**更高效的组合是：本工具先分拣 + QuickLook 空格预览一键删片**：

### 安装步骤

1. 安装 Windows 开源空格预览工具 **[QuickLook](https://github.com/QL-Win/QuickLook)**（可从 Microsoft Store 或 GitHub Releases 安装，确保在系统托盘运行）。
2. 下载 QuickLook.Plugin.FitsViewer-QuickDelete 的 `.qlplugin` 安装包。[插件 1.3.1 下载页](https://github.com/Tony-Liu217/QuickLook.Plugin.FitsViewer-QuickDelete/releases/tag/1.3.1) · [对应公开源码 `e3bc174`](https://github.com/Tony-Liu217/QuickLook.Plugin.FitsViewer-QuickDelete/tree/e3bc1745d98490c1a769791f54f51552a629eb19)
   - **预览时删除废片**。插件读取完成后会释放 FITS 文件占用。核对资源管理器中选中的文件后，可以在预览打开时用资源管理器的 `Delete` 删除。
   - **已修复中文 / 非 ASCII 路径崩溃问题**：原版插件在中文路径下会闪退，本分支已修复，可直接预览本工具生成的 `E_大于等于0.85`、`F_大于等于3.60` 等中文分类子目录。
3. 在资源管理器中选中下载好的 `.qlplugin` 文件，按 **`Space`（空格键）**，点击弹窗中的 **Click here to install this plugin**。
4. 右键系统托盘的 QuickLook 图标选择 **Quit** 退出后重新启动 QuickLook，即完成安装。

### 推荐协同筛片流程

1. **先用本工具分析并分类**。用 `FQ_F..._E..._N...` 标记素材，将超标帧分到对应的子目录。
2. **集中复核待剔除目录**。选中第一张文件按 **`Space`**，用 **`←` / `→`** 方向键翻页。
   - 确认是拖线/肥星废片 → 直接按 **`Delete`** 一键删除；
   - 若偶有误杀的可用帧 → 拖回根目录保留。
3. **抽查根目录边界帧**：在根目录按文件名排序，直接跳到 `F` 最大的末尾几张（如 `F = 3.20–3.59`）按空格快速扫一眼，排查有无飞机/卫星线或边缘模糊帧，有则同样按 `Delete` 删掉。
4. **直接进叠图软件**：剩余根目录即为干净的良片集合，可直接导入 Siril / PixInsight / DeepSkyStacker 叠加。

整个过程无需打开重型天文后期软件。以本批 M45 为例，程序分析 126 帧用时约 21 秒，人工只需重点复核被分出的 9 帧，外加根目录 F 值最大的少数边界帧。

---

## 安全机制与撤销

- **绝不删除、绝不覆盖**：本工具没有任何删文件功能；分类移动遇到同名冲突会直接跳过并记录原因，也不会跟随符号链接或目录联接点。
- **操作日志与内容校验**：素材根目录生成的 `.fits_quality_history.jsonl`（改名记录）和 `.fits_sort_history.jsonl`（分类记录）会保存文件校验信息；建议随素材目录一起保留。
- **完整两步还原**（保持选中最初的素材根目录）：
  1. 在「分类规则」页点击「**撤销最近一次分类**」，按批次将已移动的照片原样移回根目录；
  2. 若要去掉 `FQ_...__` 前缀，再点击「**恢复本层原文件名**」。
- 恢复前会自动校验文件内容，若文件已被外部修改或位置不符，程序会保留现状并在日志说明，绝不盲目覆盖。

---

## 命令行与批处理（可选）

便携 EXE 与源码 `launcher.py` 共用入口：不带参数或仅传一个目录路径时打开 GUI；带上 `--` 参数时进入命令行模式。发行包内还附带 `只统计不改名.bat`、`恢复原文件名.bat`、`单进程兼容模式.bat`。

```powershell
# 打开 GUI 并定位到指定目录
FITS星点筛选器.exe "D:\Astro\M45"

# 命令行：仅统计不改名，提高星数上限至 2000，高性能模式
FITS星点筛选器.exe "D:\Astro\M45" --preview --max-stars 2000 --performance performance --memory-percent 60 --no-pause

# 命令行：分析并标记，自定义 8 路并发
FITS星点筛选器.exe "D:\Astro\M45" --workers 8 --no-pause

# 命令行：恢复该目录原文件名
FITS星点筛选器.exe "D:\Astro\M45" --undo --no-pause
```

---

## 从源码运行、测试与打包

开发环境为 **Python 3.10+ (Windows x64)**，GUI 基于 Python 内置 Tkinter，核心依赖见 [`requirements.txt`](requirements.txt)（`numpy`、`scipy`、`astropy`、`sep`）。

```powershell
# 1. 创建虚拟环境并安装依赖
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. 启动图形界面
.\.venv\Scripts\python.exe launcher.py

# 3. 运行单元测试（169 项核心用例）
.\.venv\Scripts\python.exe -m pytest test_fits_quality.py test_cpu_parallel.py test_classification.py test_gui_logic.py test_gui_widgets.py -q
```

如需自行打包单文件便携 EXE，可参考 [`build.ps1`](build.ps1) 与 [`prepare_release.py`](prepare_release.py)（注意两个脚本默认假设源码目录、`.venv-fits` 环境与输出目录位于同一父目录下）。

---

## 详细技术文档

- [docs/技术说明.md](docs/技术说明.md)：完整的 PSF 测量算法原理、性能/内存调度机制、组合分类边界规则与全量 CLI 参数说明。
- [GUI使用说明.txt](GUI使用说明.txt)：随便携包分发的离线中文操作指南。

---

## 开源许可

- 本项目自研源码采用 **[GNU General Public License v3.0 (GPL-3.0)](LICENSE)** 协议开源。
- 便携发行包内随附 `第三方许可/` 目录，保留各开源依赖的完整许可与版本声明，包括但不限于：
  - **SEP**（LGPL-3.0）
  - **Astropy** / **NumPy** / **SciPy**（BSD-3-Clause）
  - **PyInstaller**（GPL-2.0 with Bootloader Exception）

---

## 致谢与参考

本项目测量模块为独立实现，未复制 Siril、NINA 或 Hocus Focus 源码，在算法设计与工作流上参考和受益于以下优秀开源项目：

- [Siril Dynamic PSF](https://siril.org/tutorials/dynamic-psf/)：PSF 拟合、FWHM 与圆度评估思路
- [Hocus Focus Star Detection](https://ghilios.github.io/hocus-focus/overview/star-detection/)：背景估计、邻星污染与异常候选过滤参考
- [SEP (Source Extractor in Python)](https://github.com/sep-developers/sep) / [Astropy](https://www.astropy.org/) / [SciPy](https://scipy.org/)：FITS 读取、背景检测与非线性最小二乘拟合
- [QuickLook](https://github.com/QL-Win/QuickLook) 与 [siyu6974/QuickLook.Plugin.FitsViewer](https://github.com/siyu6974/QuickLook.Plugin.FitsViewer)：Windows 端高效 FITS 空格预览生态
