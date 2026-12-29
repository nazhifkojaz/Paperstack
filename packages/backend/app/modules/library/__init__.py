"""The library of the new app: its papers, how they are found and how they get in."""

from app.modules.library.adding import KnownPaper, add_known_paper
from app.modules.library.details import export_bibtex, find_details
from app.modules.library.names import family_names
from app.modules.library.papers import (
    AddedPaper,
    Paper,
    read_collection,
    read_papers,
)
from app.modules.library.routes import own_paper, router

__all__ = [
    "AddedPaper",
    "KnownPaper",
    "Paper",
    "add_known_paper",
    "export_bibtex",
    "family_names",
    "find_details",
    "own_paper",
    "read_collection",
    "read_papers",
    "router",
]
