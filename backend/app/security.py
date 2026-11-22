import base64
import hashlib
import hmac
import json
import secrets
import time
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.config import settings
from app.db import get_db
from app.models import User

hasher = PasswordHasher()
bearer = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return hasher.hash(password)


def check_password(password: str, encoded: str) -> bool:
    try:
        return hasher.verify(encoded, password)
    except VerifyMismatchError:
        return False


def issue_token(user_id: int, auth_version: int = 0) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"sub": user_id, "ver": auth_version, "exp": int(time.time()) + settings.token_ttl_hours * 3600}).encode()).decode().rstrip("=")
    signature = hmac.new(settings.forge_token_secret.get_secret_value().encode(), payload.encode(), hashlib.sha256).digest()
    return payload + "." + base64.urlsafe_b64encode(signature).decode().rstrip("=")


def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> User:
    unauthorized = HTTPException(401, "Valid bearer token required", headers={"WWW-Authenticate": "Bearer"})
    if not credentials:
        raise unauthorized
    user = decode_user(credentials.credentials, db)
    if not user:
        raise unauthorized
    return user


def optional_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> User | None:
    if not credentials:
        return None
    return decode_user(credentials.credentials, db)


def decode_user(token: str, db: Session) -> User | None:
    try:
        payload, supplied = token.split(".", 1)
        expected = hmac.new(settings.forge_token_secret.get_secret_value().encode(), payload.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(expected, base64.urlsafe_b64decode(supplied + "=" * (-len(supplied) % 4))):
            return None
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if data["exp"] < time.time():
            return None
        user = db.scalar(select(User).where(User.id == int(data["sub"])))
        if user is None or data.get("ver", 0) != getattr(user, "auth_version", 0):
            return None
        return user
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None


def new_secret() -> str:
    return secrets.token_urlsafe(32)
