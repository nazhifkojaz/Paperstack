from datetime import date, datetime
from typing import Optional, Any
import uuid

from app.core.username import generate_placeholder_username
from app.schemas.types import ContextChunkDict
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Float,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID, ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from pgvector.sqlalchemy import HALFVEC


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'admin')", name="ck_users_role"),
        CheckConstraint("tier IN ('free', 'paid')", name="ck_users_tier"),
        # Case-insensitive uniqueness on the handle. Declared here as well as
        # in migration 7c1a4b9e2d05 so the two agree: the test database is
        # built by Base.metadata.create_all, not by Alembic, and without this
        # the constraint that makes a concurrent claim fail would be absent
        # from every test — the 409 path would pass for the wrong reason.
        Index("uq_users_username_lower", text("lower(username)"), unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    # Authorization: gates the /admin console. Orthogonal to `tier` on purpose,
    # so an admin can sit on the free tier and reproduce what free users see.
    role: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'user'")
    )  # 'user' | 'admin'
    # Entitlement: governs daily in-house quotas and model access. Set manually
    # by an admin — there is no billing integration.
    tier: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'free'")
    )  # 'free' | 'paid'
    # Set while a deletion that its owner asked for waits (modules/account).
    delete_after: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # Deprecated: GitHub OAuth moved to UserOAuthAccount
    github_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, unique=True, nullable=True
    )
    github_login: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    access_token: Mapped[Optional[str]] = mapped_column(
        String, nullable=True
    )  # deprecated encrypted token
    repo_created: Mapped[bool] = mapped_column(Boolean, default=False)
    # Provider-agnostic fields
    # The Paperstack handle — the identity the user picks at signup, and the
    # only one that does not depend on which provider they arrived through.
    # Lowercase-canonical (see app/core/username.py), with a unique index on
    # lower(username) so casing can never fork one handle into two accounts.
    #
    # NOT NULL here as well as in migration 7c1a4b9e2d05, and not merely for
    # tidiness: the test database is built by Base.metadata.create_all, so a
    # column left nullable in Python is nullable in every test while being NOT
    # NULL in production — an insert that omits it then passes the whole suite
    # and 500s on the first real signup. The Python-side default is what keeps
    # the two agreeing: an account that has not chosen a handle still gets one.
    # It is deliberately not a marker for "signup unfinished" — after the
    # migration's backfill every row has a handle, so only
    # profile_completed_at can tell a finished account from an unfinished one.
    username: Mapped[str] = mapped_column(
        String(30), nullable=False, default=generate_placeholder_username
    )
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    storage_provider: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default=text("'github'")
    )
    display_name: Mapped[Optional[str]] = mapped_column(String(255))
    avatar_url: Mapped[Optional[str]] = mapped_column(String)
    affiliation: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    # list[str]. The schema layer caps it at 5 entries of 40 characters and
    # de-duplicates rather than rejecting — a chip input produces stray
    # duplicates through ordinary use, and failing a whole submit over one
    # would be hostile.
    research_interests: Mapped[Optional[list[str]]] = mapped_column(
        JSONB, nullable=True
    )
    # The signup gate. Null means setup was never completed, which is true of a
    # brand-new account *and* of a pre-existing one whose handle the migration
    # assigned — both should see the setup screen exactly once. This is why the
    # gate is a timestamp and not `username IS NULL`: after the backfill every
    # user has a handle, so a null handle could no longer tell the two apart.
    profile_completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    color_labels: Mapped[Optional[dict[str, str]]] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=text("now()")
    )

    @property
    def profile_completed(self) -> bool:
        """Whether the user has finished signup.

        Exposed on UserResponse — Pydantic's `from_attributes` reads plain
        properties — so the client gate can ask one boolean question instead of
        reasoning about a timestamp.
        """
        return self.profile_completed_at is not None


