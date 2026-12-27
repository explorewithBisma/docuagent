"""Accounts: register, log in, log out, and find who a session cookie belongs to. All the rules live here; the routes in api/auth.py only translate.

Security rules kept in this file:
  * a login answers with ONE message for an unknown email, a wrong password and a disabled account, and does one real password verification in every case;
  * failed attempts are limited (rate_limit.py) and the limit applies before the password is looked at;
  * the session token is random (256 bits) and only its SHA-256 is stored; a new token is made at every login (no fixation);
  * registration is closed unless REGISTRATION_OPEN, and needs INVITE_CODE when one is set;
  * the company name and tax ID are typed by a stranger and will be put into AI prompts, so text that reads like an instruction is refused."""

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Optional

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.models import AuthSession, Company, Membership, User, utcnow
from backend.services import passwords, rate_limit
from backend.services.validation import looks_like_instruction

WRONG_LOGIN = "Email or password is wrong."
PASSWORD_MIN, PASSWORD_MAX = 10, 128
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")


class AccountError(Exception):
    """Something the user can act on. `status_code` is the HTTP status; `headers` is for the few answers that need one (Retry-After)."""

    def __init__(self, status_code: int, detail: str, headers: Optional[dict[str, str]] = None):
        super().__init__(detail)
        self.status_code, self.detail, self.headers = status_code, detail, headers or {}


@dataclass
class AuthContext:
    """Who is asking: the logged-in user, their active company and role, and the session row."""
    user: User
    company: Company
    role: str
    session: AuthSession


def normalize_email(raw: str) -> str:
    return raw.strip().lower()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _too_many(error: rate_limit.TooManyAttempts) -> AccountError:
    return AccountError(429, str(error), {"Retry-After": str(error.retry_after_seconds)})


# --- checks on what a stranger typed -----------------------------------------------------------------------------------------------------------
def _clean(value: Optional[str], label: str, minimum: int, maximum: int, required: bool = True) -> Optional[str]:
    text = (value or "").strip()
    if not text:
        if required:
            raise AccountError(422, f"Enter the {label}.")
        return None
    if CONTROL_CHARACTERS.search(text):
        raise AccountError(422, f"The {label} contains characters that are not allowed.")
    if not minimum <= len(text) <= maximum:
        raise AccountError(422, f"The {label} must be {minimum} to {maximum} characters.")
    return text


def _check_password(password: str) -> None:
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        raise AccountError(422, f"The password must be {PASSWORD_MIN} to {PASSWORD_MAX} characters.")


def _check_company_text(text: Optional[str], label: str, advice: str) -> None:
    if looks_like_instruction(text):
        raise AccountError(422, f"The {label} reads like an instruction, not a {advice}. Please enter your company's real {advice}.")


# --- sessions ---------------------------------------------------------------------------------------------------------------------------------
def _start_session(db: Session, settings: Settings, user: User, company: Company) -> str:
    now = utcnow()
    db.execute(delete(AuthSession).where(AuthSession.user_id == user.id, AuthSession.expires_at <= now))    # old logins of this user are of no use
    token = secrets.token_urlsafe(32)                                                                        # 256 random bits; only the hash is stored
    db.add(AuthSession(token_hash=hash_token(token), user_id=user.id, company_id=company.id, created_at=now, expires_at=now + timedelta(days=settings.session_days)))
    return token


def _context(db: Session, user: User, company: Company, session: AuthSession) -> Optional[AuthContext]:
    membership = db.scalar(select(Membership).where(Membership.user_id == user.id, Membership.company_id == company.id))
    return None if membership is None else AuthContext(user=user, company=company, role=membership.role, session=session)


def context_for_token(db: Session, token: Optional[str]) -> Optional[AuthContext]:
    """The login behind a cookie value, or None (no cookie, unknown token, expired, disabled user, no longer a member)."""
    if not token:
        return None
    session = db.get(AuthSession, hash_token(token))
    if session is None:
        return None
    if session.expires_at <= utcnow():
        db.delete(session)
        db.commit()
        return None
    user, company = db.get(User, session.user_id), db.get(Company, session.company_id)
    if user is None or company is None or not user.is_active:
        return None
    return _context(db, user, company, session)


