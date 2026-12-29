import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from app.core.config import settings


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
    username: Optional[str] = None
    display_name: Optional[str] = None
    avatar_url: Optional[str] = None
    affiliation: Optional[str] = None
    research_interests: Optional[list[str]] = None
    storage_provider: str
    # Whether new papers go to Paperstack's own storage. If so, the setting above
    # only says where older ones may still be.
    files_hosted: bool = Field(default_factory=lambda: settings.files_hosted)
    # Drives the client-side signup gate. Advisory in exactly the same sense as
    # `role` and `tier` below: the real check is deps.require_profile_completed,
    # applied in main.py to every router except /auth, /profile, and /admin.
    profile_completed: bool = False
    # Exposed so the client can hide admin nav and render tier-aware UI. Both
    # are advisory client-side: every real check happens in require_admin and
    # the quota/model resolution paths.
    role: str = "user"
    tier: str = "free"
    # When the account goes, if its owner asked for that. They can still undo it.
    delete_after: Optional[datetime] = None
    model_config = ConfigDict(from_attributes=True)
