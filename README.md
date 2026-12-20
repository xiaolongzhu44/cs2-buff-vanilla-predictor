# BUFF Lens — CS2 饰品实时监控、90 天底价预测与持仓/租买决策桌面端

一款面向 CS2（Counter-Strike 2）玩家的 Windows 桌面端饰品行情分析与资产决策工具（**v2.0.0 全面升级为 Google Material 3 / Antigravity 风格 WebView2 桌面端**），内置全套 **20 款原版无涂装刀具** 预置列表与 **3,427 条国服 / 网易 BUFF 全刀具涂装图鉴库**，集成了实时行情、网易 BUFF 免登录公开租金抓取、90 天底价预测、30/60/90 天租买性价比对比及持仓回本/止损趋势分析。

## 核心功能

- **Google Material 3 / Antigravity 风格 WebView2 桌面端（`BUFF Lens`，v2.0.0 全新重构）**
  - **深浅双主题一键切换**：支持 **Antigravity Obsidian（深色）** 与 **Google Clean Daylight（浅色）** 双主题实时切换，并通过 Windows DWM API 自动联动系统原生标题栏深浅色。
  - **四大工作区视图**：清晰划分 **`总览监控`**、**`刀具涂装库`**、**`租金管理`** 与 **`我的持仓`** 四个工作区，兼顾盯盘效率与资产管理。
  - **交互式 HiDPI `<canvas>` 三合一图表**：内置高分屏自适应交互图表，支持在 **`90天底价预估`**、**`租买性价比`** 与 **`持仓止损与回本`** 三种视图间即时切换并悬停查看逐日详情。
  - **兼容旧版界面**：完整保留经典 Tkinter 界面，可通过 `python main.py --classic-tk` 或 `CS2_BUFF_Predictor.exe --classic-tk` 启动。
- **全套饰品图片预览（v2.0.0 新增）**
  - 内置 `src/data/knives_cn.json` 全量国服 / BUFF 官方中文译名刀具库（20 种刀具 × 26 种常见涂装、含 5 档磨损与普通/StatTrak 暗金共 **3,427 条 SKU**），全量覆盖 `icon_url`。
  - 预置 **20 款无涂装原版刀本地 WebP 图标**（`src/data/icons/*.webp`），涂装图鉴第 1 页零延迟秒开；其余涂装采用 **URL 级内存 + 本地磁盘双层缓存** 与加载微光（shimmer）占位，自动去重、离线安全降级。
- **实时网易 BUFF 行情 + Waxpeer 备用实盘源**
  - 优先实时拉取网易 BUFF 公开行情（在售最低价、求购最高价、Steam 参考价、在售数量等），内置限速保护与指数退避重试。
  - 当 BUFF 接口限流或受登录限制时，自动回退至 **Waxpeer 实时行情 + USD/CNY 汇率换算**，并在界面中明确区分 `BUFF实时`、`Waxpeer实时` 与 `本地缓存` 来源。
- **网易 BUFF 公开租金实时读取 + 租金记录管理（v2.0.0 升级）**
  - 新增免登录接入网易 BUFF 公开租金接口 `/api/market/goods/rent_order`，支持 **单品一键读取** 与 **批量实时抓取** 最新日租、短租/长租及押金参考。
  - 注：**悠悠有品匿名接口当前受限**，程序完整保留手动录入、编辑、删除与多平台（悠悠有品 / 网易BUFF / C5 / 其他）历史租金记录管理兜底，持久化至本地 SQLite。
- **我的持仓、BUFF 2026 手续费回本测算与止损趋势分析（v2.0.0 新增）**
  - 支持录入每笔刀具持仓的 **购入价、数量、购入时间与止损容忍度**。
  - 默认按网易 BUFF 现行费率标准——**`1.5%` 出售手续费 + `1.0%` 提现费（最低 ¥2）**——精确测算 **`BUFF余额回本价`** 与 **`RMB到手回本价`**，实时展示当前浮盈/浮亏与回本进度条。
  - 结合 90 天预测价格走势自动区分 **上涨持有** 与 **下跌止损** 趋势信号，给出止损紧迫度评估与中文决策建议。
- **90 天底价预测模型 & 30/60/90 天租买性价比分析**
  - 通过蒙特卡洛路径模拟与阻尼趋势模型预估未来 90 天底价、中位走势及置信区间。
  - 将周期累计租金（含押金资金成本）与预测下跌空间下的 **底价情景买入综合成本（预测跌幅 + 卖出手续费 + 资金成本）** 及 **中位情景买入净成本** 进行量化对比，自动输出 **年化租售比（%）**、**盈亏平衡跌幅（%）**、30/60/90 天多周期结论与 5 档中文建议（`建议租赁` / `偏建议租赁` / `租买接近` / `偏建议购买` / `建议购买`）。
- **可选 BUFF Cookie 设置与 CSV 导出**
  - 免登录即可使用公开行情、公开租金抓取、全刀具图鉴搜索、租买分析与持仓测算；按需填入个人 BUFF Cookie（仅保存在本地 `%LOCALAPPDATA%` 目录，绝不上传）后可解锁 BUFF 完整历史价格曲线。
  - 支持一键导出含行情、预测、租金与租买建议的 CSV 报告。

