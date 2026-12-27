"""SQLAlchemy tables: an uploaded document, an agent chat, and (Task 23) companies, users, memberships, login sessions and login attempts.

The document table. The extracted data, the issues and the duplicate result are stored as JSON;
the few fields the duplicate check searches on (normalised vendor and invoice number, total, date) are also real columns."""

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from backend.database import Base
from backend.timeutil import as_utc


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """A timestamp that always comes back timezone-aware in UTC, on SQLite and Postgres alike.
    Written as UTC too: SQLite would otherwise keep an aware value's clock time and silently drop its offset."""
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: Optional[datetime], dialect: Dialect) -> Optional[datetime]:
        return None if value is None else as_utc(value)

    def process_result_value(self, value: Optional[datetime], dialect: Dialect) -> Optional[datetime]:
        return None if value is None else as_utc(value)


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("company_id", "file_hash", name="uq_documents_company_id_file_hash"),)       # the same file may exist in two companies

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))                # whose it is; read ONLY through backend/services/scope.py
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)       # draft | confirmed
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(64))
    file_hash: Mapped[str] = mapped_column(String(64), index=True)                     # SHA-256 of the uploaded bytes (unique per company, not globally)
    file_path: Mapped[str] = mapped_column(String(512))
    provider: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)         # which LLM read it

    data: Mapped[dict[str, Any]] = mapped_column(JSON)                                 # Invoice as JSON
    issues: Mapped[list[Any]] = mapped_column(JSON, default=list)
    duplicate: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)

    # Searchable copies used by the duplicate check
    vendor_key: Mapped[Optional[str]] = mapped_column(String(255), index=True, nullable=True)
    invoice_number_key: Mapped[Optional[str]] = mapped_column(String(128), index=True, nullable=True)
    total: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    invoice_date: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)

    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime, nullable=True)


class Company(Base):
    """A workspace. All data will belong to one (Task 23 steps 3-4); today only the account tables use it. `name` and `tax_id` are typed by the user."""
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200))
    tax_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)             # trimmed and lower-cased before it is stored or looked up
    password_hash: Mapped[str] = mapped_column(String(255))                              # argon2id; the password itself is never stored
    display_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Membership(Base):
    """A user belongs to a company. One company per user for now (unique user_id); drop `uq_memberships_user_id` to allow several later."""
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("user_id", name="uq_memberships_user_id"), UniqueConstraint("company_id", "user_id", name="uq_memberships_company_id_user_id"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    role: Mapped[str] = mapped_column(String(16), default="owner")                       # owner | member
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class AuthSession(Base):
    """One login. The browser holds a random token in an HttpOnly cookie; only its SHA-256 is stored here, so a copy of the database cannot be used to log in.
    Logout deletes the row, which ends the login at once."""
    __tablename__ = "auth_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))                  # the active company (several per user are possible later)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)


class AuthAttempt(Base):
    """A FAILED login (kind "login") or a wrong invite code (kind "register"), kept for the length of the rate-limit window."""
    __tablename__ = "auth_attempts"
    __table_args__ = (Index("ix_auth_attempts_kind_ip_at", "kind", "ip", "at"), Index("ix_auth_attempts_kind_email_key_at", "kind", "email_key", "at"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(16))
    email_key: Mapped[Optional[str]] = mapped_column(String(254), nullable=True)
    ip: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(UTCDateTime)


class UsageEvent(Base):
    """One AI call a company spent (kind "upload" now, "chat" in step 4). The daily caps count these rows, so a failed call counts too."""
    __tablename__ = "usage_events"
    __table_args__ = (Index("ix_usage_events_company_id_kind_at", "company_id", "kind", "at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(16))
    at: Mapped[datetime] = mapped_column(UTCDateTime)


class ChatSession(Base):
    """One agent conversation. `messages` is a list of {role: user|assistant|note, content, at, tool_trace?}; `pending_action` is a save request
    waiting for the user's Approve click (the agent can only create it, never approve it)."""
    __tablename__ = "chat_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)                       # built by the SERVER: co<company>-u<user>-doc<document> (never chosen by a client)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)     # read ONLY through backend/services/scope.py
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)   # NULL = an old chat nobody owns yet (no lookup matches it)
    document_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    messages: Mapped[list[Any]] = mapped_column(JSON, default=list)
    pending_action: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)
