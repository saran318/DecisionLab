"""Phase 4B — AWS Amplify / Cognito JWT access-token verification.

Follows official Amazon Cognito verification rules:
- Enforces RS256 signature verification against User Pool JWKS.
- Verifies issuer (iss), expiration (exp), token_use == "access", and client_id.
- Never trusts client-supplied user IDs, emails, or ownership fields.
- Fails closed (HTTP 503) when DECISIONLAB_AUTH_REQUIRED=true and auth config is missing.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Callable

from fastapi import Header, HTTPException, status


def _env_bool(name: str, default: bool) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class AuthConfig:
    auth_required: bool = False
    aws_region: str = ""
    user_pool_id: str = ""
    app_client_id: str = ""

    @property
    def is_configured(self) -> bool:
        return bool(self.aws_region and self.user_pool_id and self.app_client_id)

    @property
    def issuer(self) -> str:
        return f"https://cognito-idp.{self.aws_region}.amazonaws.com/{self.user_pool_id}"

    @property
    def jwks_url(self) -> str:
        return f"{self.issuer}/.well-known/jwks.json"

    @classmethod
    def from_env(cls) -> "AuthConfig":
        return cls(
            auth_required=_env_bool("DECISIONLAB_AUTH_REQUIRED", False),
            aws_region=(os.getenv("AWS_REGION") or "").strip(),
            user_pool_id=(os.getenv("COGNITO_USER_POOL_ID") or "").strip(),
            app_client_id=(os.getenv("COGNITO_APP_CLIENT_ID") or "").strip(),
        )


@dataclass(frozen=True)
class AuthenticatedUser:
    user_id: str
    email: str | None = None
    username: str | None = None
    is_anonymous: bool = False


class AuthVerificationError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


# Test-only injectable verifier hook (never controllable via HTTP requests).
_custom_token_verifier: Callable[[str], AuthenticatedUser] | None = None
_jwks_client_cache: dict[str, Any] = {}


def set_custom_token_verifier(verifier: Callable[[str], AuthenticatedUser] | None) -> None:
    """Install a deterministic verifier for offline automated tests only."""
    global _custom_token_verifier
    _custom_token_verifier = verifier


def _verify_cognito_jwt(token: str, config: AuthConfig) -> AuthenticatedUser:
    if not config.is_configured:
        raise AuthVerificationError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="AUTH_NOT_CONFIGURED",
            message="Authentication is required but server auth configuration is incomplete.",
        )
    try:
        import jwt  # type: ignore[import-not-found]
    except ImportError as exc:
        raise AuthVerificationError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="AUTH_DEPENDENCY_MISSING",
            message="Server JWT verification library (PyJWT) is not installed.",
        ) from exc

    jwks_client = _jwks_client_cache.get(config.jwks_url)
    if jwks_client is None:
        jwks_client = jwt.PyJWKClient(config.jwks_url)
        _jwks_client_cache[config.jwks_url] = jwks_client

    try:
        try:
            signing_key = jwks_client.get_signing_key_from_jwt(token)
        except Exception:
            # Handle Cognito signing-key rotation by refreshing the JWKS client once.
            jwks_client = jwt.PyJWKClient(config.jwks_url)
            _jwks_client_cache[config.jwks_url] = jwks_client
            signing_key = jwks_client.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            issuer=config.issuer,
            options={
                "verify_signature": True,
                "verify_exp": True,
                "verify_iss": True,
            },
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthVerificationError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="TOKEN_EXPIRED",
            message="Your session has expired. Please sign in again.",
        ) from exc
    except Exception as exc:
        raise AuthVerificationError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="INVALID_TOKEN",
            message="Could not verify authentication credentials.",
        ) from exc

    if claims.get("token_use") != "access":
        raise AuthVerificationError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="INVALID_TOKEN_USE",
            message="Expected a Cognito access token.",
        )
    if claims.get("client_id") != config.app_client_id:
        raise AuthVerificationError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="INVALID_CLIENT_ID",
            message="Token was not issued for this application client.",
        )
    required_scopes = [
        s.strip()
        for s in (os.getenv("COGNITO_REQUIRED_SCOPES") or "").split()
        if s.strip()
    ]
    if required_scopes:
        token_scopes = set(str(claims.get("scope") or "").split())
        if not set(required_scopes).issubset(token_scopes):
            raise AuthVerificationError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="INSUFFICIENT_SCOPE",
                message="Your account token does not include the required access scope.",
            )
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise AuthVerificationError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="MISSING_SUBJECT",
            message="Token is missing a valid user identifier.",
        )
    return AuthenticatedUser(
        user_id=sub.strip(),
        email=claims.get("email") if isinstance(claims.get("email"), str) else None,
        username=claims.get("username") if isinstance(claims.get("username"), str) else None,
        is_anonymous=False,
    )


def verify_bearer_token(authorization: str | None, config: AuthConfig | None = None) -> AuthenticatedUser:
    """Verify an Authorization: Bearer <jwt> header and return the verified user."""
    cfg = config or AuthConfig.from_env()
    if not authorization or not authorization.lower().startswith("bearer "):
        if cfg.auth_required:
            raise AuthVerificationError(
                status_code=status.HTTP_401_UNAUTHORIZED,
                code="AUTH_REQUIRED",
                message="Authentication is required.",
            )
        return AuthenticatedUser(user_id="anonymous", is_anonymous=True)

    token = authorization[7:].strip()
    if not token:
        raise AuthVerificationError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="AUTH_REQUIRED",
            message="Authentication token is empty.",
        )
    if _custom_token_verifier is not None:
        return _custom_token_verifier(token)
    return _verify_cognito_jwt(token, cfg)


def get_current_user(authorization: str | None = Header(default=None)) -> AuthenticatedUser:
    """FastAPI dependency returning the verified user (or anonymous in local dev mode)."""
    try:
        return verify_bearer_token(authorization)
    except AuthVerificationError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
