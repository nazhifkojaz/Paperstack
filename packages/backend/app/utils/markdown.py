import re


def without_emphasis(text: str) -> str:
    """The words as they are on the page. The text we take out of a PDF is Markdown,
    where a formula can read ``_x_ = 0 _._ 1``, and models quote it like that."""
    text = re.sub(r"\*\*(\S(?:.*?\S)?)\*\*", r"\1", text, flags=re.DOTALL)
    return re.sub(r"(?<!\w)_(\S(?:.*?\S)?)_(?!\w)", r"\1", text, flags=re.DOTALL)
