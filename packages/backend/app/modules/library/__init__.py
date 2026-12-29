"""The library of the new app: its papers, how they are found and how they get in."""

from app.modules.library.details import find_details
from app.modules.library.routes import own_paper, router

__all__ = ["find_details", "own_paper", "router"]
