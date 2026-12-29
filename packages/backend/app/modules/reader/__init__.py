"""The reader of the new app: highlights and notes on a paper."""

from app.modules.reader.highlights import (
    Highlight,
    HighlightList,
    read_highlights,
)
from app.modules.reader.routes import router

__all__ = ["Highlight", "HighlightList", "read_highlights", "router"]