class LLMModelConfig(Base):
    """Live model catalog. Seeded from app.constants.models, edited from /admin.

    Rows are never required: config_service falls back to the built-in catalog
    when this table is empty, so a fresh or unreachable database still serves
    chat rather than presenting a user with no selectable models.
    """

    __tablename__ = "llm_models"
    __table_args__ = (
        CheckConstraint(
            "provider IN ('opencode', 'anthropic')",
            name="ck_llm_models_provider",
        ),
        CheckConstraint("min_tier IN ('free', 'paid')", name="ck_llm_models_min_tier"),
        CheckConstraint(
            "credit_multiplier > 0", name="ck_llm_models_credit_multiplier"
        ),
        Index("idx_llm_models_enabled_sort", "enabled", "sort_order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    model_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    # Provider-side id this model is really served by. Null means model_id is
    # sent upstream as-is; a value makes model_id a branded alias (the Paper*
    # models), re-pointable from /admin without touching user preferences.
    upstream_model: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    # App-key rows only: the OpenCode upstream to retry on when this row's own
    # provider can't answer — Claude's monthly pool running dry, an outage, a
    # refusal. Null means settings.OPENCODE_FALLBACK_MODEL.
    fallback_model: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    # Who serves it on our keys: 'opencode' or 'anthropic', one app-key pool
    # (config_service.APP_KEY_PROVIDERS). Models on a user's own key are not
    # catalogued: users pick those straight from the provider's list.
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("''")
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    # Minimum tier that may select this model; see config_service.models_for_tier.
    min_tier: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'free'")
    )
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    is_provider_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # Verified native tool-calling support (agent harness). Seeded from the
    # smoke script's verdicts; editable from /admin. Models without it stay on
    # the one-shot RAG path.
    supports_tools: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # Weight applied to (input + output) tokens when charging the credit
    # budget. Heavier models cost more of the same daily pool; see
    # config_service.credit_multiplier_for.
    credit_multiplier: Mapped[float] = mapped_column(
        Numeric(6, 2), nullable=False, server_default=text("1.0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=text("now()")
    )


class TierQuota(Base):
    """Per-(tier, feature) daily allowance. -1 means unlimited."""

    __tablename__ = "tier_quotas"
    __table_args__ = (
        UniqueConstraint("tier", "feature", name="uq_tier_quotas_tier_feature"),
        CheckConstraint("tier IN ('free', 'paid')", name="ck_tier_quotas_tier"),
        CheckConstraint("daily_limit >= -1", name="ck_tier_quotas_daily_limit"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tier: Mapped[str] = mapped_column(String(16), nullable=False)
    feature: Mapped[str] = mapped_column(String(40), nullable=False)
    daily_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=text("now()")
    )


class AppSetting(Base):
    """Runtime override for one allowlisted knob from app.core.config.

    Only keys in the Phase C allowlist are ever written here. Secrets are not
    merely uneditable but unreadable through the admin API, which reads this
    table rather than the Settings object.
    """

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=text("now()")
    )


class AdminAuditLog(Base):
    """Forensic trail for admin mutations.

    Once config is editable at runtime there is no git blame to consult when
    "the models changed and chat broke" — the before/after payloads are the
    only record of what happened.
    """

    __tablename__ = "admin_audit_log"
    __table_args__ = (
        Index("idx_admin_audit_created", "created_at"),
        Index("idx_admin_audit_actor", "actor_user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    # SET NULL rather than CASCADE: deleting an admin must not erase the record
    # of what they changed.
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str] = mapped_column(String(40), nullable=False)
    target_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    before: Mapped[Optional[Any]] = mapped_column(JSONB, nullable=True)
    after: Mapped[Optional[Any]] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class UserOAuthAccount(Base):
    __tablename__ = "user_oauth_accounts"
    __table_args__ = (
        UniqueConstraint("provider", "provider_user_id", name="uq_oauth_provider_user"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(
        String(10), nullable=False
    )  # 'github' | 'google'
    provider_user_id: Mapped[str] = mapped_column(
        String(255), nullable=False
    )  # GitHub numeric ID or Google sub
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # Whether the provider told us that this address is really theirs. Only then may
    # it connect another login to the same user.
    email_verified: Mapped[bool] = mapped_column(server_default=text("false"))
    # For the user's GitHub repo or Google Drive. None if they only ever signed in
    # with the new login, which doesn't ask for access to those.
    encrypted_access_token: Mapped[Optional[str]] = mapped_column(Text)
    encrypted_refresh_token: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    token_expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    extra_data: Mapped[Optional[Any]] = mapped_column(
        JSONB, nullable=True
    )  # provider-specific (github_login, drive_folder_id, …)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=text("now()")
    )


class UserSession(Base):
    """A browser signed in to the new app (app/modules/auth)."""

    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    device: Mapped[str] = mapped_column(String(255))  # the browser's user agent
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Pdf(Base):
    __tablename__ = "pdfs"
    __table_args__ = (
        UniqueConstraint("user_id", "filename", name="uq_pdfs_user_filename"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    filename: Mapped[str] = mapped_column(String(500), nullable=False)
    github_sha: Mapped[Optional[str]] = mapped_column(String(40))
    drive_file_id: Mapped[Optional[str]] = mapped_column(String(255))
    # Set once the file is in our own storage; the two above are older places.
    storage_key: Mapped[Optional[str]] = mapped_column(String(255))
    sha256: Mapped[Optional[str]] = mapped_column(String(64))
    stored_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # Why the last try to copy it there failed (CopyReason in schemas/admin.py).
    copy_error: Mapped[Optional[str]] = mapped_column(String(20))
    file_size: Mapped[Optional[int]] = mapped_column(BigInteger)
    page_count: Mapped[Optional[int]] = mapped_column(Integer)
    source_url: Mapped[Optional[str]] = mapped_column(String(2048))
    doi: Mapped[Optional[str]] = mapped_column(String(255))
    isbn: Mapped[Optional[str]] = mapped_column(String(20))
    # The page someone was last on, in the new app's reader.
    last_page: Mapped[Optional[int]] = mapped_column(Integer)
    last_read_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=text("now()")
    )

    @property
    def has_file(self) -> bool:
        """Whether we can read its file. False for a linked paper."""
        return bool(self.storage_key or self.github_sha or self.drive_file_id)


class AnnotationSet(Base):
    __tablename__ = "annotation_sets"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    pdf_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pdfs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False, default="Default")
    color: Mapped[Optional[str]] = mapped_column(String(7), default="#FFFF00")
    source: Mapped[Optional[str]] = mapped_column(
        String(20), server_default=text("'manual'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=text("now()")
    )


class Annotation(Base):
    __tablename__ = "annotations"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("annotation_sets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    rects: Mapped[list[dict[str, float]]] = mapped_column(JSONB, nullable=False)
    selected_text: Mapped[Optional[str]] = mapped_column(Text)
    note_content: Mapped[Optional[str]] = mapped_column(Text)
    color: Mapped[Optional[str]] = mapped_column(String(7))
    ann_metadata: Mapped[Optional[Any]] = mapped_column(
        "metadata", JSONB, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=text("now()")
    )


class Collection(Base):
    __tablename__ = "collections"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    parent_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("collections.id", ondelete="CASCADE")
    )
    position: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class PdfCollection(Base):
    __tablename__ = "pdf_collections"

    pdf_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pdfs.id", ondelete="CASCADE"), primary_key=True
    )
    collection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("collections.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class Tag(Base):
    __tablename__ = "tags"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_tags_user_name"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    color: Mapped[Optional[str]] = mapped_column(String(7), default="#808080")


class PdfTag(Base):
    __tablename__ = "pdf_tags"

    pdf_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pdfs.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True
    )


class Citation(Base):
    __tablename__ = "citations"
    __table_args__ = (
        UniqueConstraint("pdf_id", "user_id", name="uq_citations_pdf_user"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    pdf_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pdfs.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    bibtex: Mapped[str] = mapped_column(Text, nullable=False)
    csl_json: Mapped[Optional[Any]] = mapped_column(JSONB)
    doi: Mapped[Optional[str]] = mapped_column(String(255))
    title: Mapped[Optional[str]] = mapped_column(String(1000))
    authors: Mapped[Optional[str]] = mapped_column(Text)
    year: Mapped[Optional[int]] = mapped_column(Integer)
    source: Mapped[Optional[str]] = mapped_column(String(50), default="manual")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=text("now()")
    )


class Share(Base):
    """DEPRECATED — annotation-set sharing, retired 2026-09-01.

    An early experiment that did not prove useful enough to keep. The routes,
    schemas, share dialog, and public viewer page were removed on the signup
    branch; this model and the `shares` table are deliberately retained so the
    data survives and a future revisit is a re-add rather than a rewrite. Both
    original migrations (ba0db7f2ac83, f909f7eeb9e6) are untouched.

    Nothing reads this table today. If you are here to build sharing again,
    note the design flaw that helped kill it: recipients were resolved by
    GitHub login, so Google-only users could never be shared with at all.
    Resolve by `users.username` instead — that column exists now.
    """

    __tablename__ = "shares"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    annotation_set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("annotation_sets.id", ondelete="CASCADE"), nullable=False
    )
    shared_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    shared_with: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE")
    )  # null = public link
    share_token: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    permission: Mapped[str] = mapped_column(
        String(10), default="view"
    )  # 'view' | 'comment'
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class UserApiKey(Base):
    __tablename__ = "user_api_keys"
    __table_args__ = (
        UniqueConstraint("user_id", "provider", name="uq_user_api_keys_user_provider"),
        CheckConstraint(
            "provider IN ('openrouter', 'opencode')", name="ck_user_api_keys_provider"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    encrypted_key: Mapped[str] = mapped_column(Text, nullable=False)
    # OpenCode only: which plans the key was found to reach when it was last
    # checked, 'go' and/or 'zen'. One OpenCode key is account-wide; the plans
    # are entitlements on the account. Null for OpenRouter keys.
    plans: Mapped[Optional[list[str]]] = mapped_column(ARRAY(String(20)), nullable=True)
    # When the provider last accepted the key. Null for keys stored before keys
    # were checked on save.
    verified_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=text("now()")
    )


class AutoHighlightCache(Base):
    __tablename__ = "auto_highlight_cache"
    __table_args__ = (
        UniqueConstraint(
            "pdf_id",
            "user_id",
            "categories",
            "pages",
            name="uq_auto_highlight_cache_pdf_user_cats_pages",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    pdf_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pdfs.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    categories: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    pages: Mapped[list[int]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'pending'")
    )  # 'pending' | 'running' | 'complete' | 'failed' | 'cancelled'
    progress_pct: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    tier: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'quick'")
    )  # 'quick' | 'thorough'
    provider: Mapped[Optional[str]] = mapped_column(String(20))
    llm_response: Mapped[Optional[Any]] = mapped_column(JSONB)
    reasoning_trace: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    annotation_set_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("annotation_sets.id", ondelete="CASCADE")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )

    @property
    def error_message(self) -> Optional[str]:
        if isinstance(self.llm_response, dict):
            error = self.llm_response.get("error")
            if isinstance(error, str):
                return error
        return None


class UserUsageQuota(Base):
    __tablename__ = "user_usage_quotas"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    chat_uses_remaining: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("50")
    )
    explain_uses_remaining: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("30")
    )
    auto_highlight_quick_remaining: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("5")
    )
    auto_highlight_thorough_remaining: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("3")
    )
    summary_uses_remaining: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("10")
    )
    # Today's remaining budget, in millicredits (1 credit = 1,000 weighted
    # tokens, so one millicredit is one weighted token and every charge stays
    # integer). This is the live counter; the five *_remaining columns above
    # are dead weight kept only so a rollback of this deploy is not lossy, and
    # a follow-up migration drops them.
    credit_balance_millis: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("200000")
    )
    reset_at: Mapped[date] = mapped_column(
        Date, nullable=False, server_default=text("(now() AT TIME ZONE 'UTC')::date")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=text("now()")
    )


