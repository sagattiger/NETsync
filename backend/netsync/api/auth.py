import base64
import binascii
import re
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import undefer

from netsync import totp
from netsync.api.deps import CurrentUser, Session
from netsync.models import User
from netsync.probing.secrets import decrypt, encrypt
from netsync.security import create_token, hash_password, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])
avatars = APIRouter(tags=["auth"])

AVATAR_MAX_BYTES = 512 * 1024
AVATAR_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
DATA_URL = re.compile(r"^data:(image/[a-z+]+);base64,(.+)$", re.S)

# UI settings accepted in preferences, with allowed values (None = any string).
PREFERENCE_KEYS: dict[str, set | None] = {
    "theme": {"dark", "light", "system"},
    "default_range": {"1h", "6h", "24h", "7d", "30d", "1y"},
    "time_format": {"24h", "12h"},
    "refresh_interval": {"10", "30", "60", "300"},
    "landing_page": {"/", "/problems", "/devices"},
    "table_density": {"comfortable", "compact"},
    "sidebar": {"expanded", "collapsed"},
    "dismissed_notice": None,  # id of the last dismissed announcement
    "corners": {"rounded", "medium", "small", "sharp"},
    "pills": {"round", "soft", "square"},
}

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
CHART_PALETTES = {"netsync", "classic", "tableau", "colorblind", "blues", "custom"}


def chart_preferences(value: Any) -> dict[str, Any]:
    """Chart look (Settings → Charts): checked field by field, unknown fields dropped."""
    if not isinstance(value, dict):
        raise HTTPException(400, "Invalid value for chart")
    out: dict[str, Any] = {}
    for key in ("glow", "smooth", "grid"):
        if key in value:
            out[key] = bool(value[key])
    if value.get("palette") in CHART_PALETTES:
        out["palette"] = value["palette"]
    if isinstance(value.get("colors"), list):
        colors = [c for c in value["colors"][:8] if isinstance(c, str) and HEX.match(c)]
        if len(colors) != len(value["colors"][:8]):
            raise HTTPException(400, "Chart colours must be #rrggbb")
        out["colors"] = colors
    if value.get("fill") in ("gradient", "solid", "none"):
        out["fill"] = value["fill"]
    if value.get("style") in ("area", "line"):
        out["style"] = value["style"]
    for key, lo, hi in (("line_width", 0.5, 4.0), ("fill_opacity", 0.0, 0.8)):
        if key in value:
            try:
                out[key] = min(hi, max(lo, float(value[key])))
            except (TypeError, ValueError) as e:
                raise HTTPException(400, f"Invalid value for chart.{key}") from e
    return out


class LoginIn(BaseModel):
    username: str
    password: str
    code: str | None = None  # authenticator code or recovery code, when two-factor login is on


class MeOut(BaseModel):
    id: int
    username: str
    email: str | None
    full_name: str | None
    phone: str | None
    job_title: str | None
    timezone: str | None
    role: str
    customer: bool = False
    groups: list[str]
    preferences: dict[str, Any]
    avatar_url: str | None
    created_at: datetime
    last_login: datetime | None
    password_changed_at: datetime | None
    totp_enabled: bool = False


class ProfileIn(BaseModel):
    email: str | None = Field(None, max_length=255)
    full_name: str | None = Field(None, max_length=128)
    phone: str | None = Field(None, max_length=64)
    job_title: str | None = Field(None, max_length=128)
    timezone: str | None = Field(None, max_length=64)
    preferences: dict[str, Any] | None = None


class PasswordIn(BaseModel):
    current: str
    new: str


class AvatarIn(BaseModel):
    data_url: str


def avatar_url(user: User) -> str | None:
    return f"/api/avatars/{user.id}?v={user.avatar_version}" if user.avatar_mime else None


