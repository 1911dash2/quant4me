# quant4me 完整架构设计方案 (v1.0 定稿)

本文档面向项目研发与协作开发者，完整定义 `quant4me` 的设计决策基线、六层单向依赖架构、核心业务数据流、工程目录全景、嵌入式数仓表结构及关键工程约束。

---

## 1. 设计目标与核心决策基线

`quant4me` 致力于打造一套**轻量零运维、数据源解耦、策略可组合、回测与实盘选股同源**的 A 股量化选股与监控框架。

| 维度 | v1.0 定稿决策 | 前瞻预留与扩展能力 |
| :--- | :--- | :--- |
| **1. 监控时效** | 一期聚焦**盘后全市场日线（EOD）**批量选股 | 预留尾盘预估量截面接口与分钟线扩展能力 |
| **2. 策略时序模型** | **「锚点事件日 `T` + 观察窗口 `T+k`」**通用模型（`T` 可为任意日或特定形态日） | 支持多锚点串联、多条件 `AND/OR` 组合与打分排序 |
| **3. 数据源架构** | **双高质源主备链**（东方财富等比复权 -> BaoStock 长连接）+ 本地 **Seed 演示模拟器** | 标准 `DataProvider` 接口与依赖注入，入库强制校验非零换手与涨跌幅一致性 |
| **4. 策略开发模式** | **Python 向量化算子插件 + DuckDB 参数预设**（支持目录自动扫描发现） | 多人协作新增策略只需 1 个 `.py` 文件，前端自动根据 Pydantic `ParamModel` Schema 渲染调参表单 |
| **5. 交付形态** | **Web 可视化看板 + CLI 命令行 + 历史信号后验评估闭环** | 预留飞书/企微/Webhook 盘后自动推送通道 |
| **6. 前后端与部署** | `FastAPI` 模块化服务 + `web/src/` 单源编译输出至 `api/static/` | 纯 REST 接口解耦；免 Node 开箱即用；WSL2 支持 IPv4 + IPv6 双栈访问 |
| **7. A股业务默认口径** | **全 A 股扫描（含双创/北交/ST/次新，仅默认剔除停牌）**；默认**原始成交手数**比值；默认**最近 1 年（可选半年~5年/自定义区间）双向差量补数与断点续传** | 板块、ST、上市天数、成交额/换手率、不复权/前复权均支持面板热切换 |

---

## 2. 系统六层架构与单向依赖准则

### 2.1 分层拓扑图

```mermaid
flowchart TB
    subgraph L6["L6 服务与交互层 (api / cli / web)"]
        API["FastAPI 模块化服务 (routers + schemas + deps)"]
        UI_Static["内置预编译静态 SPA (api/static/)"]
        UI_React["React + ECharts 前端源码工程 (web/src/)"]
        CLI["quant4me CLI 命令行工具"]
    end

    subgraph L5["L5 工作流编排与评估层 (pipelines / evaluator)"]
        SyncSvc["DataSyncService (Seed / 指定代码 / 抽样 / 智能差量补齐 / 全市场续传)"]
        ScreenSvc["ScreeningService (单日截面扫描与运行记录)"]
        EvalSvc["SignalEvaluator (T+1/3/5/10 前瞻收益与胜率统计)"]
        Exporter["Exporter (BOM CSV / 通达信自选股 txt)"]
    end

    subgraph L4["L4 股票池与策略插件层 (universe / strategies)"]
        Universe["UniverseFilter (板块 / ST / 次新 / 停牌过滤)"]
        Registry["自动发现注册表 + DuckDB 预设管理"]
        StratPlugins["策略插件 (volume_surge / shrink_surge / ...)"]
    end

    subgraph L3["L3 向量化因子与时序算子层 (factors)"]
        FactorEng["FactorEngine 五大类引擎 (technical / candlestick / sentiment / timeseries / transforms)"]
        VolPriceOps["基础算子 & 跨资产 (volume / price / valuation / commodity)"]
        WindowOps["Window 算子 (evaluate_anchor_followup)"]
    end

    subgraph L2["L2 本地嵌入式存储引擎层 (storage)"]
        Parquet["列式行情文件 (stocks.parquet / bars.parquet)"]
        DuckDB["DuckDB 元数据与状态库 (sync_state / screen_history)"]
        Repo["MarketRepository (原子写入 / 区间扫描 / 动态前复权)"]
    end

    subgraph L1["L1 数据接入防腐层 (providers)"]
        Proto["DataProvider 抽象协议"]
        Seed["SeedDataProvider (内置3年演示数据)"]
        Live["Eastmoney / Sina / Tencent / BaoStock 适配器"]
        Chain["CompositeProvider (依赖注入与优先级降级路由)"]
    end

    L1 --> L2
    L2 --> L3
    L2 --> L4
    L3 --> L4
    L4 --> L5
    L2 --> L5
    L5 --> L6
```

