"""Password hashing and JWT access-token helpers (Phase 2).

Single source of truth for auth primitives so routes, dependencies, and the
seed script all hash and sign the same way.

- Passwords: bcrypt via passlib ``CryptContext`` (``bcrypt`` pinned <4.1 to avoid
  the passlib/bcrypt version-probe warning).
- Tokens: short-lived HS256 JWTs carrying the user id (``sub``) and ``role``
  claim. The role claim is advisory for clients; authorization always re-reads
  the authoritative role from the database (see ``app.api.deps``).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
from passlib.context import CryptContext

from app.core.config import settings
from app.models.enums import Role

_pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    """Return a bcrypt hash of ``password``."""
    return _pwd_context.hash(password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Check ``plain_password`` against a stored bcrypt hash."""
    return _pwd_context.verify(plain_password, password_hash)


def create_access_token(
    *,
    subject: str,
    role: Role | str,
    expires_minutes: int | None = None,
) -> str:
    """Sign a short-lived HS256 access token for ``subject`` (the user id).

    Includes ``iat`` and ``exp`` so tokens expire; ``role`` is embedded for
    convenience but is never trusted for authorization on its own.
    """
    now = datetime.now(UTC)
    ttl = expires_minutes if expires_minutes is not None else settings.access_token_expire_minutes
    expire = now + timedelta(minutes=ttl)
    role_value = role.value if isinstance(role, Role) else str(role)
    payload = {
        "sub": subject,
        "role": role_value,
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict:
    """Decode and verify a token. Raises ``jwt.PyJWTError`` on any problem."""
    return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
