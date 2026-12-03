# Quant4Mine — A股盘后选股与策略监控框架

基于 **Polars + DuckDB/Parquet + FastAPI** 构建的轻量、零运维、前瞻性分层 A 股选股研究看板（底层 Python 包与 CLI 沿用 `quant4me`）。

## 文档导航索引 (Documentation Index)

方便协作者快速了解系统全貌、上手策略开发与认领后续功能：

| 文档 | 内容说明 |
| :--- | :--- |
| [完整架构设计方案 (v1.0 定稿)](docs/ARCHITECTURE.md) | 7 项核心决策基线、六层单向依赖架构图、3 条核心业务数据流、工程目录全景与 DuckDB/Parquet 表结构字典 |
| [选股策略开发实战指南](docs/STRATEGY_GUIDE.md) | WebUI 参数预设调优 + Python 向量化策略插件完整开发教程（含「涨停锚点+反包」端到端源码示例） |
| [后续开发方向与扩展指南](docs/ROADMAP.md) | L1~L6 扩展路线：盘中尾盘预估量、Tushare/QMT 接入、多策略组合打分、交易级回测与飞书/企微自动推送 |
| [项目变更记录](docs/CHANGELOG.md) | 按日期简洁记录每次功能新增、Bug 修复与架构演进摘要 |

## 快速启动

首次克隆项目后，先创建 `.venv` 虚拟环境并安装依赖（推荐 `uv` 或 `python3 -m venv`）：

```bash
# 方式 A：使用 uv（推荐）
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python3 -e .

# 方式 B：使用标准 python3 venv
python3 -m venv .venv
.venv/bin/pip install -e .
```

项目已内置零构建开箱即用的 Web 看板（无需启动任何外部数据库或先编译前端）：

```bash
# 一键启动 Web 看板（默认启用 IPv4+IPv6 双栈监听 0.0.0.0:8000 与 [::]:8000）
./scripts/start.sh

# 如需自定义端口、绑定地址或关闭自动重启：
QUANT4ME_PORT=8080 QUANT4ME_HOST=dual QUANT4ME_RELOAD=0 ./scripts/start.sh
```

> **跨机迁移与免爬开箱即用**：本地数据全部存储在 `data/` 目录（不直接提交大体积二进制到 Git 仓库）。首次部署启动若检测到本地无行情，看板会自动优先读取 `data/snapshots/quant4me-data-snapshot.tar.gz` 或从 `configs/settings.yaml` 中配置的 Release `snapshot_url`（可用 `QUANT4ME_SNAPSHOT_URL` 覆盖）下载全市场基线快照；若公司网络限制本地上传 Release，可直接在 GitHub 仓库 `Actions` 页面手动运行 **Build & Publish Data Snapshot** 由云端自动生成并发布；导入后在「数据中心」手动点一次「一键自动补齐已有股票缺口」即可补全最新几个交易日。

### WSL2 / 远程环境浏览器访问说明

启动后脚本会自动打印所有可用访问地址：
1. **本机 Windows 浏览器直连**：访问 `http://localhost:8000` 或 `http://127.0.0.1:8000`。
2. **开启 Clash / TUN 代理软件时**：若 `localhost` / `127.0.0.1` 被代理接管，请直接访问脚本打印的 WSL2 网卡直连地址 `http://<WSL_IP>:8000`（可通过 `hostname -I` 查看），或在代理软件将 `localhost,127.0.0.1,172.*` 加入绕过列表。
3. **跨设备 SSH 远程连接时**：请在 IDE 底部 **Ports（端口转发）** 面板转发端口 `8000`（或本地执行 `ssh -L 8000:127.0.0.1:8000 ...`），再访问 `http://127.0.0.1:8000`。

### 核心功能模块

- **选股工作台**：支持 WebUI 可视化参数框调参、预设另存与删除、**日/周/月/季/年五档 K 线周期直接选股**、全 A 股过滤池、导出通达信 `.txt` / `CSV`；内置放量系列及多因子共振策略（如 `boll_squeeze_breakout`、`pullback_resonance`），支持 `score` 综合打分优先排序；点击结果弹出支持**鼠标滚轮无级缩放、拖拽平移与底部缩略滑块**且默认前复权（`qfq`）的**三栏联动 K 线交互图**（主图 `MA`/`BOLL`/`裸K` 切换 + 常驻成交量 `VOL` + 底栏 `MACD`/`RSI`/`KDJ` 副图切换，并标注 `[T 基准]` 与 `[T+k]`），同时在详情弹窗联动展示关联化工/大宗品景气走势。
- **历史信号统计**：左侧共享参数框支持边调参边跑回测，按所选 K 线周期向量化回溯 `T+1 / T+3 / T+5 / T+10` 个周期的胜率与收益分布，点击历史信号可回看当时 K 线。
- **多维因子引擎 (`FactorEngine`)**：基于纯 Polars 向量化实现五大类 OHLCV 衍生因子（`technical` 技术指标、`candlestick` K线形态与A股精确涨跌停/连板/炸板、`sentiment` 全市场横截面情绪、`timeseries` 时序动量/波动/偏度/量价相关性、`transforms` 乖离率/斜率/截面排名），内置「前复权算跨日指标 + 原始价算涨跌停」双轨保护，既服务内置与自研策略插件，也支撑策略工坊自然语言指标调用。
- **策略工坊 (Strategy Lab)**：支持自然语言描述选股策略（可切换 DeepSeek / 通义千问 / Kimi / OpenAI / Claude / Ollama 或免 Key 本地规则引擎）、两阶段本地数据充足性检测与 BaoStock 估值/指数按需自动同步、条件参数微调、**T+N 信号统计 + 组合级净值回测（含止盈止损、交易费率与沪深300基准对比）**、保存独立 `BaseStrategy` 至第三方目录 `lab_strategies/` 及一键吸收进主模块。
- **大宗/化工看板**：独立分表管理化工现货、期货主力、基差与加工费价差配方（如 PTA 加工费、MTO 利润），支持日/周/月/季/年切换与动态缩放拖拽走势图、1Y/3Y 分位数进度条、底部拐头/加工费走阔等异动雷达、本地长/宽表 CSV 导入及关联 A 股龙头一键跳转看盘。
- **数据管理中心**：一键加载 3 年演示数据（同步初始化 A 股与化工演示序列），支持手动触发**智能差量补数**（默认最近 1 年，可选半年/2年/3年/5年或自定义日期区间；先核对每只股票本地 `min_date` / `max_date`，自动向前补齐历史并按 `max_date` 仅拉取缺失增量），以及指定代码、抽样或全市场断点续传。