### 2.2 严格单向依赖原则

代码依赖必须严格遵守从基础层向应用层的单向流转：

```text
core -> storage / providers -> universe / factors -> strategies -> evaluator / pipelines -> api / cli -> web
```

1. **禁止跨层反向引用**：`providers`、`storage`、`factors`、`strategies` 绝对不允许导入 `api` 或 `pipelines` 模块，确保核心引擎可以脱离 Web 服务独立运行、单测与复用。
2. **防腐层隔离外部字段**：所有外部行情平台（腾讯、东财、BaoStock）的字段命名、单位差异（如 BaoStock 成交量单位为“股”，腾讯/东财为“手”）必须在 `L1 providers` 内部完成归一化，统一转为 `BARS_SCHEMA` 标准（成交量统一为**手**）后才能进入 `L2`。
3. **核心模型全共享**：`core/models.py` 承载标准化股票代码转换（`XXXXXX.SH / .SZ / .BJ`）、板块推断与前后端契约模型。

---

## 3. 核心业务数据流

### 3.1 链路 A：渐进式数据同步与复权分离落库流

```mermaid
sequenceDiagram
    participant User as 用户 / CLI / Web
    participant Sync as DataSyncService
    participant Chain as CompositeProvider
    participant Repo as MarketRepository
    participant Disk as Parquet & DuckDB

    User->>Sync: 触发同步 (seed / symbols / sample / backfill / progressive)
    alt 演示模式 (seed)
        Sync->>Chain: 调用 SeedDataProvider 本地生成 36 只 × 3 年数据
    else 真实行情模式 (并发池 + 分批 chunk=20 + 差量规划)
        Sync->>Chain: fetch_stock_list() / fetch_quotes_meta()
        Chain-->>Sync: 股票元数据 DataFrame
        Sync->>Repo: upsert_stocks() 原子落盘 stocks.parquet
        Sync->>Repo: 读取 sync_state (min_date/max_date) 计算每只标的缺失区间
        loop 每批标的 (Semaphore 并发控制)
            Sync->>Chain: fetch_daily_bars_with_source(symbol, 向前/向后缺失切片)
            Note over Chain: 东财(含hfq推导adj_factor) -> 新浪 -> 腾讯 降级
            Chain-->>Sync: 标准原始日线 bars + 来源标识
            Sync->>Repo: upsert_daily_bars() 原子去重落盘 bars.parquet
            Repo->>Disk: 更新 DuckDB sync_state 水位线 (min_date/max_date)
        end
    end
    Sync-->>User: 返回实时同步状态 (支持随时暂停并断点续传)
```

### 3.2 链路 B：盘后选股与 K 线锚点溯源流

```mermaid
flowchart LR
    A["调参请求 (WebUI参数框)"] --> B["ScreeningService.run_screen()"]
    B --> C["MarketRepository.load_bars() (近200日历日切片)"]
    C --> D["UniverseFilter (匹配板块/ST/上市天数)"]
    D --> E["Strategy.scan_signals_df() (Polars向量化计算)"]
    E --> F["evaluate_anchor_followup() (跳过停牌日对齐 T 与 T+k)"]
    F --> G["过滤 target_date 产出 SignalHit 列表"]
    G --> H["记录 screen_history 到 DuckDB"]
    G --> I["前端列表展示 / 导出 CSV 或 通达信.txt"]
    G --> J["点击标的 -> /api/stocks/{symbol}/kline -> 标注 [T 基准] 与 [T+k]"]
```

### 3.3 链路 C：同源历史信号后验评估流

为了消除“回测代码一套、选股代码另一套”导致的偏差，`SignalEvaluator` 与 `ScreeningService` **复用同一个 `strategy.scan_signals_df()` 方法**：

