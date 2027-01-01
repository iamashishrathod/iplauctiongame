import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
STATIC_DIR = BASE_DIR / "static"
UPLOAD_DIR = STATIC_DIR / "uploads"
TEMPLATES_DIR = BASE_DIR / "templates"
DB_PATH = DATA_DIR / "auction.db"
SECRET_FILE = DATA_DIR / ".secret_key"
ENV_FILE = BASE_DIR / ".env"

DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(ENV_FILE)


def _get_or_create_secret() -> str:
    env_secret = os.environ.get("SESSION_SECRET", "").strip()
    if env_secret:
        return env_secret
    if SECRET_FILE.exists():
        existing = SECRET_FILE.read_text(encoding="utf-8").strip()
        if existing:
            return existing
    generated = secrets.token_hex(32)
    SECRET_FILE.write_text(generated, encoding="utf-8")
    try:
        os.chmod(SECRET_FILE, 0o600)
    except OSError:
        pass
    return generated


SESSION_SECRET = _get_or_create_secret()
ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "ashadmin").strip()
# Generate a local admin password into .env if not provided so no weak secret sits in source.
_env_admin_pass = os.environ.get("ADMIN_PASSWORD", "").strip()
if _env_admin_pass:
    ADMIN_PASSWORD = _env_admin_pass
else:
    ADMIN_PASSWORD = secrets.token_urlsafe(12)
    if not ENV_FILE.exists():
        ENV_FILE.write_text(
            f"ADMIN_USERNAME={ADMIN_USERNAME}\n"
            f"ADMIN_PASSWORD={ADMIN_PASSWORD}\n"
            f"SESSION_SECRET={SESSION_SECRET}\n",
            encoding="utf-8",
        )
        try:
            os.chmod(ENV_FILE, 0o600)
        except OSError:
            pass

# Auction rules & squad balance requirements
MEGA_MIN_PLAYERS = 18
MEGA_MAX_PLAYERS = 25
MINI_MIN_PLAYERS = 14
MINI_MAX_PLAYERS = 18
PLAYING11_MIN_PLAYERS = 11
PLAYING11_MAX_PLAYERS = 11
PLAYING10_MIN_PLAYERS = 10
PLAYING10_MAX_PLAYERS = 10
PLAYING7_MIN_PLAYERS = 7
PLAYING7_MAX_PLAYERS = 7
PLAYING5_MIN_PLAYERS = 5
PLAYING5_MAX_PLAYERS = 5
IMPACT_MIN_PLAYERS = 16
IMPACT_MAX_PLAYERS = 16

DEFAULT_MEGA_PURSE_CR = 130.0
DEFAULT_MINI_PURSE_CR = 130.0
DEFAULT_PLAYING11_PURSE_CR = 100.0
DEFAULT_PLAYING10_PURSE_CR = 90.0
DEFAULT_PLAYING7_PURSE_CR = 80.0
DEFAULT_PLAYING5_PURSE_CR = 60.0
DEFAULT_IMPACT_PURSE_CR = 110.0

MAX_OVERSEAS_PER_TEAM = 8
MIN_WK_PER_TEAM = 1
MIN_BOWL_ALL_PER_TEAM = 5
MIN_BAT_RECOMMENDED = 5
MIN_ALL_RECOMMENDED = 2

TRADE_WINDOW_SECONDS = 300        # 5-minute post-auction trade window
LOW_PURSE_REPEAT_SECONDS = 150    # Re-notify every 2.5 minutes while purse is low
SET_BATCH_SIZE = 10               # 10 players per set wave
MARQUEE_BASE_PRICE_CR = 5.0

MARQUEE_SET_01_NAMES = [
    "Virat Kohli",
    "Rohit Sharma",
    "Shubman Gill",
    "Shreyas Iyer",
    "Sunil Narine",
    "KL Rahul",
    "Yashasvi Jaiswal",
    "Sanju Samson",
    "Nicholas Pooran",
    "Heinrich Klaasen",
]

