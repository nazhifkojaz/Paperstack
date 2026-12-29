"""Notes from before explanations had a place of their own.

Explanations used to be added to the user's note, below a heading. New ones are in
the annotation's metadata, but the old notes are still in the database.
"""

# pyright: strict

import re

_HEADING = re.compile(r"^\[AI Explanation {0,4}[—-][^\]\n]{1,100}\]", re.MULTILINE)


def split_note(note: str | None) -> tuple[str | None, str | None]:
    """The user's own note, and the last explanation that was added to it."""
    own, *explanations = (part.strip() for part in _HEADING.split(note or ""))
    return own or None, next((text for text in reversed(explanations) if text), None)
