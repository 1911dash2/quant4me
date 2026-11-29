from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, ClassVar

import polars as pl
from pydantic import BaseModel

from quant4me.core.models import UniverseConfig


class BaseStrategy(ABC):
    """Base plugin class for composable vectorized A-share strategies."""

    strategy_id: ClassVar[str]
    display_name: ClassVar[str]
    description: ClassVar[str]
    ParamModel: ClassVar[type[BaseModel]]

    @classmethod
    def default_params(cls) -> dict[str, Any]:
        return cls.ParamModel().model_dump()

    @classmethod
    def param_schema(cls) -> dict[str, Any]:
        return cls.ParamModel.model_json_schema()

    @abstractmethod
    def scan_signals_df(
        self,
        bars_df: pl.DataFrame,
        stocks_df: pl.DataFrame,
        params: BaseModel,
        universe: UniverseConfig,
    ) -> pl.DataFrame:
        """Return a Polars DataFrame containing all signal hits across the provided bars.

        Required output columns:
          symbol, code, name, board, is_st, trade_date, close, pct_chg,
          volume, amount, turnover, matched_rule, anchor_date, offset_days,
          anchor_volume, trigger_volume, volume_ratio
        """