def logout(db: Session, token: Optional[str]) -> None:
    """Deletes the login behind the cookie (only that one; the user's other devices stay logged in). Nothing to delete is not an error."""
    if token:
        db.execute(delete(AuthSession).where(AuthSession.token_hash == hash_token(token)))
        db.commit()


# --- register and log in ----------------------------------------------------------------------------------------------------------------------
def register(db: Session, settings: Settings, *, email: str, password: str, company_name: str, company_tax_id: Optional[str], display_name: Optional[str],
             invite_code: Optional[str], ip: str) -> tuple[str, AuthContext]:
    if not settings.registration_open:
        raise AccountError(403, "Registration is closed.")
    try:
        rate_limit.check_allowed(db, settings, rate_limit.REGISTER, None, ip)
    except rate_limit.TooManyAttempts as error:
        raise _too_many(error)
    expected = settings.invite_code.get_secret_value()
    if expected and not hmac.compare_digest((invite_code or "").encode("utf-8"), expected.encode("utf-8")):      # constant-time compare
        rate_limit.record_failure(db, settings, rate_limit.REGISTER, None, ip)
        raise AccountError(403, "The invite code is not valid.")

    email = normalize_email(email)
    if len(email) > 254 or not EMAIL_PATTERN.match(email):
        raise AccountError(422, "Enter a valid email address.")
    _check_password(password)                                    # not trimmed or changed in any way
    name = _clean(company_name, "company name", 2, 120)
    tax_id = _clean(company_tax_id, "company tax ID", 1, 64, required=False)
    shown_name = _clean(display_name, "name", 1, 120, required=False)
    _check_company_text(name, "company name", "name")
    _check_company_text(tax_id, "company tax ID", "tax ID")

    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise AccountError(409, "An account with this email already exists. Log in instead.")
    try:
        company = Company(name=name, tax_id=tax_id, created_at=utcnow())
        user = User(email=email, password_hash=passwords.hash_password(password), display_name=shown_name, is_active=True, created_at=utcnow())
        db.add_all([company, user])
        db.flush()
        db.add(Membership(user_id=user.id, company_id=company.id, role="owner", created_at=utcnow()))
        token = _start_session(db, settings, user, company)
        db.commit()
    except IntegrityError:                                        # two registrations with the same email at the same moment
        db.rollback()
        raise AccountError(409, "An account with this email already exists. Log in instead.")
    context = context_for_token(db, token)
    assert context is not None
    return token, context


def login(db: Session, settings: Settings, *, email: str, password: str, ip: str) -> tuple[str, AuthContext]:
    email_key = normalize_email(email)[:254]
    try:
        rate_limit.check_allowed(db, settings, rate_limit.LOGIN, email_key, ip)
    except rate_limit.TooManyAttempts as error:
        raise _too_many(error)

    user = db.scalar(select(User).where(User.email == email_key))
    if user is not None and user.is_active:
        correct = passwords.verify_password(user.password_hash, password)
    else:
        passwords.spend_verification_time(password)               # same cost as a real check: timing must not reveal that the account does not exist
        correct = False
    if not correct:
        rate_limit.record_failure(db, settings, rate_limit.LOGIN, email_key, ip)
        raise AccountError(401, WRONG_LOGIN)
    assert user is not None

    membership = db.scalar(select(Membership).where(Membership.user_id == user.id))
    company = db.get(Company, membership.company_id) if membership else None
    if company is None:
        raise AccountError(403, "This account does not belong to a company.")
    if passwords.needs_rehash(user.password_hash):                # the hash settings were made stronger since this password was stored
        user.password_hash = passwords.hash_password(password)
    rate_limit.clear_failures(db, rate_limit.LOGIN, email_key, ip)
    token = _start_session(db, settings, user, company)           # always a NEW token: a token an attacker planted before the login is worthless
    db.commit()
    context = context_for_token(db, token)
    assert context is not None
    return token, context