## 命令行工作流

```bash
# 1. 初始化内置演示行情（36只典型A股 × 3年日线，含 T+1 放量2倍 / T+2 放量3倍 案例）
.venv/bin/quant4me seed

# 2. 同步指定真实A股或按已有水位线智能补数（默认最近 1 年，支持 --years 0.5/1/2/3/5 或 --start-date/--end-date）
.venv/bin/quant4me sync --symbols 000001,600519,300750,688981
.venv/bin/quant4me sync --backfill --years 1
.venv/bin/quant4me sync --backfill --start-date 2024-01-01 --end-date 2026-11-30
.venv/bin/quant4me sync --progressive --years 3

# 3. 执行选股并导出通达信自选股列表（支持 --period day|week|month|quarter|year）
.venv/bin/quant4me screen --preset volume_surge --export-tdx hits.txt
.venv/bin/quant4me screen --preset volume_surge --period week

# 4. 统计历史信号胜率与 T+1/3/5/10 收益分布（支持 --period 多周期评估）
.venv/bin/quant4me evaluate --preset volume_surge
.venv/bin/quant4me evaluate --preset volume_surge --period week

# 5. 大宗商品与化工数据管理（演示 / 在线同步 / CSV 导入 / 景气度雷达）
.venv/bin/quant4me commodity seed
.venv/bin/quant4me commodity sync --symbols CHEM.PTA.SPOT,CHEM.SA.SPOT
.venv/bin/quant4me commodity import-csv --file path/to/chem.csv
.venv/bin/quant4me commodity radar

# 6. 打包导出 / 手动导入历史基线快照包（用于 GitHub Release 分发；或直接在 GitHub Actions 手动运行 Build & Publish Data Snapshot）
.venv/bin/quant4me snapshot export
.venv/bin/quant4me snapshot import --url https://github.com/1911dash2/quant4me/releases/download/data-latest/quant4me-data-snapshot.tar.gz

# 7. 启动 Web 服务（默认 --host dual 同时监听 IPv4 与 IPv6）
.venv/bin/quant4me serve --host dual --port 8000

# 8. 策略工坊 CLI（自然语言生成、查看实验策略、吸收进主模块）
.venv/bin/quant4me lab generate "市盈率小于30，放量2倍，站上20日均线" --save low_pe_surge
.venv/bin/quant4me lab list
.venv/bin/quant4me lab promote low_pe_surge
```

## 目录结构与测试

```text
quant4me/
├── configs/               # 全局配置文件 (configs/settings.yaml)
├── docs/ARCHITECTURE.md   # 分层架构与新增自定义策略指南
├── scripts/start.sh       # 一键启动脚本
├── scripts/build_web.sh   # 将 web/src 编译输出至 src/quant4me/api/static/
├── src/quant4me/          # 核心分层包 (core / providers / storage / universe / factors / strategies / evaluator / pipelines / api)
├── tests/                 # 单元测试与 API 全链路测试
└── web/                   # React + TypeScript + ECharts 前端源码工程（构建产物内置于 api/static/）
```

运行测试：

```bash
.venv/bin/pytest -v
```

更多分层设计与新策略扩展方法，请参考 [架构设计文档](docs/ARCHITECTURE.md)。

## 前端二次开发与构建 (`web/`)

项目默认内置的开箱即用看板由 `web/`（React + TypeScript + Vite + ECharts）预构建至 `src/quant4me/api/static/`，普通用户无需安装 Node.js 即可直接启动使用。若需修改前端源码（`web/src/`），请在安装 Node.js 后执行一键构建脚本：

```bash
./scripts/build_web.sh
```

脚本会自动安装依赖（如尚未安装）并将最新产物输出至 `src/quant4me/api/static/`，刷新浏览器即可生效（本地开发热更新也可在 `web/` 下运行 `npm run dev`）。
