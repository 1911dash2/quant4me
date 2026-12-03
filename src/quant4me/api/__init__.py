"""
Web API 接口包 / Web API package.

导出 FastAPI 应用实例与工厂函数 / Re-exports the FastAPI application instance and factory function.
"""

from quant4me.api.app import app, create_app

__all__ = ["app", "create_app"]
