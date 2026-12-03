"""兼容环境代理并规避 Linux/WSL2 IPv6 超时的异步 HTTP 客户端工厂 / Async HTTP client factory respecting env proxies and avoiding Linux/WSL2 IPv6 timeouts."""

from __future__ import annotations

import os
import sys

import httpx

_PROXY_ENV_KEYS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)


def create_ipv4_client(
    headers: dict[str, str] | None = None,
    timeout: float = 8.0,
) -> httpx.AsyncClient:
    """创建支持环境变量代理并避免 Linux/WSL2 下 IPv6 超时的 AsyncClient / Create an AsyncClient that respects env proxies and avoids WSL2 IPv6 timeouts on Linux."""
    has_proxy = any(os.environ.get(key) for key in _PROXY_ENV_KEYS)
    if has_proxy:
        return httpx.AsyncClient(
            headers=headers,
            timeout=timeout,
            follow_redirects=True,
        )

    transport_kwargs: dict[str, object] = {"retries": 2}
    if sys.platform.startswith("linux"):
        transport_kwargs["local_address"] = "0.0.0.0"
    transport = httpx.AsyncHTTPTransport(**transport_kwargs)
    return httpx.AsyncClient(
        transport=transport,
        headers=headers,
        timeout=timeout,
        follow_redirects=True,
    )
