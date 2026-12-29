"""Which account a sign-in belongs to."""

import logging

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.models import User, UserOAuthAccount
from app.modules.auth.providers import Identity

logger = logging.getLogger(__name__)


async def find_or_create_user(db: AsyncSession, identity: Identity) -> User:
    """The user behind an identity, new if there is none yet. The caller commits.

    Leaves the GitHub and Google tokens of an existing account alone: older papers
    are still read with them.
    """
    account = await db.scalar(
        select(UserOAuthAccount).where(
            UserOAuthAccount.provider == identity.provider,
            UserOAuthAccount.provider_user_id == identity.subject,
        )
    )
    if account is not None:
        user = await db.get_one(User, account.user_id)
    else:
        user = await _user_with_email(db, identity.email)
        if user is None:
            user = User(email=identity.email, storage_provider=identity.provider)
            db.add(user)
            await db.flush()
        account = UserOAuthAccount(
            user_id=user.id,
            provider=identity.provider,
            provider_user_id=identity.subject,
        )
        db.add(account)

    if identity.email:
        account.email = identity.email
        user.email = user.email or identity.email
    if identity.github_login:
        account.extra_data = {
            **(account.extra_data or {}),
            "github_login": identity.github_login,
        }
    # Only to start with: both can be changed in the profile.
    user.display_name = user.display_name or identity.name
    user.avatar_url = user.avatar_url or identity.avatar_url
    _make_admin_if_listed(user, identity.email)
    return user


async def _user_with_email(db: AsyncSession, email: str | None) -> User | None:
    """An existing user with this address, which the provider has verified."""
    if email is None:
        return None
    return await db.scalar(
        select(User)
        .where(func.lower(User.email) == email.lower())
        .order_by(User.created_at)
        .limit(1)
    )


def _make_admin_if_listed(user: User, verified_email: str | None) -> None:
    """ADMIN_EMAILS only ever adds admins; the console is where they are removed."""
    if (
        verified_email
        and verified_email.lower() in settings.admin_email_set
        and user.role != "admin"
    ):
        logger.info("Promoting user %s to admin via ADMIN_EMAILS", user.id)
        user.role = "admin"