class PdfIndexStatus(Base):
    __tablename__ = "pdf_index_status"

    pdf_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pdfs.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'not_indexed'")
    )
    # 'not_indexed' | 'indexing' | 'indexed' | 'failed'
    extraction_backend: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    chunk_count: Mapped[Optional[int]] = mapped_column(Integer)
    error_message: Mapped[Optional[str]] = mapped_column(Text)
    indexed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=text("now()")
    )


class PdfSummary(Base):
    __tablename__ = "pdf_summaries"
    __table_args__ = (
        CheckConstraint(
            "status IN ('not_generated', 'generating', 'complete', 'failed')",
            name="ck_pdf_summaries_status",
        ),
    )

    pdf_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pdfs.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'not_generated'")
    )
    progress_pct: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    error_message: Mapped[Optional[str]] = mapped_column(Text)
    tldr: Mapped[Optional[str]] = mapped_column(Text)
    problem: Mapped[Optional[str]] = mapped_column(Text)
    method: Mapped[Optional[str]] = mapped_column(Text)
    dataset: Mapped[Optional[str]] = mapped_column(Text)
    result: Mapped[Optional[str]] = mapped_column(Text)
    contribution: Mapped[Optional[str]] = mapped_column(Text)
    key_claims: Mapped[Optional[list[str]]] = mapped_column(JSONB)
    # Column names the user has manually edited; generation must not
    # overwrite these fields.
    edited_fields: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    paper_embedding: Mapped[Optional[list[float]]] = mapped_column(HALFVEC(1024))
    openalex_id: Mapped[Optional[str]] = mapped_column(String(64))
    referenced_openalex_ids: Mapped[Optional[list[str]]] = mapped_column(JSONB)
    model: Mapped[Optional[str]] = mapped_column(String(100))
    generated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=text("now()")
    )