1. **全量计算未来收益率（避免未来函数泄露）**：先在**完整活跃交易日序列**（`~is_suspended & volume > 0`）上按股票分组计算 `fwd_ret_{1,3,5,10} = (close.shift(-h) / close - 1) * 100`。
2. **纯历史区间信号扫描**：调用 `strategy.scan_signals_df(...)` 生成全历史命中表（策略内部严禁引用未来数据）。
3. **左连接聚合指标**：按 `(symbol, trade_date)` 将信号与 `fwd_ret_*` 关联，计算各持有周期的 `sample_count`、`win_rate`、`avg_return`、`median_return`、`avg_win`、`avg_loss` 及月度信号频次，并支持在前端表格点击任意历史信号回看当时的复盘 K 线。

---

## 4. 工程目录全景

```text
quant4me/
├── pyproject.toml                  # Python 包定义与依赖清单 (Polars, DuckDB, FastAPI, Pydantic, BaoStock 等)
├── README.md                       # 快速启动、WSL2/SSH 访问说明与文档索引
├── configs/
│   ├── settings.yaml               # 全局配置 (data目录、同步并发数、默认年数、源优先级)
│   └── commodities.yaml            # 大宗商品/化工品种基线目录、结构化加工费配方与 A 股映射
├── data/                           # 本地嵌入式数仓目录 (已加入 .gitignore)
│   ├── meta/stocks.parquet         # 股票基础元数据
│   ├── meta/commodities.parquet    # 化工/大宗商品基础元数据
│   ├── daily/bars.parquet          # 原始不复权日线 + adj_factor 复权因子
│   ├── daily/commodity_bars.parquet # 大宗商品现货/期货参考价与基差日线
│   └── quant4me.duckdb             # sync_state、screen_history、strategy_presets、commodity_* 关系表
├── docs/
│   ├── ARCHITECTURE.md             # 本文档：完整架构设计方案 v1.0
│   ├── STRATEGY_GUIDE.md           # 选股策略开发实战指南 (WebUI 预设 + Python 插件用例)
│   └── ROADMAP.md                  # 后续开发方向与架构扩展指南
├── scripts/
│   ├── start.sh                    # WSL2 双栈一键启动脚本
│   └── build_web.sh                # 将 web/src 编译输出至 src/quant4me/api/static/
├── src/quant4me/
│   ├── __init__.py
│   ├── config.py                   # 配置读取与路径解析
│   ├── cli.py                      # CLI 入口 (seed / sync / screen / evaluate / serve 双栈启动)
│   ├── core/
│   │   ├── models.py               # 代码标准化、板块推断、UniverseConfig(含period)、SignalHit(含score) 等领域模型
│   │   ├── indicators.py           # 无状态纯 Polars 基础技术指标计算 (MA/BOLL/MACD/RSI/KDJ)，供存储看板与因子层复用
│   │   └── resample.py             # 个股与大宗商品日/周/月/季/年 Polars 动态前复权与 OHLCV 重采样引擎
│   ├── providers/                  # L1 多源采集适配与自动降级链
│   │   ├── base.py                 # DataProvider 抽象协议
│   │   ├── http_client.py          # IPv4 绑定传输封装 (规避 WSL2 IPv6 超时)
│   │   ├── validator.py            # 入库质量强拦截、六维全库审计与定向修复清单提取
│   │   ├── seed.py                 # 36只典型A股×3年确定性演示数据源
│   │   ├── eastmoney.py            # 东财全A列表与日K(换手率+官方pre_close等比复权+限流保护)
│   │   ├── sina.py                 # 新浪财经日K适配器（保留供显式指定，不列入默认高质量链）
│   │   ├── tencent.py              # 腾讯日K与批量行情接口（保留供显式指定）
│   │   ├── baostock_provider.py    # BaoStock 长连接稳定历史/估值/指数与真实复权因子源
│   │   └── composite.py            # 主备路由聚合器 (默认 eastmoney -> baostock，含入库强拦截)
│   ├── storage/
│   │   ├── schemas.py              # Parquet 6 张核心表的列类型 Schema 字典
│   │   ├── base.py                 # StorageBase 底座（目录初始化、RLock、DuckDB 建表与原子写盘）
│   │   ├── stock_mixin.py          # 股票元数据、日线 K 线、估值与市场指数存储 Mixin
│   │   ├── commodity_mixin.py      # 大宗商品行情、价差配方与股商映射存储 Mixin
│   │   ├── meta_mixin.py           # 同步水位线、调参预设、选股历史、清理与快照运维 Mixin
│   │   └── repository.py           # MarketRepository 统一组合门面（零改动兼容全仓调用）
│   ├── universe/
│   │   └── filter.py               # 股票池过滤 (板块 / ST / 次新 / 停牌)
│   ├── factors/
│   │   ├── engine.py               # FactorEngine 统一编排器 (支持按组按需极速计算与全量因子宽表输出)
│   │   ├── technical.py            # 双轨前复权技术指标 (MA/EMA/MACD/KDJ/RSI/BOLL/ATR/ADX/CCI/WR/MFI/OBV/VWAP)
│   │   ├── candlestick.py          # K线蜡烛形态 + A股精确涨跌停/连板/炸板/反包/突破结构算子
│   │   ├── sentiment.py            # 全市场横截面情绪聚合 (涨跌比/涨停数/炸板率/连板高度/市场宽度，含单股防失真保护)
│   │   ├── timeseries.py           # 时序统计特征 (多期动量/回撤/波动率/偏度/峰度/量价相关/Amihud非流动性)
│   │   ├── transforms.py           # 衍生特征工程 (乖离率/斜率/差分/滚动分位/同日横截面排名与标准化)
│   │   ├── volume.py               # 均量线、量比算子
│   │   ├── price.py                # 价格均线、振幅算子
│   │   ├── valuation.py            # join_asof 时点对齐估值因子算子
│   │   └── window.py               # 通用 AnchorFollowup (T 锚点 + T+k 窗口) 算子
│   ├── strategies/
│   │   ├── base.py                 # BaseStrategy 抽象基类 & Schema 导出（支持可选综合打分 score 列）
│   │   ├── registry.py             # 基于 pkgutil 的策略自动发现注册表、热刷新与实验区挂载开关
│   │   ├── volume_surge.py         # 多窗口倍量选股策略插件
│   │   ├── shrink_surge.py         # 缩量锚点 + 倍量突破策略插件
│   │   ├── boll_squeeze_breakout.py # 布林收口蓄势 + 多因子放量突破策略插件
│   │   └── pullback_resonance.py   # 多头趋势缩量回踩 + RSI/MACD 拐头共振策略插件
│   ├── strategy_lab/               # AI 策略工坊实验模块（位于 strategies 同层）
│   │   ├── dsl.py                  # 结构化指标目录、不可支持字段目录与条件树 Schema
│   │   ├── compiler.py             # DSL -> 向量化 Polars BaseStrategy 即时编译器
│   │   ├── codegen.py              # 导出零 strategy_lab 依赖的纯独立 BaseStrategy .py 代码
│   │   ├── llm.py                  # OpenAI兼容 / Anthropic / 本地规则引擎两阶段解析器
│   │   └── store.py                # lab_strategies/ 持久化保存、删除与 promote 吸收管理
│   ├── evaluator/
│   │   ├── signal_evaluator.py     # 历史信号回溯评估引擎
│   │   └── portfolio_backtester.py # 次日开盘组合回测引擎（止盈止损/费率/沪深300基准）
│   ├── pipelines/
│   │   ├── lab_service.py          # 数据充足性检查、按需同步协调与策略工坊编排服务
│   │   ├── snapshot_service.py     # 全市场基线快照打包导出、安全校验导入与流式下载
│   │   ├── sync_service.py         # 渐进式后台异步同步协调器
│   │   ├── screen_service.py       # 盘后单日选股执行器
│   │   └── exporter.py             # UTF-8 BOM CSV & 通达信代码清单导出
│   └── api/
│       ├── app.py                  # FastAPI 应用工厂、生命周期与静态 SPA 托管组装
│       ├── deps.py                 # AppContainer 依赖容器与 get_container 注入函数
│       ├── schemas.py              # REST API 请求 Pydantic 模型定义
│       ├── routers/                # 按业务拆分的 5 个 APIRouter（sync/screening/stocks/commodities/lab）
│       └── static/                 # 由 web/src 编译生成的静态前端产物（免 Node 开箱即用）
├── tests/                          # 单元测试与全链路集成测试
│   ├── test_universe.py
│   ├── test_volume_surge.py
│   ├── test_evaluator.py
│   └── test_api_and_ui.py
└── web/                            # React 18 + TypeScript + Vite + ECharts 单源前端工程
```

