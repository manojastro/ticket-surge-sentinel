"""HMAC-signed, expiring, single-use, level-bound approval tokens."""

import base64
import hashlib
import hmac
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel


class LinkError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason  # expired | tampered | wrong_level | superseded | used


class LinkPayload(BaseModel):
    case_id: str
    gate: Literal["propose", "recovery", "resolve"]
    action: Literal["approve", "reject"]
    level: int
    opening: str = ""  # which opening of the gate; unique across runs
    exp: int
    nonce: str


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _signature(body: str, secret: str) -> str:
    return _encode(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())


def sign(payload: LinkPayload, secret: str) -> str:
    body = _encode(payload.model_dump_json().encode())
    return f"{body}.{_signature(body, secret)}"


def verify(token: str, secret: str, now: datetime, current_level: int,
           store: "NonceStore | None" = None, opening: str | None = None) -> LinkPayload:
    """Check a token without consuming it."""
    payload = read(token, secret)
    if now.timestamp() > payload.exp:
        raise LinkError("expired")
    if payload.level != current_level:
        raise LinkError("wrong_level")
    if opening is not None and payload.opening != opening:
        raise LinkError("superseded")
    if store is not None and store.is_used(payload.nonce):
        raise LinkError("used")
    return payload


def read(token: str, secret: str) -> LinkPayload:
    """Check the signature only and return the payload."""
    body, _, signature = token.partition(".")
    if not signature or not hmac.compare_digest(
            signature.encode(), _signature(body, secret).encode()):
        raise LinkError("tampered")
    try:
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        return LinkPayload.model_validate_json(raw)
    except ValueError as error:
        raise LinkError("tampered") from error


class NonceStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._run("CREATE TABLE IF NOT EXISTS nonces (nonce TEXT PRIMARY KEY)")

    def _run(self, sql: str, args: tuple = ()) -> list:
        with closing(sqlite3.connect(self.db_path, timeout=10)) as db, db:
            return db.execute(sql, args).fetchall()

    def is_used(self, nonce: str) -> bool:
        return bool(self._run("SELECT 1 FROM nonces WHERE nonce = ?", (nonce,)))

    def consume(self, nonce: str) -> bool:
        try:
            self._run("INSERT INTO nonces (nonce) VALUES (?)", (nonce,))
        except sqlite3.IntegrityError:
            return False
        return True
