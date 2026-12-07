# 项目变更记录 (Changelog)

> 按日期**倒序（最新在前）**在顶部**简洁追加**每次功能开发、修复或架构调整要点（每次 1~3 条），具体实现与规范详见 [AGENTS.md](../AGENTS.md)。

---

## 2026-12-07

- **存储 Mixin 静态类型占位声明**：为 `StockStorageMixin`、`CommodityStorageMixin` 与 `MetaStorageMixin` 补充 `if TYPE_CHECKING:` 宿主属性与跨 Mixin 方法存根，消除静态类型检查与 IDE 未解析引用告警。

## 2026-12-04

- **盘中未收盘日线门禁（`15:05` EOD 约束）**：新增 `effective_eod_date`（北京时间工作日 `15:05` 前默认回退至上一已收盘交易日），在 `resolve_sync_window`、在线同步入库前及 `check-data --clean` / `/api/storage/clean` 拦截或清理未收盘半截 K 线并回退 `sync_state.max_date`，防止盘中拉数锁死收盘后增量补齐。
- **四层行情数据质量保障体系与定向修复**：
  1. 重构 `EastmoneyProvider`（单次 `fqt=0` 标准等比复权校准 + 软限流空包拦截）、`BaoStockProvider`（全局长连接复用），将默认数据源收敛为 `eastmoney -> baostock`（并发 `6`）并在 `CompositeProvider` 增加活跃日零换手与涨跌幅一致性强拦截。
  2. 新增 `sanitize_bars_adj_factor`（消除无除权跨源跳变与算术复权漂移，接入 `upsert_daily_bars` 增量缝合、`resample.py` 前复权看盘与 `FactorEngine`）。
  3. 升级六维全库质量审计（新增虚假复权跳变、除权漏复权、零换手率与最新日截面覆盖度）、`sync_repair` / `POST /api/sync/repair` / `quant4me check-data --repair` 定向自愈、`snapshot export --strict` 门禁及 Web 全局软告警条。

## 2026-12-03

- **API 服务模块化与架构文档同步**：将 `api/app.py`（868 行、47 个端点）拆分为 `schemas.py`、`deps.py`（`AppContainer` + `Depends` 注入）及 5 个业务 `APIRouter`（`sync` / `screening` / `stocks` / `commodities` / `lab`），同步更新 `docs/ARCHITECTURE.md` 目录与前端托管说明。
- **存储层按领域 Mixin 拆分**：将 `storage/repository.py`（1,755 行）拆分为 `schemas.py`、`base.py`（`StorageBase`）、`stock_mixin.py`（`StockStorageMixin`）、`commodity_mixin.py`（`CommodityStorageMixin`）与 `meta_mixin.py`（`MetaStorageMixin`），由 `MarketRepository` 统一门面组合并保持全仓接口零改动兼容。
- **前端单源收敛与演进优先级规划**：删除手写 `static/index.html` 双端维护负担，新增 `scripts/build_web.sh` 并将 `web/`（React + TypeScript + ECharts）构建产物统一输出至 `src/quant4me/api/static/`；在 `docs/ROADMAP.md` 明确近期落地优先级（第一优先级 15:35 盘后自动同步+选股+飞书/企微推送，第二优先级二期 ML 因子排序管线），并清理工作区实验残留与忽略 `uv.lock`。
- **全仓 Python 源码与测试补齐中英双语注释**：为 `src/quant4me/`（64 个受控模块）与 `tests/`（14 个测试文件）全部补齐模块级核心作用注释、类与关键属性说明、函数/方法 Docstring 及英译中行内注释，全量 49 项测试全部通过。
- **新增中英双语代码注释与 Commit 信息规范**：在 [AGENTS.md](../AGENTS.md) 固化“所有新增/修改代码注释（含 Docstring 与关键行内注释）及 Git Commit 提交信息均采用中英双语”的协作约定。

## 2026-12-02

