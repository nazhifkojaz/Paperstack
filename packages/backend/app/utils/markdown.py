import re

# People can send us any text, so these take one pass however it is written: from
# where one match could start, neither looks further than where the next one could.
_BOLD = re.compile(r"\*\*(?=\S)([^*]+)(?<=\S)\*\*")
_ITALIC = re.compile(
    r"(?<!\w)_(?=\S)([^_]+(?:(?<=\w)_(?=\w)[^_]+)*)(?<=\S)_(?!\w)",
)
_LONGEST = 20_000  # more than any quote


def without_emphasis(text: str) -> str:
    """The words as they are on the page. The text we take out of a PDF is Markdown,
    where a formula can read ``_x_ = 0 _._ 1``, and models quote it like that."""
    if len(text) > _LONGEST:
        return text
    return _ITALIC.sub(r"\1", _BOLD.sub(r"\1", text))
