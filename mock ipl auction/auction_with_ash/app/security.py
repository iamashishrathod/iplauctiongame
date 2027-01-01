import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from typing import Any, Optional

from .config import SESSION_SECRET

PBKDF2_ITERATIONS = 120_000


def hash_secret(plain: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", plain.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2${PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_secret(plain: str, stored_hash: str) -> bool:
    try:
        scheme, iters_s, salt_hex, dk_hex = stored_hash.split("$", 3)
        if scheme != "pbkdf2":
            return False
        iters = int(iters_s)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
        actual = hashlib.pbkdf2_hmac("sha256", plain.encode("utf-8"), salt, iters)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_signed_token(payload: dict[str, Any], ttl_seconds: int = 86400 * 7) -> str:
    body = dict(payload)
    body["exp"] = int(time.time()) + ttl_seconds
    raw = json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")
    encoded = _b64url_encode(raw)
    sig = hmac.new(SESSION_SECRET.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded}.{_b64url_encode(sig)}"


def verify_signed_token(token: Optional[str], expected_scope: str) -> Optional[dict[str, Any]]:
    if not token or "." not in token:
        return None
    try:
        encoded, sig_b64 = token.split(".", 1)
        expected_sig = hmac.new(
            SESSION_SECRET.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256
        ).digest()
        actual_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, actual_sig):
            return None
        payload = json.loads(_b64url_decode(encoded).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        if payload.get("scope") != expected_scope:
            return None
        return payload
    except Exception:
        return None


def normalize_mobile(mobile: str) -> Optional[str]:
    digits = re.sub(r"\D", "", mobile or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != 10:
        return None
    return digits


def mask_mobile(mobile: str) -> str:
    if str(mobile or "").startswith("guest_"):
        return "GUEST"
    digits = re.sub(r"\D", "", mobile or "")
    if len(digits) >= 4:
        return f"••••••{digits[-4:]}"
    return "••••••"


def generate_room_code(length: int = 6) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def safe_url(value: Optional[str]) -> str:
    if not value:
        return ""
    v = value.strip()
    if v.startswith("/") and not v.startswith("//"):
        return v
    if v.startswith("https://") or v.startswith("http://"):
        return v
    return ""


_GIBBERISH_NAMES = {"asdf", "asdff", "qwerty", "qwert", "zxcv", "zxcvb", "abc", "abcd", "abcde", "xyz", "aaa", "bbb", "ccc", "xxx", "none", "null", "na", "n/a", "test", "testing", "room", "name", "team"}


def validate_proper_name(raw: str, kind: str = "Room name", min_len: int = 3, max_len: int = 50) -> tuple[bool, str]:
    """Validate that a room or team name is a meaningful proper name (not symbols, digits, or spam)."""
    cleaned = re.sub(r"\s+", " ", (raw or "").strip())
    if len(cleaned) < min_len or len(cleaned) > max_len:
        return False, f"Enter a proper {kind.lower()} ({min_len}–{max_len} characters)."
    letters = re.findall(r"[A-Za-z]", cleaned)
    if len(letters) < 3:
        return False, f"{kind} must contain at least 3 real letters (e.g., 'Weekend Mega Auction')."
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9 &'\-.,()]*$", cleaned):
        return False, f"{kind} can only use letters, numbers, spaces, and basic punctuation."
    if len({ch.lower() for ch in letters}) < 2:
        return False, f"Enter a proper {kind.lower()} instead of repeated characters."
    if re.search(r"(.)\1{3,}", cleaned.lower()):
        return False, f"Enter a proper {kind.lower()} without repeated character spam."
    low = cleaned.lower()
    if low in _GIBBERISH_NAMES:
        return False, f"Please enter a proper, descriptive {kind.lower()}."
    return True, cleaned
