"""Fetching from addresses that lead wherever someone else likes."""

import gzip
import socket

import httpx
import pytest

from app.core.external_fetch import ResponseRefusedError, fetch_external
from app.core.url_safety import UrlSafetyError


@pytest.fixture(autouse=True)
def public_names(monkeypatch):
    def resolve(host, *args, **kwargs):
        return [(0, 0, 0, 0, ("93.184.215.14", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)


async def _fetch(url: str = "https://a.test/") -> bytes:
    return await fetch_external(url, max_bytes=100, timeout=5)


async def test_follows_redirects_without_reading_them(respx_mock):
    async def endless():
        yield b"x" * 10
        raise AssertionError("read the body of a redirect")

    respx_mock.get("https://a.test/").mock(
        return_value=httpx.Response(302, headers={"location": "/b"}, content=endless())
    )
    last = respx_mock.get("https://a.test/b").respond(content=b"paper")
    assert await _fetch() == b"paper"
    assert last.calls.last.request.headers["accept-encoding"] == "identity"


async def test_refuses_internal_addresses_on_the_way(respx_mock):
    for inside in ("http://10.0.0.1/", "http://100.100.100.200/", "file:///etc/passwd"):
        respx_mock.get("https://a.test/").respond(302, headers={"location": inside})
        with pytest.raises((UrlSafetyError, httpx.HTTPError)):
            await _fetch()


async def test_refuses_what_is_too_large_or_packed(respx_mock):
    page = respx_mock.get("https://a.test/")
    page.respond(content=b"x" * 101)
    with pytest.raises(ResponseRefusedError):
        await _fetch()
    page.respond(
        content=gzip.compress(b"x" * 10**6), headers={"content-encoding": "gzip"}
    )
    with pytest.raises(ResponseRefusedError):
        await _fetch()


async def test_gives_up_on_loops_and_errors(respx_mock):
    respx_mock.get("https://a.test/").respond(302, headers={"location": "/"})
    with pytest.raises(httpx.TooManyRedirects):
        await _fetch()
    respx_mock.get("https://gone.test/").respond(404)
    with pytest.raises(httpx.HTTPStatusError):
        await _fetch("https://gone.test/")
