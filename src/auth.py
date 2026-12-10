"""Server-side API key authentication and team resolution."""

from __future__ import annotations

import hashlib
import hmac
import json
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache

from fastapi import Header, HTTPException, status

from src.config import Settings, get_settings


@dataclass(frozen=True)
class AuthContext:
    """Server-resolved identity and team attached to an authenticated request."""

    key_id: str
    team: str


_current_auth_ctx: ContextVar[AuthContext | None] = ContextVar("current_auth_ctx", default=None)


def hash_api_key(raw_key: str) -> str:
    """Return SHA-256 hex digest of an API key so raw keys are never stored or logged."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def key_fingerprint(raw_key: str) -> str:
    """Return a short non-reversible identifier suitable for audit logs."""
    return f"sha256:{hash_api_key(raw_key)[:12]}"


@dataclass(frozen=True)
class _KeyRecord:
    key_id: str
    team: str
    active: bool
    key_hash: str


class KeyRegistry:
    """In-memory hashed API key registry."""

    def __init__(self, settings: Settings | None = None) -> None:
        cfg = settings or get_settings()
        self._records: list[_KeyRecord] = []

        if cfg.api_keys_json.strip():
            entries = json.loads(cfg.api_keys_json)
            for idx, entry in enumerate(entries):
                raw_or_hash = str(entry.get("key_hash") or entry.get("key") or "")
                if not raw_or_hash:
                    continue
                digest = (
                    raw_or_hash.removeprefix("sha256:")
                    if raw_or_hash.startswith("sha256:")
                    else hash_api_key(raw_or_hash)
                )
                self._records.append(
                    _KeyRecord(
                        key_id=str(entry.get("key_id") or f"key_{idx}"),
                        team=str(entry["team"]).strip().lower(),
                        active=bool(entry.get("active", True)),
                        key_hash=digest,
                    )
                )
        else:
            defaults = [
                ("hr_default", "hr", True, cfg.hr_api_key),
                ("finance_default", "finance", True, cfg.finance_api_key),
                ("general_default", "general", True, cfg.general_api_key),
                ("revoked_default", "general", False, cfg.revoked_api_key),
            ]
            for key_id, team, active, raw in defaults:
                if raw:
                    self._records.append(
                        _KeyRecord(
                            key_id=key_id,
                            team=team,
                            active=active,
                            key_hash=hash_api_key(raw),
                        )
                    )

    def authenticate(self, raw_key: str | None) -> AuthContext | None:
        """Validate a raw API key using constant-time hash comparison."""
        if not raw_key or not raw_key.strip():
            return None

        candidate_hash = hash_api_key(raw_key.strip())
        matched: _KeyRecord | None = None
        for rec in self._records:
            if hmac.compare_digest(candidate_hash, rec.key_hash):
                matched = rec

        if matched is None or not matched.active:
            return None
        return AuthContext(key_id=matched.key_id, team=matched.team)


@lru_cache(maxsize=1)
def get_key_registry() -> KeyRegistry:
    """Return cached API key registry."""
    return KeyRegistry()


def extract_api_key(
    x_api_key: str | None = None,
    authorization: str | None = None,
) -> str | None:
    """Extract API key from X-API-Key header or Authorization: Bearer token."""
    if x_api_key and x_api_key.strip():
        return x_api_key.strip()
    if authorization:
        parts = authorization.strip().split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
            return parts[1].strip()
    return None


def set_current_auth(ctx: AuthContext | None) -> None:
    """Bind server-resolved AuthContext for downstream MCP tool handlers."""
    _current_auth_ctx.set(ctx)


def get_current_auth() -> AuthContext:
    """Retrieve the current request's AuthContext or raise 401."""
    ctx = _current_auth_ctx.get()
    if ctx is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing, invalid, or revoked API key.",
        )
    return ctx


async def require_api_key(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> AuthContext:
    """FastAPI dependency enforcing API key authentication."""
    raw = extract_api_key(x_api_key=x_api_key, authorization=authorization)
    ctx = get_key_registry().authenticate(raw)
    if ctx is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing, invalid, or revoked API key.",
        )
    return ctx
