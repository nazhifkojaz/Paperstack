"""Signing in to the new app with GitHub or Google, and its sessions."""

import base64
import hashlib
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient, Response
from pydantic import ValidationError
from sqlalchemy import select, update

from app.api import deps
from app.core import security
from app.core.config import Settings, settings
from app.db.models import User, UserOAuthAccount, UserSession
from app.main import app
from app.middleware.rate_limit import limiter
from app.modules.auth.login_attempt import LoginAttempt, safe_next

APP = "https://beta.test"
SAME_SITE = {"sec-fetch-site": "same-origin"}
GITHUB_USER = {"id": 42, "login": "ada", "name": "Ada", "avatar_url": "https://a/1"}


@pytest.fixture(autouse=True)
def app_settings(monkeypatch):
    monkeypatch.setattr(settings, "APP_URL", APP)
    monkeypatch.setattr(settings, "GITHUB_LOGIN_CLIENT_ID", "login-app")
    monkeypatch.setattr(settings, "GITHUB_LOGIN_CLIENT_SECRET", "login-secret")
    monkeypatch.setattr(settings, "ADMIN_EMAILS", "boss@example.com")
    monkeypatch.setattr(settings, "APP_ALLOWED_EMAILS", "*")
    monkeypatch.setattr(limiter, "enabled", False)


@pytest_asyncio.fixture
async def new_browser(db_session):
    """Browsers that keep their cookies, each with its own."""

    async def override_get_db():
        yield db_session

    app.dependency_overrides[deps.get_db] = override_get_db
    browsers: list[AsyncClient] = []

    def _new(name: str = "Firefox") -> AsyncClient:
        browsers.append(
            AsyncClient(
                transport=ASGITransport(app=app),
                base_url=APP,
                headers={"user-agent": name},
            )
        )
        return browsers[-1]

    yield _new
    for browser in browsers:
        await browser.aclose()
    app.dependency_overrides.clear()


@pytest.fixture
def github(respx_mock):
    """GitHub's side. Change ``user`` and ``emails`` to sign in as someone else."""

    class GitHub:
        user = GITHUB_USER
        emails = [{"email": "ada@example.com", "primary": True, "verified": True}]
        token = {"access_token": "used-once"}

    respx_mock.post("https://github.com/login/oauth/access_token").mock(
        side_effect=lambda _: Response(200, json=GitHub.token)
    )
    respx_mock.get("https://api.github.com/user").mock(
        side_effect=lambda _: Response(200, json=GitHub.user)
    )
    respx_mock.get("https://api.github.com/user/emails").mock(
        side_effect=lambda _: Response(200, json=GitHub.emails)
    )
    GitHub.calls = respx_mock.calls
    return GitHub


@pytest.fixture
def google(respx_mock):
    class Google:
        user = {"sub": "g-1", "email": "ada@example.com", "email_verified": True}

    respx_mock.post("https://oauth2.googleapis.com/token").respond(
        200, json={"access_token": "used-once"}
    )
    respx_mock.get("https://openidconnect.googleapis.com/v1/userinfo").mock(
        side_effect=lambda _: Response(200, json=Google.user)
    )
    return Google


async def _leave(browser: AsyncClient, provider: str = "github", next: str = "/"):
    """Click "sign in", and return what the provider is asked."""
    response = await browser.get(f"/v2/auth/{provider}/login", params={"next": next})
    assert response.status_code == 303
    url = urlsplit(response.headers["location"])
    return url, {name: values[0] for name, values in parse_qs(url.query).items()}


async def _sign_in(browser: AsyncClient, provider: str = "github", next: str = "/"):
    _, asked = await _leave(browser, provider, next)
    return await browser.get(
        f"/v2/auth/{provider}/callback",
        params={"code": "the-code", "state": asked["state"]},
    )


async def _me(browser: AsyncClient) -> Response:
    return await browser.get("/v1/auth/me")


# --- signing in -------------------------------------------------------------


