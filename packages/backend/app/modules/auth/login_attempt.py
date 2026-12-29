"""What the browser has to bring back from the provider's sign-in page.

Kept in a short-lived, encrypted cookie. It proves that the browser that returns
is the one that left, so nobody can sign someone else in to their own account.
"""

import base64
import hashlib
import secrets
from typing import Self

from cryptography.fernet import InvalidToken
from pydantic import BaseModel, Field, ValidationError

from app.core.security import fernet
from app.modules.auth.providers import ProviderName

LIFETIME_SECONDS = 600


def _random() -> str:
    return secrets.token_urlsafe(32)


class LoginAttempt(BaseModel):
    provider: ProviderName
    next: str
    state: str = Field(default_factory=_random)
    code_verifier: str = Field(default_factory=_random)

    @property
    def code_challenge(self) -> str:
        digest = hashlib.sha256(self.code_verifier.encode()).digest()
        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()

    def to_cookie(self) -> str:
        return fernet.encrypt(self.model_dump_json().encode()).decode()

    @classmethod
    def from_cookie(cls, value: str | None) -> Self | None:
        try:
            data = fernet.decrypt((value or "").encode(), ttl=LIFETIME_SECONDS)
            return cls.model_validate_json(data)
        except (InvalidToken, ValidationError):
            return None


def safe_next(path: str) -> str:
    """A path on our own site to go to after signing in, or the start page.

    Browsers read "//evil.com" and "/\\evil.com" as another site.
    """
    ours = path.startswith("/") and path[1:2] not in ("/", "\\")
    return path if ours and path.isprintable() and len(path) <= 500 else "/"
