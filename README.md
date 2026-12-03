# CS2 BUFF 无涂装饰品实时监控与 90 天底价预测

一款面向 CS2（Counter-Strike 2）玩家的 Windows 桌面端饰品价格监控与趋势预测工具，内置全套 **20 款原版无涂装刀具** 预置监控列表与 **3,427 条国服 / 网易 BUFF 全刀具涂装索引库**，支持实时联网行情获取、备用实盘源自动切换、90 天底价区间预测与可视化图表分析。

## 核心功能

- **20 款无涂装原版刀预置 + 3,427 条全刀具涂装库**
  - 默认预置全部 20 款经典原版无涂装刀具（蝴蝶刀、爪子刀、M9 刺刀、刺刀、骷髅匕首、流浪者匕首、廓尔喀刀等）。
  - 内置 `src/data/knives_cn.json` 全量中文刀具涂装库（覆盖 20 种刀具 × 26 种常见涂装、含 5 档磨损与普通/StatTrak 暗金共 3,427 条国服 / BUFF 官方中文译名 SKU），支持按刀型、涂装、磨损、暗金属性级联筛选，离线亦可秒搜并添加到监控列表。
- **实时网易 BUFF 行情 + Waxpeer 备用实盘源**
  - 优先实时拉取网易 BUFF 公开行情（在售最低价、求购最高价、Steam 参考价、在售数量等），内置限速保护与重试机制。
  - 当 BUFF 接口限流或受登录限制时，自动回退至 **Waxpeer 实时行情 + USD/CNY 汇率换算**，并在界面状态栏与数据表格中清晰标注每条价格的数据来源（`BUFF实时` / `Waxpeer实时` / `本地缓存`）与更新时间，绝不将离线缓存误标为实时行情。
- **90 天底价预测模型与可视化图表**
  - 结合历史价格序列、近期成交/挂牌价及波动率特征，通过蒙特卡洛路径模拟与阻尼趋势模型（含历史样本不足时的结构化冷启动回退）计算未来 **3 个月（90 天）的预期底价、支撑/压力置信区间、最大回撤风险及买卖参考提示**。
  - 内置 Matplotlib 交互式走势与预测区间图，支持中文字体自适应显示。
- **可选 BUFF Cookie 设置**
  - 免登录即可使用公开实时行情与全刀具涂装搜索；如需拉取网易 BUFF 完整历史价格曲线与近期成交明细，可在界面中按需填入个人 BUFF Cookie（仅保存于本地 `%LOCALAPPDATA%` 配置目录，不上传至任何第三方服务器）。
- **本地 SQLite 历史积累与 CSV 导出**
  - 自动在本地持久化监控列表与历史快照，支持将监控列表与 90 天底价预测结果一键导出为 CSV 文件。

## 快速下载（Windows 免安装版）

无需安装 Python 环境，直接前往 [GitHub Releases](https://github.com/xiaolongzhu44/cs2-buff-vanilla-predictor/releases/latest) 页面下载 `CS2_BUFF_Predictor.exe`，双击即可运行。

- 运行环境：Windows 10 / 11（64 位）
- 本地数据与配置默认存储于 `%LOCALAPPDATA%\CS2BuffMonitor\`（包含 SQLite 历史数据库与可选 Cookie 配置）

## 从源码运行

### 环境要求

- Python 3.10+（推荐 Python 3.11 / 3.12，需包含 `tkinter`）

### 安装与启动

```bash
git clone https://github.com/xiaolongzhu44/cs2-buff-vanilla-predictor.git
cd cs2-buff-vanilla-predictor
pip install -r requirements.txt
python main.py
```

### 运行单元测试

```bash
# 运行离线单元测试（不含实时网络请求）
pytest -v tests -m "not live"

# 运行全部测试（含实时联网测试）
pytest -v tests
```

## 自行打包 Windows `.exe`

项目提供了一键 PyInstaller 打包脚本，会将 `src/data/knives_cn.json` 自动打入单文件可执行程序：

```bash
python build_exe.py
```

打包完成后，可执行文件位于 `dist/CS2_BUFF_Predictor.exe`。

## 项目结构

```text
cs2_buff_monitor/
├── main.py                  # 程序入口
├── build_exe.py             # PyInstaller 单文件 .exe 打包脚本
├── requirements.txt         # 依赖列表
├── src/
│   ├── app.py               # Tkinter 中文桌面端主界面与涂装级联选择器
│   ├── buff_client.py       # 网易 BUFF / Waxpeer 实时行情客户端与限流重试
│   ├── charts.py            # Matplotlib 90 天底价预测图表组件
│   ├── models.py            # 核心数据结构定义
│   ├── predictor.py         # 90 天底价预测模型（蒙特卡洛模拟 + 趋势估计）
│   ├── storage.py           # 本地 SQLite 持久化与配置管理
│   ├── vanilla_catalog.py   # 20 款无涂装原版刀预置与全刀具涂装索引检索
│   └── data/knives_cn.json  # 3,427 条国服 / BUFF 全刀具涂装 SKU 库
└── tests/                   # 单元测试与 UI 冒烟测试
```

## 免责声明

本项目提供的价格预测模型与买卖建议仅基于公开历史数据与统计学模拟结果，**仅供个人研究与参考，不构成任何投资或交易建议**。CS2 饰品市场受游戏版本更新、箱子掉落机制、赛事周期及平台政策等因素影响较大，价格波动剧烈，请谨慎决策并自行承担交易风险。本项目与 Valve、Steam、网易 BUFF 或 Waxpeer 无任何官方隶属关系。
