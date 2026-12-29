"""Which addresses POST /v1/pdfs/check-url may fetch."""

import pytest

PDF = {"content-type": "application/pdf"}


async def _check(client, auth_headers, url: str) -> dict:
    response = await client.post(
        "/v1/pdfs/check-url", json={"url": url}, headers=auth_headers
    )
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8000/x.pdf",
        "http://169.254.169.254/latest",
        "http://10.0.0.5/x.pdf",
        "http://[::1]/x.pdf",
    ],
)
async def test_internal_addresses_are_not_fetched(
    client, auth_headers, respx_mock, url
):
    route = respx_mock.route().respond(200, headers=PDF)
    assert (await _check(client, auth_headers, url))["valid"] is False
    assert not route.called


@pytest.mark.parametrize("method", ["HEAD", "GET"])
async def test_a_redirect_to_an_internal_address_is_not_followed(
    client, auth_headers, respx_mock, method
):
    url, inside = "https://93.184.216.34/x.pdf", "http://127.0.0.1:8000/x.pdf"
    respx_mock.head(url).respond(200, headers=PDF)
    respx_mock.route(method=method, url=url).respond(302, headers={"location": inside})
    internal = respx_mock.route(host="127.0.0.1").respond(200, headers=PDF)
    assert (await _check(client, auth_headers, url))["valid"] is False
    assert not internal.called


async def test_a_public_pdf_is_accepted(
    client, auth_headers, respx_mock, sample_pdf_bytes
):
    url = "https://93.184.216.34/x.pdf"
    respx_mock.head(url).respond(200, headers=PDF)
    respx_mock.get(url).respond(
        200,
        headers={**PDF, "access-control-allow-origin": "*"},
        content=sample_pdf_bytes,
    )
    assert (await _check(client, auth_headers, url))["valid"] is True
