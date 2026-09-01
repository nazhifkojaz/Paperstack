"""Request and response shapes for the signup step and later profile edits."""

from typing import Optional

from pydantic import BaseModel, Field, field_validator

MAX_INTERESTS = 5
MAX_INTEREST_LENGTH = 40


def clean_interests(value: Optional[list[str]]) -> Optional[list[str]]:
    """Normalise a research-interest list: trim, cap, de-duplicate.

    Truncating and de-duplicating rather than rejecting is deliberate. A chip
    input produces stray duplicates and trailing whitespace through ordinary
    use, and failing an entire signup submit over one is hostile when the
    intent is unambiguous.
    """
    if value is None:
        return None

    seen: set[str] = set()
    cleaned: list[str] = []
    for item in value:
        collapsed = " ".join((item or "").split())[:MAX_INTEREST_LENGTH]
        if not collapsed or collapsed.lower() in seen:
            continue
        seen.add(collapsed.lower())
        cleaned.append(collapsed)

    return cleaned[:MAX_INTERESTS]


class ProfileSetupRequest(BaseModel):
    """The one-time signup submit. Only the handle is required."""

    username: str
    display_name: Optional[str] = Field(default=None, max_length=255)
    affiliation: Optional[str] = Field(default=None, max_length=200)
    research_interests: Optional[list[str]] = None

    @field_validator("research_interests")
    @classmethod
    def _clean(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        return clean_interests(value)


class ProfileUpdateRequest(BaseModel):
    """Post-setup edits from Settings.

    `username` is deliberately absent. Changing a handle means invalidating
    anything that resolves a user by it, and the one moment an existing user
    needs to change the handle the migration assigned them is the setup screen,
    where they still can.
    """

    display_name: Optional[str] = Field(default=None, max_length=255)
    affiliation: Optional[str] = Field(default=None, max_length=200)
    research_interests: Optional[list[str]] = None

    @field_validator("research_interests")
    @classmethod
    def _clean(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        return clean_interests(value)


class UsernameAvailability(BaseModel):
    """Advisory answer for the typeahead. Never authoritative — see the route."""

    username: str
    available: bool
    reason: Optional[str] = None
