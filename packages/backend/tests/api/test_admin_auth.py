"""Tests for the admin authorization boundary and ADMIN_EMAILS bootstrap.

These cover the two halves of Phase A's authorization story:

* ``require_admin`` — the single choke point every /admin route depends on.
* ``_maybe_promote_admin`` — the only way the first admin comes into existence.

The promotion path is deliberately paranoid: it is keyed on an email address,
which is attacker-chosen at signup time on any provider that does not verify.
"""

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.deps import require_admin
from app.api.routes.auth import _is_truthy_verified_claim, _maybe_promote_admin
from app.core.config import settings


def _user(role="user", email="person@example.com"):
    return SimpleNamespace(id=uuid.uuid4(), role=role, email=email, tier="free")


@pytest.mark.asyncio
class TestRequireAdmin:
    async def test_admin_passes_through(self):
        admin = _user(role="admin")
        assert await require_admin(admin) is admin

    async def test_normal_user_is_rejected_with_403(self):
        with pytest.raises(HTTPException) as exc:
            await require_admin(_user(role="user"))

        # 403, not 404: the admin routes are a documented surface, so hiding
        # their existence buys nothing and complicates debugging.
        assert exc.value.status_code == 403

    async def test_unknown_role_is_rejected(self):
        # Fails closed on anything that is not exactly 'admin', so a future
        # role ('support', 'billing') cannot accidentally inherit admin.
        with pytest.raises(HTTPException) as exc:
            await require_admin(_user(role="support"))

        assert exc.value.status_code == 403


class TestAdminEmailPromotion:
    @pytest.fixture(autouse=True)
    def _admin_emails(self, monkeypatch):
        monkeypatch.setattr(
            "app.core.config.settings.ADMIN_EMAILS",
            "Owner@Example.com, second@example.com",
        )

    def test_promotes_verified_listed_email(self):
        user = _user(email="owner@example.com")

        _maybe_promote_admin(user, user.email)

        assert user.role == "admin"

    def test_match_is_case_insensitive_on_both_sides(self):
        # The env var holds "Owner@Example.com"; the provider may return any
        # casing. Neither side can be trusted to be normalised.
        user = _user(email="OWNER@example.COM")

        _maybe_promote_admin(user, user.email)

        assert user.role == "admin"

    @pytest.mark.parametrize("verified_now", [None, "someone@example.com"])
    def test_unverified_email_is_never_promoted(self, verified_now):
        # The core of the threat model: the stored address may be one that nobody
        # checked. Only the one this login has verified counts.
        user = _user(email="owner@example.com")

        _maybe_promote_admin(user, verified_now)

        assert user.role == "user"

    def test_unlisted_email_is_not_promoted(self):
        user = _user(email="stranger@example.com")

        _maybe_promote_admin(user, user.email)

        assert user.role == "user"

    def test_missing_email_is_not_promoted(self):
        user = _user(email=None)

        _maybe_promote_admin(user, user.email)

        assert user.role == "user"

    def test_promotion_is_one_way(self, monkeypatch):
        # Clearing ADMIN_EMAILS during an incident must not strip every admin
        # on their next login — that would leave zero admins and no recovery
        # path short of another env edit and re-login.
        monkeypatch.setattr("app.core.config.settings.ADMIN_EMAILS", "")
        user = _user(role="admin", email="owner@example.com")

        _maybe_promote_admin(user, user.email)

        assert user.role == "admin"

    def test_empty_admin_emails_promotes_nobody(self, monkeypatch):
        # Guards the blank-string split: "".split(",") yields [""], which would
        # match a user whose email is an empty string if left unfiltered.
        monkeypatch.setattr("app.core.config.settings.ADMIN_EMAILS", "")
        user = _user(email="")

        _maybe_promote_admin(user, user.email)

        assert user.role == "user"
        assert settings.admin_email_set == frozenset()


class TestVerifiedClaimParsing:
    @pytest.mark.parametrize(
        "value,expected",
        [
            (True, True),
            (False, False),
            ("true", True),
            ("True", True),
            # The reason this helper exists: bool("false") is True, so a naive
            # cast would treat an explicit denial as verification.
            ("false", False),
            ("", False),
            (None, False),
            (1, False),
        ],
    )
    def test_parses_provider_variants(self, value, expected):
        assert _is_truthy_verified_claim(value) is expected
