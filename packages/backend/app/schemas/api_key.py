from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


class ApiKeyCreate(BaseModel):
    provider: Literal["opencode"]
    api_key: str = Field(..., min_length=1, max_length=512)

    @field_validator("api_key")
    @classmethod
    def _strip(cls, value: str) -> str:
        # A key pasted with a trailing newline is the same key; a blank one isn't one.
        value = value.strip()
        if not value:
            raise ValueError("api_key is empty")
        return value


class ApiKeyResponse(BaseModel):
    """One connected key, never the key itself."""

    provider: Literal["opencode"]
    key_preview: str
    created_at: datetime
    # When the provider last accepted it; null for keys stored before checks.
    verified_at: Optional[datetime] = None
    # Which plans the key reaches: 'go' and/or 'zen'.
    plans: Optional[list[str]] = None


class ApiKeyListResponse(BaseModel):
    keys: list[ApiKeyResponse]
