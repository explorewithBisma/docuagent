"""Password hashing: argon2id (memory-hard), with a random salt per password and the cost settings stored inside each hash.
A password is never stored, logged or returned. Nothing here trims or changes what the user typed."""

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()              # argon2id with the library's current recommended cost
# A hash of a throw-away password, for the "no such account" path: the login still does one real verification, so unknown email and wrong password take alike.
_DUMMY_HASH = _hasher.hash("not-a-real-password-just-for-equal-timing")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """True when the stored hash was made with weaker settings than the current ones (it is then replaced at the next successful login)."""
    return _hasher.check_needs_rehash(password_hash)


def spend_verification_time(password: str) -> None:
    """One verification that can never succeed, so a login for an unknown (or disabled) account costs the same as a wrong password."""
    verify_password(_DUMMY_HASH, password)