async def test_a_new_user_signs_in_with_github(new_browser, github, db_session):
    browser = new_browser()
    url, asked = await _leave(browser, next="/library?tag=1")
    assert (url.hostname, asked["scope"]) == ("github.com", "user:email")
    assert asked["redirect_uri"] == f"{APP}/v2/auth/github/callback"

    back = await browser.get(
        "/v2/auth/github/callback", params={"code": "the-code", "state": asked["state"]}
    )

    assert (back.status_code, back.headers["location"]) == (303, "/library?tag=1")
    cookie = next(
        c for c in back.headers.get_list("set-cookie") if "__Host-session=" in c
    )
    for part in ("HttpOnly", "Secure", "Path=/", "SameSite=lax"):
        assert part in cookie
    assert "Domain" not in cookie

    sent = parse_qs(github.calls[0].request.content.decode())
    assert (sent["client_id"], sent["code"]) == (["login-app"], ["the-code"])
    challenge = hashlib.sha256(sent["code_verifier"][0].encode()).digest()
    assert asked["code_challenge"] == (
        base64.urlsafe_b64encode(challenge).rstrip(b"=").decode()
    )

    me = (await _me(browser)).json()
    assert (me["email"], me["display_name"]) == ("ada@example.com", "Ada")
    account = (await db_session.scalars(select(UserOAuthAccount))).one()
    assert account.encrypted_access_token is None
    assert account.extra_data == {"github_login": "ada"}


async def test_google_asks_only_for_who_you_are(new_browser, google):
    browser = new_browser()
    url, asked = await _leave(browser, "google")
    assert url.hostname == "accounts.google.com"
    assert asked["scope"] == "openid email profile"
    assert "access_type" not in asked
    await _sign_in(browser, "google")
    assert (await _me(browser)).json()["email"] == "ada@example.com"


async def test_an_existing_account_keeps_its_storage_tokens_and_profile(
    new_browser, github, db_session, test_user
):
    account = UserOAuthAccount(
        user_id=test_user.id,
        provider="github",
        provider_user_id="42",
        encrypted_access_token="repo-token",
        extra_data={"github_login": "old-name", "other": 1},
    )
    db_session.add(account)
    test_user.display_name = "My own name"
    await db_session.commit()

    browser = new_browser()
    await _sign_in(browser)

    me = (await _me(browser)).json()
    assert (me["id"], me["display_name"]) == (str(test_user.id), "My own name")
    await db_session.refresh(account)
    assert account.encrypted_access_token == "repo-token"
    assert account.extra_data == {"github_login": "ada", "other": 1}


async def test_the_same_verified_address_is_the_same_account(
    new_browser, github, google, db_session
):
    google.user = {**google.user, "email": "Ada@Example.com"}
    with_github, with_google = new_browser(), new_browser()
    await _sign_in(with_github)
    await _sign_in(with_google, "google")
    assert (await _me(with_github)).json() == (await _me(with_google)).json()
    # On the current site, neither counts as connected storage.
    user = (await db_session.scalars(select(User))).one()
    token = security.create_access_token(user.id)
    user.profile_completed_at = datetime.now(timezone.utc)
    await db_session.commit()
    accounts = await with_github.get(
        "/v1/settings/connected-accounts", headers={"Authorization": f"Bearer {token}"}
    )
    assert accounts.json() == {"accounts": []}


@pytest.mark.parametrize("address", ["test@example.com", "boss@example.com"])
async def test_an_unverified_address_opens_no_doors(
    address, new_browser, github, google, db_session, test_user
):
    test_user.email = "test@example.com"
    await db_session.commit()
    github.emails = [{"email": address, "primary": True, "verified": False}]
    google.user = {**google.user, "email": address, "email_verified": "false"}
    for provider in ("github", "google"):
        browser = new_browser()
        await _sign_in(browser, provider)
        me = (await _me(browser)).json()
        assert me["id"] != str(test_user.id)
        assert (me["email"], me["role"]) == (None, "user")


async def test_an_address_nobody_verified_before_is_not_enough(
    new_browser, github, google, db_session, test_user
):
    """Someone may have signed up on the current site with an address of another."""
    test_user.email = "Ada@example.com"
    account = UserOAuthAccount(
        user_id=test_user.id,
        provider="github",
        provider_user_id="42",
        email="Ada@example.com",
    )
    db_session.add(account)
    await db_session.commit()

    browser = new_browser()
    back = await _sign_in(browser, "google")
    assert back.headers["location"] == "/login?error=use_github"
    assert (await _me(browser)).status_code == 401
    assert (await db_session.scalars(select(User.id))).all() == [test_user.id]

    # It is theirs after all: from here on, both ways lead to the same account.
    for provider in ("github", "google"):
        browser = new_browser()
        await _sign_in(browser, provider)
        assert (await _me(browser)).json()["id"] == str(test_user.id)


