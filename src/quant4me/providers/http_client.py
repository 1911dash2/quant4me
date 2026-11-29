from __future__ import annotations

import httpx


def create_ipv4_client(
    headers: dict[str, str] | None = None,
    timeout: float = 8.0,
) -> httpx.AsyncClient:
    """Create an AsyncClient pinned to IPv4 (0.0.0.0) to avoid WSL2 IPv6 ConnectTimeout."""
    transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=1)
    return httpx.AsyncClient(transport=transport, headers=headers, timeout=timeout)
