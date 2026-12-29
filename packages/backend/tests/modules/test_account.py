"""What the settings of the new app show about an account."""

import uuid

from app.db.models import User, UserOAuthAccount


async def test_logins_and_what_is_stored(browser, db_session, test_user, paper):
    other = User(id=uuid.uuid4(), username="someone", storage_provider="github")
    db_session.add(other)
    await db_session.flush()
    for user, provider, email in (
        (test_user, "google", "ada@example.org"),
        (other, "google", "someone@example.org"),
    ):
        db_session.add(
            UserOAuthAccount(
                user_id=user.id,
                provider=provider,
                provider_user_id=f"{user.id}-{provider}",
                email=email,
            )
        )
    await paper(storage_key="papers/1.pdf", file_size=3_000_000_000)
    await paper(storage_key="papers/2.pdf", file_size=5)
    await paper(
        storage_key=None, file_size=70
    )  # still in the user's own GitHub repo or Drive
    await paper(user=other, storage_key="papers/3.pdf", file_size=900)

    assert (await browser.get("/v2/account")).json() == {
        "logins": [
            {"provider": "github", "email": None},
            {"provider": "google", "email": "ada@example.org"},
        ],
        "files": 2,
        "bytes": 3_000_000_005,
        "bytes_limit": 1_000_000_000,
    }


async def test_an_account_without_papers(browser):
    account = (await browser.get("/v2/account")).json()
    assert (account["files"], account["bytes"]) == (0, 0)