- **约定目录自动重启与本地规则解析优化**：`quant4me serve --reload` 与 `./scripts/start.sh`（默认 `QUANT4ME_RELOAD=1`）支持按约定目录（`src/quant4me` 与 `configs`，监听 `*.py`/`*.yaml`/`*.html`）热重启双栈服务，排除 `data/` 与 `lab_strategies/` 避免同步误中断；优化 `LocalRuleAdapter` 对「收盘红」「最近N天」及 `T-1` 量比倍数的提取。
- **五大类纯 Polars OHLCV `FactorEngine` 因子引擎与复权双轨**：新增 `core/indicators.py`、`factors/candlestick.py`、`sentiment.py`、`timeseries.py`、`transforms.py`、`engine.py`（`FactorEngine`）并扩展 `technical.py`（覆盖技术指标、K线形态与A股涨跌停/连板/炸板、全市场横截面情绪、时序统计与截面排名共百余维特征）；实现「前复权算技术/时序指标 + 原始价算涨跌停」双轨保护、补齐 BaoStock `query_adjust_factor` 真实复权因子同步，并在选股/回测/K线重算链路中挂载基于文件 mtime 缓存的全市场情绪上下文以防单股切片失真。
- **多因子示范策略、`score` 综合排序与策略工坊指标同步**：新增 `boll_squeeze_breakout`（布林收口蓄势突破）与 `pullback_resonance`（多头缩量回踩+RSI/MACD共振）策略；日线选股回溯窗口扩充至 400 日历日并打通选股/评估/组合回测的 `score` 优先排序；同步将 ATR/ADX/CCI/MFI/WR/OBV/VWAP偏离/炸板/连板/锤子线/阳包阴/反包/波动率/量价相关/市场情绪等 22 项新指标注册进 `strategy_lab/` DSL、编译器、独立代码生成器及本地规则解析引擎。
- **双端 K 线看盘三栏副图升级与 ML 二期规划**：扩展 `get_stock_kline` 输出 `BOLL`、`MACD`、`RSI(6/14)` 与 `KDJ` 指标，升级 React 端 `StockKlineModal.tsx` 与内置零构建看板 `index.html` 为「主图(`MA`/`BOLL`/`裸K`) + 成交量 `VOL` + 技术副图(`MACD`/`RSI`/`KDJ`)」三栏联动视图；并在 `docs/ROADMAP.md` 补充二期 `MLModelTrainer`（爆发力评分 + 横截面分档 + `LGBMRanker`）规划蓝图。
- **新增 AI「策略工坊 (Strategy Lab)」全链路能力**：新增 `strategy_lab/`（多模型 OpenAI/Anthropic 适配器 + 免 Key 本地规则解析引擎、JSON DSL 编译与独立 `BaseStrategy` 代码生成器）、`portfolio_backtester.py`（次日开盘买入、持仓上限、止盈止损、佣金/印花税/滑点与沪深300基准对比）及双端「策略工坊」页面与 `quant4me lab` CLI。
- **两阶段数据充足性校验与按需估值/指数同步**：新增独立 `data/valuation/valuation.parquet`（`pe_ttm/pb_mrq/ps_ttm/pcf_ttm/total_mv/circ_mv`）与 `data/daily/index_bars.parquet`，通过 BaoStock 按需补齐回测池估值与基准指数并自动复检解锁；对财报、资金流、北向、概念等暂不支持条件给出缺失提示与一键剥离重生成。
- **第三方实验区隔离与主模块一键吸收**：生成的实验策略以 `<id>.json` + 纯独立 `<id>.py` 保存在 `lab_strategies/`，支持 `lab.enable_in_main` 开关挂载以及 Web 一键「吸收进主模块」/ CLI `quant4me lab promote <id>` 热合入 `src/quant4me/strategies/`。
- **品牌展示名升级为 Quant4Mine**：将内置看板、React 前端、FastAPI 文档标题及 `README.md` 展示品牌更新为 `Quant4Mine`（保留底层 Python 包名 `quant4me`、CLI 入口与 `quant4me.duckdb` 存储结构以确保零迁移风险）。
- **K 线周期自适应默认视口与旧后端检测提示**：切换 K 线周期时自动匹配舒适默认视口跨度（`日K` 近半年 / `周K` 近3年 / `月季年K` 全部历史），并在后端响应未包含目标 `period` 字段时通过前端 Toast 提示重启服务。
- **K 线动态缩放拖拽与默认前复权视图**：升级内置看板与 React 端的个股 K 线弹窗及大宗商品走势图，预加载全量本地历史并支持以鼠标光标为锚点的滚轮无级缩放、按住左键左右拖拽平移、底部缩略导航滑块（Minimap Slider）以及毫秒级本地快捷视口切换，个股看盘默认启用前复权（`qfq`）。
- **日/周/月/季/年全链路多周期重采样与周期共振选股回测**：新增 `core/resample.py`（先前复权消除除权断层再按同花顺/通达信惯例聚合真实成交量额、保留最新未完结周期 K 线），打通选股工作台、历史信号统计、K 线弹窗异动重算、商品序列接口、CLI（`--period`）与预设模板的五档周期切换。

