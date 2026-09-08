"""signup profile fields

Adds the four columns the signup step writes: `username`, `affiliation`,
`research_interests`, and `profile_completed_at`.

`username` is the point of the migration. It is the first identity on `users`
that the user picks themselves and that does not depend on which OAuth provider
they arrived through — `github_login` exists only for GitHub accounts, `sub`
only for Google ones, and `display_name` is neither unique nor chosen.

Existing rows must come out the other side with a usable handle and no
interruption, so the column is added nullable, backfilled, deduplicated, and
only then constrained. `profile_completed_at` is deliberately left null for
every existing row: the backfill *assigns* a handle but the user never *chose*
one, and that distinction is exactly what makes them see the setup screen once
on their next login with the value prefilled. A null-handle test could not tell
the two apart after the backfill, which is why the gate is a timestamp.

The backfill runs in raw SQL rather than through the ORM. Loading every user
into Python to write one column does not scale, and this has to run against a
live database.

Three traps, all handled below:

* **Reserved names.** A user whose `github_login` is literally `admin` would
  otherwise be handed a handle that shadows a route. The same reserved list the
  validator uses is applied here.
* **Suffix collisions.** Appending `-2` to deduplicate can itself collide with
  a user who genuinely is `alice-2`. One pass is not enough, so a second pass
  walks each survivor's suffix upward, checking against the live table, until
  the name is unused — collision-free by construction rather than by odds.
* **Length overflow.** A long base plus a numeric suffix would exceed
  `String(30)`, so the base is capped at 20.

Revision ID: 7c1a4b9e2d05
Revises: dc312f72ec36
Create Date: 2026-09-01

"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "7c1a4b9e2d05"
down_revision = "dc312f72ec36"
branch_labels = None
depends_on = None


# Kept in lockstep with RESERVED_USERNAMES in app/core/username.py. Copied
# literally rather than imported: a migration describes the schema at this
# revision, and must not change meaning when the constant is later edited.
RESERVED = (
    "admin",
    "api",
    "auth",
    "login",
    "logout",
    "settings",
    "library",
    "viewer",
    "shared",
    "share",
    "chat",
    "me",
    "new",
    "paperstack",
    "support",
    "help",
    "root",
    "system",
    "static",
    "assets",
    "about",
    "terms",
    "privacy",
    "null",
    "undefined",
)


def upgrade() -> None:
    op.add_column("users", sa.Column("username", sa.String(30), nullable=True))
    op.add_column("users", sa.Column("affiliation", sa.String(200), nullable=True))
    op.add_column(
        "users", sa.Column("research_interests", postgresql.JSONB, nullable=True)
    )
    op.add_column(
        "users",
        sa.Column("profile_completed_at", sa.DateTime(timezone=True), nullable=True),
    )

    reserved_sql = ", ".join(f"'{name}'" for name in RESERVED)

    # Pass 1 — derive a sanitized base handle, then deduplicate it.
    # Preference order is github_login, then the local-part of the email, then
    # a UUID-derived fallback. The base is capped at 20 characters so that a
    # `-<row_number>` suffix always fits inside String(30).
    op.execute(
        f"""
        WITH base AS (
            SELECT u.id,
                   left(COALESCE(
                       NULLIF(regexp_replace(lower(COALESCE(u.github_login, '')),
                              '[^a-z0-9_-]', '', 'g'), ''),
                       NULLIF(regexp_replace(lower(split_part(COALESCE(u.email, ''), '@', 1)),
                              '[^a-z0-9_-]', '', 'g'), ''),
                       ''
                   ), 20) AS raw,
                   replace(u.id::text, '-', '') AS hex
            FROM users u
        ),
        safe AS (
            SELECT id,
                   CASE WHEN length(raw) >= 3
                         AND raw !~ '^[_-]'
                         AND raw !~ '[_-]$'
                         AND raw NOT IN ({reserved_sql})
                        THEN raw
                        ELSE 'user-' || left(hex, 12)
                   END AS name
            FROM base
        ),
        numbered AS (
            SELECT id, name,
                   row_number() OVER (PARTITION BY name ORDER BY id) AS rn
            FROM safe
        )
        UPDATE users u
        SET username = CASE WHEN n.rn = 1 THEN n.name
                            ELSE n.name || '-' || n.rn END
        FROM numbered n
        WHERE u.id = n.id
        """
    )

    # Pass 2 — the correctness backstop. Pass 1 resolves the common case in one
    # statement, but its suffix can itself collide: a real `alice-2` sitting
    # next to the `alice-2` pass 1 just generated from a duplicate `alice`.
    #
    # This loop settles it by construction rather than by probability. Each
    # iteration takes one duplicate and walks n upward until the candidate is
    # unused *against the live table*, so it cannot collide with a name pass 1
    # assigned, a name a previous iteration assigned, or a real user's handle.
    # It terminates because every iteration strictly reduces the duplicate
    # count, and it is cheap because it only ever visits actual duplicates.
    #
    # A UUID-derived fallback was tried here first and rejected: `left(hex, 12)`
    # is only unique if UUID prefixes differ, which is true of gen_random_uuid()
    # but is an assumption a migration should not need to make.
    #
    # The base is truncated to 22 so `<base>-<n>` fits String(30) for any n
    # this could plausibly reach.
    op.execute(
        """
        DO $$
        DECLARE
            dup RECORD;
            candidate text;
            n int;
        BEGIN
            LOOP
                SELECT t.id, t.username INTO dup
                FROM (
                    SELECT id, username,
                           row_number() OVER (
                               PARTITION BY lower(username) ORDER BY id
                           ) AS rn
                    FROM users
                ) t
                WHERE t.rn > 1
                LIMIT 1;

                EXIT WHEN NOT FOUND;

                n := 2;
                LOOP
                    candidate := left(dup.username, 22) || '-' || n;
                    EXIT WHEN NOT EXISTS (
                        SELECT 1 FROM users
                        WHERE lower(username) = lower(candidate)
                    );
                    n := n + 1;
                END LOOP;

                UPDATE users SET username = candidate WHERE id = dup.id;
            END LOOP;
        END $$
        """
    )

    # Case-insensitive uniqueness via a functional index rather than citext:
    # no extension to install, and it works the same on Neon as locally.
    op.execute("CREATE UNIQUE INDEX uq_users_username_lower ON users (lower(username))")
    op.alter_column("users", "username", nullable=False)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_users_username_lower")
    op.drop_column("users", "profile_completed_at")
    op.drop_column("users", "research_interests")
    op.drop_column("users", "affiliation")
    op.drop_column("users", "username")