async def test_a_listed_address_becomes_admin(new_browser, google):
    google.user = {**google.user, "email": "Boss@example.com"}
    browser = new_browser()
    await _sign_in(browser, "google")
    assert (await _me(browser)).json()["role"] == "admin"


@pytest.mark.parametrize(
    ("allowed", "may"),
    [
        ("", False),
        ("eve@example.com", False),
        ("eve@example.com, ADA@example.com", True),
    ],
)
async def test_only_invited_people_get_in(
    allowed, may, new_browser, github, db_session, monkeypatch
):
    monkeypatch.setattr(settings, "APP_ALLOWED_EMAILS", allowed)
    back = await _sign_in(new_browser())
    assert back.headers["location"] == ("/" if may else "/login?error=not_invited")
    assert (await db_session.scalar(select(User.id)) is not None) is may


async def test_admins_are_always_invited(new_browser, google, monkeypatch):
    monkeypatch.setattr(settings, "APP_ALLOWED_EMAILS", "")
    google.user = {**google.user, "email": "Boss@example.com"}
    assert (await _sign_in(new_browser(), "google")).headers["location"] == "/"


# --- when it goes wrong -----------------------------------------------------


async def test_nobody_can_be_signed_in_to_someone_elses_account(new_browser, github):
    attacker, victim = new_browser(), new_browser()
    _, asked = await _leave(attacker)
    link = {"code": "attackers-code", "state": asked["state"]}

    for prepare in (None, "own attempt"):
        if prepare:
            await _leave(victim)
        back = await victim.get("/v2/auth/github/callback", params=link)
        assert back.headers["location"] == "/login?error=expired"
        assert (await _me(victim)).status_code == 401
    assert len(github.calls) == 0


async def test_an_attempt_works_once_and_only_with_its_provider(new_browser, github):
    browser = new_browser()
    _, asked = await _leave(browser)
    params = {"code": "the-code", "state": asked["state"]}
    wrong = await browser.get("/v2/auth/google/callback", params=params)
    assert wrong.headers["location"] == "/login?error=expired"
    again = await browser.get("/v2/auth/github/callback", params=params)
    assert again.headers["location"] == "/login?error=expired"


async def test_an_attempt_expires(monkeypatch):
    cookie = LoginAttempt(provider="github", next="/").to_cookie()
    assert LoginAttempt.from_cookie(cookie) is not None
    long_ago = int(datetime.now().timestamp()) - 601
    old = Fernet(security._fernet_key).encrypt_at_time(b"{}", long_ago)
    for value in (None, "", "nonsense", old.decode()):
        assert LoginAttempt.from_cookie(value) is None


async def test_cancelling_and_refusals_go_back_to_the_login_page(new_browser, github):
    browser = new_browser()
    _, asked = await _leave(browser)
    cancelled = await browser.get(
        "/v2/auth/github/callback",
        params={"error": "access_denied", "state": asked["state"]},
    )
    assert cancelled.headers["location"] == "/login?error=cancelled"

    github.token = {"error": "bad_verification_code"}
    assert (await _sign_in(browser)).headers["location"] == "/login?error=failed"
    assert (await _me(browser)).status_code == 401


@pytest.mark.parametrize(
    ("asked", "goes_to"),
    [
        ("/library?tag=1#x", "/library?tag=1#x"),
        ("https://evil.test/", "/"),
        ("//evil.test/", "/"),
        ("/\\evil.test/", "/"),
        ("/\t/evil.test", "/"),
        ("javascript:alert(1)", "/"),
        ("", "/"),
    ],
)
def test_signing_in_never_leads_to_another_site(asked, goes_to):
    assert safe_next(asked) == goes_to


async def test_it_is_off_until_the_new_app_has_an_address(new_browser, monkeypatch):
    monkeypatch.setattr(settings, "APP_URL", "")
    assert (await new_browser().get("/v2/auth/github/login")).status_code == 404
    with pytest.raises(ValidationError, match="GITHUB_LOGIN"):
        Settings(APP_URL=APP, GITHUB_LOGIN_CLIENT_ID="", GITHUB_LOGIN_CLIENT_SECRET="")


# --- sessions ---------------------------------------------------------------


async def test_only_the_hash_is_stored(new_browser, github, db_session):
    browser = new_browser()
    await _sign_in(browser)
    token = browser.cookies["__Host-session"]
    session = (await db_session.scalars(select(UserSession))).one()
    assert session.token_hash == hashlib.sha256(token.encode()).digest()


