"""Request and response shapes for the signup step and later profile edits."""

from typing import Annotated, Optional

from pydantic import BaseModel, Field, field_validator

MAX_INTERESTS = 5
MAX_INTEREST_LENGTH = 40

# Parse-time bounds, distinct from the rules above. `clean_interests` truncates
# and de-duplicates because that is the kind way to treat a chip input, but it
# has to iterate the list and build a set of every distinct value before it can
# truncate — so an unbounded list is unbounded work on an authenticated POST.
# These caps are set well above anything the UI can produce: they exist to stop
# absurd input from being parsed at all, not to reject a real submission.
MAX_INTERESTS_SUBMITTED = 50
MAX_INTEREST_SUBMITTED_LENGTH = 200
# Comfortably past MAX_LENGTH in app/core/username.py, so an over-long handle
# still gets that module's user-facing message rather than a Pydantic error.
MAX_USERNAME_SUBMITTED_LENGTH = 100

SubmittedInterest = Annotated[str, Field(max_length=MAX_INTEREST_SUBMITTED_LENGTH)]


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

    username: str = Field(max_length=MAX_USERNAME_SUBMITTED_LENGTH)
    display_name: Optional[str] = Field(default=None, max_length=255)
    affiliation: Optional[str] = Field(default=None, max_length=200)
    research_interests: Optional[list[SubmittedInterest]] = Field(
        default=None, max_length=MAX_INTERESTS_SUBMITTED
    )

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
    research_interests: Optional[list[SubmittedInterest]] = Field(
        default=None, max_length=MAX_INTERESTS_SUBMITTED
    )

    @field_validator("research_interests")
    @classmethod
    def _clean(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        return clean_interests(value)


class UsernameAvailability(BaseModel):
    """Advisory answer for the typeahead. Never authoritative — see the route."""

    username: str
    available: bool
    reason: Optional[str] = None
