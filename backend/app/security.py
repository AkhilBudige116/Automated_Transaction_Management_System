import base64
import hashlib
import hmac
import json
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.config import get_settings

_ph = PasswordHasher()
PASSWORD_RE_LETTER = re.compile(r"[A-Za-z]")
PASSWORD_RE_DIGIT = re.compile(r"\d")


def validate_password_policy(pw: str) -> str | None:
    if len(pw) < 10:
        return "Password must be at least 10 characters"
    if len(pw) > 200:
        return "Password is too long"
    if not PASSWORD_RE_LETTER.search(pw) or not PASSWORD_RE_DIGIT.search(pw):
        return "Password must contain at least one letter and one digit"
    return None


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(pw: str, hashed: str | None) -> bool:
    if not hashed:
        # keep timing similar for unknown users
        try:
            _ph.verify(_DUMMY_HASH, pw)
        except Exception:
            pass
        return False
    try:
        return _ph.verify(hashed, pw)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


_DUMMY_HASH = _ph.hash("dummy-password-for-timing-0")


def needs_rehash(hashed: str) -> bool:
    return _ph.check_needs_rehash(hashed)


def sha256_hex(value: str | bytes) -> str:
    if isinstance(value, str):
        value = value.encode()
    return hashlib.sha256(value).hexdigest()


def new_opaque_token() -> str:
    return secrets.token_urlsafe(40)


def _secret() -> str:
    return get_settings().secret_key.get_secret_value()


def create_access_token(user_id: uuid.UUID) -> tuple[str, int]:
    s = get_settings()
    now = datetime.now(timezone.utc)
    exp = now + timedelta(minutes=s.access_token_minutes)
    token = jwt.encode({"sub": str(user_id), "type": "access", "iat": now, "exp": exp, "jti": uuid.uuid4().hex}, _secret(), algorithm="HS256")
    return token, s.access_token_minutes * 60


def decode_access_token(token: str) -> uuid.UUID | None:
    try:
        data = jwt.decode(token, _secret(), algorithms=["HS256"], options={"require": ["exp", "sub"]})
        if data.get("type") != "access":
            return None
        return uuid.UUID(data["sub"])
    except (jwt.PyJWTError, ValueError):
        return None


# ---- short-lived signed links for evidence (no bearer header needed for <img src>) ----
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def sign_link(payload: dict, ttl_seconds: int) -> tuple[str, int]:
    exp = int(time.time()) + ttl_seconds
    body = _b64(json.dumps({**payload, "exp": exp}, separators=(",", ":"), sort_keys=True).encode())
    sig = _b64(hmac.new(_secret().encode(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}", exp


def verify_link(token: str) -> dict | None:
    try:
        body, sig = token.split(".", 1)
        expected = _b64(hmac.new(_secret().encode(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        data = json.loads(_unb64(body))
        if int(data.get("exp", 0)) < time.time():
            return None
        return data
    except Exception:
        return None
