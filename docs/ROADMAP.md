# 后续开发方向与架构扩展指南 (Roadmap & Extensibility)

`quant4me` 的六层解耦架构为后续功能演进预留了清晰的切入点。协作者可以按以下四个方向并行认领开发，各模块边界互不阻塞。

---

## 0. 近期落地优先级指引（投研提效路线）

1. **第一优先级（15:35 盘后自动闭环与主动推送）**：优先落地第 4.1 节「收盘定时自动化与消息触达（`src/quant4me/reporters/`）」——每个交易日 15:35 自动触发「增量同步 -> 跑预设策略 -> 生成复盘简报 -> 飞书/企微 Webhook 推送」，让系统每天主动把命中标的与触发原因推到手机端。
2. **第二优先级（二期机器学习多因子排序管线）**：在盘后推送闭环跑稳后，推进第 5 节 `FactorEngine` 衔接 `MLModelTrainer` & `LGBMRanker`（爆发力综合评分 + 截面分档 + Walk-Forward 滚动训练 + `MLRankerStrategy` `score` 排序回测）。

---

## 1. L1 / L2 数据源、盘中准实时与多维因子库扩展

### 1.1 新增行情数据源插件 (`src/quant4me/providers/`)
- **扩展方式**：新建适配器继承 `DataProvider`，实现 `fetch_stock_list` 与 `fetch_daily_bars`，并在 `CompositeProvider` 中调整路由优先级。
- **候选接入源**：
  - **Tushare Pro 适配器**：按 `trade_date` 单次截面接口秒级同步全市场 5400+ 只股票当日行情、每日指标（`total_mv` 总市值、`circ_mv` 流通市值、`pe_ttm`、`pb`）与标准复权因子。
  - **本地通达信 `.day` / `.lc5` 解析器**：直接读取本地券商客户端落盘的二进制行情文件，完全摆脱外网限流。
  - **券商 `miniQMT / xtquant` 适配器**：打通实盘券商免费高速历史与实时行情。

### 1.2 尾盘准实时选股（14:30 ~ 14:55 盘中扫描）
- **实现思路**：
  1. 在 `providers` 新增 `fetch_realtime_snapshot()` 批量拉取全市场当日实时快照（几秒内覆盖全 A 股）。
  2. 新增**全天预估成交量折算**逻辑：例如截至 14:30 已交易 210 分钟（全天 240 分钟），可按线性比例 `est_vol = current_vol * (240 / elapsed_minutes)` 或历史同时段分时成交占比曲线折算全天预估量。
  3. 将当日临时快照 Bar 追加到近 N 日历史 `bars_df` 末尾，直接复用现有 `strategies` 引擎跑出尾盘异动池，不污染持久化历史库。

### 1.3 多周期与基本面 / 题材数据扩展 (`src/quant4me/storage/`)
- **分钟线分区存储**：在 `data/` 下按 `bars_15m/`、`bars_60m/` 年份分区存 Parquet，扩展 `MarketRepository.load_bars(timeframe="60m")`，支撑“日线选势、60分钟定买点”。
- **题材与筹码维度**：增加 `stock_concepts.parquet`（申万行业、同花顺/东财概念题材、市值、龙虎榜、融资融券余额），让 `UniverseFilter` 和策略层支持“过滤低市值”“仅扫描热门题材”等条件。

---

## 2. L3 / L4 因子算子与复合策略编排扩展

### 2.1 A股特色技术指标与形态算子 (`src/quant4me/factors/`)
- **已落地（`FactorEngine` 五大类纯 Polars 因子体系）**：
  - `technical.py`：均线/EMA、MACD、KDJ、RSI(6/14)、BOLL（含带宽与 `%B`）、ATR、ADX/DMI、CCI、WR、MFI、归一化 OBV、VWAP 偏离度（自动基于 `adj_factor` 双轨前复权消除除权断层）。
  - `candlestick.py`：实体/上下影线占比、锤子线、看涨/看跌吞没、十字星、晨星、跳空缺口，以及精确 A 股主板 10% / 双创 20% / 北交 30% / ST 5% 涨跌停、连板天数、炸板、反包阳线与 N 日新高突破。
  - `sentiment.py`：基于全市场横截面派生的上涨家数占比、涨跌比、涨停/跌停/炸板率、连板高度、站上 MA20 市场宽度、全市场量能比及个股超额收益（含单股切片自动读缓存防失真保护）。
  - `timeseries.py` & `transforms.py`：多期动量/回撤、波动率、偏度/峰度、量价相关系数、换手率变异系数、Amihud 非流动性、均线乖离率、时序分位及同日横截面排名/标准化算子。
- **后续可继续补充**：平台箱体横盘震荡识别、底背离/顶背离自动检测。

