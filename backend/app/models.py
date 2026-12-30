from datetime import datetime, timezone

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base
from .services.crypt import Encrypted


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# Stored instead of a hash; no password ever matches it.
NO_PASSWORD = "!"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    email: Mapped[str | None] = mapped_column(String(255))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default="user")  # admin | user
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    quota_bytes: Mapped[int | None] = mapped_column(BigInteger)
    default_preset_id: Mapped[int | None] = mapped_column(Integer)
    # Videos with an age limit of 18 or more are hidden on their own.
    auto_hide_adult: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("1"))
    # ntfy / Telegram settings for "download finished" messages (see services/notify.py).
    notify: Mapped[dict | None] = mapped_column(JSON)
    # Finished downloads older than this many days are deleted automatically.
    cleanup_days: Mapped[int | None] = mapped_column(Integer)
    # Own cookies.txt for sites that need a login (see services/cookies.py).
    cookies: Mapped[str | None] = mapped_column(Encrypted)
    cookies_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Key in the address of the podcast feed; none while the feed is off.
    feed_token: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    sessions: Mapped[list["UserSession"]] = relationship(back_populates="user", cascade="all, delete-orphan")

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def has_password(self) -> bool:
        """False for accounts that only sign in through an identity provider."""
        return self.password_hash != NO_PASSWORD


class UserSession(Base):
    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(512))

    user: Mapped[User] = relationship(back_populates="sessions")


class Invite(Base):
    __tablename__ = "invites"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    note: Mapped[str | None] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default="user")
    max_uses: Mapped[int] = mapped_column(Integer, default=1)
    uses: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[object] = mapped_column(JSON)


class Preset(Base):
    __tablename__ = "presets"

    id: Mapped[int] = mapped_column(primary_key=True)
    # NULL = global preset, visible to everyone and editable by admins.
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(64))
    options: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Download(Base):
    __tablename__ = "downloads"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    url: Mapped[str] = mapped_column(Text)
    video_id: Mapped[str | None] = mapped_column(String(128))
    extractor: Mapped[str | None] = mapped_column(String(64))
    title: Mapped[str | None] = mapped_column(Text)
    uploader: Mapped[str | None] = mapped_column(String(255))
    thumbnail: Mapped[str | None] = mapped_column(Text)
    duration: Mapped[float | None] = mapped_column(Float)
    preset_name: Mapped[str | None] = mapped_column(String(64))
    options: Mapped[dict] = mapped_column(JSON)  # snapshot of the preset at enqueue time
    subfolder: Mapped[str | None] = mapped_column(String(255))
    playlist_title: Mapped[str | None] = mapped_column(Text)
    playlist_index: Mapped[int | None] = mapped_column(Integer)
    subscription_id: Mapped[int | None] = mapped_column(Integer, index=True)
    # Hidden videos are shown blurred and without title, and never to dashboards.
    hidden: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))
    age_limit: Mapped[int | None] = mapped_column(Integer)
    # "Download anyway": if yt-dlp cannot handle the page, Tubesy looks for media on it itself.
    forced: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))
    # Never touched by the clean-up rules.
    protected: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))
    # Failed downloads that are worth it are tried again on their own (see services/retry.py).
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # queued | downloading | processing | completed | failed | canceled
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    error: Mapped[str | None] = mapped_column(Text)
    file_path: Mapped[str | None] = mapped_column(Text)  # relative to DOWNLOAD_DIR
    file_size: Mapped[int | None] = mapped_column(BigInteger)
    # Media folder the file goes to (or is in); none = the user's own area. No
    # foreign key: the column is added to existing databases with ADD COLUMN.
    folder_id: Mapped[int | None] = mapped_column(Integer, index=True)
    series: Mapped[str | None] = mapped_column(Text)  # name of the series there, if picked by hand
    upload_date: Mapped[str | None] = mapped_column(String(8))  # YYYYMMDD, as yt-dlp tells it

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship()
    folder: Mapped["Folder | None"] = relationship(primaryjoin="foreign(Download.folder_id) == Folder.id", lazy="joined", viewonly=True)


class Folder(Base):
    """A folder of a media server that downloads can be filed into (see services/folders.py)."""

    __tablename__ = "folders"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))  # movies | series | videos | music
    path: Mapped[str] = mapped_column(Text)
    for_users: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))


class KeptFile(Base):
    """A file whose library entry was removed while the file stayed on disk.
    It still belongs to the user and counts towards the quota."""

    __tablename__ = "kept_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    file_path: Mapped[str] = mapped_column(Text)  # relative to DOWNLOAD_DIR or the folder
    folder_id: Mapped[int | None] = mapped_column(Integer)
    file_size: Mapped[int] = mapped_column(BigInteger, default=0)


class OidcProvider(Base):
    """An identity provider (Authentik, Authelia, Keycloak ...) for single sign-on."""

    __tablename__ = "oidc_providers"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(32), unique=True, index=True)  # part of the redirect address
    name: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16), default="generic")  # picks the icon and the hints
    issuer: Mapped[str] = mapped_column(String(500))
    client_id: Mapped[str] = mapped_column(String(255))
    client_secret: Mapped[str | None] = mapped_column(Encrypted)
    scopes: Mapped[str] = mapped_column(String(255), default="openid profile email")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    auto_create: Mapped[bool] = mapped_column(Boolean, default=False)
    allowed_groups: Mapped[str] = mapped_column(String(500), default="")  # comma separated, empty = everyone
    admin_group: Mapped[str] = mapped_column(String(255), default="")  # empty = roles are managed in Tubesy
    groups_claim: Mapped[str] = mapped_column(String(64), default="groups")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OidcIdentity(Base):
    """Connects an account of a provider (its "sub") with a Tubesy user."""

    __tablename__ = "oidc_identities"
    __table_args__ = (UniqueConstraint("provider_id", "subject"), UniqueConstraint("provider_id", "user_id"))

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("oidc_providers.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    subject: Mapped[str] = mapped_column(String(255))
    label: Mapped[str | None] = mapped_column(String(255))  # name or address, for the account page
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    provider: Mapped[OidcProvider] = relationship()
    user: Mapped[User] = relationship()


class ApiToken(Base):
    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(64))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    prefix: Mapped[str] = mapped_column(String(16))  # shown in the UI to tell keys apart
    scope: Mapped[str] = mapped_column(String(8), default="read")  # read | full
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship()


class Subscription(Base):
    """A channel or playlist whose new videos are downloaded automatically."""

    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    thumbnail: Mapped[str | None] = mapped_column(Text)
    preset_id: Mapped[int | None] = mapped_column(Integer)
    own_folder: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("1"))
    hidden: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))
    interval_hours: Mapped[int] = mapped_column(Integer, default=6, server_default=text("6"))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("1"))
    folder_id: Mapped[int | None] = mapped_column(Integer)
    series: Mapped[str | None] = mapped_column(Text)
    # Older versions only ever looked at the first 50 entries of a playlist.
    whole_list: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("0"))
    # Which new videos are wanted (see services/subscriptions.py, Filters).
    filters: Mapped[dict | None] = mapped_column(JSON)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user: Mapped[User] = relationship()


class SubscriptionSeen(Base):
    """Videos a subscription already knows, so they are never queued twice
    (also after the download was deleted)."""

    __tablename__ = "subscription_seen"

    subscription_id: Mapped[int] = mapped_column(ForeignKey("subscriptions.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(String(512), primary_key=True)  # video ID, or the URL without one