def me_out(user: User) -> MeOut:
    return MeOut(
        id=user.id, username=user.username, email=user.email, full_name=user.full_name, phone=user.phone,
        job_title=user.job_title, timezone=user.timezone, role=user.role, customer=bool(user.customer),
        groups=[g.name for g in user.groups],
        preferences=user.preferences or {}, avatar_url=avatar_url(user), created_at=user.created_at,
        last_login=user.last_login, password_changed_at=user.password_changed_at,
        totp_enabled=bool(user.totp_enabled),
    )


@router.post("/login")
async def login(body: LoginIn, session: Session, request: Request):
    from netsync import general  # Settings → General → Authentication

    # nginx appends the real client address last
    ip = (request.headers.get("x-forwarded-for") or "").split(",")[-1].strip() or (request.client.host if request.client else "")
    if minutes := await general.login_locked(body.username, ip):
        raise HTTPException(429, f"Too many failed sign-ins. Try again in {minutes} minute{'s' if minutes != 1 else ''}.")
    user = await session.scalar(select(User).where(User.username == body.username))
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        await general.login_failed(body.username, ip)
        raise HTTPException(401, "Invalid username or password")
    recovery_left = None
    if user.totp_enabled:
        if not (body.code or "").strip():
            return {"totp_required": True}  # the password was right: ask for the code next
        secret = decrypt(user.totp_secret_enc).get("secret", "")
        if step := totp.verify(secret, body.code, user.totp_last_step):
            user.totp_last_step = step
        elif (left := totp.use_recovery(user.totp_recovery, body.code)) is not None:
            user.totp_recovery, recovery_left = left, len(left)
        else:
            await general.login_failed(body.username, ip)
            raise HTTPException(401, "Wrong code")
    await general.login_ok(body.username, ip)
    user.last_login = datetime.now(UTC)
    await session.commit()
    hours = (await general.get()).get("session_hours")
    # suggest_2fa: the UI offers to turn on two-factor login after every sign-in until the user does
    return {"token": create_token(user.id, float(hours) * 60 if hours else None),
            "suggest_2fa": not user.totp_enabled, "recovery_left": recovery_left}


# --------------------------------------------------------------------------- two-factor login

class PasswordCheck(BaseModel):
    password: str


class CodeIn(BaseModel):
    code: str


@router.get("/2fa")
async def two_factor(user: CurrentUser):
    return {"enabled": bool(user.totp_enabled), "recovery_left": len(user.totp_recovery or []) if user.totp_enabled else 0}


@router.post("/2fa/setup")
async def two_factor_setup(body: PasswordCheck, user: CurrentUser, session: Session):
    """A new secret to scan; nothing changes for sign-in until /2fa/enable confirms a code from it."""
    if user.totp_enabled:
        raise HTTPException(400, "Two-factor login is already on")
    if not verify_password(body.password, user.password_hash):
        raise HTTPException(400, "Password is wrong")
    u = await session.get(User, user.id)
    secret = totp.new_secret()
    u.totp_secret_enc = encrypt({"secret": secret})
    await session.commit()
    uri = totp.otpauth_uri(secret, u.username)
    return {"secret": secret, "uri": uri, "qr": totp.qr_svg(uri)}


@router.post("/2fa/enable")
async def two_factor_enable(body: CodeIn, user: CurrentUser, session: Session):
    u = await session.get(User, user.id)
    secret = decrypt(u.totp_secret_enc).get("secret") if u.totp_secret_enc else None
    if u.totp_enabled or not secret:
        raise HTTPException(400, "Start the setup first")
    step = totp.verify(secret, body.code)
    if not step:
        raise HTTPException(400, "That code doesn't match. Check the phone's clock and try the next code.")
    codes = totp.new_recovery_codes()
    u.totp_enabled, u.totp_last_step = True, step
    u.totp_recovery = [totp.hash_recovery(c) for c in codes]
    await session.commit()
    return {"recovery_codes": codes}


