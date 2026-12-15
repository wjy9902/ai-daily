"""URL policy, HTTP response buffering and safe source diagnostics."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

import httpx

from ai_daily.models import RawItem, SourceConfig


class SourceCollectionError(RuntimeError):
    pass


def _normalized_host(value: str) -> str:
    host = (urlsplit(value).hostname or "").lower()
    return host.removeprefix("www.")


def _article_url_allowed(source: SourceConfig, item: RawItem) -> bool:
    if source.kind == "huggingface_models":
        path_parts = [part for part in urlsplit(str(item.url)).path.split("/") if part]
        return (
            item.source == source.name
            and _normalized_host(str(item.url)) == _normalized_host(str(source.url))
            and len(path_parts) == 2
            and path_parts[0] == source.namespace
        )
    if source.kind not in {"rss", "html_index"}:
        return False
    item_parts = urlsplit(str(item.url))
    return (
        item.source == source.name
        and item_parts.scheme == "https"
        and _normalized_host(str(item.url)) == _normalized_host(str(source.url))
    )


def _buffered_response(response: httpx.Response, content: bytes) -> httpx.Response:
    consumed_headers = {"content-encoding", "content-length", "transfer-encoding"}
    headers = [
        (name, value)
        for name, value in response.headers.multi_items()
        if name.lower() not in consumed_headers
    ]
    return httpx.Response(
        status_code=response.status_code,
        headers=headers,
        content=content,
        request=response.request,
        extensions=response.extensions,
    )


def _total_timeout(request: httpx.Request) -> float | None:
    settings = request.extensions.get("timeout")
    if not isinstance(settings, dict):
        return None
    value = settings.get("read")
    return float(value) if isinstance(value, int | float) else None


def _validate_request_url(value: str, allowed_origin: tuple[str, str, int]) -> None:
    parts = urlsplit(value)
    if parts.username or parts.password:
        raise SourceCollectionError("source URL cannot contain credentials")
    if _origin(value) != allowed_origin or parts.scheme.lower() != "https":
        raise SourceCollectionError("source redirect left its configured HTTPS origin")
    host = parts.hostname or ""
    if host == "localhost" or host.endswith(".localhost"):
        raise SourceCollectionError("source URL cannot target localhost")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return
    if not address.is_global:
        raise SourceCollectionError("source URL cannot target a non-public address")


async def _validate_public_dns(value: str) -> None:
    parts = urlsplit(value)
    host = parts.hostname or ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        port = parts.port or 443
        records = await asyncio.to_thread(
            socket.getaddrinfo,
            host,
            port,
            type=socket.SOCK_STREAM,
        )
        addresses = {ipaddress.ip_address(record[4][0]) for record in records}
        if not addresses or any(not value.is_global for value in addresses):
            raise SourceCollectionError(
                "source hostname resolved to a non-public address"
            ) from None
        return
    if not address.is_global:
        raise SourceCollectionError("source URL cannot target a non-public address")


def _origin(value: str) -> tuple[str, str, int]:
    parts = urlsplit(value)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return parts.scheme.lower(), (parts.hostname or "").lower(), port


def source_error_detail(error: Exception, timeout: float) -> str | None:
    """Only publish fixed collector messages. HTTP exception text can include secrets."""
    if isinstance(error, SourceCollectionError):
        return str(error)
    if isinstance(error, httpx.HTTPStatusError):
        return f"HTTP {error.response.status_code}"
    if isinstance(error, TimeoutError | httpx.TimeoutException):
        return f"request timed out after {timeout:g}s"
    if isinstance(error, socket.gaierror):
        return "DNS resolution failed"
    if isinstance(error, httpx.ConnectError):
        return "connection failed"
    return None
