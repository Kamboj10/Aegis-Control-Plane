"""Cryptographic helpers, API-key authentication and RBAC dependencies."""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
from pathlib import Path

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.database import get_session, utcnow
from app.models import ROLE_RANK, TenantKey

logger = logging.getLogger("aegis.auth")

KEY_PREFIX = "sk-aegis-"
_bearer = HTTPBearer(auto_error=False, description="Aegis tenant key (sk-aegis-...)")


def generate_api_key() -> str:
    """Return a high-entropy tenant key (48 bytes of urlsafe randomness)."""
    return f"{KEY_PREFIX}{secrets.token_urlsafe(36)}"


def hash_api_key(raw_key: str, settings: Settings | None = None) -> str:
    cfg = settings or get_settings()
    return hmac.new(cfg.secret_key.encode("utf-8"), raw_key.encode("utf-8"), hashlib.sha256).hexdigest()


def key_display_prefix(raw_key: str) -> str:
    return f"{raw_key[:14]}...{raw_key[-4:]}"


def role_at_least(role: str, minimum: str) -> bool:
    return ROLE_RANK.get(role, 0) >= ROLE_RANK.get(minimum, 999)


async def authenticate_key(session: AsyncSession, raw_key: str) -> TenantKey | None:
    if not raw_key or not raw_key.startswith(KEY_PREFIX):
        return None
    digest = hash_api_key(raw_key)
    tenant = await session.scalar(select(TenantKey).where(TenantKey.key_hash == digest))
    if tenant is None or not tenant.is_active or tenant.revoked_at is not None:
        return None
    tenant.last_used_at = utcnow()
    return tenant


async def ensure_bootstrap_admin(session: AsyncSession) -> str | None:
    """Create the first admin key on an empty installation.

    Returns the plaintext key exactly once (None when keys already exist).  If
    ``ADMIN_BOOTSTRAP_KEY`` is not configured we generate one and write it to a
    local file so the operator can retrieve it.  The file never enters git.
    """
    existing = await session.scalar(select(func.count(TenantKey.id)))
    if existing:
        return None

    cfg = get_settings()
    configured = cfg.admin_bootstrap_key.strip()
    raw_key = configured or generate_api_key()

    tenant = TenantKey(
        name="bootstrap-admin",
        key_prefix=key_display_prefix(raw_key),
        key_hash=hash_api_key(raw_key),
        role="admin",
        is_active=True,
        rpm_limit=max(cfg.default_rpm_limit, 600),
        daily_budget_usd=None,
        notes="Automatically created bootstrap administrator. Rotate after first login.",
    )
    session.add(tenant)
    await session.commit()

    if not configured:
        path = Path(cfg.bootstrap_key_file)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"{raw_key}\n", encoding="utf-8")
            try:
                os.chmod(path, 0o600)
            except OSError:  # pragma: no cover - Windows filesystem nuance
                logger.warning("could not restrict bootstrap key file permissions on this platform")
            logger.warning(
                "No ADMIN_BOOTSTRAP_KEY configured. Generated an admin key and wrote it to %s. "
                "Retrieve it, store it in a secrets manager, and delete the file.",
                path,
            )
        except OSError as exc:  # pragma: no cover - defensive
            # SECURITY: never log the plaintext admin key. Fail loudly so the
            # operator configures ADMIN_BOOTSTRAP_KEY instead of a leaked log.
            logger.error("failed to persist bootstrap key file: %s", exc)
            logger.error("could not persist bootstrap key; NOT logging the key value; set ADMIN_BOOTSTRAP_KEY")
    else:
        logger.info("Bootstrap administrator created from ADMIN_BOOTSTRAP_KEY")

    return raw_key


async def get_current_key(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    session: AsyncSession = Depends(get_session),
) -> TenantKey:
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token. Use an Aegis key (sk-aegis-...).",
            headers={"WWW-Authenticate": "Bearer"},
        )
    tenant = await authenticate_key(session, credentials.credentials.strip())
    if tenant is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid, revoked or inactive API key.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    request.state.tenant = tenant
    return tenant


def require_role(minimum: str):
    """Dependency factory enforcing a minimum role level."""

    async def _guard(tenant: TenantKey = Depends(get_current_key)) -> TenantKey:
        if not role_at_least(tenant.role, minimum):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{minimum}' or higher required.",
            )
        return tenant

    return _guard


require_admin = require_role("admin")
require_operator = require_role("operator")
require_auditor = require_role("auditor")

