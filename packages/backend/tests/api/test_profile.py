"""Tests for the profile routes."""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User


@pytest.fixture(autouse=True)
def _reset_rate_limit_storage():
    """The whole suite shares one in-memory limiter, and this file makes more
    than ten setup calls — enough to trip RATE_LIMIT_PROFILE_SETUP mid-run."""
    from app.middleware.rate_limit import limiter

    limiter.limiter.storage.reset()
    yield


@pytest.fixture(autouse=True)
async def _mid_signup(db_session: AsyncSession, test_user: User):
    """Put the shared user back where this suite needs it: mid-signup.

    conftest marks its users as established, because every other suite needs
    them past deps.require_profile_completed. This one is about the step that
    gets them there, so it has to undo that. The handle stays: the migration
    backfills one for every existing row and a new account is minted one at
    insert, so a user without a completed profile still has a handle — which
    is exactly why profile_completed_at, not `username IS NULL`, is the gate.
    """
    test_user.profile_completed_at = None
    db_session.add(test_user)
    await db_session.commit()
    yield


class TestUsernameAvailable:
    """GET /v1/profile/username-available"""

    async def test_requires_auth(self, client: AsyncClient) -> None:
        """An open endpoint here would be a username enumeration oracle."""
        response = await client.get("/v1/profile/username-available?username=alice")
        assert response.status_code == 401

    async def test_free_handle_is_available(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        response = await client.get(
            "/v1/profile/username-available?username=freshhandle",
            headers=auth_headers,
        )
        assert response.status_code == 200
        body = response.json()
        assert body == {"username": "freshhandle", "available": True, "reason": None}

    async def test_normalises_before_answering(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        response = await client.get(
            "/v1/profile/username-available?username=%20FreshHandle%20",
            headers=auth_headers,
        )
        assert response.json()["username"] == "freshhandle"

    async def test_invalid_handle_reports_a_reason(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        response = await client.get(
            "/v1/profile/username-available?username=ab", headers=auth_headers
        )
        body = response.json()
        assert body["available"] is False
        assert "at least" in body["reason"]

    async def test_reserved_handle_is_unavailable(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        response = await client.get(
            "/v1/profile/username-available?username=admin", headers=auth_headers
        )
        assert response.json()["available"] is False

    async def test_handle_taken_by_another_user(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        db_session: AsyncSession,
        test_user_2: User,
    ) -> None:
        test_user_2.username = "spoken4"
        db_session.add(test_user_2)
        await db_session.commit()

        response = await client.get(
            "/v1/profile/username-available?username=spoken4", headers=auth_headers
        )
        body = response.json()
        assert body["available"] is False
        assert body["reason"] == "That handle is taken. Try another."

    async def test_own_handle_reads_as_available(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        db_session: AsyncSession,
        test_user: User,
    ) -> None:
        """Re-submitting the prefilled value on the setup screen is not an error."""
        test_user.username = "mine"
        db_session.add(test_user)
        await db_session.commit()

        response = await client.get(
            "/v1/profile/username-available?username=mine", headers=auth_headers
        )
        assert response.json()["available"] is True

    async def test_match_is_case_insensitive(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        db_session: AsyncSession,
        test_user_2: User,
    ) -> None:
        test_user_2.username = "casey"
        db_session.add(test_user_2)
        await db_session.commit()

        response = await client.get(
            "/v1/profile/username-available?username=CASEY", headers=auth_headers
        )
        assert response.json()["available"] is False


class TestSetupProfile:
    """POST /v1/profile/setup"""

    async def test_requires_auth(self, client: AsyncClient) -> None:
        response = await client.post("/v1/profile/setup", json={"username": "alice123"})
        assert response.status_code == 401

    async def test_handle_only_is_enough(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        """Only the handle is required — that is the whole point of the gate."""
        response = await client.post(
            "/v1/profile/setup",
            json={"username": "alice123"},
            headers=auth_headers,
        )
        assert response.status_code == 200
        body = response.json()
        assert body["username"] == "alice123"
        assert body["profile_completed"] is True

    async def test_stores_every_optional_field(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        response = await client.post(
            "/v1/profile/setup",
            json={
                "username": "alice123",
                "display_name": "Alice Smith",
                "affiliation": "Institute of Papers",
                "research_interests": ["NLP", "Retrieval"],
            },
            headers=auth_headers,
        )
        body = response.json()
        assert body["display_name"] == "Alice Smith"
        assert body["affiliation"] == "Institute of Papers"
        assert body["research_interests"] == ["NLP", "Retrieval"]

    async def test_handle_is_normalised_on_write(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        response = await client.post(
            "/v1/profile/setup",
            json={"username": "  AliceSmith  "},
            headers=auth_headers,
        )
        assert response.json()["username"] == "alicesmith"

    async def test_invalid_handle_is_422(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        response = await client.post(
            "/v1/profile/setup", json={"username": "ab"}, headers=auth_headers
        )
        assert response.status_code == 422

    async def test_reserved_handle_is_422(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        response = await client.post(
            "/v1/profile/setup", json={"username": "admin"}, headers=auth_headers
        )
        assert response.status_code == 422

    async def test_second_call_is_409(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        """A stale tab must not be able to stomp a finished profile."""
        first = await client.post(
            "/v1/profile/setup", json={"username": "alice123"}, headers=auth_headers
        )
        assert first.status_code == 200

        second = await client.post(
            "/v1/profile/setup", json={"username": "different"}, headers=auth_headers
        )
        assert second.status_code == 409

    async def test_handle_taken_concurrently_is_409_not_500(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        db_session: AsyncSession,
        test_user_2: User,
    ) -> None:
        """The advisory check said yes and the unique index said no.

        Simulated by planting the competing row rather than racing two
        requests: the branch under test is the IntegrityError handler, and the
        index is what triggers it either way.
        """
        test_user_2.username = "contested"
        db_session.add(test_user_2)
        await db_session.commit()

        response = await client.post(
            "/v1/profile/setup",
            json={"username": "contested"},
            headers=auth_headers,
        )
        assert response.status_code == 409
        assert response.json()["detail"] == "That handle is taken. Try another."

    async def test_failed_claim_leaves_the_account_unset(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        db_session: AsyncSession,
        test_user_2: User,
    ) -> None:
        """A lost race must not half-complete the profile."""
        test_user_2.username = "contested"
        db_session.add(test_user_2)
        await db_session.commit()

        lost = await client.post(
            "/v1/profile/setup",
            json={"username": "contested"},
            headers=auth_headers,
        )
        assert lost.status_code == 409

        # Read the post-condition back through the API. Re-querying the test
        # session here instead would fight the savepoint fixture, because the
        # route rolled the transaction back underneath it.
        me = (await client.get("/v1/auth/me", headers=auth_headers)).json()
        assert me["username"] != "contested"
        assert me["profile_completed"] is False

    async def test_interests_are_capped_deduped_and_trimmed(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        response = await client.post(
            "/v1/profile/setup",
            json={
                "username": "alice123",
                "research_interests": [
                    "  NLP  ",
                    "nlp",  # duplicate, case-insensitive
                    "   ",  # whitespace only
                    "Retrieval",
                    "Graphs",
                    "Vision",
                    "Robotics",
                    "Ethics",  # 6th distinct — over the cap
                ],
            },
            headers=auth_headers,
        )
        interests = response.json()["research_interests"]
        assert interests == ["NLP", "Retrieval", "Graphs", "Vision", "Robotics"]

    async def test_overlong_interest_is_truncated(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        response = await client.post(
            "/v1/profile/setup",
            json={"username": "alice123", "research_interests": ["x" * 100]},
            headers=auth_headers,
        )
        assert len(response.json()["research_interests"][0]) == 40


class TestUpdateProfile:
    """PATCH /v1/profile"""

    async def test_requires_auth(self, client: AsyncClient) -> None:
        response = await client.patch("/v1/profile", json={"display_name": "X"})
        assert response.status_code == 401

    async def test_updates_optional_fields(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        response = await client.patch(
            "/v1/profile",
            json={"display_name": "New Name", "affiliation": "New Lab"},
            headers=auth_headers,
        )
        assert response.status_code == 200
        assert response.json()["display_name"] == "New Name"
        assert response.json()["affiliation"] == "New Lab"

    async def test_omitted_field_is_left_alone(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        await client.patch(
            "/v1/profile", json={"affiliation": "Keep Me"}, headers=auth_headers
        )
        response = await client.patch(
            "/v1/profile", json={"display_name": "Only This"}, headers=auth_headers
        )
        assert response.json()["affiliation"] == "Keep Me"

    async def test_empty_string_clears_a_field(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        """`None` means leave alone; `""` means clear. Collapsing the two would
        make an affiliation impossible to blank once set."""
        await client.patch(
            "/v1/profile", json={"affiliation": "Somewhere"}, headers=auth_headers
        )
        response = await client.patch(
            "/v1/profile", json={"affiliation": ""}, headers=auth_headers
        )
        assert response.json()["affiliation"] is None

    async def test_cannot_change_the_handle(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        db_session: AsyncSession,
        test_user: User,
    ) -> None:
        test_user.username = "original"
        db_session.add(test_user)
        await db_session.commit()

        response = await client.patch(
            "/v1/profile",
            json={"username": "hijacked", "display_name": "X"},
            headers=auth_headers,
        )
        assert response.status_code == 200
        assert response.json()["username"] == "original"

    async def test_does_not_complete_the_profile(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        """Editing a field is not signup — the gate must stay shut."""
        response = await client.patch(
            "/v1/profile", json={"display_name": "X"}, headers=auth_headers
        )
        assert response.json()["profile_completed"] is False


class TestAuthMeShape:
    """The client gate reads these off /v1/auth/me, so they must ship there."""

    async def test_me_exposes_the_profile_fields(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        response = await client.get("/v1/auth/me", headers=auth_headers)
        assert response.status_code == 200
        body = response.json()
        for field in (
            "username",
            "affiliation",
            "research_interests",
            "profile_completed",
        ):
            assert field in body

    async def test_me_reports_incomplete_before_setup(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        body = (await client.get("/v1/auth/me", headers=auth_headers)).json()
        assert body["profile_completed"] is False
        # Not null: `username` is NOT NULL, so an account that has not chosen a
        # handle still carries the placeholder it was minted with.
        assert body["username"] is not None

    async def test_me_reports_complete_after_setup(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        await client.post(
            "/v1/profile/setup", json={"username": "alice123"}, headers=auth_headers
        )
        body = (await client.get("/v1/auth/me", headers=auth_headers)).json()
        assert body["profile_completed"] is True
        assert body["username"] == "alice123"

    async def test_me_never_leaks_internals(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        body = (await client.get("/v1/auth/me", headers=auth_headers)).json()
        for leaked in ("access_token", "github_id", "profile_completed_at"):
            assert leaked not in body


class TestOnboardingGate:
    """deps.require_profile_completed — the server half of the /welcome gate.

    The client redirect is routing, not a boundary: a valid token works without
    ever loading the SPA, so `profile_completed` on /auth/me is only advisory
    if nothing re-checks it.
    """

    async def test_content_route_is_refused_before_setup(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        response = await client.get("/v1/tags", headers=auth_headers)
        assert response.status_code == 403

    async def test_setup_opens_the_rest_of_the_app(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        assert (await client.get("/v1/tags", headers=auth_headers)).status_code == 403

        setup = await client.post(
            "/v1/profile/setup", json={"username": "alice123"}, headers=auth_headers
        )
        assert setup.status_code == 200

        assert (await client.get("/v1/tags", headers=auth_headers)).status_code == 200

    async def test_the_signup_routes_stay_reachable(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ) -> None:
        """Gating these would leave an unfinished account with no way to finish.

        /auth/me is how the client reads the flag it is gated on, and
        /profile is where the handle is claimed.
        """
        assert (
            await client.get("/v1/auth/me", headers=auth_headers)
        ).status_code == 200
        assert (
            await client.get(
                "/v1/profile/username-available?username=freshhandle",
                headers=auth_headers,
            )
        ).status_code == 200
