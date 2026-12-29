"""Tests for /v2/about, and for what has to be known before the app is public."""

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.core.config import Settings, settings
from app.main import app

PUBLIC = {
    "APP_URL": "https://papers.example.org",
    "GITHUB_LOGIN_CLIENT_ID": "id",
    "GITHUB_LOGIN_CLIENT_SECRET": "secret",
    "APP_ALLOWED_EMAILS": "*",
    "OPERATOR_NAME": "Ada Lovelace",
    "CONTACT_EMAIL": "help@example.org",
    "HOSTING": "Everything is on a server in Finland.",
    "TRAINING_DATA_LOGGING_ENABLED": False,
}


async def test_anyone_can_see_who_runs_this(monkeypatch):
    monkeypatch.setattr(settings, "OPERATOR_NAME", "Ada Lovelace")
    monkeypatch.setattr(settings, "CONTACT_EMAIL", "")
    monkeypatch.setattr(settings, "HOSTING", "")
    monkeypatch.setattr(settings, "SOURCE_URL", "https://example.org/source")
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="https://beta.test"
    ) as visitor:
        answer = await visitor.get("/v2/about")
    assert answer.status_code == 200
    assert answer.json() == {
        "operator": "Ada Lovelace",
        "contact": None,
        "hosting": None,
        "source_url": "https://example.org/source",
    }


@pytest.mark.parametrize("missing", ["OPERATOR_NAME", "CONTACT_EMAIL", "HOSTING"])
def test_the_app_is_not_public_without_a_complete_privacy_page(missing):
    Settings(**PUBLIC)
    with pytest.raises(ValidationError, match="the privacy page shows them"):
        Settings(**{**PUBLIC, missing: ""})
    # For invited people, or on one's own machine, it doesn't have to be.
    Settings(**{**PUBLIC, missing: "", "APP_ALLOWED_EMAILS": "ada@example.org"})
    Settings(**{**PUBLIC, missing: "", "APP_URL": "http://localhost:5174"})


def test_the_public_app_collects_nothing_for_training():
    with pytest.raises(ValidationError, match="nothing is collected for training"):
        Settings(**{**PUBLIC, "TRAINING_DATA_LOGGING_ENABLED": True})