## 2026-12-01

- **大宗商品与化工投研扩展（独立分表、加工费雷达与跨资产共振选股）**：新增 `configs/commodities.yaml` 基线配置（覆盖聚酯、纯碱氯碱、煤化工、精细化工 18 个品种、3 组结构化加工费配方及 A 股映射）、独立 `commodities.parquet` / `commodity_bars.parquet` 存储与 DuckDB 映射/配方表、零重依赖东财期现/新浪期货/生意社/CSV 导入与演示适配器，并保持 `snapshot_service` 对旧版纯股票快照向后兼容。
- **价差过期熔断、策略层非量能解耦与双端联动看板**：新增 `factors/commodity.py`（含 `max_stale_days=10` 过期熔断、1Y/3Y 历史分位数与异动雷达、Polars `join_asof` 零未来函数对齐）；解耦 `BaseStrategy` 量能衍生列强绑定，新增 `chem_cycle_resonance` 示例策略与 `quant4me commodity` CLI / REST API；同步更新内置零构建看板与 `web/` React 端的「大宗/化工看板」Tab 及个股 K 线弹窗关联商品走势卡片。
- **GitHub Actions 云端一键生成并发布数据快照**：新增 `.github/workflows/snapshot.yml`（支持 `workflow_dispatch` 手动选年数触发，自动探测云端可用数据源、全量同步清洗并发布至 `data-latest` Release），并将默认 `snapshot_url` 固定为 `data-latest` 下载地址。
- **历史基线快照打包分发与启动自动导入**：新增 `snapshot_service`（`quant4me snapshot export/import`、`GET /api/sync/snapshot/info`、`POST /api/sync/snapshot/export|import` 与数据中心操作面板），支持将全市场清洗后的 `stocks.parquet` + `bars.parquet` 导出为 `.tar.gz` 挂至 GitHub Release；新部署首次启动若本地无行情则自动下载导入基线包，后续仅需手动执行一次差量补齐。
- **修复实盘选股清单与多源行情拉取**：修复 `create_ipv4_client` 代理环境变量失效与东方财富 `clist/get` 单页上限 100 截断分页问题；新增新浪全市场清单分页抓取并切换新浪日线至可用接口（`money.finance.sina.com.cn`）；优化 BaoStock `query_stock_basic` 与超时策略，统一空异常类名展示及无数据时 K 线弹窗引导提示。
- **变更记录同步规范**：新增本变更记录文档并在 `AGENTS.md` 固化“每次改动后按日期倒序简洁记录至 `docs/CHANGELOG.md`”的协作规范。
- **全区间异动扫描与单股多信号 K 线标记**：`ScreeningService` 支持 `[start_date, end_date]` 与指定标的过滤；新增 `SignalEvaluator.inspect_stock_signals_kline` 与 `POST /api/stocks/{symbol}/signals-kline`，K 线弹窗对所有策略自动标注区间内全部 `(T -> T+k)` 异动与 `T+1/3/5/10` 收益（`9b518ff`、`54e664b`）。

## 2026-11-30

- **手动智能差量补数**：默认同步/补数窗口设为最近 1 年（可选半年~5 年或自定义区间），按每只股票本地 `min_date` / `max_date` 双向精准补齐缺失区间，支持 WebUI / API / CLI 手动触发（`7661005`）。
- **移除策略 YAML，统一 WebUI 调参回测**：策略预设改为从 `ParamModel` 自动初始化并持久化至 DuckDB `strategy_presets` 表；选股页与历史回测页共享左侧参数框，支持保存、另存与删除自定义预设（`eece254`）。
- **数据源依赖注入与优先级透传**：`DataProvider` 补齐默认接口，`CompositeProvider` 与 `DataSyncService` 支持构造函数注入，并打通 `settings.yaml` 中 `provider_priority` 动态排序（`31794bb`）。

## 2026-11-29

- **行情质量与 WSL2 兼容**：新增入库清洗与质量审计（`validator.py`）、IPv4 绑定 HTTP 传输（规避 WSL2 IPv6 超时）以及 `999xxx` 隔离演示数据（`704f726`）。
- **项目初始化与双栈看板**：建立六层单向分层架构（Polars + DuckDB/Parquet + FastAPI），实现 `volume_surge` / `shrink_surge` 策略自动发现注册、零构建内置看板与 IPv4/IPv6 双栈服务（`faf1fda`、`e083adc`）。
