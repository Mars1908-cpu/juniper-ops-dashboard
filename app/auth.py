import hashlib
import hmac
import logging
import os
import secrets
from pathlib import Path

from . import database

logger = logging.getLogger("juniper_ops.auth")

HOME_DIR = Path(os.environ.get("JOPS_HOME", Path.home() / ".juniper_ops_dashboard"))
CREDENTIALS_FILE = HOME_DIR / "admin_credentials.txt"
SESSION_SECRET_FILE = HOME_DIR / "session_secret.key"

PBKDF2_ITERATIONS = 200_000


def _hash_password(password: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ITERATIONS).hex()


def ensure_admin_exists():
    """Generates a random admin username/password on first run only. Logged once
    and saved to a restricted-permission file - never stored or shown as plaintext
    again after this call."""
    if database.get_admin_auth():
        return

    username = f"admin-{secrets.token_hex(3)}"
    password = secrets.token_urlsafe(14)
    salt = secrets.token_bytes(16)
    password_hash = _hash_password(password, salt)

    database.set_admin_auth(username, password_hash, salt.hex())

    HOME_DIR.mkdir(parents=True, exist_ok=True)
    CREDENTIALS_FILE.write_text(
        f"Juniper Ops Dashboard - admin login (generated once, not recoverable after this)\n"
        f"username: {username}\n"
        f"password: {password}\n"
        f"\n"
        f"To generate new credentials later, run: python -m app.reset_admin\n"
    )
    CREDENTIALS_FILE.chmod(0o600)

    logger.warning(
        "Generated admin credentials (also saved to %s) - username=%s password=%s",
        CREDENTIALS_FILE, username, password,
    )


def verify_admin(username: str, password: str) -> bool:
    auth = database.get_admin_auth()
    if not auth:
        return False
    if not hmac.compare_digest(username, auth["username"]):
        return False
    salt = bytes.fromhex(auth["salt_hex"])
    return hmac.compare_digest(_hash_password(password, salt), auth["password_hash"])


def get_session_secret() -> str:
    HOME_DIR.mkdir(parents=True, exist_ok=True)
    if SESSION_SECRET_FILE.exists():
        return SESSION_SECRET_FILE.read_text().strip()
    secret = secrets.token_hex(32)
    SESSION_SECRET_FILE.write_text(secret)
    SESSION_SECRET_FILE.chmod(0o600)
    return secret


def is_admin(request) -> bool:
    return bool(request.session.get("admin"))
