"""What belongs to an account as a whole, rather than to its papers."""

from app.modules.account.deletion import run_account_deletion
from app.modules.account.routes import router

__all__ = ["router", "run_account_deletion"]
