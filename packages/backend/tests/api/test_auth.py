"""Tests for authentication routes."""

from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import select

from app.db.models import UserOAuthAccount


class TestGitHubLogin:
    """Tests for GET /v1/auth/github/login"""

    async def test_github_login_redirects(self, client: AsyncClient) -> None:
        """Test that login endpoint redirects to GitHub OAuth."""
        response = await client.get("/v1/auth/github/login", follow_redirects=False)

        assert response.status_code == 307 or response.status_code == 302
        assert "github.com/login/oauth/authorize" in response.headers.get(
            "location", ""
        )

    async def test_github_login_includes_client_id(self, client: AsyncClient) -> None:
        """Test that GitHub OAuth URL includes client ID."""
        response = await client.get("/v1/auth/github/login", follow_redirects=False)

        location = response.headers.get("location", "")
        # Check that client_id parameter exists (not the specific value, as it may be from env)
        assert "client_id=" in location
        assert "scope=repo" in location or "scope=user" in location


class TestGitHubCallback:
    """Tests for GET /v1/auth/github/callback"""

    async def test_callback_creates_new_user(
        self, client: AsyncClient, mock_github_api
    ) -> None:
        """Test that callback creates a new user on first login."""
        # First, check if user doesn't exist

        # Make callback request
        response = await client.get(
            "/v1/auth/github/callback",
            params={"code": "test_code"},
            follow_redirects=False,
        )

        # Should redirect to frontend with tokens
        assert response.status_code in (307, 302)
        location = response.headers.get("location", "")
        assert "access_token" in location
        assert "refresh_token" in location

    async def test_callback_gives_a_new_user_a_handle(
        self, client: AsyncClient, db_session, mock_github_api
    ) -> None:
        """`users.username` is NOT NULL, so a signup that omits it 500s.

        This asserts the stored value rather than the redirect because the
        redirect was never the part that broke: the ORM column was nullable
        while the migration made it NOT NULL, so the test database disagreed
        with production and the whole suite passed on a schema no deploy has.
        """
        from sqlalchemy import select
        from app.core.username import validate_username
        from app.db.models import User

        response = await client.get(
            "/v1/auth/github/callback",
            params={"code": "test_code"},
            follow_redirects=False,
        )
        assert response.status_code in (307, 302)

        user = (
            await db_session.execute(select(User).where(User.github_id == 123456))
        ).scalar_one()
        assert user.username is not None
        ok, reason = validate_username(user.username)
        assert ok, reason
        # Having a handle is not the same as having chosen one — the setup
        # screen must still run for this account.
        assert user.profile_completed is False

    async def test_callback_updates_existing_user(
        self, client: AsyncClient, db_session, mock_github_api
    ) -> None:
        """Test that callback updates existing user's data."""
        import uuid
        from app.core import security
        from app.db.models import User, UserOAuthAccount

        # Create existing user with linked OAuth account
        existing_user = User(
            id=uuid.uuid4(),
            github_id=123456,
            github_login="oldlogin",
            display_name="Old Name",
            avatar_url="https://example.com/old.png",
            access_token="old_encrypted_token",
        )
        db_session.add(existing_user)
        await db_session.commit()
        await db_session.refresh(existing_user)

        oauth = UserOAuthAccount(
            user_id=existing_user.id,
            provider="github",
            provider_user_id="123456",
            encrypted_access_token=security.encrypt_token("old_token"),
            extra_data={"github_login": "oldlogin"},
        )
        db_session.add(oauth)
        await db_session.commit()

        # Make callback request
        response = await client.get(
            "/v1/auth/github/callback",
            params={"code": "test_code"},
            follow_redirects=False,
        )

        assert response.status_code in (307, 302)

        # Verify user was updated
        await db_session.refresh(existing_user)
        assert existing_user.github_login == "testuser"
        assert existing_user.display_name == "Test User"

    async def test_callback_invalid_code_returns_400(self, client: AsyncClient) -> None:
        """Test that invalid OAuth code returns error (GitHub returns 400 for bad code)."""
        import respx
        from httpx import Response

        with respx.mock:
            respx.post("https://github.com/login/oauth/access_token").mock(
                return_value=Response(
                    200,
                    json={
                        "error": "bad_verification_code",
                        "error_description": "The code passed is incorrect or expired",
                    },
                )
            )
            response = await client.get(
                "/v1/auth/github/callback",
                params={"code": "invalid_code"},
            )

            assert response.status_code == 400

    async def test_callback_returns_tokens(
        self, client: AsyncClient, mock_github_api
    ) -> None:
        """Test that callback returns both access and refresh tokens."""
        response = await client.get(
            "/v1/auth/github/callback",
            params={"code": "test_code"},
            follow_redirects=False,
        )

        location = response.headers.get("location", "")
        # Tokens are now in URL fragment (#) for security, not query params
        assert "#" in location
        fragment = location.split("#")[1]
        params = parse_qs(fragment)

        assert "access_token" in params
        assert "refresh_token" in params
        assert len(params["access_token"][0]) > 0
        assert len(params["refresh_token"][0]) > 0


