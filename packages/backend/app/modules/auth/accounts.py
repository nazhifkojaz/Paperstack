"""Which account a sign-in belongs to."""

import logging

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.models import User, UserOAuthAccount
from app.modules.auth.providers import Identity

logger = logging.getLogger(__name__)


class UseOtherProviderError(Exception):
    """This address belongs to a user who signed up with another provider."""

    def __init__(self, provider: str) -> None:
        super().__init__(provider)
        self.provider = provider


async def find_or_create_user(db: AsyncSession, identity: Identity) -> User:
    """The user behind an identity, new if there is none yet. The caller commits.

    Leaves the GitHub and Google tokens of an existing account alone: older papers
    are still read with them. Raises ``UseOtherProviderError``.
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
        account.email_verified = True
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
    """The user who has proved that this address, verified just now, is theirs too.

    Without that proof, whoever once signed up with someone else's address would
    share an account with them from the day they join.
    """
    if email is None:
        return None
    user = await db.scalar(
        select(User)
        .join(UserOAuthAccount, UserOAuthAccount.user_id == User.id)
        .where(
            func.lower(UserOAuthAccount.email) == email.lower(),
            UserOAuthAccount.email_verified,
        )
        .order_by(User.created_at)
        .limit(1)
    )
    if user is not None:
        return user
    # Probably the same person, from before we noted what was verified. Signing in
    # the way they did before proves it, and connects the two from then on.
    provider = await db.scalar(
        select(UserOAuthAccount.provider)
        .join(User, UserOAuthAccount.user_id == User.id)
        .where(func.lower(User.email) == email.lower())
        .limit(1)
    )
    if provider is not None:
        raise UseOtherProviderError(provider)
    return None


def _make_admin_if_listed(user: User, verified_email: str | None) -> None:
    """ADMIN_EMAILS only ever adds admins; the console is where they are removed."""
    if (
        verified_email
        and verified_email.lower() in settings.admin_email_set
        and user.role != "admin"
    ):
        logger.info("Promoting user %s to admin via ADMIN_EMAILS", user.id)
        user.role = "admin"
