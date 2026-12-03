# 选股策略开发实战指南 (Strategy Development Guide)

`quant4me` 采用 **「Python 向量化算子插件 + WebUI 参数预设（DuckDB 持久化）」** 策略体系，兼顾日常快速调参回测与复杂形态自由研发。

---

## 1. 开发模式选择建议

| 场景需求 | 推荐模式 | 改动范围 |
| :--- | :--- | :--- |
| 调整放量倍数（如 2 倍改 2.5 倍）、调整 `T+k` 天数、切换量能口径（手数/成交额/换手率）、开关 ST/板块过滤、组合已有锚点约束 | **模式一：WebUI 参数框调参 & 另存预设** | 直接在选股工作台或历史信号统计页调参、运行回测并点击「保存 / 另存」，**零代码**持久化到 DuckDB |
| 引入新的技术指标组合、全新K线形态（如首板涨停锚点+回调反包、均线多头排列、突破N日新高） | **模式二：Python 策略插件** | 在 `src/quant4me/strategies/` 新增 1 个 `.py` 文件，系统**自动发现注册、自动初始化默认预设并渲染 WebUI 表单** |

---

## 2. 模式一：WebUI 零代码调参与预设管理

系统启动或调用 `/api/strategies` 时，会自动根据所有已注册 Python 策略的 `ParamModel` 与 `UniverseConfig` 在 DuckDB（`strategy_presets` 表）初始化默认预设：

1. 在「选股工作台」或「历史信号统计（回测）」左侧参数面板直接修改指标倍数、窗口偏移 `T+k`、板块过滤与 ST/次新股条件。
2. 在回测页点击**「立即运行回测」**，无需切换页面即可对比不同参数的 `T+1 / T+3 / T+5 / T+10` 胜率与平均收益。
3. 调优满意后点击**「保存」**覆盖当前预设，或点击**「另存」**生成新的自定义预设（可在 CLI 中通过 `--preset <preset_name>` 复用；自定义预设支持一键**「删除」**）。

---

## 3. 模式二：编写全新 Python 策略插件

框架通过 `pkgutil` 自动扫描 `src/quant4me/strategies/` 下所有非下划线开头的模块。**多人协作时，每人新建一个独立 `.py` 文件即可，无需修改 `registry.py`，零 Git 冲突！**

### 3.1 核心契约与内置算子速查

1. **继承 `BaseStrategy` 并使用 `@register_strategy`**：
   - 定义类属性：`strategy_id`、`display_name`、`description`、`ParamModel`。
   - `ParamModel` 继承自 `pydantic.BaseModel`，字段的 `description` 会自动生成 Web 页面的表单标签。
2. **输入与输出契约**：
   - `scan_signals_df(self, bars_df, stocks_df, params, universe) -> pl.DataFrame`（如需跨资产/化工景气因子，可声明第 5 个可选参数 `context: StrategyContext | None = None`，由引擎统一注入）
   - 必须返回包含以下核心列名的 `Polars DataFrame`：
     `symbol`, `code`, `name`, `board`, `is_st`, `trade_date`, `close`, `pct_chg`, `volume`, `amount`, `turnover`, `matched_rule`。
   - 可选量能窗口列（非量能策略如 `chem_cycle_resonance` 可省略，由 `BaseStrategy.run_scan` 自动兜底补默认）：
     `anchor_date`, `offset_days`, `anchor_volume`, `trigger_volume`, `volume_ratio`, `score`（可选综合评分，提供后选股工作台与组合回测均优先按 `score` 降序排列）。
3. **内置可复用工具函数与 `FactorEngine` 多维因子引擎**：
   - **`FactorEngine.compute(bars_df, stocks_df, groups=("technical", "candlestick", ...), context=context, adjust_prices=(universe.period == "day"))`**：支持按组按需极速计算五大类 OHLCV 衍生因子（`technical`、`candlestick`、`sentiment`、`timeseries`、`transforms`）及可选 `valuation` / `commodity` 特征；内置「前复权算跨日技术/时序指标、原始价算精确涨跌停」双轨保护及单股切片全市场情绪缓存读取；调用 `FactorEngine.compute_all(...)` 可一键产出完整因子宽表。
   - `attach_stock_meta(bars_df, stocks_df)`：挂载股票名称、板块、ST、上市日期。
   - `apply_universe_filter(df, universe)`：执行板块/ST/最小上市天数过滤。
   - `with_volume_ma(df, metric="volume", windows=(5, 10, 20))`：生成 `{metric}_ma{w}` 列。
   - `volume_to_ma_expr(metric, window)`：返回当前量能与均量的比值表达式。
   - `with_price_ma(df, windows=(5, 10, 20, 60))`：生成收盘均线 `ma5/10/20/60`。
   - `amplitude_pct_expr()`：返回当日振幅百分比表达式 `(high - low) / pre_close * 100`。
   - `evaluate_anchor_followup(...)`：核心时序窗口算子——自动跳过停牌日，检验“锚点日 `T` 满足 `anchor_expr`，且 `T+k` 满足放量规则与 `trigger_expr`”，自动填充上述全部必需输出列！
   - `attach_commodity_features_asof(...)`（`quant4me.factors.commodity`）：使用严格向后 `join_asof` 将关联大宗商品的区间涨跌幅与 1 年分位数对齐到每个股票交易日，零未来函数。