@router.post("/2fa/recovery")
async def two_factor_new_recovery(body: PasswordCheck, user: CurrentUser, session: Session):
    if not user.totp_enabled:
        raise HTTPException(400, "Two-factor login is off")
    if not verify_password(body.password, user.password_hash):
        raise HTTPException(400, "Password is wrong")
    u = await session.get(User, user.id)
    codes = totp.new_recovery_codes()
    u.totp_recovery = [totp.hash_recovery(c) for c in codes]
    await session.commit()
    return {"recovery_codes": codes}


@router.post("/2fa/disable")
async def two_factor_disable(body: PasswordCheck, user: CurrentUser, session: Session):
    if not verify_password(body.password, user.password_hash):
        raise HTTPException(400, "Password is wrong")
    u = await session.get(User, user.id)
    clear_two_factor(u)
    await session.commit()
    return {"ok": True}


def clear_two_factor(u: User) -> None:
    u.totp_enabled, u.totp_secret_enc, u.totp_last_step, u.totp_recovery = False, None, None, None


@router.get("/me", response_model=MeOut)
async def me(user: CurrentUser):
    return me_out(user)


@router.patch("/me", response_model=MeOut)
async def update_me(body: ProfileIn, user: CurrentUser, session: Session):
    u = await session.get(User, user.id)
    data = body.model_dump(exclude_unset=True)
    if (prefs := data.pop("preferences", None)) is not None:
        merged = dict(u.preferences or {})
        for key, value in prefs.items():
            if key == "chart":
                merged["chart"] = chart_preferences(value) if value is not None else {}
                continue
            allowed = PREFERENCE_KEYS.get(key, False)
            if allowed is False:
                raise HTTPException(400, f"Unknown preference {key}")
            if allowed is not None and str(value) not in allowed:
                raise HTTPException(400, f"Invalid value for {key}")
            merged[key] = str(value)
        u.preferences = merged
    for key, value in data.items():
        setattr(u, key, (value or "").strip() or None)
    await session.commit()
    return me_out(u)


@router.post("/password")
async def change_password(body: PasswordIn, user: CurrentUser, session: Session):
    if not verify_password(body.current, user.password_hash):
        raise HTTPException(400, "Current password is wrong")
    if len(body.new) < 8:
        raise HTTPException(400, "Password must be at least 8 characters")
    if body.new == body.current:
        raise HTTPException(400, "New password must be different")
    u = await session.get(User, user.id)
    u.password_hash = hash_password(body.new)
    u.password_changed_at = datetime.now(UTC)
    await session.commit()
    return {"ok": True}


@router.put("/me/avatar", response_model=MeOut)
async def set_avatar(body: AvatarIn, user: CurrentUser, session: Session):
    m = DATA_URL.match(body.data_url)
    if not m or m.group(1) not in AVATAR_TYPES:
        raise HTTPException(400, "Avatar must be a PNG, JPEG, WebP or GIF image")
    try:
        data = base64.b64decode(m.group(2), validate=True)
    except (binascii.Error, ValueError) as e:
        raise HTTPException(400, "Invalid image data") from e
    if len(data) > AVATAR_MAX_BYTES:
        raise HTTPException(400, "Avatar must be smaller than 512 KB")
    u = await session.get(User, user.id)
    u.avatar, u.avatar_mime, u.avatar_version = data, m.group(1), (u.avatar_version or 0) + 1
    await session.commit()
    return me_out(u)


@router.delete("/me/avatar", response_model=MeOut)
async def remove_avatar(user: CurrentUser, session: Session):
    await session.execute(update(User).where(User.id == user.id).values(avatar=None, avatar_mime=None))
    await session.commit()
    u = await session.get(User, user.id)
    await session.refresh(u)
    return me_out(u)


@avatars.get("/avatars/{user_id}")
async def get_avatar(user_id: int, session: Session):
    """Avatars are served without auth so <img> tags work; they are versioned via ?v= and cached."""
    u = await session.scalar(select(User).options(undefer(User.avatar)).where(User.id == user_id))
    if not u or not u.avatar:
        raise HTTPException(404)
    return Response(u.avatar, media_type=u.avatar_mime,
                    headers={"Cache-Control": "public, max-age=31536000, immutable"})