class CollectionInsight(Base):
    __tablename__ = "collection_insights"
    __table_args__ = (
        UniqueConstraint("collection_id", "kind", name="uq_collection_insight_kind"),
        CheckConstraint(
            "kind IN ('synthesis', 'gaps', 'graph', 'comparison', 'recommendations')",
            name="ck_collection_insight_kind",
        ),
        CheckConstraint(
            "status IN ('generating', 'complete', 'failed')",
            name="ck_collection_insight_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    collection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("collections.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'generating'")
    )
    progress_pct: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    is_stale: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    payload: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB)
    error_message: Mapped[Optional[str]] = mapped_column(Text)
    model: Mapped[Optional[str]] = mapped_column(String(100))
    generated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=text("now()")
    )


class PdfChunk(Base):
    __tablename__ = "pdf_chunks"
    __table_args__ = (
        UniqueConstraint("pdf_id", "chunk_index", name="uq_pdf_chunks_pdf_idx"),
        Index("idx_pdf_chunks_pdf_type", "pdf_id", "chunk_type"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    pdf_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pdfs.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    end_page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_for_embedding: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    embedding: Mapped[Optional[list[float]]] = mapped_column(HALFVEC(1024))
    section_title: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    section_level: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # 'paragraph' | 'heading' | 'table' | 'caption' | 'code' | 'equation'
    chunk_type: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="paragraph"
    )
    search_vector = Column(
        TSVECTOR, Computed("to_tsvector('english', content)"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class ChatConversation(Base):
    __tablename__ = "chat_conversations"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    pdf_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("pdfs.id", ondelete="CASCADE")
    )
    collection_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("collections.id", ondelete="CASCADE")
    )
    title: Mapped[Optional[str]] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=text("now()")
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chat_conversations.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(
        String(10), nullable=False
    )  # 'user' | 'assistant'
    content: Mapped[str] = mapped_column(Text, nullable=False)
    context_chunks: Mapped[Optional[list[ContextChunkDict]]] = mapped_column(
        JSONB
    )  # [{chunk_id, page_number, snippet}]
    # Agent-harness activity trace for this reply (tool_call / tool_result /
    # grounding_nudge / budget_exhausted records). Null = one-shot message.
    agent_steps: Mapped[Optional[list[dict]]] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class TrainingRagInteraction(Base):
    __tablename__ = "rag_interactions"
    __table_args__ = (
        CheckConstraint(
            "scope_type IN ('single_pdf', 'collection')",
            name="ck_training_rag_interactions_scope_type",
        ),
        Index("idx_rag_interactions_user", "user_id"),
        Index("idx_rag_interactions_created", "created_at"),
        Index("idx_rag_interactions_pdf", "pdf_id"),
        Index("idx_rag_interactions_conversation", "conversation_id"),
        Index(
            "idx_rag_interactions_assistant_message",
            "assistant_message_id",
            unique=True,
        ),
        {"schema": "training_data"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chat_conversations.id", ondelete="CASCADE"), nullable=False
    )
    user_message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chat_messages.id", ondelete="CASCADE"), nullable=False
    )
    assistant_message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chat_messages.id", ondelete="CASCADE"), nullable=False
    )
    query_text: Mapped[str] = mapped_column(Text, nullable=False)
    query_embedding: Mapped[Optional[list[float]]] = mapped_column(HALFVEC(1024))
    embedding_model: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_dimensions: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("1024")
    )
    scope_type: Mapped[str] = mapped_column(String(20), nullable=False)
    pdf_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("pdfs.id", ondelete="SET NULL")
    )
    collection_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("collections.id", ondelete="SET NULL")
    )
    retrieved_chunks: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False
    )
    retrieval_top_k: Mapped[int] = mapped_column(Integer, nullable=False)
    retrieval_config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    prompt_context: Mapped[str] = mapped_column(Text, nullable=False)
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    system_prompt_hash: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_messages: Mapped[list[dict[str, str]]] = mapped_column(JSONB, nullable=False)
    llm_model: Mapped[str] = mapped_column(Text, nullable=False)
    llm_provider: Mapped[str] = mapped_column(Text, nullable=False)
    generation_config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    assistant_reply: Mapped[str] = mapped_column(Text, nullable=False)
    cited_chunk_ids: Mapped[Optional[list[uuid.UUID]]] = mapped_column(
        ARRAY(UUID(as_uuid=True))
    )
    cited_page_nums: Mapped[Optional[list[int]]] = mapped_column(ARRAY(Integer))
    citation_events: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    citation_parse_status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'parsed'")
    )
    latency_ms: Mapped[Optional[int]] = mapped_column(Integer)
    token_count: Mapped[Optional[int]] = mapped_column(Integer)
    training_eligible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    consent_version: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class TrainingChunkFeedback(Base):
    __tablename__ = "chunk_feedback"
    __table_args__ = (
        UniqueConstraint(
            "interaction_id",
            "chunk_id",
            name="uq_training_chunk_feedback_interaction_chunk",
        ),
        Index("idx_chunk_feedback_interaction", "interaction_id"),
        Index("idx_chunk_feedback_chunk", "chunk_id"),
        {"schema": "training_data"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    interaction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("training_data.rag_interactions.id", ondelete="CASCADE"),
        nullable=False,
    )
    chunk_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pdf_chunks.id", ondelete="CASCADE"), nullable=False
    )
    retrieval_rank: Mapped[int] = mapped_column(Integer, nullable=False)
    retrieval_score: Mapped[float] = mapped_column(Float, nullable=False)
    included_in_prompt: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    prompt_rank: Mapped[Optional[int]] = mapped_column(Integer)
    was_cited: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    citation_rank: Mapped[Optional[int]] = mapped_column(Integer)
    citation_text: Mapped[Optional[str]] = mapped_column(Text)
    user_rating: Mapped[Optional[int]] = mapped_column(SmallInteger)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class TrainingInteractionFeedback(Base):
    __tablename__ = "interaction_feedback"
    __table_args__ = (
        UniqueConstraint(
            "interaction_id",
            name="uq_training_interaction_feedback_interaction",
        ),
        {"schema": "training_data"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    interaction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("training_data.rag_interactions.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    thumbs_up: Mapped[Optional[bool]] = mapped_column(Boolean)
    feedback_text: Mapped[Optional[str]] = mapped_column(Text)
    follow_up_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    copied_answer: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    expanded_citations: Mapped[Optional[list[str]]] = mapped_column(ARRAY(Text))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=text("now()")
    )


# Who pays for a pick: our keys and the user's daily credits, or one of the
# user's own keys. See api_key_service for how each is routed.
MODEL_SOURCES = ("paperstack", "openrouter", "opencode-go", "opencode-zen")
_SOURCE_LIST = ", ".join(f"'{s}'" for s in MODEL_SOURCES)


class UserLLMPreferences(Base):
    __tablename__ = "user_llm_preferences"
    __table_args__ = tuple(
        constraint
        for field in ("conversation", "analysis")
        for constraint in (
            CheckConstraint(
                f"{field}_source IN ({_SOURCE_LIST})",
                name=f"ck_user_llm_preferences_{field}_source",
            ),
            # A key of your own pays for a model you named; only the Paperstack
            # source has a default to fall back on.
            CheckConstraint(
                f"{field}_source = 'paperstack' OR {field}_model IS NOT NULL",
                name=f"ck_user_llm_preferences_{field}_model",
            ),
        )
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # Two model knobs grouped by task category rather than per feature:
    #   - conversation_model: chat + explain (interactive, latency-sensitive)
    #   - analysis_model: auto-highlight + summaries (background, quality-focused)
    conversation_model: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True
    )
    analysis_model: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    # Who pays for each pick (MODEL_SOURCES). With 'paperstack' a null model
    # means the app-key default; any other source names its model.
    conversation_source: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="paperstack", default="paperstack"
    )
    analysis_source: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="paperstack", default="paperstack"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=text("now()")
    )