### 3.1.1 `FactorEngine` 五大类因子速查与调用方式

当需要编写突破、回踩、多因子打分等非纯放量策略时，推荐直接调用 `FactorEngine.compute(...)`（或 `FactorEngine.compute_all(...)` 获取全量宽表）：

| 分组名 (`groups`) | 核心产出字段示例 | 说明与复权口径 |
| :--- | :--- | :--- |
| `technical` | `qfq_open/high/low/close`、`ma5/10/20/60/120`、`ema12/26`、`macd_dif/dea/hist`、`rsi_6/14`、`kdj_k/d/j`、`boll_mid/upper/lower/width/pct_b`、`atr_14`、`atr_pct_14`、`adx_14`、`cci_14`、`wr_14`、`mfi_14`、`obv_norm_20`、`vwap_bias_pct` | 自动基于 `adj_factor` 折算前复权计算跨日指标（若已由多周期重采样为前复权，传 `adjust_prices=(universe.period == "day")` 避免二次折算） |
| `candlestick` | `is_limit_up`、`is_limit_down`、`is_fried_board`（炸板）、`limit_up_streak`（连板数）、`body_ratio`、`upper/lower_shadow_ratio`、`is_doji`、`is_hammer`、`is_bullish_engulfing`、`is_morning_star`、`is_bullish_reversal`（反包阳）、`gap_up_pct`、`breakout_high_20d/60d` | **双轨计算**：涨跌停与炸板按**原始不复权价 + 分板块规则**精确判定；形态与突破按前复权价计算 |
| `sentiment` | `mkt_adv_ratio`（上涨占比%）、`mkt_adr`、`mkt_limit_up_cnt`、`mkt_limit_down_cnt`、`mkt_fried_rate`、`mkt_max_streak`、`mkt_above_ma20_pct`、`mkt_amount_ratio_5d/20d`、`excess_ret_1d` | 全市场每日横截面情绪；若传入 `context`，单股切片看盘/回测会自动读取缓存的全市场情绪防失真 |
| `timeseries` | `ret_3d/5d/10d/20d/60d`、`drawdown_20d/60d`、`volatility_10d/20d`、`ret_skew_20d`、`ret_kurt_20d`、`corr_close_vol_20d`（量价相关）、`turnover_ma5/20/cv20`、`amihud_20d` | 统计时序特征与流动性特征 |
| `transforms` | `bias_5/20/60`、`ma20_slope5`、`macd_hist_diff1`、`vol_ratio_5/20`、`close_pctile_60`、`ret_20d_cs_rank`、`volatility_20d_cs_rank`、`turnover_ma5_cs_rank` | 派生斜率、乖离率、时序分位及同日横截面百分位排名 |

**策略内调用示例**（更多实战可参考内置插件 `src/quant4me/strategies/boll_squeeze_breakout.py` 与 `pullback_resonance.py`）：

```python
from quant4me.factors.engine import FactorEngine

df = FactorEngine.compute(
    bars_df=df,
    stocks_df=None,  # 已在前方 attach_stock_meta 时传 None 即可
    groups=("technical", "candlestick", "sentiment", "transforms"),
    context=context,
    adjust_prices=(universe.period == "day"),
    exclude_suspended=universe.exclude_suspended,
)
# 直接使用产出列过滤并写入综合打分 score（选股列表与组合回测将按 score 降序优先录取）
hits = df.filter(
    (pl.col("qfq_close") > pl.col("boll_upper"))
    & (pl.col("adx_14") >= 18.0)
    & (~pl.col("is_fried_board"))
).with_columns(
    (pl.col("vol_ratio_5") * 20.0 + pl.col("adx_14")).round(2).alias("score")
)
```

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

#### 第 2 步：编写单元测试 `tests/test_limit_up_surge.py`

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
5. **策略工坊实验与吸收**：通过 Web「策略工坊」或 `quant4me lab generate` 产出的策略会保存为 `lab_strategies/<id>.json` 与独立 `<id>.py`；回测验证有效后，可在页面点击「吸收进主模块」或执行 `quant4me lab promote <id>` 将其合入 `src/quant4me/strategies/`。
