"""Rules for the Paperstack handle.

One module because the rules are needed in three places — the availability
endpoint, the setup endpoint, and the migration that backfills existing rows —
and a copy that drifts from the others is worse than no check at all.

Handles are **lowercase-canonical**. Allowing mixed case would mean storing a
display casing while matching case-insensitively, which invites two accounts
that differ only by capitalisation and the confusable-character problems that
follow. `display_name` carries the human-readable identity; this is a key.
"""

import re

# Kept in lockstep with the RESERVED tuple in migration 7c1a4b9e2d05. Anything
# that is, or could plausibly become, a top-level route belongs here — a handle
# that shadows /settings or /admin is a support ticket waiting to happen.
RESERVED_USERNAMES = frozenset(
    {
        "admin",
        "api",
        "auth",
        "login",
        "logout",
        "settings",
        "library",
        "viewer",
        "shared",
        "share",
        "chat",
        "me",
        "new",
        "paperstack",
        "support",
        "help",
        "root",
        "system",
        "static",
        "assets",
        "about",
        "terms",
        "privacy",
        "null",
        "undefined",
    }
)

MIN_LENGTH = 3
MAX_LENGTH = 30

# Letters, digits, hyphen, underscore. Must start and end on a letter or digit,
# so a handle can never be mistaken for a flag, a path fragment, or padding.
_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9_-]*[a-z0-9])?$")


def normalize_username(raw: str | None) -> str:
    """Fold input to the single canonical form: trimmed and lowercased."""
    return (raw or "").strip().lower()


def validate_username(raw: str | None) -> tuple[bool, str | None]:
    """Check a handle against the rules.

    Returns ``(ok, reason)``. ``reason`` is user-facing copy meant to be shown
    verbatim on the field, not an error code — the caller should not have to
    translate it.
    """
    name = normalize_username(raw)

    if len(name) < MIN_LENGTH:
        return False, f"Handles are at least {MIN_LENGTH} characters."
    if len(name) > MAX_LENGTH:
        return False, f"Handles are at most {MAX_LENGTH} characters."
    if not _PATTERN.match(name):
        return False, (
            "Use letters, numbers, hyphens, and underscores. "
            "Start and end with a letter or number."
        )
    if name in RESERVED_USERNAMES:
        return False, "That handle is reserved."

    return True, None
