"""Authentication endpoints (register / login / logout / me / password reset)."""
import os
import re
import secrets
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response

from .. import schemas
from ..auth import (
    COOKIE_NAME,
    RESET_MINUTES,
    SESSION_DAYS,
    consume_reset_token,
    create_reset_token,
    create_session,
    get_current_user,
    hash_password,
    send_email,
    token_digest,
    verify_password,
)
from ..db import get_db
from ..utils import now_iso

router = APIRouter(prefix="/auth", tags=["auth"])


def _cookie_secure() -> bool:
    return os.environ.get("FORELI_COOKIE_SECURE", "0").lower() in ("1", "true", "yes")


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(),
        max_age=SESSION_DAYS * 24 * 3600,
        path="/",
    )


@router.post("/register")
def register(payload: schemas.Credentials, response: Response, db=Depends(get_db, scope="function")):
    cur = db.execute(
        "INSERT INTO users (email, password_hash, created_at) VALUES (?, ?, ?) ON CONFLICT(email) DO NOTHING RETURNING id",
        (payload.email, hash_password(payload.password), now_iso()),
    )
    created = cur.fetchone()
    if created is None:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    token = create_session(db, created["id"])
    _set_session_cookie(response, token)
    return {"id": created["id"], "email": payload.email}


@router.post("/profile", response_model=schemas.ProfileOut)
def save_profile(payload: schemas.ProfileIn, user=Depends(get_current_user), db=Depends(get_db, scope="function")):
    """Save or update the user's quiz/profile data.

    Called right after registration so the prediction engine can personalize
    results (weather, accident risk, etc.).
    """
    now = now_iso()
    existing = db.execute(
        "SELECT id FROM user_profiles WHERE user_id = ?", (user["id"],)
    ).fetchone()
    if existing is not None:
        # Reopening the optional quiz must preserve unanswered fields.
        changes = payload.model_dump(exclude_unset=True)
        if changes:
            fields = ", ".join(f"{key} = ?" for key in changes)
            db.execute(
                f"UPDATE user_profiles SET {fields} WHERE user_id = ?",
                (*changes.values(), user["id"]),
            )
        row = db.execute(
            "SELECT * FROM user_profiles WHERE user_id = ?", (user["id"],)
        ).fetchone()
    else:
        cur = db.execute(
            """INSERT INTO user_profiles
               (user_id, city, commute_mode, commute_minutes, work_type,
                exercise_days, sleep_hours, stress_level, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING *""",
            (
                user["id"], payload.city, payload.commute_mode,
                payload.commute_minutes, payload.work_type,
                payload.exercise_days, payload.sleep_hours,
                payload.stress_level, now,
            ),
        )
        row = cur.fetchone()
    return dict(row)


@router.get("/profile", response_model=schemas.ProfileOut)
def get_profile(user=Depends(get_current_user), db=Depends(get_db, scope="function")):
    """Return the authenticated user's profile, or a 404 if not set."""
    row = db.execute(
        "SELECT * FROM user_profiles WHERE user_id = ?", (user["id"],)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Profile not set")
    return dict(row)


@router.post("/login")
def login(payload: schemas.Credentials, response: Response, db=Depends(get_db, scope="function")):
    row = db.execute("SELECT * FROM users WHERE email = ?", (payload.email,)).fetchone()
    if row is None or not verify_password(payload.password, row["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    token = create_session(db, row["id"])
    _set_session_cookie(response, token)
    return {"id": row["id"], "email": row["email"]}


@router.post("/logout")
def logout(request: Request, response: Response, db=Depends(get_db, scope="function")):
    token = request.cookies.get(COOKIE_NAME)
    if token:
        db.execute("DELETE FROM sessions WHERE token = ?", (token,))
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/me")
def me(user=Depends(get_current_user)):
    return user


@router.post("/recovery-code")
def recovery_code(payload: schemas.RecoveryIn, response: Response,
                  user=Depends(get_current_user), db=Depends(get_db, scope="function")):
    row = db.execute("SELECT password_hash FROM users WHERE id = ?", (user["id"],)).fetchone()
    if not row or not verify_password(payload.password, row["password_hash"]):
        raise HTTPException(403, "Check your current password.")
    code = "FL-" + secrets.token_urlsafe(24)
    changed = db.execute(
        "UPDATE users SET recovery_hash = ? WHERE id = ? AND password_hash = ?",
        (token_digest(code), user["id"], row["password_hash"]),
    )
    if not changed.rowcount:
        raise HTTPException(403, "Please sign in again.")
    response.headers["Cache-Control"] = "no-store"
    return {"code": code}


def _mail_origin():
    origin = os.getenv("FORELI_PUBLIC_ORIGIN", "").rstrip("/")
    if not origin and os.getenv("VERCEL_PROJECT_PRODUCTION_URL"):
        origin = "https://" + os.environ["VERCEL_PROJECT_PRODUCTION_URL"]
    if not (os.getenv("FORELI_SMTP_HOST") and os.getenv("FORELI_SMTP_FROM")):
        return None
    parts = urlsplit(origin)
    if (parts.scheme == "https" and parts.hostname and not parts.username and
            not parts.path and not parts.query and not parts.fragment):
        return origin
    return None


@router.get("/recovery-options")
def recovery_options():
    return {"email": bool(_mail_origin())}


@router.post("/forgot")
def forgot(payload: schemas.ForgotIn, background: BackgroundTasks,
           db=Depends(get_db, scope="function")):
    origin = _mail_origin()
    if not origin:
        raise HTTPException(503, "Email delivery is off. Use your saved recovery code.")
    result = {"ok": True}
    if not re.fullmatch(r"[a-z0-9._%+'-]+@[a-z0-9.-]+", payload.email):
        return result
    cutoff = (datetime.now() - timedelta(minutes=5)).isoformat(timespec="seconds")
    row = db.execute(
        """SELECT id FROM users WHERE email = ? AND NOT EXISTS
           (SELECT 1 FROM password_resets WHERE user_id = users.id AND created_at > ?)""",
        (payload.email, cutoff),
    ).fetchone()
    if row:
        token = create_reset_token(db, row["id"])
        # Fragments stay out of access logs. Never derive this origin from Host.
        link = f"{origin}/reset.html#token={token}"
        background.add_task(
            send_email, payload.email, "Reset your Foreli password",
            f"Use this link once within {RESET_MINUTES} minutes to set a new password.\n"
            f"{link}\nIf you did not request this change, ignore this email.",
        )
    return result


@router.post("/reset")
def reset(payload: schemas.ResetIn, response: Response, db=Depends(get_db, scope="function")):
    """Complete a password reset with a valid single-use token."""
    user_id = consume_reset_token(db, payload.token)
    if user_id is None:
        raise HTTPException(status_code=400, detail="Invalid, expired or already used recovery code or link.")
    db.execute(
        "UPDATE users SET password_hash = ? WHERE id = ?",
        (hash_password(payload.password), user_id),
    )
    db.execute("DELETE FROM password_resets WHERE user_id = ?", (user_id,))
    db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True, "message": "Password updated. Please sign in."}
