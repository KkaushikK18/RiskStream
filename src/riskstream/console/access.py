"""Short-lived, single-use browser handoff. Store only hashed secrets."""

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import Request
from sqlalchemy import delete, update

from riskstream.api.errors import AppError
from riskstream.api.security import Principal
from riskstream.console.journal import digest
from riskstream.storage.database import utc, utcnow
from riskstream.storage.models import ConsoleSession

COOKIE = "riskstream_console"
LIFETIME = 3600


@dataclass(frozen=True)
class Identity:
    owner: str
    viewer: bool
    token: str
    expires: datetime
    analyst: str | None = None

    @property
    def csrf(self):
        return digest("csrf/" + self.token)


def issue(s, owner, viewer, analyst=None):
    if viewer and analyst:
        raise ValueError("Viewer sessions cannot manage investigations")
    value = secrets.token_urlsafe(32)
    s.execute(delete(ConsoleSession).where(ConsoleSession.expires <= utcnow()))
    s.add(ConsoleSession(digest=digest(value), owner=owner, viewer=viewer, analyst=analyst, ticket=True,
                         expires=utcnow() + timedelta(minutes=2)))
    return value


def exchange(s, value):
    row = s.execute(update(ConsoleSession).where(
        ConsoleSession.digest == digest(value), ConsoleSession.ticket.is_(True),
        ConsoleSession.expires > utcnow()).values(expires=utcnow()).returning(ConsoleSession.owner, ConsoleSession.viewer, ConsoleSession.analyst)).first()
    if not row:
        raise AppError(401, "invalid_ticket", "Invalid or expired pairing code")
    token = secrets.token_urlsafe(32)
    expires = utcnow() + timedelta(seconds=LIFETIME)
    s.add(ConsoleSession(digest=digest(token), owner=row.owner, viewer=row.viewer, analyst=row.analyst, ticket=False, expires=expires))
    return Identity(row.owner, row.viewer, token, expires, row.analyst)


def same_origin(request: Request):
    origin = request.headers.get("origin")
    local = request.url.hostname in ("localhost", "127.0.0.1", "::1")
    if (not local and request.url.scheme != "https") or origin != str(request.base_url).rstrip("/"):
        raise AppError(403, "invalid_origin", "Use the same secure console origin")


def sessions(request: Request):
    factory = request.app.state.sessions
    if factory is None:
        raise AppError(503, "service_unavailable", "Console database unavailable")
    return factory


def identity(request: Request) -> Identity:
    token = request.cookies.get(COOKIE, "")
    with sessions(request)() as s:
        row = s.get(ConsoleSession, digest(token))
        if not row or row.ticket or utc(row.expires) <= utcnow():
            raise AppError(401, "session_expired", "Pair this browser with the console")
        user = Identity(row.owner, row.viewer, token, utc(row.expires), row.analyst)
    request.app.state.limiter.check(Principal("console." + user.owner, frozenset(), None))
    if request.method != "GET":
        same_origin(request)
        supplied = request.headers.get("x-csrf-token", "")
        if not secrets.compare_digest(supplied.encode(), user.csrf.encode()):
            raise AppError(403, "csrf", "Invalid console token")
    return user


def presenter(request: Request) -> Identity:
    user = identity(request)
    if user.viewer:
        raise AppError(403, "forbidden", "Presenter access required")
    return user


def pair(args):
    import re

    from sqlalchemy.orm import Session

    from riskstream.config import get_settings
    from riskstream.storage.database import create_db_engine

    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", args.owner):
        raise ValueError("Use a short workspace identifier")
    if args.analyst is not None and not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", args.analyst):
        raise ValueError("Use a short analyst identifier")
    engine = create_db_engine(get_settings().admin_database_url)
    with Session(engine) as s, s.begin():
        code = issue(s, args.owner, args.viewer, args.analyst)
    print("Single-use console code (expires in two minutes):", code)
    return 0
