"""What GitHub and Google know about someone who signs in.

Asks only for name and email. The access token is used once, here, and then
forgotten; the tokens for GitHub repos and Google Drive are separate and stay as
they are.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, TypeAdapter

from app.core.config import settings


class ProviderName(StrEnum):
    GITHUB = "github"
    GOOGLE = "google"


@dataclass(frozen=True)
class Identity:
    provider: ProviderName
    subject: str  # the provider's own id for this person, which never changes
    email: str | None  # only if the provider has verified it
    name: str | None
    avatar_url: str | None
    github_login: str | None = None


class SignInFailedError(Exception):
    """The provider refused the code, or gave an answer we can't use."""


class _Token(BaseModel):
    access_token: str


class _GitHubUser(BaseModel):
    id: int
    login: str
    name: str | None = None
    avatar_url: str | None = None


class _GitHubEmail(BaseModel):
    email: str
    primary: bool
    verified: bool


class _GoogleUser(BaseModel):
    sub: str
    email: str | None = None
    email_verified: bool = False  # sometimes the text "true", which this accepts
    name: str | None = None
    picture: str | None = None


async def _github_identity(client: httpx.AsyncClient) -> Identity:
    user = _GitHubUser.model_validate(await _get(client, "https://api.github.com/user"))
    # The address in the profile above is whatever someone chose to show.
    emails = TypeAdapter(list[_GitHubEmail]).validate_python(
        await _get(client, "https://api.github.com/user/emails")
    )
    return Identity(
        provider=ProviderName.GITHUB,
        subject=str(user.id),
        email=next((e.email for e in emails if e.primary and e.verified), None),
        name=user.name,
        avatar_url=user.avatar_url,
        github_login=user.login,
    )


async def _google_identity(client: httpx.AsyncClient) -> Identity:
    user = _GoogleUser.model_validate(
        await _get(client, "https://openidconnect.googleapis.com/v1/userinfo")
    )
    return Identity(
        provider=ProviderName.GOOGLE,
        subject=user.sub,
        email=user.email if user.email_verified else None,
        name=user.name,
        avatar_url=user.picture,
    )


@dataclass(frozen=True)
class _Provider:
    authorize_url: str
    token_url: str
    scope: str
    credentials: Callable[[], tuple[str, str]]
    identity: Callable[[httpx.AsyncClient], Awaitable[Identity]]
    extra: dict[str, str] = field(default_factory=dict[str, str])


_PROVIDERS = {
    ProviderName.GITHUB: _Provider(
        authorize_url="https://github.com/login/oauth/authorize",
        token_url="https://github.com/login/oauth/access_token",
        scope="user:email",
        credentials=lambda: (
            settings.GITHUB_LOGIN_CLIENT_ID,
            settings.GITHUB_LOGIN_CLIENT_SECRET,
        ),
        identity=_github_identity,
    ),
    ProviderName.GOOGLE: _Provider(
        authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
        token_url="https://oauth2.googleapis.com/token",
        scope="openid email profile",
        credentials=lambda: (settings.GOOGLE_CLIENT_ID, settings.GOOGLE_CLIENT_SECRET),
        identity=_google_identity,
        extra={"response_type": "code", "prompt": "select_account"},
    ),
}


def authorize_url(name: ProviderName, *, state: str, code_challenge: str) -> str:
    """Where to send the browser so that someone can sign in."""
    provider = _PROVIDERS[name]
    query = {
        "client_id": provider.credentials()[0],
        "redirect_uri": _redirect_uri(name),
        "scope": provider.scope,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        **provider.extra,
    }
    return f"{provider.authorize_url}?{urlencode(query)}"


async def identify(name: ProviderName, *, code: str, code_verifier: str) -> Identity:
    """Trade the code the browser came back with for who signed in."""
    provider = _PROVIDERS[name]
    client_id, client_secret = provider.credentials()
    try:
        async with httpx.AsyncClient(
            timeout=20, headers={"Accept": "application/json"}
        ) as client:
            response = await client.post(
                provider.token_url,
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": code,
                    "code_verifier": code_verifier,
                    "redirect_uri": _redirect_uri(name),
                    "grant_type": "authorization_code",
                },
            )
            response.raise_for_status()
            # GitHub answers 200 even when it refuses, without a token.
            token = _Token.model_validate(response.json()).access_token
            client.headers["Authorization"] = f"Bearer {token}"
            return await provider.identity(client)
    except (httpx.HTTPError, ValueError) as exc:
        # Not the cause itself: a validation error quotes the provider's answer.
        raise SignInFailedError(f"{name}: {type(exc).__name__}") from None


async def _get(client: httpx.AsyncClient, url: str) -> Any:
    response = await client.get(url)
    response.raise_for_status()
    return response.json()


def _redirect_uri(name: ProviderName) -> str:
    return f"{settings.APP_URL}/v2/auth/{name}/callback"