### 2.2 多策略共振组合器与横截面打分器 (`src/quant4me/strategies/`)
- **Meta-Strategy（策略组合器）**：允许通过 YAML 定义“策略 A（放量） AND 策略 B（趋势多头）”，取交集降低假信号。
- **Ranking（综合打分排序）**：当某天市场普涨选出上百只股票时，按“量比 × 换手健康度 × 均线斜率”综合打分截取 Top 10/Top 20。

---

## 3. L5 交易级回测与观察池跟踪闭环

当前一期的 `SignalEvaluator` 统计的是“信号触发收盘买入后持有 `T+1/3/5/10` 的裸收益分布”。二期可向**真实交易级组合回测**演进：

1. **真实买点模拟**：支持以触发日次日（`T+k+1`）开盘价买入，并自动过滤“次日一字涨停买不进”的虚假成交。
2. **交易成本与仓位管理**：加入印花税、过户费、万一佣金与滑点；支持等权分仓与最大持仓上限约束。
3. **动态出场规则**：支持固定止损（如跌破锚点日最低价止损）、移动止盈、跌破 5 日/10 日均线卖出，输出完整资金曲线、年化收益、夏普比率与最大回撤。
4. **自选观察池跟踪（Watchlist）**：把每天人工复盘看好的命中股加入观察池，系统每日收盘自动更新入池以来的累计涨跌幅。

---

## 4. L6 自动化调度、消息推送与前端看板升级

### 4.1 收盘定时自动化与消息触达 (`src/quant4me/reporters/` 新建模块)
- **盘后自动流水线**：结合系统 `cron` 或轻量调度器，每个交易日 15:35 自动执行 `增量同步 -> 跑预设策略 -> 生成复盘简报`。
- **多渠道推送插件**：实现 `BaseReporter` 接口，接入**飞书机器人交互卡片**、**企业微信群机器人**、**钉钉 Webhook** 或 **SMTP 邮件**，盘后直接把命中股票表格与触发原因发到手机上。

### 4.2 Web 看板体验升级 (`web/` React + ECharts)
- **一键编译切换**：在本地终端进入 `web/` 执行 `npm install && npm run build`，服务即可自动切换为 React + ECharts 完整版 SPA。
- **看板演进方向**：
  - 支持同屏多图浏览（一次展示 4~6 只命中股票的缩略 K 线墙，快速人工肉眼筛形态）。
  - 在 K 线图叠加复盘笔记与买卖点标注存档。
  - 增加策略预设的新增、复制、重命名与删除管理界面。

---

## 5. 二期 TODO：机器学习因子排序管线 (`MLModelTrainer` & `LGBMRanker`)

在现有 `FactorEngine` 五大类 OHLCV 因子（及可选 `valuation` / `commodity` 时点特征）与 `PortfolioBacktester` 基础上，二期可扩展完整的机器学习多因子排序流水线，且严格遵守 **`AGENTS.md` 零未来函数隔离原则**：

1. **特征矩阵输入 (`FactorEngine`)**：
   - 直接调用 `FactorEngine.compute_all(bars_df, stocks_df, context=context)` 一键生成无未来函数的百维级因子宽表；
   - 如需加速重复训练实验，可新增可选 `data/factors/features.parquet` 缓存导出命令（与原始 `bars.parquet` 物理隔离，可随时全量重建）。
2. **标签构造 (`src/quant4me/ml/label_builder.py`，严格隔离于训练/评估层)**：
   - 仅允许在离线训练与评估层使用 `shift(-k)` 计算前瞻窗口表现，严禁反向导入 `strategies/` 或 `factors/`；
   - 构造「**爆发力综合评分（Explosive Power Score）**」：综合未来 `T+1 ~ T+N` 窗口内的最大冲高收益、期末持有收益与最大回撤惩罚；
   - 按每个 `trade_date` 横截面将连续评分离散化为 `N_BINS`（如 5 档或 10 档整数等级标签），消除大盘牛熊切换带来的收益均值漂移。
3. **时间滚动训练与评估 (`src/quant4me/ml/trainer.py`)**：
   - 采用严格的 **Walk-Forward 时间滚动切分**（`Train / Valid / Embargo / Test`，中间留出至少 `N` 个交易日隔离带防止跨期标签泄露）；
   - 使用 `LGBMRanker` / `XGBRanker`（`lambdarank` 目标函数，以每日截面股票数量作为 `group`），输出样本外 `IC`、`RankIC`、`ICIR`、分层收益单调性与特征重要性分布，并将训练好的模型权重与特征签名持久化至 `data/models/`。
4. **无缝策略推理与组合回测 (`src/quant4me/strategies/ml_ranker.py`)**：
   - 实现继承 `BaseStrategy` 并标注 `@register_strategy` 的 `MLRankerStrategy`；
   - 盘后选股或回测时，调用 `FactorEngine` 实时计算当期横截面特征、加载模型推理输出预测得分至标准 `score` 列，自动复用现有 `ScreeningService`（按 `score` 降序展示）、`SignalEvaluator` 与 `PortfolioBacktester`（每日按 `score` 降序买入 Top-K 持仓并评估净值曲线与夏普比率）。
