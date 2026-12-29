"""A collection in the new app: its papers side by side, on a map and in one text."""

from app.modules.collections.briefing import Briefing, Piece, Point, read_briefing
from app.modules.collections.routes import router

__all__ = ["Briefing", "Piece", "Point", "read_briefing", "router"]
