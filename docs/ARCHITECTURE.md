# quant4me 架构设计说明

## 1. 分层依赖原则（严格单向依赖）

```text
core -> storage / providers -> universe / factors -> strategies -> evaluator / pipelines -> api / cli -> web
```

- **L1 数据接入防腐层 (`quant4me.providers`)**：定义 `DataProvider` 抽象接口。内置 `SeedDataProvider`（0等待全市场演示数据）、`TencentProvider`（高并发日K线）、`EastmoneyProvider`（全市场股票列表与换手率）、`BaoStockProvider`（历史兜底），由 `CompositeProvider` 统一路由与自动降级。
- **L2 本地嵌入式数仓 (`quant4me.storage`)**：基于 **DuckDB + Parquet**，零后台进程、零运维。存储**原始不复权行情 + 复权因子**，在查询 K 线时按需动态计算前复权（避免每次除权分红重刷全量历史）。
- **L3 因子与时序算子层 (`quant4me.factors`)**：基于 Polars 实现列式向量化计算，核心算子 `evaluate_anchor_followup` 支持通用「锚点事件日 `T` + 观察窗口 `T+k`」模式，自动跳过停牌日对齐交易日历。
- **L4 股票池与策略插件层 (`quant4me.universe`, `quant4me.strategies`)**：
  - 默认 `UniverseConfig` 覆盖全 A 股（沪深主板、创业板、科创板、北交所、ST、次新股），仅默认开启 `exclude_suspended=True`。
  - 通过 `@register_strategy` 注册新策略，自动向前端暴露 Pydantic JSON Schema 生成可视化表单，并支持 YAML 预设双模驱动。
- **L5 编排与信号评估 (`quant4me.pipelines`, `quant4me.evaluator`)**：
  - `DataSyncService` 支持 Seed、按代码同步、小批量样本同步与可暂停/断点续传的渐进补数。
  - `SignalEvaluator` 与选股引擎共享同一套向量化扫描逻辑，消除“回测与实盘选股不一致”。
- **L6 服务与交互层 (`quant4me.api`, `quant4me.cli`, `web/`)**：FastAPI + React + ECharts 本地看板与 CLI。

## 2. 如何新增一个自定义策略

1. 在 `src/quant4me/strategies/` 下新建文件（如 `my_strategy.py`），继承 `BaseStrategy` 并加上 `@register_strategy` 装饰器。
2. 定义 Pydantic 参数模型 `ParamModel`，字段 `description` 会自动显示在前端参数面板中。
3. 在 `src/quant4me/strategies/registry.py` 中导入新模块（或在 `__init__.py` 自动发现），并在 `configs/strategies/` 添加对应 `.yaml` 预设即可。
