"""Limits on failed logins and wrong invite codes, kept in the database (so they survive a restart and work with several server processes).

Only FAILURES are counted, and an unknown email counts like a known one, so the limit tells an attacker nothing about which accounts exist.
Three limits stop three different attacks: per email + IP (guessing one password), per email from any IP (guessing spread over many addresses),
per IP for any email (trying one password on many accounts). While a limit is reached even the right password is refused."""

import math
from datetime import timedelta
from typing import Optional

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.models import AuthAttempt, utcnow

LOGIN, REGISTER = "login", "register"


class TooManyAttempts(Exception):
    def __init__(self, retry_after_seconds: int):
        self.retry_after_seconds = max(1, retry_after_seconds)
        minutes = math.ceil(self.retry_after_seconds / 60)
        super().__init__(f"Too many failed attempts. Try again in {minutes} minute{'s' if minutes != 1 else ''}.")


def _window(settings: Settings):
    return timedelta(minutes=settings.login_window_minutes)


def _limits(settings: Settings, kind: str, email_key: Optional[str], ip: str) -> list[tuple[object, int]]:
    """(the rows that count, how many are allowed) for each limit that applies."""
    if kind == REGISTER:
        return [((AuthAttempt.kind == kind) & (AuthAttempt.ip == ip), settings.register_max_attempts)]
    return [
        ((AuthAttempt.kind == kind) & (AuthAttempt.ip == ip) & (AuthAttempt.email_key == email_key), settings.login_max_attempts),
        ((AuthAttempt.kind == kind) & (AuthAttempt.email_key == email_key), settings.login_max_attempts_per_email),
        ((AuthAttempt.kind == kind) & (AuthAttempt.ip == ip), settings.login_max_attempts_per_ip),
    ]


def check_allowed(db: Session, settings: Settings, kind: str, email_key: Optional[str], ip: str) -> None:
    """Raises TooManyAttempts when a limit is reached; the wait is until the oldest failure in that limit leaves the window."""
    now = utcnow()
    cutoff = now - _window(settings)
    wait = 0
    for condition, allowed in _limits(settings, kind, email_key, ip):
        recent = (condition) & (AuthAttempt.at > cutoff)
        count = db.scalar(select(func.count()).select_from(AuthAttempt).where(recent)) or 0
        if count >= allowed:
            # the failure that must expire for one more attempt to be allowed is the (count - allowed + 1)-th oldest
            times = list(db.scalars(select(AuthAttempt.at).where(recent).order_by(AuthAttempt.at)))
            frees_at = times[count - allowed] + _window(settings)
            wait = max(wait, math.ceil((frees_at - now).total_seconds()))
    if wait:
        raise TooManyAttempts(wait)


def record_failure(db: Session, settings: Settings, kind: str, email_key: Optional[str], ip: str) -> None:
    now = utcnow()
    db.execute(delete(AuthAttempt).where(AuthAttempt.at <= now - _window(settings)))        # old rows are of no use: keep the table small
    db.add(AuthAttempt(kind=kind, email_key=email_key, ip=ip, at=now))
    db.commit()


def clear_failures(db: Session, kind: str, email_key: str, ip: str) -> None:
    """After a successful login: forget the failures of THIS email from THIS address only (not another account's, not other addresses')."""
    db.execute(delete(AuthAttempt).where((AuthAttempt.kind == kind) & (AuthAttempt.email_key == email_key) & (AuthAttempt.ip == ip)))
    db.commit()