## 快速下载（Windows 免安装版）

无需安装 Python 环境，直接前往 [GitHub Releases（最新版本 v2.0.0）](https://github.com/xiaolongzhu44/cs2-buff-vanilla-predictor/releases/latest)（或直达 [v2.0.0 发布页](https://github.com/xiaolongzhu44/cs2-buff-vanilla-predictor/releases/tag/v2.0.0)）下载 `CS2_BUFF_Predictor.exe`，双击即可运行。

- 运行环境：Windows 10 / 11（64 位），系统需已安装 **Microsoft Edge WebView2 Runtime**（Windows 11 及大多数 Windows 10 已内置；如缺失可从微软官网下载 Evergreen Runtime，或使用 `--classic-tk` 参数启动经典版）
- 本地数据与缓存默认存储于 `%LOCALAPPDATA%\CS2BuffMonitor\`（包含 SQLite 数据库、图标缓存与可选 Cookie 配置）

## 从源码运行

### 环境要求

- Python 3.10+（推荐 Python 3.11 / 3.12）
- Windows 平台运行新版 `BUFF Lens` 桌面端需要 **`pywebview`** 及 **Microsoft Edge WebView2 Runtime**（运行旧版 `--classic-tk` 界面需要 `tkinter`）

### 安装与启动

```bash
git clone https://github.com/xiaolongzhu44/cs2-buff-vanilla-predictor.git
cd cs2-buff-vanilla-predictor
pip install -r requirements.txt pywebview

# 启动 v2.0.0 新版 WebView2 桌面端（BUFF Lens）
python main.py

# 启动经典 Tkinter 桌面端
python main.py --classic-tk
```

### 运行单元测试

```bash
# 运行离线单元测试（不含实时网络请求）
pytest -v tests -m "not live"

# 运行全部测试（含实时联网测试）
pytest -v tests
```

## 自行打包 Windows `.exe`

项目提供了一键 PyInstaller 打包脚本，会自动将 `src/web/` 前端资源、`src/data/knives_cn.json` 全刀具库及 `src/data/icons/*.webp` 预置图标打入单文件可执行程序：

```bash
python build_exe.py
```

打包完成后，可执行文件位于 `dist/CS2_BUFF_Predictor.exe`。

## 项目结构

```text
cs2_buff_monitor/
├── main.py                      # 程序入口（默认启动 WebView2，支持 --classic-tk）
├── build_exe.py                 # PyInstaller 单文件 .exe 打包脚本
├── requirements.txt             # 基础依赖列表（新版前端额外依赖 pywebview）
├── src/
│   ├── webview_app.py           # pywebview 桌面容器、本地 HTTP 服务与 JS Bridge API
│   ├── web/                     # BUFF Lens 前端界面（index.html / styles.css / app.js / charts.js）
│   ├── image_cache.py           # 饰品图片双层缓存（预置 WebP + 磁盘/URL 去重缓存 + 离线兜底）
│   ├── buff_client.py           # 网易 BUFF / Waxpeer 实时行情客户端与限流重试
│   ├── rental_client.py         # 网易 BUFF 免登录公开租金实时抓取客户端（rent_order）
│   ├── predictor.py             # 90 天底价预测模型（蒙特卡洛模拟 + 趋势估计）
│   ├── rental_analyzer.py       # 30/60/90 天租买性价比分析引擎
│   ├── position_analyzer.py     # 持仓回本测算（BUFF 1.5% 出售 + 1.0% 提现）与止损趋势分析
│   ├── storage.py               # 本地 SQLite 持久化（行情、监控、租金、持仓与主题偏好）
│   ├── vanilla_catalog.py       # 20 款无涂装原版刀预置与 3,427 条全刀具涂装库检索
│   ├── models.py                # 核心数据结构定义
│   ├── app.py                   # 经典 Tkinter 桌面端界面（--classic-tk）
│   ├── charts.py                # 经典 Matplotlib 图表组件
│   └── data/
│       ├── knives_cn.json       # 3,427 条国服 / BUFF 全刀具涂装 SKU 及图标地址库
│       └── icons/*.webp         # 20 款原版无涂装刀具本地预置 WebP 图标
└── tests/                       # 单元测试、图片缓存、WebView Bridge、持仓与 UI 冒烟测试
```

## 免责声明

本项目提供的价格预测模型、租买性价比评估、持仓回本测算与止损/买卖提示仅基于公开历史数据、平台费率规则、用户输入记录及统计学模拟结果，**仅供个人研究与参考，不构成任何投资、租赁或交易建议**。CS2 饰品市场受游戏版本更新、箱子掉落机制、赛事周期及平台政策等因素影响较大，价格与租金波动剧烈，请谨慎决策并自行承担交易风险。本项目与 Valve、Steam、网易 BUFF、悠悠有品或 Waxpeer 无任何官方隶属关系。