MEGA_RETENTION_SLABS_CR = [25.0, 18.0, 15.0, 10.0]  # 4 players = 68 Cr -> 62 Cr left
MINI_RETENTION_SLABS_CR = [25.0, 18.0, 15.0, 10.0, 10.0, 10.0, 8.0, 5.0, 5.0, 5.0]  # 10 players = 111 Cr -> 19 Cr left
MINI_MAX_RETENTIONS = len(MINI_RETENTION_SLABS_CR)

BOT_DIFFICULTIES = {
    "easy":   {"label": "Easy",   "val_mult": 0.78, "aggression": 0.70, "pass_prob": 0.28, "noise": (0.70, 1.10)},
    "medium": {"label": "Medium", "val_mult": 0.94, "aggression": 0.92, "pass_prob": 0.16, "noise": (0.78, 1.22)},
    "hard":   {"label": "Hard",   "val_mult": 1.06, "aggression": 1.08, "pass_prob": 0.10, "noise": (0.85, 1.28)},
    "expert": {"label": "Expert", "val_mult": 1.15, "aggression": 1.18, "pass_prob": 0.06, "noise": (0.90, 1.32)},
    "legend": {"label": "Legend", "val_mult": 1.24, "aggression": 1.28, "pass_prob": 0.03, "noise": (0.95, 1.36)},
}

JUDGES_DEFAULT = [
    (1, "Aakash Chopra",      "Strategy Expert — auction tactics & match balance"),
    (2, "AB de Villiers (ABD)", "Squad Expert — 360° power, versatility & depth"),
    (3, "Suresh Raina",       "Management Expert — fielding, leadership & team vibe"),
    (4, "Irfan Pathan",       "Bowling Coach — pace, spin & death-over bowling"),
    (5, "Sachin Tendulkar",   "Batting Coach — consistency, class & big-match batting"),
]

AUCTION_MODES = {
    "mega": {
        "code": "mega",
        "label": "Mega Auction",
        "short_label": "MEGA",
        "min_players": MEGA_MIN_PLAYERS,
        "max_players": MEGA_MAX_PLAYERS,
        "max_overseas": 8,
        "purse_cr": DEFAULT_MEGA_PURSE_CR,
        "pool_size": 240,
        "retention_slabs": MEGA_RETENTION_SLABS_CR,
        "allow_retentions": True,
        "judge_max_total": 200,
        "judge_max_others": 15,
    },
    "mini": {
        "code": "mini",
        "label": "Mini Auction",
        "short_label": "MINI",
        "min_players": MINI_MIN_PLAYERS,
        "max_players": MINI_MAX_PLAYERS,
        "max_overseas": 8,
        "purse_cr": DEFAULT_MINI_PURSE_CR,
        "pool_size": 240,
        "retention_slabs": MINI_RETENTION_SLABS_CR,
        "allow_retentions": True,
        "judge_max_total": 170,
        "judge_max_others": 12,
    },
    "playing11": {
        "code": "playing11",
        "label": "Playing 11 Auction",
        "short_label": "P11",
        "min_players": PLAYING11_MIN_PLAYERS,
        "max_players": PLAYING11_MAX_PLAYERS,
        "max_overseas": 4,
        "purse_cr": DEFAULT_PLAYING11_PURSE_CR,
        "pool_size": 125,
        "retention_slabs": [],
        "allow_retentions": False,
        "judge_max_total": 140,
        "judge_max_others": 9,
    },
    "impact": {
        "code": "impact",
        "label": "Impact Auction",
        "short_label": "IMP",
        "min_players": IMPACT_MIN_PLAYERS,
        "max_players": IMPACT_MAX_PLAYERS,
        "max_overseas": 5,
        "purse_cr": DEFAULT_IMPACT_PURSE_CR,
        "pool_size": 180,
        "retention_slabs": [],
        "allow_retentions": False,
        "judge_max_total": 190,
        "judge_max_others": 14,
    },
    "playing10": {
        "code": "playing10",
        "label": "Playing 10 Auction",
        "short_label": "P10",
        "min_players": PLAYING10_MIN_PLAYERS,
        "max_players": PLAYING10_MAX_PLAYERS,
        "max_overseas": 4,
        "purse_cr": DEFAULT_PLAYING10_PURSE_CR,
        "pool_size": 110,
        "retention_slabs": [],
        "allow_retentions": False,
        "judge_max_total": 130,
        "judge_max_others": 8,
    },
    "playing7": {
        "code": "playing7",
        "label": "Playing 7 Auction",
        "short_label": "P7",
        "min_players": PLAYING7_MIN_PLAYERS,
        "max_players": PLAYING7_MAX_PLAYERS,
        "max_overseas": 3,
        "purse_cr": DEFAULT_PLAYING7_PURSE_CR,
        "pool_size": 85,
        "retention_slabs": [],
        "allow_retentions": False,
        "judge_max_total": 100,
        "judge_max_others": 5,
    },
    "playing5": {
        "code": "playing5",
        "label": "Playing 5 Auction",
        "short_label": "P5",
        "min_players": PLAYING5_MIN_PLAYERS,
        "max_players": PLAYING5_MAX_PLAYERS,
        "max_overseas": None,
        "purse_cr": DEFAULT_PLAYING5_PURSE_CR,
        "pool_size": 60,
        "retention_slabs": [],
        "allow_retentions": False,
        "judge_max_total": 80,
        "judge_max_others": 3,
    },
    "playing11_40": {
        "code": "playing11_40",
        "label": "Playing 11 (₹40 Cr)",
        "short_label": "P11·40",
        "min_players": 11,
        "max_players": 11,
        "max_overseas": 4,
        "purse_cr": 40.0,
        "pool_size": 125,
        "marquee_base_cr": 2.0,
        "retention_slabs": [],
        "allow_retentions": False,
        "judge_max_total": 140,
        "judge_max_others": 9,
    },
    "playing12_40": {
        "code": "playing12_40",
        "label": "Playing 12 (₹40 Cr)",
        "short_label": "P12·40",
        "min_players": 12,
        "max_players": 12,
        "max_overseas": 4,
        "purse_cr": 40.0,
        "pool_size": 150,
        "marquee_base_cr": 2.0,
        "retention_slabs": [],
        "allow_retentions": False,
        "judge_max_total": 150,
        "judge_max_others": 10,
    },
    "impact7_30": {
        "code": "impact7_30",
        "label": "Impact 7 (₹30 Cr)",
        "short_label": "IMP7",
        "min_players": 7,
        "max_players": 7,
        "max_overseas": 3,
        "purse_cr": 30.0,
        "pool_size": 90,
        "marquee_base_cr": 2.0,
        "retention_slabs": [],
        "allow_retentions": False,
        "judge_max_total": 100,
        "judge_max_others": 5,
    },
}