class TestRefreshToken:
    """Tests for POST /v1/auth/refresh"""

    async def test_refresh_token_success(self, client: AsyncClient, test_user) -> None:
        """Test that valid refresh token returns new access token."""
        from app.core.security import create_refresh_token

        refresh_token = create_refresh_token(test_user.id)

        response = await client.post(
            "/v1/auth/refresh",
            json={"refresh_token": refresh_token},
        )

        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert "refresh_token" in data
        assert data["token_type"] == "bearer"

    async def test_refresh_token_invalid_returns_401(self, client: AsyncClient) -> None:
        """Test that invalid refresh token returns 401."""
        response = await client.post(
            "/v1/auth/refresh",
            json={"refresh_token": "invalid_token"},
        )

        assert response.status_code == 401
        assert "Invalid refresh token" in response.json()["detail"]

    async def test_refresh_token_expired_returns_401(
        self, client: AsyncClient, expired_token
    ) -> None:
        """Test that expired refresh token returns 401."""
        response = await client.post(
            "/v1/auth/refresh",
            json={"refresh_token": expired_token},
        )

        assert response.status_code == 401


class TestGetCurrentUser:
    """Tests for GET /v1/auth/me"""

    async def test_me_returns_user_profile(
        self, client: AsyncClient, auth_headers, test_user
    ) -> None:
        """Test that /me returns authenticated user's profile."""
        response = await client.get(
            "/v1/auth/me",
            headers=auth_headers,
        )

        assert response.status_code == 200
        data = response.json()
        assert data["id"] == str(test_user.id)
        assert data["display_name"] == test_user.display_name

    async def test_me_without_auth_returns_401(self, client: AsyncClient) -> None:
        """Test that /me without authentication returns 401."""
        response = await client.get("/v1/auth/me")

        assert response.status_code == 401

    async def test_me_with_invalid_token_returns_401(
        self, client: AsyncClient, invalid_token
    ) -> None:
        """Test that /me with invalid token returns 401."""
        response = await client.get(
            "/v1/auth/me",
            headers={"Authorization": f"Bearer {invalid_token}"},
        )

        assert response.status_code == 401


class TestLogout:
    """Tests for POST /v1/auth/logout"""

    async def test_logout_returns_success_message(self, client: AsyncClient) -> None:
        """Test that logout returns success message."""
        response = await client.post("/v1/auth/logout")

        assert response.status_code == 200
        data = response.json()
        assert "message" in data
        assert "logged out" in data["message"].lower()

    async def test_logout_accepts_authenticated_request(
        self, client: AsyncClient, auth_headers
    ) -> None:
        """Test that logout works with authenticated request."""
        response = await client.post(
            "/v1/auth/logout",
            headers=auth_headers,
        )

        assert response.status_code == 200


async def _share_address(db_session, user, *, verified: bool = True) -> None:
    """Give this user the address that the logins below come with."""
    user.email = "shared@example.com"
    db_session.add(
        UserOAuthAccount(
            user_id=user.id,
            provider="github",
            provider_user_id="1",
            email=user.email,
            email_verified=verified,
        )
    )
    await db_session.commit()


async def _linked_user_id(db_session, provider_user_id: str):
    return await db_session.scalar(
        select(UserOAuthAccount.user_id).where(
            UserOAuthAccount.provider_user_id == provider_user_id
        )
    )


@pytest.mark.parametrize("verified", [True, False])
async def test_google_login_only_uses_a_verified_address(
    verified, client, db_session, test_user
):
    await _share_address(db_session, test_user)
    tokens = {"access_token": "token", "expires_in": 3600}
    person = {"sub": "g-9", "email": test_user.email, "email_verified": verified}
    with (
        patch("app.core.google.get_google_tokens", AsyncMock(return_value=tokens)),
        patch("app.core.google.get_google_user", AsyncMock(return_value=person)),
    ):
        await client.get("/v1/auth/google/callback?code=x", follow_redirects=False)
    assert (await _linked_user_id(db_session, "g-9") == test_user.id) is verified


@pytest.mark.parametrize("verified", [True, False])
async def test_github_login_only_uses_a_verified_address(
    verified, client, db_session, test_user, respx_mock
):
    await _share_address(db_session, test_user)
    respx_mock.post("https://github.com/login/oauth/access_token").respond(
        json={"access_token": "token"}
    )
    respx_mock.get("https://api.github.com/user").respond(
        json={"id": 777, "login": "someone", "email": test_user.email}
    )
    respx_mock.get("https://api.github.com/user/emails").mock(
        return_value=Response(
            200,
            json=[
                {"email": "own@example.com", "primary": True, "verified": True},
                {"email": test_user.email, "primary": False, "verified": verified},
            ],
        )
    )
    await client.get("/v1/auth/github/callback?code=x", follow_redirects=False)
    assert (await _linked_user_id(db_session, "777") == test_user.id) is verified


async def test_an_address_nobody_verified_before_connects_nothing(
    client, db_session, test_user
):
    await _share_address(db_session, test_user, verified=False)
    tokens = {"access_token": "token", "expires_in": 3600}
    person = {"sub": "g-9", "email": test_user.email, "email_verified": True}
    with (
        patch("app.core.google.get_google_tokens", AsyncMock(return_value=tokens)),
        patch("app.core.google.get_google_user", AsyncMock(return_value=person)),
    ):
        response = await client.get("/v1/auth/google/callback?code=x")
    assert response.status_code == 409
    assert "log in with GitHub" in response.json()["detail"]
    assert await _linked_user_id(db_session, "g-9") is None