---

## 5. 本地数仓表结构（Schema 字典）

### 5.1 `data/meta/stocks.parquet`

| 字段 | Polars 类型 | 说明 |
| :--- | :--- | :--- |
| `symbol` | `Utf8` | 标准代码，主键，如 `600519.SH`、`300750.SZ`、`830799.BJ` |
| `code` | `Utf8` | 6 位数字代码，如 `600519` |
| `name` | `Utf8` | 股票简称（含 `*ST`、`ST` 标识） |
| `board` | `Utf8` | 板块枚举：`sh_main` / `sz_main` / `chinext` / `star` / `bse` / `other` |
| `list_date` | `Utf8` | 上市日期 `YYYY-MM-DD`（可为空） |
| `is_st` | `Boolean` | 是否为 ST / *ST 标的 |
| `updated_at` | `Utf8` | 元数据最后更新时间 ISO 字符串 |

### 5.2 `data/daily/bars.parquet`

| 字段 | Polars 类型 | 说明 |
| :--- | :--- | :--- |
| `symbol` | `Utf8` | 标准股票代码 |
| `trade_date` | `Date` | 交易日期（联合 `(symbol, trade_date)` 唯一） |
| `open / high / low / close / pre_close` | `Float64` | **原始不复权**价格（元） |
| `pct_chg` | `Float64` | 涨跌幅（百分比，如 `4.82` 表示 `+4.82%`） |
| `volume` | `Float64` | 原始成交量（统一单位：**手** = 100 股） |
| `amount` | `Float64` | 成交额（元） |
| `turnover` | `Float64` | 换手率（%） |
| `adj_factor` | `Float64` | 复权因子（用于看盘动态计算前复权，默认 `1.0`） |
| `is_suspended` | `Boolean` | 是否停牌（或零成交量标记） |