class UpstreamModelFormat(Base):
    """The wire format an OpenCode model answers in, when it isn't chat.

    OpenCode serves each model in one native format (OpenAI Chat Completions,
    Anthropic Messages, OpenAI Responses) and translates only some models into
    the others, refusing the rest with ModelProtocolUnsupported. The app speaks
    all three; a model's format is learned the first time chat is refused and
    recorded here. No row means chat. 'none' means refused in all three, the
    only case a picker locks. See app.services.model_formats.
    """

    __tablename__ = "upstream_model_formats"
    __table_args__ = (
        CheckConstraint(
            "format IN ('chat', 'messages', 'responses', 'none')",
            name="ck_upstream_model_formats_format",
        ),
    )

    # 'opencode-go' or 'opencode-zen': the same id can differ by plan.
    source: Mapped[str] = mapped_column(String(20), primary_key=True)
    model_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    format: Mapped[str] = mapped_column(String(12), nullable=False)
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )


class OpenrouterUsageCache(Base):
    __tablename__ = "openrouter_usage_cache"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_count_today: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    day_started_at: Mapped[date] = mapped_column(Date, nullable=False)
    last_request_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_key_response: Mapped[Optional[Any]] = mapped_column(JSONB, nullable=True)
    last_key_fetched_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )


class UsageEvent(Base):
    """Append-only telemetry for one LLM call (admin usage dashboard).

    Written exclusively by usage_service.record_usage_event on the caller's
    session; rows are never updated or deleted. Null user_id is reserved for
    system/background jobs. Token columns are nullable because providers
    differ in what they report — null means "not reported", never zero.
    """

    __tablename__ = "usage_events"
    __table_args__ = (
        Index("idx_usage_events_created", "created_at"),
        Index("idx_usage_events_model_created", "model", "created_at"),
        Index("idx_usage_events_user_created", "user_id", "created_at"),
        Index("idx_usage_events_feature_created", "feature", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    # chat | explain_paraphrase | auto_highlight_quick | auto_highlight_thorough
    # | summary | collection_insight | paper_queries — vocabulary lives in
    # usage_service.UsageFeature (single source, landmine 4).
    feature: Mapped[str] = mapped_column(String(32), nullable=False)
    # openrouter | opencode
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    # Resolved model actually used (post-fallback), not the requested one.
    # For an aliased model this is the *upstream* id the provider was sent.
    model: Mapped[str] = mapped_column(Text, nullable=False)
    # Catalog id the user actually selected, when it differs from `model`
    # (the Paper* aliases). Null means the two are the same, or the call ran
    # on a model with no catalog row (the OpenCode fallback retry).
    model_alias: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # app | byok — who bears the cost.
    key_mode: Mapped[str] = mapped_column(String(10), nullable=False)
    input_tokens: Mapped[Optional[int]] = mapped_column(Integer)
    output_tokens: Mapped[Optional[int]] = mapped_column(Integer)
    cached_tokens: Mapped[Optional[int]] = mapped_column(Integer)
    latency_ms: Mapped[Optional[int]] = mapped_column(Integer)
    # ok | error
    status: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default=text("'ok'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
