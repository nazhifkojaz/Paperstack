"""Who is asking: sign-in with GitHub or Google, and sessions.

The new app signs in here and gets a session cookie. The current site keeps its
own login (app/api/routes/auth.py), which hands out tokens, until the switch.
"""

from app.modules.auth.current_user import get_current_user
from app.modules.auth.routes import router

__all__ = ["get_current_user", "router"]
