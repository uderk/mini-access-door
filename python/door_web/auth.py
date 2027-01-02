"""Passwords and login sessions.

- A password is stored only as an Argon2 hash (argon2-cffi's defaults).
- A login gives the browser a random session token in an HttpOnly cookie. The database keeps only
  the token's SHA-256, the session's expiry, and its CSRF token.
- Every request that changes something must send the session's CSRF token in the X-CSRF-Token
  header. A cookie is sent by the browser on its own, also when another site triggers the request;
  the header can only come from a page that read the token from our API. So a foreign page can't
  make a logged-in admin's browser change users (cross-site request forgery).
"""

from __future__ import annotations

import datetime
import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .database import LoginSession, User

SESSION_COOKIE = "door_session"
CSRF_HEADER = "X-CSRF-Token"
SESSION_LIFETIME = datetime.timedelta(hours=12)
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128

_hasher = PasswordHasher()
# Checked against when the username doesn't exist, so a wrong username takes as long as a wrong
# password: the answer time doesn't tell which usernames exist.
_UNKNOWN_USER_HASH = _hasher.hash(secrets.token_urlsafe(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def password_matches(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _UNKNOWN_USER_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def authenticate(db: Session, username: str, password: str) -> User | None:
    """The user with this username and password, or None. Both mistakes look the same from outside."""
    user = db.scalar(select(User).where(User.username == username))
    return user if password_matches(user.password_hash if user else None, password) else None


def start_session(db: Session, user: User) -> tuple[str, LoginSession]:
    """Logs the user in: returns the token for the cookie, and the stored session."""
    token = secrets.token_urlsafe(32)
    login = LoginSession(
        token_hash=_hash_token(token),
        user_id=user.id,
        csrf_token=secrets.token_urlsafe(32),
        expires_at=_now() + SESSION_LIFETIME,
    )
    db.add(login)
    db.commit()
    return token, login


def find_session(db: Session, token: str | None) -> LoginSession | None:
    """The session of this cookie token, if it exists and hasn't expired (an expired one is deleted)."""
    if not token:
        return None
    login = db.get(LoginSession, _hash_token(token))
    if login is not None and login.expires_at <= _now():
        db.delete(login)
        db.commit()
        return None
    return login


def end_sessions(db: Session, user_id: int, keep: LoginSession | None = None) -> None:
    """Logs the user out everywhere (except the session `keep`). Doesn't commit."""
    query = delete(LoginSession).where(LoginSession.user_id == user_id)
    if keep is not None:
        query = query.where(LoginSession.token_hash != keep.token_hash)
    db.execute(query)


def csrf_token_matches(login: LoginSession, sent: str | None) -> bool:
    return sent is not None and secrets.compare_digest(login.csrf_token, sent)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)
