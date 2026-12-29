"""Fetching from addresses that a user picked, or that lead wherever others like."""

import asyncio
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager

import httpx

from app.core.url_safety import validate_external_url

_MAX_HOPS = 8


class ResponseRefusedError(httpx.RequestError):
    """The answer is too large, or packed so that its size can't be known."""


@asynccontextmanager
async def open_external(
    client: httpx.AsyncClient, url: str, headers: Mapping[str, str] | None = None
) -> AsyncGenerator[httpx.Response]:
    """GET an address, and check every address it redirects to.

    Read the response in pieces, and stop when there are too many. Redirects are
    followed here because httpx would read each one's whole body on the way.
    """
    request = client.build_request(
        "GET", url, headers={**(headers or {}), "Accept-Encoding": "identity"}
    )
    for _ in range(_MAX_HOPS):
        # Looking up the name takes a while when its server is slow.
        await asyncio.to_thread(validate_external_url, request.url)
        response = await client.send(request, stream=True, follow_redirects=False)
        try:
            if response.next_request is None:
                encoding = response.headers.get("content-encoding", "identity")
                if encoding.lower() != "identity":
                    # A few packed bytes can unpack to gigabytes.
                    raise ResponseRefusedError(f"unexpected encoding: {encoding}")
                yield response
                return
            request = response.next_request
        finally:
            await response.aclose()
    raise httpx.TooManyRedirects("too many redirects", request=request)


async def fetch_external(
    url: str,
    *,
    max_bytes: int,
    timeout: float,
    headers: Mapping[str, str] | None = None,
) -> bytes:
    """The whole body at an address. Raises ``httpx.HTTPStatusError`` if it fails."""
    async with (
        httpx.AsyncClient(timeout=timeout) as client,
        open_external(client, url, headers) as response,
    ):
        response.raise_for_status()
        body = bytearray()
        async for piece in response.aiter_raw():
            body += piece
            if len(body) > max_bytes:
                raise ResponseRefusedError(f"more than {max_bytes} bytes")
        return bytes(body)
