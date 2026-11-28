"""Token, OTP and phone-number helpers."""
import hashlib
import re
import secrets

# Crockford base32: no I, L, O, U, so codes are easy to read and type.
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
TOKEN_LEN = 20  # 20 chars x 5 bits = 100 bits of randomness. Unguessable.


def new_qr_token() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(TOKEN_LEN))


def normalize_token(raw: str) -> str:
    """Accept a raw code, a formatted code (XXXX-XXXX-...) or a full QR URL."""
    raw = (raw or "").strip()
    m = re.search(r"[#?&]t=([A-Za-z0-9\-]+)", raw)
    if m:
        raw = m.group(1)
    raw = raw.upper().replace("-", "").replace(" ", "")
    raw = raw.replace("O", "0").replace("I", "1").replace("L", "1")
    return raw


def format_token(token: str) -> str:
    return "-".join(token[i:i + 4] for i in range(0, len(token), 4))


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def hash_qr_token(token: str) -> str:
    # The token already has 100 bits of entropy, so a plain SHA-256 cannot be
    # reversed or brute-forced even if the database leaks. No secret pepper is
    # needed, which also means there is no key that could be lost and break
    # every printed sticker.
    return sha256("qr:" + normalize_token(token))


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def new_otp() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def normalize_bd_mobile(raw: str) -> str | None:
    """Return 01XXXXXXXXX or None. Accepts +8801..., 8801..., 01..."""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("880"):
        digits = digits[2:]
    if re.fullmatch(r"01[3-9]\d{8}", digits):
        return digits
    return None
