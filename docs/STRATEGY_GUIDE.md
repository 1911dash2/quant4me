# 选股策略开发实战指南 (Strategy Development Guide)

`quant4me` 采用 **「YAML 参数预设 + Python 向量化算子插件」** 双模策略体系，兼顾日常快速调参与复杂形态自由研发。

---

## 1. 开发模式选择建议

| 场景需求 | 推荐模式 | 改动范围 |
| :--- | :--- | :--- |
| 调整放量倍数（如 2 倍改 2.5 倍）、调整 `T+k` 天数、切换量能口径（手数/成交额/换手率）、开关 ST/板块过滤、组合已有锚点约束 | **模式一：YAML 预设配置**（或直接 Web 界面调参保存） | 仅在 `configs/strategies/` 新增或修改 `.yaml` 文件，**零 Python 代码** |
| 引入新的技术指标组合、全新K线形态（如首板涨停锚点+回调反包、均线多头排列、突破N日新高） | **模式二：Python 策略插件** | 在 `src/quant4me/strategies/` 新增一个 `.py` 文件，系统**自动发现注册**，无需改框架代码 |

---

## 2. 模式一：零代码 YAML 预设配置（含实战用例）

每一个 `.yaml` 文件放置在 `configs/strategies/` 目录下，即可自动出现在前端「策略与预设模板」下拉框与 CLI `--preset` 参数中。

### 预设结构说明

```yaml
preset_name: my_preset          # 预设标识（建议与文件名一致）
strategy_id: volume_surge       # 绑定的底层 Python 策略 ID
name: 我的策略显示名称            # 前端下拉框展示名
description: 策略用途简短说明
universe:                       # 股票池前置过滤器
  exclude_suspended: true       # 默认 true：剔除停牌/零量
  exclude_st: false             # 默认 false：包含 ST/*ST
  min_listed_days: 0            # 默认 0：包含次新股（如设 60 可剔除新股）
  boards:                       # 扫描板块范围
    - sh_main                   # 沪市主板 (60xxxx)
    - sz_main                   # 深市主板 (00xxxx)
    - chinext                   # 创业板 (300/301xxx)
    - star                      # 科创板 (688/689xxx)
    - bse                       # 北交所 (8/4/92xxxx)
params:                         # 传给对应策略 ParamModel 的参数字典
  ...
```

### 用例 A：默认全 A 股「T+1 放量 2 倍 OR T+2 放量 3 倍」

文件位于 [configs/strategies/volume_surge.yaml](../configs/strategies/volume_surge.yaml)：

```yaml
preset_name: volume_surge
strategy_id: volume_surge
name: 多窗口倍量选股 (T+1 2倍 / T+2 3倍)
universe:
  exclude_suspended: true
  exclude_st: false
  min_listed_days: 0
  boards: [sh_main, sz_main, chinext, star, bse]
params:
  metric: volume                # volume=原始成交手数, amount=成交额, turnover=换手率
  combine_mode: or
  rules:
    - offset: 1
      min_ratio: 2.0
      enabled: true
    - offset: 2
      min_ratio: 3.0
      enabled: true
  anchor_enabled: false
```

### 用例 B：进阶变体「双创板缩量回踩锚点 + 次日 2.5 倍放量阳线」

无需写任何 Python 代码，只需新建 `configs/strategies/chinext_shrink_surge.yaml`：

```yaml
preset_name: chinext_shrink_surge
strategy_id: volume_surge
name: 双创板缩量回踩 + 次日2.5倍放量阳线
description: 仅扫描创业板与科创板（剔除次新与ST），要求锚点日 T 缩量至5日均量70%以内，次日放量2.5倍且上涨>=2%。
universe:
  exclude_suspended: true
  exclude_st: true
  min_listed_days: 60
  boards: [chinext, star]
params:
  metric: amount                # 改用成交额对比（真金白银）
  combine_mode: or
  rules:
    - offset: 1
      min_ratio: 2.5
      enabled: true
  anchor_enabled: true          # 开启基准日 T 约束
  anchor_max_vol_to_ma5: 0.7    # T日缩量 <= 0.7倍 5日均量
  anchor_max_pct_chg: 1.5       # T日为小阴小阳或调整日
  trigger_min_pct_chg: 2.0      # 触发日涨幅 >= 2%
```

保存后直接运行：

```bash
.venv/bin/quant4me screen --preset chinext_shrink_surge
.venv/bin/quant4me evaluate --preset chinext_shrink_surge
```

---

## 3. 模式二：编写全新 Python 策略插件

框架通过 `pkgutil` 自动扫描 `src/quant4me/strategies/` 下所有非下划线开头的模块。**多人协作时，每人新建一个独立 `.py` 文件即可，无需修改 `registry.py`，零 Git 冲突！**

