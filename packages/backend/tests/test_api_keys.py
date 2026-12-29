"""Tests for /settings/api-keys: connecting a user's own OpenRouter or OpenCode key.

Pinned here: a key is checked with its provider before it's stored, and a
rejected one is never stored; the check's findings (OpenCode plans, OpenRouter
credit) come back without the key itself; a stored key can be checked again;
and removing a key sends every pick it paid for back to Paperstack.
"""

import pytest
from httpx import AsyncClient

from app.services.key_check_service import KeyCheckUnavailable, KeyRejected, KeyStatus


@pytest.fixture(autouse=True)
def _llm_http_client(monkeypatch):
    from app.main import app

    monkeypatch.setattr(app.state, "llm_http_client", None, raising=False)


@pytest.fixture
def provider_check(monkeypatch):
    """What the provider says about a key; set per test via .answer."""

    class Check:
        answer: KeyStatus | Exception = KeyStatus()
        calls: list[tuple[str, str]] = []

        async def __call__(self, provider, key, client):
            self.calls.append((provider, key))
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

    check = Check()
    check.calls = []
    monkeypatch.setattr("app.api.routes.api_keys.check_key", check)
    return check


async def _connect(client, headers, provider="openrouter", key="sk-test-key-12345"):
    return await client.post(
        "/v1/settings/api-keys",
        json={"provider": provider, "api_key": key},
        headers=headers,
    )


@pytest.mark.asyncio
async def test_connect_checks_the_key_then_stores_it_masked(
    admin_client: AsyncClient, auth_headers, provider_check
):
    provider_check.answer = KeyStatus(is_free_tier=False, limit_remaining=4.2)

    resp = await _connect(admin_client, auth_headers, key="  sk-test-key-12345\n")

    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"] == "openrouter"
    assert data["key_preview"] == "••••2345"
    assert data["verified_at"] is not None
    assert data["limit_remaining"] == 4.2
    # Pasted whitespace isn't part of the key.
    assert provider_check.calls == [("openrouter", "sk-test-key-12345")]

    listed = await admin_client.get("/v1/settings/api-keys", headers=auth_headers)
    assert [k["provider"] for k in listed.json()["keys"]] == ["openrouter"]
    assert "sk-test" not in listed.text


@pytest.mark.asyncio
async def test_an_opencode_key_records_the_plans_it_reaches(
    admin_client: AsyncClient, auth_headers, provider_check
):
    provider_check.answer = KeyStatus(plans=["go"])

    resp = await _connect(admin_client, auth_headers, provider="opencode")

    assert resp.status_code == 200
    assert resp.json()["plans"] == ["go"]


@pytest.mark.asyncio
async def test_a_rejected_key_is_not_stored(
    admin_client: AsyncClient, auth_headers, provider_check
):
    provider_check.answer = KeyRejected("OpenRouter didn't accept this key.")

    resp = await _connect(admin_client, auth_headers)

    assert resp.status_code == 422
    assert resp.json()["detail"] == "OpenRouter didn't accept this key."
    listed = await admin_client.get("/v1/settings/api-keys", headers=auth_headers)
    assert listed.json()["keys"] == []


@pytest.mark.asyncio
async def test_an_unreachable_provider_stores_nothing(
    admin_client: AsyncClient, auth_headers, provider_check
):
    provider_check.answer = KeyCheckUnavailable("OpenRouter didn't answer.")

    resp = await _connect(admin_client, auth_headers)

    assert resp.status_code == 503
    listed = await admin_client.get("/v1/settings/api-keys", headers=auth_headers)
    assert listed.json()["keys"] == []


@pytest.mark.asyncio
async def test_unknown_provider_is_rejected(admin_client: AsyncClient, auth_headers):
    resp = await admin_client.post(
        "/v1/settings/api-keys",
        json={"provider": "gemini", "api_key": "test"},
        headers=auth_headers,
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_connecting_again_replaces_the_key(
    admin_client: AsyncClient, auth_headers, provider_check
):
    await _connect(admin_client, auth_headers, key="old-key-aaaa")
    resp = await _connect(admin_client, auth_headers, key="new-key-bbbb")

    assert resp.status_code == 200
    listed = await admin_client.get("/v1/settings/api-keys", headers=auth_headers)
    assert [k["key_preview"] for k in listed.json()["keys"]] == ["••••bbbb"]


@pytest.mark.asyncio
async def test_check_again_updates_the_plans(
    admin_client: AsyncClient, auth_headers, provider_check
):
    provider_check.answer = KeyStatus(plans=["go"])
    await _connect(admin_client, auth_headers, provider="opencode", key="oc-key-1234")

    provider_check.answer = KeyStatus(plans=["go", "zen"])
    resp = await admin_client.post(
        "/v1/settings/api-keys/opencode/check", headers=auth_headers
    )

    assert resp.status_code == 200
    assert resp.json()["plans"] == ["go", "zen"]
    # The stored key is what gets checked, not anything the client sent.
    assert provider_check.calls[-1] == ("opencode", "oc-key-1234")


@pytest.mark.asyncio
async def test_check_again_without_a_key_is_404(
    admin_client: AsyncClient, auth_headers, provider_check
):
    resp = await admin_client.post(
        "/v1/settings/api-keys/openrouter/check", headers=auth_headers
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_removing_a_key_sends_its_picks_back_to_paperstack(
    admin_client: AsyncClient, auth_headers, provider_check
):
    provider_check.answer = KeyStatus(plans=["go", "zen"])
    await _connect(admin_client, auth_headers, provider="opencode")
    provider_check.answer = KeyStatus()
    await _connect(admin_client, auth_headers, provider="openrouter")
    prefs = await admin_client.patch(
        "/v1/settings/llm-preferences",
        json={
            "conversation": {"source": "opencode-zen", "model": "deepseek-v4-pro"},
            "analysis": {"source": "openrouter", "model": "openai/gpt-5.5"},
        },
        headers=auth_headers,
    )
    assert prefs.status_code == 200

    resp = await admin_client.delete(
        "/v1/settings/api-keys/opencode", headers=auth_headers
    )
    assert resp.status_code == 204

    data = (
        await admin_client.get("/v1/settings/llm-preferences", headers=auth_headers)
    ).json()
    assert data["conversation"] == {
        "source": "paperstack",
        "model": "paper-fast",
        "label": "PaperFast",
    }
    # The OpenRouter pick wasn't paid by the removed key.
    assert data["analysis"] == {
        "source": "openrouter",
        "model": "openai/gpt-5.5",
        "label": "openai/gpt-5.5",
    }


@pytest.mark.asyncio
async def test_removing_a_missing_key_is_404(admin_client: AsyncClient, auth_headers):
    resp = await admin_client.delete(
        "/v1/settings/api-keys/openrouter", headers=auth_headers
    )
    assert resp.status_code == 404
