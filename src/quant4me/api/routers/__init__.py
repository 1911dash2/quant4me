"""
FastAPI 业务子路由包 / FastAPI business sub-routers package.

导出健康/同步、选股评估、个股 K 线、大宗商品与策略工坊五个业务路由器 /
Exports the five domain routers for sync, screening, stocks, commodities, and Strategy Lab.
"""

from quant4me.api.routers.commodities import router as commodities_router
from quant4me.api.routers.lab import router as lab_router
from quant4me.api.routers.screening import router as screening_router
from quant4me.api.routers.stocks import router as stocks_router
from quant4me.api.routers.sync import router as sync_router

__all__ = [
    "commodities_router",
    "lab_router",
    "screening_router",
    "stocks_router",
    "sync_router",
]