### 3.1 核心契约与内置算子速查

1. **继承 `BaseStrategy` 并使用 `@register_strategy`**：
   - 定义类属性：`strategy_id`、`display_name`、`description`、`ParamModel`。
   - `ParamModel` 继承自 `pydantic.BaseModel`，字段的 `description` 会自动生成 Web 页面的表单标签。
2. **输入与输出契约**：
   - `scan_signals_df(self, bars_df, stocks_df, params, universe) -> pl.DataFrame`
   - 必须返回包含以下列名的 `Polars DataFrame`：
     `symbol`, `code`, `name`, `board`, `is_st`, `trade_date`, `close`, `pct_chg`, `volume`, `amount`, `turnover`, `matched_rule`, `anchor_date`, `offset_days`, `anchor_volume`, `trigger_volume`, `volume_ratio`。
3. **内置可复用工具函数**：
   - `attach_stock_meta(bars_df, stocks_df)`：挂载股票名称、板块、ST、上市日期。
   - `apply_universe_filter(df, universe)`：执行板块/ST/最小上市天数过滤。
   - `with_volume_ma(df, metric="volume", windows=(5, 10, 20))`：生成 `{metric}_ma{w}` 列。
   - `volume_to_ma_expr(metric, window)`：返回当前量能与均量的比值表达式。
   - `with_price_ma(df, windows=(5, 10, 20, 60))`：生成收盘均线 `ma5/10/20/60`。
   - `amplitude_pct_expr()`：返回当日振幅百分比表达式 `(high - low) / pre_close * 100`。
   - `evaluate_anchor_followup(...)`：核心时序窗口算子——自动跳过停牌日，检验“锚点日 `T` 满足 `anchor_expr`，且 `T+k` 满足放量规则与 `trigger_expr`”，自动填充上述全部必需输出列！

### 3.2 完整端到端开发用例：首板涨停锚点 + 调整后倍量反包

假设你想实现一个全新策略：**先定位曾经涨停（`pct_chg >= 9.5%`）的基准日 `T`，随后在 `T+2 ~ T+5` 天内，某天收盘创基准日以来新强且成交量达到基准日的 `1.5` 倍以上（或保持高量能启动）。**

#### 第 1 步：新建策略插件 `src/quant4me/strategies/limit_up_surge.py`

```python
from __future__ import annotations

from typing import Literal

import polars as pl
from pydantic import BaseModel, Field

from quant4me.core.models import UniverseConfig
from quant4me.factors.price import with_price_ma
from quant4me.factors.window import FollowupRuleSpec, evaluate_anchor_followup
from quant4me.strategies.base import BaseStrategy
from quant4me.strategies.registry import register_strategy
from quant4me.universe.filter import apply_universe_filter, attach_stock_meta


class LimitUpSurgeParams(BaseModel):
    metric: Literal["volume", "amount", "turnover"] = Field(
        default="volume", description="量能对比口径"
    )
    anchor_min_pct_chg: float = Field(
        default=9.5, ge=5.0, le=30.0, description="锚点日 T 最小涨幅(%)，默认9.5识别主板涨停"
    )
    min_offset_days: int = Field(
        default=2, ge=1, le=10, description="最小观察偏移天数"
    )
    max_offset_days: int = Field(
        default=5, ge=1, le=15, description="最大观察偏移天数"
    )
    min_surge_ratio: float = Field(
        default=1.5, gt=0.0, description="反包日相对涨停日 T 的量能倍数"
    )
    trigger_min_pct_chg: float = Field(
        default=3.0, description="反包触发日最小涨幅(%)"
    )
    require_above_ma10: bool = Field(
        default=True, description="触发日收盘需站在10日均线上方"
    )


@register_strategy
class LimitUpSurgeStrategy(BaseStrategy):
    strategy_id = "limit_up_surge"
    display_name = "涨停锚点 + 二次放量反包"
    description = "以大涨/涨停日为锚点 T，在 T+2 ~ T+5 窗口内捕捉二次放量走强信号。"
    ParamModel = LimitUpSurgeParams

    def scan_signals_df(
        self,
        bars_df: pl.DataFrame,
        stocks_df: pl.DataFrame,
        params: LimitUpSurgeParams,
        universe: UniverseConfig,
    ) -> pl.DataFrame:
        if bars_df.is_empty():
            return bars_df

        df = attach_stock_meta(bars_df, stocks_df)
        df = apply_universe_filter(df, universe)
        if df.is_empty():
            return df

        df = df.sort(["symbol", "trade_date"])
        df = with_price_ma(df, windows=(10,))

        # 1. 定义锚点日 T 条件：当日大涨/涨停
        anchor_expr = pl.col("pct_chg") >= params.anchor_min_pct_chg

        # 2. 定义触发日条件：二次走强且站上均线
        trigger_expr = pl.col("pct_chg") >= params.trigger_min_pct_chg
        if params.require_above_ma10:
            trigger_expr = (
                trigger_expr
                & pl.col("ma10").is_not_null()
                & (pl.col("close") >= pl.col("ma10"))
            )

        # 3. 构造 T+min ~ T+max 观察窗口规则列表
        start_k = min(params.min_offset_days, params.max_offset_days)
        end_k = max(params.min_offset_days, params.max_offset_days)
        rules = [
            FollowupRuleSpec(offset=k, min_ratio=params.min_surge_ratio)
            for k in range(start_k, end_k + 1)
        ]

        # 4. 调用统一向量化窗口算子（自动跳过停牌、输出锚点追溯字段）
        return evaluate_anchor_followup(
            df=df,
            anchor_expr=anchor_expr,
            rules=rules,
            metric=params.metric,
            combine_mode="or",
            trigger_expr=trigger_expr,
            exclude_suspended=universe.exclude_suspended,
        )
```

