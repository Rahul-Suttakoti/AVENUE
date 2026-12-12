"""Authentication routes: password login, registration, logout, OAuth (Google/GitHub), and password reset."""

from __future__ import annotations

import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import create_access_token, get_current_user, hash_password, verify_password
from app.config import get_settings
from app.database import get_db, write_transaction
from app.models import PasswordResetToken, User, UserRole
from app.schemas import (
    ForgotPasswordOut,
    ForgotPasswordRequest,
    LoginRequest,
    OAuthCallbackRequest,
    OAuthStartOut,
    RegisterRequest,
    ResetPasswordRequest,
    TokenResponse,
    UserOut,
)
from app.services.audit_service import record_audit_event

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _to_user_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        role=user.role,  # type: ignore[arg-type]
        is_active=user.is_active,
        created_at=user.created_at,
    )


def _hash_reset_code(raw_code: str) -> str:
    return hashlib.sha256(raw_code.strip().encode("utf-8")).hexdigest()


def _create_oauth_state(provider: str) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "purpose": "oauth_state",
        "provider": provider,
        "nonce": secrets.token_hex(12),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=10)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def _verify_oauth_state(state: str, expected_provider: str) -> None:
    settings = get_settings()
    try:
        payload = jwt.decode(
            state, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm]
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OAuth session expired or invalid. Please try again.",
        ) from exc
    if payload.get("purpose") != "oauth_state" or payload.get("provider") != expected_provider:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OAuth state mismatch.",
        )


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, db: AsyncSession = Depends(get_db)) -> TokenResponse:
    """Authenticate username/password and issue a signed HS256 JWT Bearer token."""
    username = body.username.strip().lower()
    user = (await db.execute(select(User).where(User.username == username))).scalar_one_or_none()
    if user is None or not verify_password(body.password, user.password_hash):
        await record_audit_event(
            db,
            event_type="AUTH_LOGIN_FAILED",
            actor=username or "unknown",
            actor_role="ANONYMOUS",
            detail="Invalid username or password attempt.",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is disabled.",
        )

    token, expires_in = create_access_token(user)
    user_out = _to_user_out(user)
    db.expunge(user)
    await db.rollback()
    await record_audit_event(
        db,
        event_type="AUTH_LOGIN",
        actor=user_out.username,
        actor_role=user_out.role,
        detail=f"Issued JWT token for role {user_out.role}.",
    )
    return TokenResponse(
        access_token=token,
        expires_in_seconds=expires_in,
        user=user_out,
    )


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterRequest, db: AsyncSession = Depends(get_db)) -> TokenResponse:
    """Register a new CUSTOMER account (privileged roles cannot be self-assigned)."""
    username = body.username.strip().lower()
    existing = (await db.execute(select(User).where(User.username == username))).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Username '{username}' is already taken.",
        )

    async with write_transaction(db):
        user = User(
            username=username,
            display_name=body.display_name.strip(),
            password_hash=hash_password(body.password),
            role=UserRole.CUSTOMER.value,
        )
        db.add(user)
        await db.flush()

    token, expires_in = create_access_token(user)
    user_out = _to_user_out(user)
    await record_audit_event(
        db,
        event_type="AUTH_REGISTER",
        actor=user_out.username,
        actor_role=user_out.role,
        detail="Self-registered new CUSTOMER account.",
    )
    return TokenResponse(
        access_token=token,
        expires_in_seconds=expires_in,
        user=user_out,
    )


@router.get("/oauth/{provider}/start", response_model=OAuthStartOut)
async def oauth_start(provider: str) -> OAuthStartOut:
    """Initiate Google or GitHub OAuth 2.0 flow with signed CSRF state."""
    norm = provider.lower()
    if norm not in ("google", "github"):
        raise HTTPException(status_code=404, detail="Unsupported OAuth provider.")

    settings = get_settings()
    state = _create_oauth_state(norm)
    redirect_uri = f"{settings.oauth_redirect_base_url}/oauth-callback/{norm}"

    if norm == "google" and settings.google_client_id:
        params = urlencode(
            {
                "client_id": settings.google_client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "openid email profile",
                "state": state,
            }
        )
        return OAuthStartOut(
            provider="google",
            mode="external",
            state=state,
            authorize_url=f"https://accounts.google.com/o/oauth2/v2/auth?{params}",
        )

    if norm == "github" and settings.github_client_id:
        params = urlencode(
            {
                "client_id": settings.github_client_id,
                "redirect_uri": redirect_uri,
                "scope": "read:user user:email",
                "state": state,
            }
        )
        return OAuthStartOut(
            provider="github",
            mode="external",
            state=state,
            authorize_url=f"https://github.com/login/oauth/authorize?{params}",
        )

    if not settings.is_development:
        # The local consent screen trusts whatever email is typed, so it is dev-only.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Sign-in with {norm.title()} isn't available yet. Please use a username and password.",
        )
    return OAuthStartOut(provider=norm, mode="local_consent", state=state, authorize_url=None)  # type: ignore[arg-type]


