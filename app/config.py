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

# DEV_MODE=1 returns the OTP in the API response (no SMS needed for testing).
# MUST be 0 in production.
DEV_MODE = _bool("DEV_MODE", True)

# SMS gateway. Most Bangladeshi gateways (BulkSMSBD, SSL Wireless, Alpha SMS,
# etc.) accept a simple HTTP GET. Put their URL here with {to} and {message}
# placeholders, e.g.
# https://bulksmsbd.net/api/smsapi?api_key=XXX&type=text&senderid=YYY&number={to}&message={message}
SMS_HTTP_URL = os.getenv("SMS_HTTP_URL", "")
SMS_SENDER_NAME = os.getenv("SMS_SENDER_NAME", "Literature Notebook")

OTP_TTL_SECONDS = int(os.getenv("OTP_TTL_SECONDS", "300"))
OTP_MAX_ATTEMPTS = int(os.getenv("OTP_MAX_ATTEMPTS", "5"))
OTP_MIN_INTERVAL_SECONDS = int(os.getenv("OTP_MIN_INTERVAL_SECONDS", "60"))
OTP_MAX_PER_HOUR = int(os.getenv("OTP_MAX_PER_HOUR", "5"))

USER_SESSION_DAYS = int(os.getenv("USER_SESSION_DAYS", "180"))
ADMIN_SESSION_HOURS = int(os.getenv("ADMIN_SESSION_HOURS", "12"))

# Wrong QR guesses allowed per user per hour before they are blocked.
ACTIVATION_FAILS_PER_HOUR = int(os.getenv("ACTIVATION_FAILS_PER_HOUR", "10"))

# Where print files (PDF/CSV with raw tokens) are written. Purge after printing.
EXPORT_DIR = Path(os.getenv("EXPORT_DIR", str(BASE_DIR / "data" / "exports")))

# Print the code as text under the QR so a buyer can type it if the camera fails.
PRINT_TOKEN_TEXT = _bool("PRINT_TOKEN_TEXT", True)

MAX_BATCH_SIZE = int(os.getenv("MAX_BATCH_SIZE", "20000"))