def get_mode_max_overseas(auction_type: str | None) -> int | None:
    cfg = AUCTION_MODES.get(auction_type or "mega", AUCTION_MODES["mega"])
    return cfg.get("max_overseas")

MAX_UPLOAD_BYTES = 4 * 1024 * 1024
ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}

PLAYER_SETS = [
    ("2Cr", "₹2.00 Cr Set"),
    ("1.5Cr", "₹1.50 Cr Set"),
    ("Bat", "Batters"),
    ("WK", "Wicketkeepers"),
    ("All", "All-Rounders"),
    ("Fast", "Fast Bowlers"),
    ("Spin", "Spin Bowlers"),
]
SET_ORDER = [code for code, _ in PLAYER_SETS]
VALID_ROLES = {"BAT", "WK", "ALL", "BOWL"}
VALID_BOWL_STYLES = {"FAST", "SPIN", "NA"}

REAL_IPL_OWNERS = {
    "CSK": "N. Srinivasan",
    "MI": "Nita Ambani",
    "RCB": "Prathmesh Mishra",
    "KKR": "Shah Rukh Khan",
    "SRH": "Kavya Maran",
    "RR": "Manoj Badale",
    "DC": "Parth Jindal",
    "PBKS": "Preity Zinta",
    "GT": "Vikram Solanki",
    "LSG": "Sanjiv Goenka",
    "DCH": "T. Venkattram Reddy",
    "KTK": "Rendezvous Sports",
    "PWI": "Subrata Roy",
    "GL": "Keshav Bansal",
    "RPS": "Sanjiv Goenka",
}

COOKIE_USER = "awa_user_session"
COOKIE_ADMIN = "awa_admin_session"
