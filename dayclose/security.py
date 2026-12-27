"""PIN sign-in and server-side sessions.

Staff do not have company email addresses, so sign-in is a staff ID and a PIN.
A short PIN is only safe because wrong guesses lock the account.
"""

import base64
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .models import LoginSession, Person, RoleAssignment

MAX_FAILURES = 5
LOCKOUT = timedelta(minutes=15)


def hash_pin(pin: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(pin.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def check_pin(pin: str, stored: str) -> bool:
    salt = base64.b64decode(stored.split("$")[0])
    return hmac.compare_digest(hash_pin(pin, salt), stored)


_DUMMY_HASH = hash_pin(secrets.token_hex(8))


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)  # SQLite drops the zone


def login(db: Session, person_id: str, pin: str) -> str | None:
    """Return a session token, or None. Never says which part was wrong."""
    moment = datetime.now(UTC)
    person = db.scalar(select(Person).where(Person.id == person_id).with_for_update())
    if person is None or not person.active:
        check_pin(pin, _DUMMY_HASH)  # keep the timing the same
        return None
    if person.locked_until and _utc(person.locked_until) > moment:
        return None
    if not check_pin(pin, person.pin_hash):
        person.failed_logins += 1
        if person.failed_logins >= MAX_FAILURES:
            person.locked_until = moment + LOCKOUT
            person.failed_logins = 0
        db.commit()
        return None
    person.failed_logins, person.locked_until = 0, None
    token = secrets.token_urlsafe(32)
    db.add(
        LoginSession(
            token_hash=_digest(token),
            person_id=person.id,
            expires_at=moment + timedelta(hours=settings.session_hours),
        )
    )
    db.commit()
    return token


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def person_for_token(db: Session, token: str) -> Person | None:
    session = db.get(LoginSession, _digest(token))
    if session is None or _utc(session.expires_at) <= datetime.now(UTC):
        return None
    person = db.get(Person, session.person_id)
    return person if person and person.active else None


def logout(db: Session, token: str) -> None:
    if session := db.get(LoginSession, _digest(token)):
        db.delete(session)
        db.commit()


def roles_of(db: Session, person_id: str) -> list[RoleAssignment]:
    return list(
        db.scalars(
            select(RoleAssignment)
            .where(RoleAssignment.person_id == person_id)
            .order_by(RoleAssignment.id)
        )
    )