async def _exchange_external_oauth(provider: str, code: str) -> tuple[str, str, str]:
    """Exchange authorization code with Google or GitHub for (subject, email, display_name)."""
    settings = get_settings()
    redirect_uri = f"{settings.oauth_redirect_base_url}/oauth-callback/{provider}"

    async with httpx.AsyncClient(timeout=10.0) as client:
        if provider == "google":
            tok_resp = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": settings.google_client_id,
                    "client_secret": settings.google_client_secret,
                    "code": code,
                    "grant_type": "authorization_code",
                    "redirect_uri": redirect_uri,
                },
            )
            tok_resp.raise_for_status()
            access_tok = tok_resp.json()["access_token"]
            info = (
                await client.get(
                    "https://www.googleapis.com/oauth2/v3/userinfo",
                    headers={"Authorization": f"Bearer {access_tok}"},
                )
            ).json()
            return str(info["sub"]), str(info["email"]), str(info.get("name") or info["email"])

        # GitHub
        tok_resp = await client.post(
            "https://github.com/login/oauth/access_token",
            headers={"Accept": "application/json"},
            data={
                "client_id": settings.github_client_id,
                "client_secret": settings.github_client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            },
        )
        tok_resp.raise_for_status()
        access_tok = tok_resp.json()["access_token"]
        gh_user = (
            await client.get(
                "https://api.github.com/user",
                headers={"Authorization": f"Bearer {access_tok}"},
            )
        ).json()
        email = gh_user.get("email") or f"{gh_user['login']}@users.noreply.github.com"
        return str(gh_user["id"]), str(email), str(gh_user.get("name") or gh_user["login"])


@router.post("/oauth/{provider}/callback", response_model=TokenResponse)
async def oauth_callback(
    provider: str,
    body: OAuthCallbackRequest,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    """Complete OAuth sign-in, link or create a CUSTOMER account, and issue a session token."""
    norm = provider.lower()
    if norm not in ("google", "github"):
        raise HTTPException(status_code=404, detail="Unsupported OAuth provider.")

    _verify_oauth_state(body.state, norm)
    settings = get_settings()

    if body.code and (
        (norm == "google" and settings.google_client_id and settings.google_client_secret)
        or (norm == "github" and settings.github_client_id and settings.github_client_secret)
    ):
        subject, email, display_name = await _exchange_external_oauth(norm, body.code)
    else:
        if not settings.is_development:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Sign-in with {norm.title()} isn't available yet. Please use a username and password.",
            )
        if not body.email or "@" not in body.email:
            raise HTTPException(status_code=400, detail="A valid email is required to continue.")
        email = body.email.strip().lower()
        display_name = (body.display_name or email.split("@")[0]).strip()
        subject = f"{norm}:{email}"

    existing = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if existing is None:
        base_username = re.sub(r"[^a-z0-9_]", "_", email.split("@")[0].lower())[:40] or "member"
        candidate = base_username
        suffix = 1
        while (
            await db.execute(select(User.id).where(User.username == candidate))
        ).scalar_one_or_none() is not None:
            suffix += 1
            candidate = f"{base_username}_{suffix}"

        async with write_transaction(db):
            user = User(
                username=candidate,
                email=email,
                display_name=display_name,
                password_hash=hash_password(secrets.token_urlsafe(24)),
                role=UserRole.CUSTOMER.value,
                oauth_provider=norm,
                oauth_subject=subject,
            )
            db.add(user)
            await db.flush()
    else:
        if not existing.is_active:
            raise HTTPException(status_code=403, detail="User account is disabled.")
        if existing.role != UserRole.CUSTOMER.value:
            # Staff accounts must sign in with their password; never link them via OAuth email.
            raise HTTPException(
                status_code=403,
                detail="This account must sign in with its username and password.",
            )
        async with write_transaction(db):
            user_row = (await db.execute(select(User).where(User.id == existing.id))).scalar_one()
            user_row.oauth_provider = norm
            user_row.oauth_subject = subject
            user = user_row

    token, expires_in = create_access_token(user)
    user_out = _to_user_out(user)
    db.expunge(user)
    await db.rollback()

    await record_audit_event(
        db,
        event_type="AUTH_OAUTH_LOGIN",
        actor=user_out.username,
        actor_role=user_out.role,
        detail=f"Signed in via {norm.title()} OAuth ({email}).",
    )
    return TokenResponse(
        access_token=token,
        expires_in_seconds=expires_in,
        user=user_out,
    )