#### 第 2 步：添加默认 YAML 预设 `configs/strategies/limit_up_surge.yaml`

```yaml
preset_name: limit_up_surge
strategy_id: limit_up_surge
name: 涨停锚点 + 二次放量反包
description: 锚点日 T 涨幅 >= 9.5%，在 T+2 至 T+5 内出现 >= 1.5倍量且涨幅 >= 3%。
universe:
  exclude_suspended: true
  exclude_st: true
  min_listed_days: 30
  boards: [sh_main, sz_main, chinext, star]
params:
  metric: volume
  anchor_min_pct_chg: 9.5
  min_offset_days: 2
  max_offset_days: 5
  min_surge_ratio: 1.5
  trigger_min_pct_chg: 3.0
  require_above_ma10: true
```

#### 第 3 步：编写单元测试 `tests/test_limit_up_surge.py`

```python
import datetime as dt
import polars as pl
from quant4me.core.models import UniverseConfig
from quant4me.strategies.registry import get_strategy_cls


def test_limit_up_surge_hits_on_t_plus_3():
    cls = get_strategy_cls("limit_up_surge")
    strategy = cls()
    params = cls.ParamModel(require_above_ma10=False)
    # 构造 T(涨停 10%, vol=1000) -> T+1(缩量) -> T+2(缩量) -> T+3(涨幅4.5%, vol=1800)
    dates = [dt.date(2026, 11, d) for d in (16, 17, 18, 19)]
    pcts = [10.0, -2.0, -1.0, 4.5]
    vols = [1000.0, 600.0, 500.0, 1800.0]
    bars = pl.DataFrame(
        [
            {
                "symbol": "000001.SZ", "trade_date": d, "open": 10.0, "high": 11.0,
                "low": 9.8, "close": 10.5, "pre_close": 10.0, "pct_chg": p,
                "volume": v, "amount": v * 1000.0, "turnover": 2.0,
                "adj_factor": 1.0, "is_suspended": False,
            }
            for d, p, v in zip(dates, pcts, vols)
        ]
    )
    stocks = pl.DataFrame([{"symbol": "000001.SZ", "code": "000001", "name": "平安银行", "board": "sz_main", "list_date": "1991-04-03", "is_st": False}])
    hits = strategy.scan_signals_df(bars, stocks, params, UniverseConfig())
    assert hits.height == 1
    assert hits["trade_date"][0] == dt.date(2026, 11, 19)
    assert int(hits["offset_days"][0]) == 3
```

完成后重启 `./scripts/start.sh`，Web 看板、CLI 和历史评估器都会**自动出现该新策略**并自动渲染调参表单！

---

## 4. 策略研发防坑自检清单

1. **严禁使用未来函数**：在 `scan_signals_df` 中**绝对禁止**使用负偏移（如 `shift(-1)` 或全序列 `.max()`）。未来收益仅由 `SignalEvaluator` 在外层计算。
2. **分组滚动必须先排序**：所有 `.over("symbol")` 的 `shift` / `rolling_mean` 之前，务必先执行 `.sort(["symbol", "trade_date"])`。
3. **除零与停牌保护**：使用 `pl.when(denom > 0).then(...).otherwise(None)` 处理分母；若不调用 `evaluate_anchor_followup` 而自写窗口逻辑，必须显式过滤停牌零量行。
4. **先单测再全历史评估**：新策略写完后先跑 `.venv/bin/pytest -v`，再用 `.venv/bin/quant4me evaluate --preset <name>` 检查信号数量是否过稀或过密、胜率是否受个别极端值影响。
