"""Notes from before explanations had a place of their own.

Explanations used to be added to the user's note, below a heading. New ones are in
the annotation's metadata, but the old notes are still in the database.
"""

# pyright: strict

import re

_AI_BLOCK = re.compile(
    r"(?:^|\n{2,})\[AI Explanation\s*[—-]\s*([^\]]+)\]\s*"
    r"([\s\S]*?)(?=\n{2,}\[AI Explanation\s*[—-]|\s*$)"
)


def split_note(note: str | None) -> tuple[str | None, str | None]:
    """The user's own note, and the last explanation that was added to it."""
    if not note:
        return None, None
    explanations = [block[2].strip() for block in _AI_BLOCK.finditer(note)]
    own = _AI_BLOCK.sub("", note).strip()
    return own or None, next((text for text in reversed(explanations) if text), None)