@router.post("/forgot-password", response_model=ForgotPasswordOut)
async def forgot_password(
    body: ForgotPasswordRequest,
    db: AsyncSession = Depends(get_db),
) -> ForgotPasswordOut:
    """Create a 15-minute single-use verification code for resetting a user's password."""
    username = body.username.strip().lower()
    user = (await db.execute(select(User).where(User.username == username))).scalar_one_or_none()
    if user is None:
        return ForgotPasswordOut(
            message="If an account matches that username, a verification code has been issued."
        )

    user_id = user.id
    user_role = user.role
    db.expunge(user)
    await db.rollback()

    raw_code = str(secrets.randbelow(900000) + 100000)
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)

    async with write_transaction(db):
        db.add(
            PasswordResetToken(
                user_id=user_id,
                token_hash=_hash_reset_code(raw_code),
                expires_at=expires_at,
            )
        )

    await record_audit_event(
        db,
        event_type="AUTH_PASSWORD_RESET_REQUESTED",
        actor=username,
        actor_role=user_role,
        detail="Issued single-use password reset verification code.",
    )

    settings = get_settings()
    return ForgotPasswordOut(
        message="Verification code generated (valid for 15 minutes).",
        dev_reset_code=raw_code if settings.is_development else None,
    )


@router.post("/reset-password")
async def reset_password(
    body: ResetPasswordRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    """Verify single-use code and update the user's password."""
    username = body.username.strip().lower()
    user = (await db.execute(select(User).where(User.username == username))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=400, detail="Invalid username or verification code.")

    user_id = user.id
    user_role = user.role
    db.expunge(user)
    await db.rollback()

    now = datetime.now(timezone.utc)
    code_hash = _hash_reset_code(body.reset_code)

    async with write_transaction(db):
        token_row = (
            await db.execute(
                select(PasswordResetToken)
                .where(
                    PasswordResetToken.user_id == user_id,
                    PasswordResetToken.token_hash == code_hash,
                    PasswordResetToken.used_at.is_(None),
                )
                .order_by(PasswordResetToken.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

        if token_row is None:
            raise HTTPException(status_code=400, detail="Invalid or already used verification code.")

        exp = token_row.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp <= now:
            raise HTTPException(status_code=400, detail="Verification code has expired.")

        target_user = (await db.execute(select(User).where(User.id == user_id))).scalar_one()
        target_user.password_hash = hash_password(body.new_password)
        token_row.used_at = now

    await record_audit_event(
        db,
        event_type="AUTH_PASSWORD_RESET",
        actor=username,
        actor_role=user_role,
        detail="Password reset completed successfully.",
    )
    return {"status": "password_updated"}


@router.get("/me", response_model=UserOut)
async def get_me(current_user: User = Depends(get_current_user)) -> UserOut:
    """Return the currently authenticated user's profile and RBAC role."""
    return _to_user_out(current_user)


@router.post("/logout")
async def logout(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    """Record user sign-out in the immutable audit log."""
    await record_audit_event(
        db,
        event_type="AUTH_LOGOUT",
        actor=current_user.username,
        actor_role=current_user.role,
        detail=f"Signed out from {current_user.role} session.",
    )
    return {"status": "signed_out"}