async def test_signing_out_ends_the_session_itself(new_browser, github, db_session):
    browser = new_browser()
    await _sign_in(browser)
    token = browser.cookies["__Host-session"]

    response = await browser.post("/v2/auth/logout", headers=SAME_SITE)
    assert response.status_code == 204
    assert "__Host-session" not in browser.cookies

    stolen = new_browser()
    stolen.cookies.set("__Host-session", token)
    assert (await _me(stolen)).status_code == 401


async def test_signing_in_again_replaces_the_session(new_browser, github, db_session):
    browser = new_browser()
    await _sign_in(browser)
    await _sign_in(browser)
    assert len((await db_session.scalars(select(UserSession))).all()) == 1


async def test_a_session_lasts_while_it_is_used(new_browser, github, db_session):
    browser = new_browser()
    await _sign_in(browser)

    async def move(**times) -> None:
        now = datetime.now(timezone.utc)
        values = {name: now + delta for name, delta in times.items()}
        await db_session.execute(update(UserSession).values(**values))
        await db_session.commit()

    async def expires_in() -> timedelta:
        session = (await db_session.scalars(select(UserSession))).one()
        await db_session.refresh(session)
        return session.expires_at - datetime.now(timezone.utc)

    await move(last_seen_at=-timedelta(minutes=5), expires_at=timedelta(days=1))
    assert (await _me(browser)).status_code == 200
    assert await expires_in() < timedelta(days=2)  # used just before: not noted

    await move(last_seen_at=-timedelta(hours=2), expires_at=timedelta(days=1))
    assert (await _me(browser)).status_code == 200
    assert await expires_in() > timedelta(days=29)

    await move(expires_at=-timedelta(seconds=1))
    assert (await _me(browser)).status_code == 401


async def test_sessions_can_be_seen_and_ended(
    new_browser, github, db_session, test_user_2
):
    laptop, phone, tablet = (new_browser(n) for n in ("Laptop", "Phone", "Tablet"))
    for browser in (laptop, phone, tablet):
        await _sign_in(browser)
    someone_else = UserSession(
        token_hash=b"x",
        user_id=test_user_2.id,
        device="Theirs",
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    db_session.add(someone_else)
    await db_session.commit()

    listed = (await laptop.get("/v2/auth/sessions")).json()
    assert {s["device"]: s["current"] for s in listed} == {
        "Laptop": True,
        "Phone": False,
        "Tablet": False,
    }

    ids = {s["device"]: s["id"] for s in listed} | {"Theirs": str(someone_else.id)}
    for device in ("Phone", "Theirs"):
        url = f"/v2/auth/sessions/{ids[device]}"
        assert (await laptop.delete(url, headers=SAME_SITE)).status_code == 204
    assert [(await _me(b)).status_code for b in (laptop, phone, tablet)] == [
        200,
        401,
        200,
    ]

    await laptop.delete("/v2/auth/sessions", headers=SAME_SITE)
    assert [(await _me(b)).status_code for b in (laptop, tablet)] == [200, 401]
    left = (await db_session.scalars(select(UserSession.device))).all()
    assert sorted(left) == ["Laptop", "Theirs"]


# --- requests other websites make -------------------------------------------


@pytest.mark.parametrize(
    ("headers", "allowed"),
    [
        ({"sec-fetch-site": "same-origin"}, True),
        ({"origin": APP}, True),
        ({"sec-fetch-site": "cross-site", "origin": APP}, False),
        ({"sec-fetch-site": "same-site"}, False),  # another subdomain
        ({"sec-fetch-site": "none"}, False),
        ({"origin": "https://evil.test"}, False),
        ({"origin": "null"}, False),
        ({}, False),
    ],
)
async def test_changes_must_come_from_our_own_pages(
    headers, allowed, new_browser, github, db_session
):
    browser = new_browser()
    await _sign_in(browser)
    changed = await browser.patch(
        "/v1/profile", json={"display_name": "Changed"}, headers=headers
    )
    assert (changed.status_code != 403) is allowed
    out = await browser.post("/v2/auth/logout", headers=headers)
    assert out.status_code == (204 if allowed else 403)
    assert (await _me(browser)).status_code == (401 if allowed else 200)


async def test_the_current_sites_tokens_need_no_such_check(
    new_browser, auth_headers, github
):
    # A token is never sent by the browser on its own.
    response = await new_browser().patch(
        "/v1/profile", json={"display_name": "Changed"}, headers=auth_headers
    )
    assert response.status_code == 200
