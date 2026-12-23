"""Production authentication: scrypt passwords, short-lived JWT, session revocation & OIDC hook (C135).

ZERO committed secrets: signing key is always passed from environment or generated ephemerally per process.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time
from dataclasses import dataclass
from typing import Any

import jwt

ROLES = ("viewer", "operator", "reliability_engineer", "admin", "org_admin")
ROLE_RANK = {
    "viewer": 1,
    "operator": 2,
    "reliability_engineer": 3,
    "org_admin": 4,
    "admin": 5,
}


def hash_password(password: str) -> str:
    """Hash password with per-user random salt using stdlib scrypt."""
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        alg, salt_b64, dk_b64 = stored_hash.split("$", 2)
        if alg != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=len(expected))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


@dataclass(frozen=True)
class AuthClaims:
    user_id: str
    tenant_id: str
    role: str
    jti: str
    exp: int


class JWTAuthService:
    """Short-lived HS256 JWT issuer/verifier with optional persistent revocation & OIDC hook."""

    def __init__(
        self,
        *,
        secret_key: str | None = None,
        issuer: str = "machinasense-x",
        access_ttl_s: int = 900,
        oidc_issuer_url: str | None = None,
        revocation_store: Any | None = None,
    ) -> None:
        env_secret = os.environ.get("MACHINASENSE_JWT_SECRET")
        self._secret = secret_key or env_secret or secrets.token_urlsafe(32)
        self.ephemeral_secret = (secret_key is None and env_secret is None)
        self.issuer = issuer
        self.access_ttl_s = access_ttl_s
        self.oidc_issuer_url = oidc_issuer_url
        self._revoked_jti: set[str] = set()
        self._revocation_store = revocation_store

    def issue_token(self, *, user_id: str, tenant_id: str, role: str) -> str:
        if role not in ROLE_RANK:
            raise ValueError(f"Unknown role '{role}'")
        now = int(time.time())
        jti = secrets.token_hex(16)
        payload = {
            "sub": user_id,
            "tenant_id": tenant_id,
            "role": role,
            "iss": self.issuer,
            "iat": now,
            "exp": now + self.access_ttl_s,
            "jti": jti,
        }
        return str(jwt.encode(payload, self._secret, algorithm="HS256"))

    def verify_token(self, token: str) -> AuthClaims:
        data: dict[str, Any] = jwt.decode(
            token,
            self._secret,
            algorithms=["HS256"],
            issuer=self.issuer,
            options={"require": ["sub", "tenant_id", "role", "exp", "jti"]},
        )
        jti = str(data["jti"])
        if jti in self._revoked_jti or (
            self._revocation_store is not None and bool(self._revocation_store.is_jti_revoked(jti))
        ):
            raise jwt.InvalidTokenError("Token has been revoked")
        return AuthClaims(
            user_id=str(data["sub"]),
            tenant_id=str(data["tenant_id"]),
            role=str(data["role"]),
            jti=jti,
            exp=int(data["exp"]),
        )

    def revoke(self, token: str) -> None:
        claims = self.verify_token(token)
        self._revoked_jti.add(claims.jti)
        if self._revocation_store is not None:
            self._revocation_store.revoke_jti(claims.jti, float(claims.exp))

    def oidc_discovery_config(self) -> dict[str, Any]:
        return {
            "enabled": bool(self.oidc_issuer_url),
            "issuer_url": self.oidc_issuer_url,
            "discovery_endpoint": f"{self.oidc_issuer_url.rstrip('/')}/.well-known/openid-configuration" if self.oidc_issuer_url else None,
            "note": "Configure MACHINASENSE_OIDC_ISSUER & JWKS verification for enterprise IdP SSO.",
        }
