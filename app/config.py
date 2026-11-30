"""All settings come from environment variables so nothing secret lives in code."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


# Database. SQLite is fine for a pilot; use PostgreSQL in production, e.g.
# postgresql+psycopg2://user:pass@host:5432/litnotebook
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'data' / 'litnotebook.db'}")

# Public URL of the reader web app. Printed inside every QR code, so set it
# BEFORE generating the print batch (e.g. https://app.yourpublisher.com).
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")

# Admin login for the web panel. Change these before going live.
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "change-me-now")

# Readers sign up with a mobile number + a password they choose. There is no
# SMS and no OTP: the proof of purchase is the QR code inside the book.
MIN_PASSWORD_LEN = int(os.getenv("MIN_PASSWORD_LEN", "6"))

# Shown on the login screen under "Forgot password?" (phone, WhatsApp, email...).
SUPPORT_CONTACT = os.getenv("SUPPORT_CONTACT", "").strip()

# Guessing protection for passwords.
LOGIN_FAILS_PER_MOBILE = int(os.getenv("LOGIN_FAILS_PER_MOBILE", "8"))      # per 15 minutes
# Backstop only: on some hosts every reader can share one address, so keep this high.
LOGIN_FAILS_PER_IP = int(os.getenv("LOGIN_FAILS_PER_IP", "300"))            # per hour

USER_SESSION_DAYS = int(os.getenv("USER_SESSION_DAYS", "180"))
ADMIN_SESSION_HOURS = int(os.getenv("ADMIN_SESSION_HOURS", "12"))

# Wrong QR guesses allowed per user per hour before they are blocked.
ACTIVATION_FAILS_PER_HOUR = int(os.getenv("ACTIVATION_FAILS_PER_HOUR", "10"))

# The Android app file offered on the public /download page. Lives next to the
# database, so it survives redeploys when a Volume is mounted at /srv/data.
APK_DIR = Path(os.getenv("APK_DIR", str(BASE_DIR / "data" / "apk")))
APK_MAX_MB = int(os.getenv("APK_MAX_MB", "120"))

# Where print files (PDF/CSV with raw tokens) are written. Purge after printing.
EXPORT_DIR = Path(os.getenv("EXPORT_DIR", str(BASE_DIR / "data" / "exports")))

# Print the code as text under the QR so a buyer can type it if the camera fails.
PRINT_TOKEN_TEXT = _bool("PRINT_TOKEN_TEXT", True)

MAX_BATCH_SIZE = int(os.getenv("MAX_BATCH_SIZE", "20000"))
