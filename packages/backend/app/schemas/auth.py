import uuid
from pydantic import BaseModel, ConfigDict
from typing import Optional


class Token(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str


class TokenPayload(BaseModel):
    sub: Optional[str] = None


class RefreshTokenRequest(BaseModel):
    refresh_token: str


class UserResponse(BaseModel):
    id: uuid.UUID
    email: Optional[str] = None
    display_name: Optional[str] = None
    avatar_url: Optional[str] = None
    storage_provider: str
    # Exposed so the client can hide admin nav and render tier-aware UI. Both
    # are advisory client-side: every real check happens in require_admin and
    # the quota/model resolution paths.
    role: str = "user"
    tier: str = "free"
    model_config = ConfigDict(from_attributes=True)
