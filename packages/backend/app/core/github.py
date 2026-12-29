import httpx
from typing import Any, Dict, Optional
from app.core.config import settings

GITHUB_OAUTH_URL = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_USER_URL = "https://api.github.com/user"
GITHUB_EMAILS_URL = "https://api.github.com/user/emails"


async def get_github_access_token(code: str) -> Optional[str]:
    async with httpx.AsyncClient() as client:
        response = await client.post(
            GITHUB_TOKEN_URL,
            data={
                "client_id": settings.GITHUB_CLIENT_ID,
                "client_secret": settings.GITHUB_CLIENT_SECRET,
                "code": code,
            },
            headers={"Accept": "application/json"},
        )
        if response.status_code != 200:
            return None
        data = response.json()
        return data.get("access_token")


async def get_github_user(access_token: str) -> Optional[Dict[str, Any]]:
    async with httpx.AsyncClient() as client:
        response = await client.get(
            GITHUB_USER_URL,
            headers={
                "Authorization": f"token {access_token}",
                "Accept": "application/json",
            },
        )
        if response.status_code != 200:
            return None
        return response.json()


async def get_github_emails(
    access_token: str, public_email: Optional[str] = None
) -> Optional[str]:
    """Fetch a verified email address of the user from GitHub.

    That is the one on their public profile if GitHub has verified it, else their
    primary one. None if neither is verified.
    """
    async with httpx.AsyncClient() as client:
        response = await client.get(
            GITHUB_EMAILS_URL,
            headers={
                "Authorization": f"token {access_token}",
                "Accept": "application/json",
            },
        )
        if response.status_code != 200:
            return None
        verified = [email for email in response.json() if email.get("verified")]
        for email in verified:
            if public_email and email["email"].lower() == public_email.lower():
                return email["email"]
        return next((e["email"] for e in verified if e.get("primary")), None)