### 5.3 `data/quant4me.duckdb` 关系表

- `sync_state(symbol PRIMARY KEY, min_date, max_date, bar_count, source, updated_at)`：记录每只股票的本地同步水位线，实现全市场渐进补数断点续传。
- `screen_history(run_id PRIMARY KEY, created_at, strategy_id, target_date, hit_count, params_json)`：审计每次盘后选股执行的参数与命中规模。
- `strategy_presets(preset_name PRIMARY KEY, strategy_id, name, description, universe_json, params_json, updated_at)`：存储内置自动初始化及用户在 WebUI 保存/另存的参数预设。
- `commodity_sync_state / commodity_stock_map / commodity_spread_recipes`：分别记录大宗商品同步水位线、「商品 ↔ A 股」多对多产业链映射（含 `role` / `direction` / `weight`）及结构化加工费线性配方（含 `max_stale_days` 过期熔断阈值）。
- `valuation_sync_state / index_sync_state`：分别记录按需同步的日频估值（`data/valuation/valuation.parquet`）与基准指数（`data/daily/index_bars.parquet`）水位线，不侵入 `BARS_SCHEMA`。

---

## 6. 关键工程设计考量

1. **原始行情 + 动态前复权与多周期重采样分离**：如果直接落库“前复权价格”，每次公司分红送转都需要重新洗刷全量历史数据。本框架落库不复权原始 OHLCV 与 `adj_factor`，在 `MarketRepository.get_stock_kline(adjust="qfq")` 或非日线多周期重采样（`core/resample.py` 支持 `day/week/month/quarter/year`）时以最新复权因子先动态折算再聚合真实成交量/额，保留最新未完结周期并支持选股与历史信号评估全链路复用。
2. **活跃交易日对齐（停牌 Immune）**：在 `evaluate_anchor_followup` 中，先剔除 `is_suspended=True` 或 `volume <= 0` 的停牌日再做 `.shift(offset).over("symbol")`，既防止了 `T` 日成交量为 0 导致的除零异常，又确保 `T+1 / T+2` 严格按**真实活跃交易日**偏移。
3. **原子落盘并发安全**：`MarketRepository` 通过 `threading.RLock` 保护写入，先写 `.parquet.tmp` 再调用 `os.replace` 原子替换，防止后台渐进同步过程中并发读库读取到半成品文件。
4. **单源静态前端与 WSL2 双栈监听**：服务默认通过 `uvicorn.Server.run(sockets=[s4, s6])` 同时绑定 IPv4 `0.0.0.0` 与 IPv6 `[::]`，确保 Windows 浏览器访问 `localhost`、`127.0.0.1` 或 WSL2 直连 IP 均能正常响应；前端统一在 `web/src/` 开发，通过 `./scripts/build_web.sh` 编译输出至 `api/static/` 随版本分发（保留对 `web/dist` 的向后优先挂载兼容）。
