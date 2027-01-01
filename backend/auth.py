"""Server-side authentication for Foreli (stdlib only).

* Passwords are hashed with PBKDF2-HMAC-SHA256 and a per-user random salt.
  Plaintext passwords are never stored.
* Sessions are opaque bearer tokens stored server-side and delivered to the
  browser as an HttpOnly cookie. Protected API routes are enforced server-side.
* Password recovery uses a single-use saved code or an emailed link.
"""
import hashlib
import hmac
import os
import secrets
import smtplib
import ssl
from email.message import EmailMessage
from datetime import datetime, timedelta

from fastapi import Depends, HTTPException, Request

from .db import get_db
from .utils import parse_dt

PBKDF2_ITERATIONS = 210_000
SESSION_DAYS = 30
COOKIE_NAME = "foreli_session"

RESET_MINUTES = 30


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iterations, salt_hex, digest_hex = stored.split("$")
        if scheme != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations)
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def smtp_config() -> dict | None:
    """Return SMTP config from env, or None if not configured."""
    host = os.environ.get("FORELI_SMTP_HOST")
    if not host:
        return None
    return {
        "host": host,
        "port": int(os.environ.get("FORELI_SMTP_PORT", "587")),
        "user": os.environ.get("FORELI_SMTP_USER", ""),
        "pass": os.environ.get("FORELI_SMTP_PASS", ""),
        "from": os.environ.get("FORELI_SMTP_FROM", "noreply@foreli.local"),
        "use_tls": os.environ.get("FORELI_SMTP_TLS", "1").lower() in ("1", "true", "yes"),
    }


def send_email(to: str, subject: str, body: str) -> bool:
    """Send an email via SMTP if configured. Returns True on success."""
    cfg = smtp_config()
    if not cfg:
        return False
    msg = EmailMessage()
    msg["From"] = cfg["from"]
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    try:
        with smtplib.SMTP(cfg["host"], cfg["port"], timeout=10) as server:
            if cfg["use_tls"]:
                server.starttls(context=ssl.create_default_context())
            if cfg["user"] and cfg["pass"]:
                server.login(cfg["user"], cfg["pass"])
            server.send_message(msg)
        return True
    except Exception:
        return False


def create_session(db, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    created = datetime.now()
    expires = created + timedelta(days=SESSION_DAYS)
    db.execute(
        "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
        (
            token,
            user_id,
            created.isoformat(timespec="seconds"),
            expires.isoformat(timespec="seconds"),
        ),
    )
    return token


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_reset_token(db, user_id: int) -> str:
    """Create a single-use, expiring reset token; only its hash is stored."""
    token = "link-" + secrets.token_urlsafe(32)
    now = datetime.now()
    db.execute(
        "INSERT INTO password_resets (user_id, token_hash, expires_at, used, created_at) "
        "VALUES (?, ?, ?, 0, ?)",
        (
            user_id,
            token_digest(token),
            (now + timedelta(minutes=RESET_MINUTES)).isoformat(timespec="seconds"),
            now.isoformat(timespec="seconds"),
        ),
    )
    return token


def consume_reset_token(db, token: str):
    """Lock the account first so concurrent redemptions cannot both succeed."""
    digest = token_digest(token)
    if token.startswith("FL-"):
        row = db.execute(
            "UPDATE users SET recovery_hash = NULL WHERE recovery_hash = ? RETURNING id",
            (digest,),
        ).fetchone()
        return row["id"] if row else None

    now = datetime.now().isoformat(timespec="seconds")
    row = db.execute(
        """UPDATE users SET recovery_hash = NULL WHERE id IN
           (SELECT user_id FROM password_resets WHERE token_hash = ? AND used = 0
            AND expires_at > ?) RETURNING id""", (digest, now),
    ).fetchone()
    if row:
        claimed = db.execute(
            "UPDATE password_resets SET used = 1 WHERE token_hash = ? AND used = 0 RETURNING user_id",
            (digest,),
        ).fetchone()
        return claimed["user_id"] if claimed else None
    return None


def get_current_user(request: Request, db=Depends(get_db, scope="function")):
    """FastAPI dependency: resolve the authenticated user or raise 401."""
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    row = db.execute("SELECT * FROM sessions WHERE token = ?", (token,)).fetchone()
    if row is None:
        raise HTTPException(status_code=401, detail="Invalid or expired session")
    expires = parse_dt(row["expires_at"])
    if expires is None or expires < datetime.now():
        raise HTTPException(status_code=401, detail="Session expired")
    user = db.execute(
        "SELECT id, email, created_at FROM users WHERE id = ?", (row["user_id"],)
    ).fetchone()
    if user is None:
        raise HTTPException(status_code=401, detail="User not found")
    return dict(user)


def get_current_user_optional(request: Request, db=Depends(get_db, scope="function")):
    """Like get_current_user but returns None instead of raising 401."""
    try:
        return get_current_user(request, db)
    except HTTPException:
        return None
