import hmac
import json
import secrets
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from typing import Any, Optional

from fastapi import (
    Depends,
    FastAPI,
    File,
    HTTPException,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field

from .config import (
    ADMIN_PASSWORD,
    ADMIN_USERNAME,
    ALLOWED_IMAGE_EXTENSIONS,
    AUCTION_MODES,
    BOT_DIFFICULTIES,
    COOKIE_ADMIN,
    COOKIE_USER,
    JUDGES_DEFAULT,
    MAX_OVERSEAS_PER_TEAM,
    MAX_UPLOAD_BYTES,
    MIN_BOWL_ALL_PER_TEAM,
    MIN_WK_PER_TEAM,
    PLAYER_SETS,
    STATIC_DIR,
    TEMPLATES_DIR,
    UPLOAD_DIR,
    VALID_BOWL_STYLES,
    VALID_ROLES,
)
from .db import (
    db_session,
    get_settings,
    init_db,
    now_ts,
    serialize_player,
    serialize_team,
)
from .engine import auction_manager
from .security import (
    create_signed_token,
    generate_room_code,
    hash_secret,
    mask_mobile,
    normalize_mobile,
    safe_url,
    validate_proper_name,
    verify_secret,
    verify_signed_token,
)
from .exports import build_squads_docx, build_squads_pdf
from .seed import seed_database
import time as _time
from collections import defaultdict as _defaultdict


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    seed_database()
    yield


from fastapi.middleware.gzip import GZipMiddleware

app = FastAPI(title="Mock IPL Auction with Friends", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=500, compresslevel=5)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# ---- Lightweight in-memory sliding-window rate limiter ----
_RATE_BUCKETS: dict[str, list[float]] = _defaultdict(list)


def _check_rate_limit(request: Request, bucket: str, max_hits: int, window_s: int = 60) -> None:
    ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip()) or (request.client.host if request.client else "unknown")
    key = f"{bucket}:{ip}"
    now = _time.time()
    cutoff = now - window_s
    hits = [t for t in _RATE_BUCKETS[key] if t > cutoff]
    if len(hits) >= max_hits:
        raise HTTPException(status_code=429, detail="Too many requests. Please wait a minute and try again.")
    hits.append(now)
    _RATE_BUCKETS[key] = hits
    if len(_RATE_BUCKETS) > 1000:
        stale_keys = [k for k, vals in _RATE_BUCKETS.items() if not vals or vals[-1] <= cutoff]
        for k in stale_keys:
            _RATE_BUCKETS.pop(k, None)


def _is_https(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return proto == "https" or request.url.scheme == "https"


# ---- Security headers & CSRF Origin middleware ----
@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    if request.method in {"POST", "PUT", "DELETE", "PATCH"} and request.url.path.startswith("/api/"):
        origin = request.headers.get("origin")
        host = request.headers.get("host")
        if origin and host:
            from urllib.parse import urlparse
            orig_host = urlparse(origin).netloc
            if orig_host and orig_host != host:
                return JSONResponse({"detail": "Cross-origin request blocked"}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com data:; "
        "img-src 'self' data: https:; "
        "media-src 'self' data: blob:; "
        "connect-src 'self' ws: wss:; "
        "frame-ancestors 'none'; "
        "base-uri 'self';"
    )
    path = request.url.path
    if path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    elif path == "/sw.js":
        response.headers["Cache-Control"] = "no-cache"
    elif path.startswith("/static/"):
        if request.url.query:
            response.headers["Cache-Control"] = "public, max-age=604800"
        else:
            response.headers["Cache-Control"] = "public, max-age=3600"
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    import logging
    logging.getLogger("auction_with_ash.api").exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse({"detail": "An unexpected server error occurred. Please try again."}, status_code=500)


@app.get("/favicon.ico", include_in_schema=False)
async def favicon_ico():
    return FileResponse(STATIC_DIR / "assets" / "favicon.png", media_type="image/png")


# ---- Auth dependencies ----
def get_optional_user(request: Request) -> Optional[dict[str, Any]]:
    payload = verify_signed_token(request.cookies.get(COOKIE_USER), "user")
    if not payload:
        return None
    user_id = int(payload.get("uid", 0))
    if not user_id:
        return None
    with db_session() as conn:
        row = conn.execute(
            "SELECT id, mobile, display_name FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "display_name": row["display_name"],
        "mobile_masked": mask_mobile(row["mobile"]),
        "is_guest": str(row["mobile"] or "").startswith("guest_"),
    }


def require_user(request: Request) -> dict[str, Any]:
    user = get_optional_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Please login with your mobile number")
    return user


def is_admin_authenticated(request: Request) -> bool:
    payload = verify_signed_token(request.cookies.get(COOKIE_ADMIN), "admin")
    return bool(payload and payload.get("role") == "admin")


def require_admin(request: Request) -> None:
    if not is_admin_authenticated(request):
        raise HTTPException(status_code=401, detail="Admin authentication required")


def _get_room_access(room_code: str, user_id: int) -> tuple[dict[str, Any], Optional[dict[str, Any]]]:
    code = room_code.strip().upper()
    with db_session() as conn:
        room = conn.execute("SELECT * FROM rooms WHERE room_code = ?", (code,)).fetchone()
        if not room:
            raise HTTPException(status_code=404, detail="Room not found")
        part = conn.execute(
            "SELECT * FROM room_participants WHERE room_id = ? AND user_id = ?",
            (room["id"], user_id),
        ).fetchone()
        if not part and room["host_user_id"] != user_id:
            raise HTTPException(status_code=403, detail="Join this private room with its password first")
        return dict(room), dict(part) if part else None


# ---- Pydantic Schemas ----
class MobileLoginBody(BaseModel):
    mobile: str
    display_name: Optional[str] = None


class GuestLoginBody(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=32)


class CreateRoomBody(BaseModel):
    name: str = Field(..., min_length=2, max_length=60)
    room_code: Optional[str] = None
    password: Optional[str] = Field(default="", max_length=40)
    auction_type: str = "mega"  # mega, mini, impact, playing11, playing10, playing7, playing5, playing11_40, playing12_40, impact7_30
    team_count: int = Field(default=10, ge=2, le=15)
    team_id: int
    owner_name: Optional[str] = Field(default=None, max_length=32)
    bid_timer_seconds: int = Field(default=15, ge=5, le=45)
    is_public: bool = False
    bot_difficulty: str = "medium"
    ai_bidding_enabled: bool = True


class JoinRoomBody(BaseModel):
    room_code: str
    password: Optional[str] = ""
    team_id: int
    owner_name: Optional[str] = Field(default=None, max_length=32)


class OwnerNameBody(BaseModel):
    team_id: int
    owner_name: str = Field(..., min_length=1, max_length=32)


class BidBody(BaseModel):
    amount_cr: Optional[float] = None


class AdminLoginBody(BaseModel):
    username: str
    password: str


class TeamBody(BaseModel):
    name: str = Field(..., min_length=2, max_length=60)
    short_name: str = Field(..., min_length=2, max_length=6)
    logo_url: Optional[str] = ""
    primary_color: Optional[str] = "#d4a024"
    secondary_color: Optional[str] = "#0f172a"
    purse_cr: float = Field(default=130.0, ge=5.0, le=500.0)
    city: Optional[str] = ""
    is_active: bool = True


class BulkPurseBody(BaseModel):
    purse_cr: float = Field(..., ge=5.0, le=500.0)


class PlayerStatsBody(BaseModel):
    matches: int = 0
    runs: int = 0
    avg: float = 0.0
    sr: float = 0.0
    wickets: int = 0
    econ: float = 0.0
    best: str = "-"
    note: str = ""


class PlayerBody(BaseModel):
    name: str = Field(..., min_length=2, max_length=80)
    country: str = Field(default="India", min_length=2, max_length=40)
    is_overseas: Optional[bool] = None
    role: str
    bowl_style: str = "NA"
    auction_set: str
    base_price_cr: float = Field(default=0.5, ge=0.1, le=20.0)
    rating: int = Field(default=80, ge=50, le=99)
    photo_url: Optional[str] = ""
    last_year_team: Optional[str] = ""
    stats: PlayerStatsBody = Field(default_factory=PlayerStatsBody)
    is_active: bool = True


class SettingsBody(BaseModel):
    mega_purse_cr: float = Field(default=130.0, ge=20.0, le=500.0)
    mini_purse_cr: float = Field(default=130.0, ge=10.0, le=500.0)
    mega_max_players: int = Field(default=25, ge=11, le=25)
    mini_max_players: int = Field(default=18, ge=8, le=25)
    default_timer_seconds: int = Field(default=15, ge=5, le=45)


class LeadershipBody(BaseModel):
    team_id: int
    captain_player_id: Optional[int] = None
    vice_captain_player_id: Optional[int] = None


class TradeBody(BaseModel):
    from_team_id: int
    to_team_id: int
    player_given_id: Optional[int] = None
    player_received_id: Optional[int] = None
    cash_cr: float = Field(default=0.0, ge=0.0, le=200.0)
    cash_direction: str = "to_to_from"
    deal_mode: str = "notebook"


class JudgeScoreBody(BaseModel):
    judge_index: int = Field(..., ge=1, le=5)
    team_id: int
    player_id: int
    points: float = Field(..., ge=0.0, le=30.0)


class JudgeRenameBody(BaseModel):
    judge_index: int = Field(..., ge=1, le=5)
    judge_name: str = Field(..., min_length=1, max_length=40)


class BulkPlayersBody(BaseModel):
    players: list[PlayerBody] = Field(..., min_length=1, max_length=50)


class RetentionItemBody(BaseModel):
    player_id: int
    salary_cr: Optional[float] = None


class RetentionsBody(BaseModel):
    team_id: int
    retentions: list[RetentionItemBody] = Field(default_factory=list, max_length=10)


# ---- Page routes ----
@app.get("/")
async def index_page():
    return FileResponse(TEMPLATES_DIR / "index.html")


@app.get("/admin")
async def admin_page():
    return FileResponse(TEMPLATES_DIR / "admin.html")


@app.get("/manifest.webmanifest")
async def pwa_manifest():
    return FileResponse(STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
async def pwa_sw():
    return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript")


@app.get("/api/health")
async def health():
    try:
        with db_session() as conn:
            conn.execute("SELECT 1").fetchone()
    except Exception:
        return JSONResponse({"status": "error", "app": "Mock IPL Auction with Friends"}, status_code=503)
    return {"status": "ok", "app": "Mock IPL Auction with Friends"}


@app.get("/api/stats/live")
async def live_stats():
    return auction_manager.get_online_stats()


# ---- User Auth ----
@app.get("/api/auth/me")
async def auth_me(request: Request):
    user = get_optional_user(request)
    if not user:
        return {"authenticated": False, "user": None}
    return {"authenticated": True, "user": user}


@app.post("/api/auth/login")
async def auth_login(body: MobileLoginBody, request: Request, response: Response):
    _check_rate_limit(request, "user_login", max_hits=20, window_s=60)
    mobile = normalize_mobile(body.mobile)
    if not mobile:
        raise HTTPException(status_code=400, detail="Enter a valid 10-digit mobile number")

    ts = now_ts()
    custom_name = (body.display_name or "").strip()[:32]
    with db_session() as conn:
        existing = conn.execute("SELECT * FROM users WHERE mobile = ?", (mobile,)).fetchone()
        if existing:
            display_name = custom_name if custom_name else existing["display_name"]
            conn.execute(
                "UPDATE users SET display_name = ?, last_login_at = ? WHERE id = ?",
                (display_name, ts, existing["id"]),
            )
            user_id = int(existing["id"])
        else:
            display_name = custom_name if custom_name else f"Manager {mobile[-4:]}"
            cur = conn.execute(
                "INSERT INTO users (mobile, display_name, created_at, last_login_at) VALUES (?, ?, ?, ?)",
                (mobile, display_name, ts, ts),
            )
            user_id = int(cur.lastrowid)

    token = create_signed_token({"scope": "user", "uid": user_id})
    response.set_cookie(
        key=COOKIE_USER,
        value=token,
        httponly=True,
        secure=_is_https(request),
        samesite="lax",
        max_age=86400 * 7,
        path="/",
    )
    return {
        "authenticated": True,
        "user": {
            "id": user_id,
            "display_name": display_name,
            "mobile_masked": mask_mobile(mobile),
            "is_guest": False,
        },
    }


@app.post("/api/auth/guest")
async def auth_guest(request: Request, response: Response, body: Optional[GuestLoginBody] = None):
    _check_rate_limit(request, "guest_login", max_hits=30, window_s=60)
    ts = now_ts()
    custom_name = ((body.display_name if body else None) or "").strip()[:32]
    display_name = custom_name if custom_name else f"Guest {secrets.randbelow(9000) + 1000}"
    guest_key = f"guest_{secrets.token_hex(6)}"
    with db_session() as conn:
        cur = conn.execute(
            "INSERT INTO users (mobile, display_name, created_at, last_login_at) VALUES (?, ?, ?, ?)",
            (guest_key, display_name, ts, ts),
        )
        user_id = int(cur.lastrowid)

    token = create_signed_token({"scope": "user", "uid": user_id})
    response.set_cookie(
        key=COOKIE_USER,
        value=token,
        httponly=True,
        secure=_is_https(request),
        samesite="lax",
        max_age=86400 * 7,
        path="/",
    )
    return {
        "authenticated": True,
        "user": {
            "id": user_id,
            "display_name": display_name,
            "mobile_masked": mask_mobile(guest_key),
            "is_guest": True,
        },
    }


@app.post("/api/auth/logout")
async def auth_logout(response: Response):
    response.delete_cookie(key=COOKIE_USER, path="/")
    return {"ok": True}


# ---- Public catalog endpoints (no secrets or user mobiles) ----
@app.get("/api/settings/public")
async def public_settings():
    with db_session() as conn:
        settings = get_settings(conn)
        player_count = conn.execute("SELECT COUNT(*) FROM players WHERE is_active = 1").fetchone()[0]
        team_count = conn.execute("SELECT COUNT(*) FROM teams WHERE is_active = 1").fetchone()[0]
    return {
        "mega_purse_cr": settings["mega_purse_cr"],
        "mini_purse_cr": settings["mini_purse_cr"],
        "mega_min_players": settings["mega_min_players"],
        "mega_max_players": settings["mega_max_players"],
        "mini_min_players": settings["mini_min_players"],
        "mini_max_players": settings["mini_max_players"],
        "playing11_purse_cr": AUCTION_MODES["playing11"]["purse_cr"],
        "playing11_min_players": AUCTION_MODES["playing11"]["min_players"],
        "playing11_max_players": AUCTION_MODES["playing11"]["max_players"],
        "playing5_purse_cr": AUCTION_MODES["playing5"]["purse_cr"],
        "playing5_min_players": AUCTION_MODES["playing5"]["min_players"],
        "playing5_max_players": AUCTION_MODES["playing5"]["max_players"],
        "auction_modes": list(AUCTION_MODES.values()),
        "bot_difficulties": [{"code": k, "label": v["label"]} for k, v in BOT_DIFFICULTIES.items()],
        "rules_summary": {
            "min_wk": MIN_WK_PER_TEAM,
            "min_bowl_all": MIN_BOWL_ALL_PER_TEAM,
            "max_os": MAX_OVERSEAS_PER_TEAM,
        },
        "judges_default": [{"judge_index": i, "judge_name": n, "judge_focus": f} for i, n, f in JUDGES_DEFAULT],
        "default_timer_seconds": settings["default_timer_seconds"],
        "player_sets": [{"code": c, "label": l} for c, l in PLAYER_SETS],
        "counts": {"players": player_count, "teams": team_count},
    }


@app.get("/api/teams")
async def list_public_teams():
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM teams WHERE is_active = 1 ORDER BY id ASC").fetchall()
    return {"teams": [serialize_team(r) for r in rows]}


@app.get("/api/players")
async def list_public_players(auction_set: Optional[str] = None, role: Optional[str] = None):
    query = "SELECT * FROM players WHERE is_active = 1"
    params: list[Any] = []
    if auction_set:
        query += " AND auction_set = ?"
        params.append(auction_set)
    if role:
        query += " AND role = ?"
        params.append(role)
    query += " ORDER BY id ASC"
    with db_session() as conn:
        rows = conn.execute(query, params).fetchall()
    return {"players": [serialize_player(r, include_rating=False) for r in rows]}


# ---- Public & Private Rooms ----
@app.get("/api/rooms/public")
async def list_public_rooms():
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT r.room_code, r.name, r.auction_type, r.max_players_per_team, r.team_count,
                   r.status, r.bot_difficulty, r.created_at,
                   (SELECT COUNT(*) FROM room_participants rp2 WHERE rp2.room_id = r.id AND rp2.is_bot = 0) AS human_count,
                   (SELECT COUNT(*) FROM room_participants rp3 WHERE rp3.room_id = r.id) AS total_joined
            FROM rooms r
            WHERE r.is_public = 1 AND r.status IN ('lobby', 'live')
            ORDER BY r.status ASC, r.created_at DESC
            LIMIT 25
            """
        ).fetchall()
    return {
        "rooms": [
            {
                "room_code": r["room_code"],
                "name": r["name"],
                "auction_type": r["auction_type"],
                "mode_label": AUCTION_MODES.get(r["auction_type"], AUCTION_MODES["mega"])["label"],
                "max_players_per_team": r["max_players_per_team"],
                "team_count": r["team_count"],
                "status": r["status"],
                "bot_difficulty": r["bot_difficulty"] or "medium",
                "human_count": r["human_count"],
                "open_slots": max(0, int(r["team_count"]) - int(r["total_joined"])),
            }
            for r in rows
        ]
    }


@app.get("/api/rooms/mine")
async def my_rooms(user: dict[str, Any] = Depends(require_user)):
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT r.room_code, r.name, r.auction_type, r.max_players_per_team, r.team_count,
                   r.status, r.created_at, r.host_user_id, r.is_public, r.bot_difficulty,
                   t.short_name AS my_team_short, t.name AS my_team_name, t.logo_url AS my_team_logo,
                   (SELECT COUNT(*) FROM room_participants rp2 WHERE rp2.room_id = r.id AND rp2.is_bot = 0) AS human_count,
                   (SELECT COUNT(*) FROM room_participants rp3 WHERE rp3.room_id = r.id AND rp3.is_bot = 1) AS bot_count
            FROM rooms r
            JOIN room_participants rp ON rp.room_id = r.id AND rp.user_id = ?
            JOIN teams t ON t.id = rp.team_id
            ORDER BY r.created_at DESC
            LIMIT 20
            """,
            (user["id"],),
        ).fetchall()
    return {
        "rooms": [
            {
                "room_code": r["room_code"],
                "name": r["name"],
                "auction_type": r["auction_type"],
                "max_players_per_team": r["max_players_per_team"],
                "team_count": r["team_count"],
                "status": r["status"],
                "is_public": bool(r["is_public"] or 0),
                "bot_difficulty": r["bot_difficulty"] or "medium",
                "is_host": r["host_user_id"] == user["id"],
                "my_team_short": r["my_team_short"],
                "my_team_name": r["my_team_name"],
                "my_team_logo": r["my_team_logo"],
                "human_count": r["human_count"],
                "bot_count": r["bot_count"],
            }
            for r in rows
        ]
    }


@app.post("/api/rooms/create")
async def create_room(body: CreateRoomBody, user: dict[str, Any] = Depends(require_user)):
    ok_rname, clean_room_name = validate_proper_name(body.name, kind="Room name", min_len=3, max_len=50)
    if not ok_rname:
        raise HTTPException(status_code=400, detail=clean_room_name)

    auction_type = body.auction_type.strip().lower()
    if auction_type not in AUCTION_MODES:
        raise HTTPException(status_code=400, detail="Select a valid auction type")

    is_public = bool(body.is_public)
    raw_password = (body.password or "").strip()
    if not is_public and len(raw_password) < 3:
        raise HTTPException(status_code=400, detail="Private room password must be at least 3 characters")
    pw_to_hash = raw_password if raw_password else secrets.token_hex(12)

    bot_diff = (body.bot_difficulty or "medium").strip().lower()
    if bot_diff not in BOT_DIFFICULTIES:
        bot_diff = "medium"

    custom_code = (body.room_code or "").strip().upper()
    if custom_code:
        if not custom_code.isalnum() or not (4 <= len(custom_code) <= 12):
            raise HTTPException(status_code=400, detail="Room ID must be 4-12 letters/numbers")
        room_code = custom_code
    else:
        room_code = generate_room_code(6)

    with db_session() as conn:
        settings = get_settings(conn)
        active_teams_cnt = conn.execute("SELECT COUNT(*) FROM teams WHERE is_active = 1").fetchone()[0]
        if active_teams_cnt < 2:
            raise HTTPException(status_code=400, detail="Need at least 2 active teams to start a room")
        team_count = min(int(body.team_count), int(active_teams_cnt))

        team = conn.execute("SELECT * FROM teams WHERE id = ? AND is_active = 1", (body.team_id,)).fetchone()
        if not team:
            raise HTTPException(status_code=404, detail="Selected team not found")

        exists = conn.execute("SELECT 1 FROM rooms WHERE room_code = ?", (room_code,)).fetchone()
        if exists:
            if custom_code:
                raise HTTPException(status_code=409, detail="Room ID already exists. Try another one.")
            room_code = generate_room_code(7)

        mode_cfg = AUCTION_MODES[auction_type]
        if auction_type == "mega":
            max_players = settings["mega_max_players"]
            default_purse = settings["mega_purse_cr"]
        elif auction_type == "mini":
            max_players = settings["mini_max_players"]
            default_purse = settings["mini_purse_cr"]
        else:
            max_players = mode_cfg["max_players"]
            default_purse = mode_cfg["purse_cr"]
        starting_purse = round(float(default_purse), 2)
        owner_label = (body.owner_name or "").strip()[:32] or user["display_name"]

        ts = now_ts()
        cur = conn.execute(
            """
            INSERT INTO rooms
            (room_code, name, password_hash, auction_type, max_players_per_team, team_count, purse_override_cr, bid_timer_seconds, host_user_id, status, created_at, is_public, bot_difficulty, ai_bidding_enabled)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'lobby', ?, ?, ?, ?)
            """,
            (
                room_code,
                clean_room_name,
                hash_secret(pw_to_hash),
                auction_type,
                max_players,
                team_count,
                starting_purse,
                body.bid_timer_seconds,
                user["id"],
                ts,
                1 if is_public else 0,
                bot_diff,
                1 if body.ai_bidding_enabled else 0,
            ),
        )
        room_id = int(cur.lastrowid)
        conn.execute(
            """
            INSERT INTO room_participants
            (room_id, user_id, team_id, is_bot, label, bot_style, remaining_purse_cr, joined_at)
            VALUES (?, ?, ?, 0, ?, 'human', ?, ?)
            """,
            (room_id, user["id"], team["id"], owner_label, starting_purse, ts),
        )

    state = auction_manager.get_room_state(room_code)
    return {"room_code": room_code, "state": state}


@app.post("/api/rooms/join/preview")
async def preview_room_for_join(body: dict[str, str], request: Request, _user: dict[str, Any] = Depends(require_user)):
    _check_rate_limit(request, "room_preview", max_hits=20, window_s=60)
    code = (body.get("room_code") or "").strip().upper()
    password = body.get("password") or ""
    if not code:
        raise HTTPException(status_code=400, detail="Enter a Room ID")
    with db_session() as conn:
        room = conn.execute("SELECT * FROM rooms WHERE room_code = ?", (code,)).fetchone()
        if not room:
            raise HTTPException(status_code=404, detail="Room not found")
        is_pub = bool(room["is_public"] or 0)
        if not is_pub:
            if not password or not verify_secret(password, room["password_hash"]):
                raise HTTPException(status_code=401, detail="Invalid Room ID or Password")
        existing_part = conn.execute(
            "SELECT team_id FROM room_participants WHERE room_id = ? AND user_id = ?",
            (room["id"], _user["id"]),
        ).fetchone()
        taken = {
            r["team_id"]
            for r in conn.execute("SELECT team_id FROM room_participants WHERE room_id = ?", (room["id"],)).fetchall()
        }
        teams = conn.execute(
            "SELECT id, name, short_name, logo_url, primary_color, purse_cr FROM teams WHERE is_active = 1 ORDER BY id ASC"
        ).fetchall()
        open_teams = [
            {
                "id": t["id"],
                "name": t["name"],
                "short_name": t["short_name"],
                "logo_url": t["logo_url"] or "",
                "primary_color": t["primary_color"],
                "purse_cr": round(float(room["purse_override_cr"]) if room["purse_override_cr"] else float(t["purse_cr"]), 2),
            }
            for t in teams
            if t["id"] not in taken
        ]
    return {
        "room_code": room["room_code"],
        "name": room["name"],
        "auction_type": room["auction_type"],
        "team_count": room["team_count"],
        "status": room["status"],
        "is_public": is_pub,
        "bot_difficulty": room["bot_difficulty"] or "medium",
        "already_joined_team_id": existing_part["team_id"] if existing_part else None,
        "open_teams": open_teams,
        "is_full": len(taken) >= int(room["team_count"]) and existing_part is None,
    }


@app.post("/api/rooms/join")
async def join_room(body: JoinRoomBody, request: Request, user: dict[str, Any] = Depends(require_user)):
    _check_rate_limit(request, "room_join", max_hits=20, window_s=60)
    code = body.room_code.strip().upper()
    pw = body.password or ""
    with db_session() as conn:
        room = conn.execute("SELECT * FROM rooms WHERE room_code = ?", (code,)).fetchone()
        if not room:
            raise HTTPException(status_code=404, detail="Room not found")
        is_pub = bool(room["is_public"] or 0)
        if not is_pub and (not pw or not verify_secret(pw, room["password_hash"])):
            raise HTTPException(status_code=401, detail="Invalid Room ID or Password")

        existing = conn.execute(
            "SELECT * FROM room_participants WHERE room_id = ? AND user_id = ?",
            (room["id"], user["id"]),
        ).fetchone()
        if existing:
            return {"room_code": code, "state": auction_manager.get_room_state(code)}

        if room["status"] != "lobby":
            raise HTTPException(status_code=400, detail="Auction already started in this room")

        current_cnt = conn.execute(
            "SELECT COUNT(*) FROM room_participants WHERE room_id = ?", (room["id"],)
        ).fetchone()[0]
        if current_cnt >= int(room["team_count"]):
            raise HTTPException(status_code=400, detail="Room is full")

        taken_team = conn.execute(
            "SELECT 1 FROM room_participants WHERE room_id = ? AND team_id = ?",
            (room["id"], body.team_id),
        ).fetchone()
        if taken_team:
            raise HTTPException(status_code=409, detail="That franchise is already taken by another friend")

        team = conn.execute("SELECT * FROM teams WHERE id = ? AND is_active = 1", (body.team_id,)).fetchone()
        if not team:
            raise HTTPException(status_code=404, detail="Team not found")

        purse = float(room["purse_override_cr"]) if room["purse_override_cr"] else float(team["purse_cr"])
        owner_label = (body.owner_name or "").strip()[:32] or user["display_name"]
        conn.execute(
            """
            INSERT INTO room_participants
            (room_id, user_id, team_id, is_bot, label, bot_style, remaining_purse_cr, joined_at)
            VALUES (?, ?, ?, 0, ?, 'human', ?, ?)
            """,
            (room["id"], user["id"], team["id"], owner_label, round(purse, 2), now_ts()),
        )

    await auction_manager.broadcast_state(
        code,
        {"kind": "info", "message": f"{owner_label} joined as {team['short_name']}"},
    )
    return {"room_code": code, "state": auction_manager.get_room_state(code)}


@app.post("/api/rooms/{room_code}/owner-name")
async def update_owner_name_api(room_code: str, body: OwnerNameBody, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    room, part = _get_room_access(code, user["id"])
    is_host = room["host_user_id"] == user["id"]
    is_own_team = part is not None and int(part["team_id"]) == int(body.team_id)
    if not (is_host or is_own_team):
        raise HTTPException(status_code=403, detail="You can only update your own franchise owner name")
    clean = body.owner_name.strip()[:32]
    if not clean:
        raise HTTPException(status_code=400, detail="Enter a valid owner name")
    with db_session() as conn:
        conn.execute(
            "UPDATE room_participants SET label = ? WHERE room_id = ? AND team_id = ?",
            (clean, room["id"], body.team_id),
        )
    await auction_manager.broadcast_state(code, {"kind": "info", "message": f"Owner name updated to {clean}"})
    return {"ok": True, "owner_name": clean}


@app.get("/api/rooms/{room_code}/state")
async def get_room_state_api(room_code: str, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    room, _part = _get_room_access(code, user["id"])
    if room["status"] == "live":
        auction_manager.ensure_loop_running(code)
        await auction_manager.advance_if_overdue(code)
    state = auction_manager.get_room_state(code)
    if not state:
        raise HTTPException(status_code=404, detail="Room not found")
    return state


@app.post("/api/rooms/{room_code}/bid")
async def place_bid_api(room_code: str, body: BidBody, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    room, part = _get_room_access(code, user["id"])
    if not part:
        raise HTTPException(status_code=403, detail="You do not control a team in this room")
    if room["status"] == "live":
        auction_manager.ensure_loop_running(code)
        await auction_manager.advance_if_overdue(code)
    res = await auction_manager.place_bid(code, int(part["team_id"]), is_bot=False, custom_amount_cr=body.amount_cr)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Bid failed"))
    return res


@app.post("/api/rooms/{room_code}/start")
async def start_room_api(room_code: str, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    room, _part = _get_room_access(code, user["id"])
    if room["host_user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Only the room host can start the auction")
    res = await auction_manager.start_auction(code)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Unable to start"))
    return res


@app.post("/api/rooms/{room_code}/skip-intro")
async def skip_intro_api(room_code: str, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    room, _part = _get_room_access(code, user["id"])
    if room["host_user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Only the room host can skip the intro for everyone")
    res = await auction_manager.skip_intro(code)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Unable to skip intro"))
    return res


@app.post("/api/rooms/{room_code}/participants/{team_id}/remove")
async def remove_participant_api(room_code: str, team_id: int, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    room, _part = _get_room_access(code, user["id"])
    if room["host_user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Only the room host can remove players")
    res = await auction_manager.remove_participant(code, user["id"], team_id)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Unable to remove player"))
    return res


class AiBiddingBody(BaseModel):
    enabled: bool


@app.post("/api/rooms/{room_code}/ai-bidding")
async def toggle_ai_bidding_api(room_code: str, body: AiBiddingBody, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    room, _part = _get_room_access(code, user["id"])
    if room["host_user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Only the room host can change AI team bidding")
    res = await auction_manager.set_ai_bidding(code, bool(body.enabled))
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Unable to update AI bidding"))
    return res


@app.post("/api/rooms/{room_code}/pause")
async def pause_room_api(room_code: str, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    room, _part = _get_room_access(code, user["id"])
    if room["host_user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Only host can pause")
    return await auction_manager.pause_auction(code)


@app.post("/api/rooms/{room_code}/resume")
async def resume_room_api(room_code: str, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    room, _part = _get_room_access(code, user["id"])
    if room["host_user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Only host can resume")
    return await auction_manager.resume_auction(code)


@app.post("/api/rooms/{room_code}/hammer")
async def hammer_room_api(room_code: str, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    room, _part = _get_room_access(code, user["id"])
    if room["host_user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Only host can hammer")
    return await auction_manager.force_hammer(code)


@app.post("/api/rooms/{room_code}/skip")
async def skip_room_api(room_code: str, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    room, part = _get_room_access(code, user["id"])
    if not part:
        raise HTTPException(status_code=403, detail="You do not control a team in this room")
    if room["status"] == "live":
        auction_manager.ensure_loop_running(code)
        await auction_manager.advance_if_overdue(code)
    res = await auction_manager.skip_player_for_team(code, int(part["team_id"]))
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Unable to skip player"))
    return res


@app.post("/api/rooms/{room_code}/accelerated")
async def accelerated_room_api(room_code: str, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    room, _part = _get_room_access(code, user["id"])
    if room["host_user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Only host can trigger accelerated round")
    res = await auction_manager.start_accelerated_round(code)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "No unsold players"))
    return res


@app.post("/api/rooms/{room_code}/leadership")
async def set_leadership_api(room_code: str, body: LeadershipBody, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    room, part = _get_room_access(code, user["id"])
    is_host = room["host_user_id"] == user["id"]
    is_own_team = part is not None and int(part["team_id"]) == int(body.team_id)
    if not (is_host or is_own_team):
        raise HTTPException(status_code=403, detail="You can only set Captain & Vice-Captain for your own team")
    res = await auction_manager.set_team_leadership(code, body.team_id, body.captain_player_id, body.vice_captain_player_id)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Unable to update leadership"))
    return res


@app.post("/api/rooms/{room_code}/end")
async def end_room_api(room_code: str, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    room, _part = _get_room_access(code, user["id"])
    if room["host_user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Only host can end the auction")
    res = await auction_manager.end_auction_now(code)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Unable to end auction"))
    return res


@app.post("/api/rooms/{room_code}/trades")
async def execute_trade_api(room_code: str, body: TradeBody, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    room, part = _get_room_access(code, user["id"])
    is_host = room["host_user_id"] == user["id"]
    actor_tid = int(part["team_id"]) if part else None
    res = await auction_manager.execute_trade(
        code,
        actor_tid,
        is_host,
        body.from_team_id,
        body.to_team_id,
        body.player_given_id,
        body.player_received_id,
        body.cash_cr,
        body.cash_direction,
        body.deal_mode,
    )
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Trade failed"))
    return res


@app.post("/api/rooms/{room_code}/judges/auto-score")
async def judges_auto_score_api(room_code: str, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    room, _part = _get_room_access(code, user["id"])
    if room["host_user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Only the room host can run the 5 Legend Judges evaluation")
    res = await auction_manager.auto_score_judges(code)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Unable to evaluate"))
    return res


@app.post("/api/rooms/{room_code}/judges/score")
async def judges_manual_score_api(room_code: str, body: JudgeScoreBody, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    room, _part = _get_room_access(code, user["id"])
    if room["host_user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Only the room host can enter judge scores")
    res = await auction_manager.save_judge_player_score(
        code, body.judge_index, body.team_id, body.player_id, body.points
    )
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Unable to save score"))
    return res


@app.post("/api/rooms/{room_code}/judges/rename")
async def judges_rename_api(room_code: str, body: JudgeRenameBody, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    _get_room_access(code, user["id"])
    raise HTTPException(status_code=403, detail="Judge names are locked and cannot be edited")


@app.post("/api/rooms/{room_code}/retentions")
async def save_retentions_api(room_code: str, body: RetentionsBody, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    room, part = _get_room_access(code, user["id"])
    is_host = room["host_user_id"] == user["id"]
    is_own_team = part is not None and int(part["team_id"]) == int(body.team_id)
    if not (is_host or is_own_team):
        raise HTTPException(status_code=403, detail="You can only manage retentions for your own franchise")
    res = await auction_manager.save_team_retentions(
        code, body.team_id, [item.model_dump() for item in body.retentions]
    )
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Unable to save retentions"))
    return res


@app.get("/api/rooms/{room_code}/export/docx")
async def export_squads_docx_api(room_code: str, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    _get_room_access(code, user["id"])
    rs = auction_manager.get_room_state(code)
    if not rs:
        raise HTTPException(status_code=404, detail="Room not found")
    data = build_squads_docx(rs)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="Mock_IPL_Auction_with_Friends_{code}_Squads.docx"'},
    )


@app.get("/api/rooms/{room_code}/export/pdf")
async def export_squads_pdf_api(room_code: str, user: dict[str, Any] = Depends(require_user)):
    code = room_code.strip().upper()
    _get_room_access(code, user["id"])
    rs = auction_manager.get_room_state(code)
    if not rs:
        raise HTTPException(status_code=404, detail="Room not found")
    data = build_squads_pdf(rs)
    return Response(
        content=data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="Mock_IPL_Auction_with_Friends_{code}_Squads.pdf"'},
    )


@app.websocket("/ws/rooms/{room_code}")
async def ws_room(ws: WebSocket, room_code: str):
    origin = ws.headers.get("origin")
    host = ws.headers.get("host")
    if origin and host:
        from urllib.parse import urlparse
        orig_host = urlparse(origin).netloc
        if orig_host and orig_host != host:
            await ws.close(code=4403)
            return
    code = room_code.strip().upper()
    payload = verify_signed_token(ws.cookies.get(COOKIE_USER), "user")
    if not payload:
        await ws.close(code=4401)
        return
    user_id = int(payload.get("uid", 0))
    with db_session() as conn:
        room = conn.execute("SELECT id, host_user_id, status FROM rooms WHERE room_code = ?", (code,)).fetchone()
        if not room:
            await ws.close(code=4404)
            return
        part = conn.execute(
            "SELECT 1 FROM room_participants WHERE room_id = ? AND user_id = ?",
            (room["id"], user_id),
        ).fetchone()
        if not part and room["host_user_id"] != user_id:
            await ws.close(code=4403)
            return

    await auction_manager.connect(code, ws)
    if room["status"] == "live":
        auction_manager.ensure_loop_running(code)
    try:
        while True:
            raw = await ws.receive_text()
            if raw == "ping":
                await ws.send_text(json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        auction_manager.disconnect(code, ws)
    except Exception:
        auction_manager.disconnect(code, ws)


# ---- Hidden Admin APIs (strictly server-authenticated) ----
@app.get("/api/admin/me")
async def admin_me(request: Request):
    return {"authenticated": is_admin_authenticated(request)}


@app.post("/api/admin/login")
async def admin_login(body: AdminLoginBody, request: Request, response: Response):
    _check_rate_limit(request, "admin_login", max_hits=8, window_s=60)
    u_ok = hmac.compare_digest(body.username.strip().encode("utf-8"), ADMIN_USERNAME.encode("utf-8"))
    p_ok = hmac.compare_digest(body.password.encode("utf-8"), ADMIN_PASSWORD.encode("utf-8"))
    if not (u_ok and p_ok):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    token = create_signed_token({"scope": "admin", "role": "admin"}, ttl_seconds=86400)
    response.set_cookie(
        key=COOKIE_ADMIN,
        value=token,
        httponly=True,
        secure=_is_https(request),
        samesite="lax",
        max_age=86400,
        path="/",
    )
    return {"authenticated": True}


@app.post("/api/admin/logout")
async def admin_logout(response: Response):
    response.delete_cookie(key=COOKIE_ADMIN, path="/")
    return {"ok": True}


@app.get("/api/admin/overview")
async def admin_overview(_admin: None = Depends(require_admin)):
    with db_session() as conn:
        teams = conn.execute("SELECT COUNT(*) FROM teams WHERE is_active = 1").fetchone()[0]
        players = conn.execute("SELECT COUNT(*) FROM players WHERE is_active = 1").fetchone()[0]
        rooms = conn.execute("SELECT COUNT(*) FROM rooms").fetchone()[0]
        live_rooms = conn.execute("SELECT COUNT(*) FROM rooms WHERE status = 'live'").fetchone()[0]
        users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        set_breakdown = conn.execute(
            "SELECT auction_set, COUNT(*) AS cnt FROM players WHERE is_active = 1 GROUP BY auction_set"
        ).fetchall()
    return {
        "teams": teams,
        "players": players,
        "rooms": rooms,
        "live_rooms": live_rooms,
        "users": users,
        "set_breakdown": {r["auction_set"]: r["cnt"] for r in set_breakdown},
    }


@app.get("/api/admin/teams")
async def admin_list_teams(_admin: None = Depends(require_admin)):
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM teams ORDER BY id ASC").fetchall()
    return {"teams": [serialize_team(r) for r in rows]}


@app.post("/api/admin/teams")
async def admin_create_team(body: TeamBody, _admin: None = Depends(require_admin)):
    short = body.short_name.strip().upper()
    with db_session() as conn:
        dup = conn.execute("SELECT 1 FROM teams WHERE short_name = ?", (short,)).fetchone()
        if dup:
            raise HTTPException(status_code=409, detail="Short name already exists")
        cur = conn.execute(
            """
            INSERT INTO teams (name, short_name, logo_url, primary_color, secondary_color, purse_cr, city, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                body.name.strip(),
                short,
                safe_url(body.logo_url),
                (body.primary_color or "#d4a024").strip()[:16],
                (body.secondary_color or "#0f172a").strip()[:16],
                round(float(body.purse_cr), 2),
                (body.city or "").strip()[:40],
                1 if body.is_active else 0,
                now_ts(),
            ),
        )
        row = conn.execute("SELECT * FROM teams WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {"team": serialize_team(row)}


@app.put("/api/admin/teams/{team_id}")
async def admin_update_team(team_id: int, body: TeamBody, _admin: None = Depends(require_admin)):
    short = body.short_name.strip().upper()
    with db_session() as conn:
        existing = conn.execute("SELECT id FROM teams WHERE id = ?", (team_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Team not found")
        dup = conn.execute("SELECT 1 FROM teams WHERE short_name = ? AND id != ?", (short, team_id)).fetchone()
        if dup:
            raise HTTPException(status_code=409, detail="Another team already uses that short name")
        conn.execute(
            """
            UPDATE teams
            SET name = ?, short_name = ?, logo_url = ?, primary_color = ?, secondary_color = ?, purse_cr = ?, city = ?, is_active = ?
            WHERE id = ?
            """,
            (
                body.name.strip(),
                short,
                safe_url(body.logo_url),
                (body.primary_color or "#d4a024").strip()[:16],
                (body.secondary_color or "#0f172a").strip()[:16],
                round(float(body.purse_cr), 2),
                (body.city or "").strip()[:40],
                1 if body.is_active else 0,
                team_id,
            ),
        )
        row = conn.execute("SELECT * FROM teams WHERE id = ?", (team_id,)).fetchone()
    return {"team": serialize_team(row)}


@app.delete("/api/admin/teams/{team_id}")
async def admin_delete_team(team_id: int, _admin: None = Depends(require_admin)):
    with db_session() as conn:
        used = conn.execute("SELECT 1 FROM room_participants WHERE team_id = ? LIMIT 1", (team_id,)).fetchone()
        if used:
            conn.execute("UPDATE teams SET is_active = 0 WHERE id = ?", (team_id,))
            return {"ok": True, "mode": "deactivated"}
        conn.execute("DELETE FROM teams WHERE id = ?", (team_id,))
    return {"ok": True, "mode": "deleted"}


@app.post("/api/admin/teams/bulk-purse")
async def admin_bulk_purse(body: BulkPurseBody, _admin: None = Depends(require_admin)):
    with db_session() as conn:
        conn.execute("UPDATE teams SET purse_cr = ?", (round(float(body.purse_cr), 2),))
    return {"ok": True, "purse_cr": round(float(body.purse_cr), 2)}


@app.get("/api/admin/players")
async def admin_list_players(_admin: None = Depends(require_admin)):
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM players ORDER BY id DESC").fetchall()
    return {"players": [serialize_player(r, include_rating=True) for r in rows]}


@app.post("/api/admin/players")
async def admin_create_player(body: PlayerBody, _admin: None = Depends(require_admin)):
    role = body.role.strip().upper()
    bowl_style = body.bowl_style.strip().upper()
    if role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail="Role must be BAT, WK, ALL, or BOWL")
    if bowl_style not in VALID_BOWL_STYLES:
        bowl_style = "NA"
    is_overseas = body.is_overseas if body.is_overseas is not None else (body.country.strip().lower() != "india")
    with db_session() as conn:
        cur = conn.execute(
            """
            INSERT INTO players
            (name, country, is_overseas, role, bowl_style, auction_set, base_price_cr, rating, photo_url, last_year_team, stats_json, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                body.name.strip(),
                body.country.strip(),
                1 if is_overseas else 0,
                role,
                bowl_style,
                body.auction_set.strip(),
                round(float(body.base_price_cr), 2),
                int(body.rating),
                safe_url(body.photo_url),
                (body.last_year_team or "").strip()[:20],
                json.dumps(body.stats.model_dump()),
                1 if body.is_active else 0,
                now_ts(),
            ),
        )
        row = conn.execute("SELECT * FROM players WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {"player": serialize_player(row, include_rating=True)}


@app.post("/api/admin/players/bulk")
async def admin_bulk_create_players(body: BulkPlayersBody, _admin: None = Depends(require_admin)):
    if len(body.players) > 50:
        raise HTTPException(status_code=400, detail="Maximum 50 players can be added at once")
    ts = now_ts()
    created_ids: list[int] = []
    skipped = 0
    role_photo_map = {
        "Marquee": "/static/assets/players/marquee.svg",
        "Bat": "/static/assets/players/bat.svg",
        "All": "/static/assets/players/all.svg",
        "WK": "/static/assets/players/wk.svg",
        "Fast": "/static/assets/players/fast.svg",
        "Spin": "/static/assets/players/spin.svg",
    }
    with db_session() as conn:
        for p in body.players:
            name = p.name.strip()
            if len(name) < 2:
                skipped += 1
                continue
            role = p.role.strip().upper()
            if role not in VALID_ROLES:
                role = "BAT"
            bowl_style = p.bowl_style.strip().upper()
            if bowl_style not in VALID_BOWL_STYLES:
                bowl_style = "FAST" if (role == "BOWL" and p.auction_set.strip() == "Fast") else ("SPIN" if (role == "BOWL" and p.auction_set.strip() == "Spin") else "NA")
            aset = p.auction_set.strip() or "Bat"
            country = p.country.strip() or "India"
            is_overseas = p.is_overseas if p.is_overseas is not None else (country.lower() != "india")
            photo = safe_url(p.photo_url) or role_photo_map.get(aset, "/static/assets/players/bat.svg")
            cur = conn.execute(
                """
                INSERT INTO players
                (name, country, is_overseas, role, bowl_style, auction_set, base_price_cr, rating, photo_url, last_year_team, stats_json, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    name,
                    country,
                    1 if is_overseas else 0,
                    role,
                    bowl_style,
                    aset,
                    round(float(p.base_price_cr), 2),
                    int(p.rating),
                    photo,
                    (p.last_year_team or "").strip()[:20],
                    json.dumps(p.stats.model_dump()),
                    1 if p.is_active else 0,
                    ts,
                ),
            )
            created_ids.append(int(cur.lastrowid))
    return {"ok": True, "added_count": len(created_ids), "skipped_count": skipped}


@app.put("/api/admin/players/{player_id}")
async def admin_update_player(player_id: int, body: PlayerBody, _admin: None = Depends(require_admin)):
    role = body.role.strip().upper()
    bowl_style = body.bowl_style.strip().upper()
    if role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail="Role must be BAT, WK, ALL, or BOWL")
    if bowl_style not in VALID_BOWL_STYLES:
        bowl_style = "NA"
    is_overseas = body.is_overseas if body.is_overseas is not None else (body.country.strip().lower() != "india")
    with db_session() as conn:
        exists = conn.execute("SELECT 1 FROM players WHERE id = ?", (player_id,)).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="Player not found")
        conn.execute(
            """
            UPDATE players
            SET name = ?, country = ?, is_overseas = ?, role = ?, bowl_style = ?, auction_set = ?,
                base_price_cr = ?, rating = ?, photo_url = ?, last_year_team = ?, stats_json = ?, is_active = ?
            WHERE id = ?
            """,
            (
                body.name.strip(),
                body.country.strip(),
                1 if is_overseas else 0,
                role,
                bowl_style,
                body.auction_set.strip(),
                round(float(body.base_price_cr), 2),
                int(body.rating),
                safe_url(body.photo_url),
                (body.last_year_team or "").strip()[:20],
                json.dumps(body.stats.model_dump()),
                1 if body.is_active else 0,
                player_id,
            ),
        )
        row = conn.execute("SELECT * FROM players WHERE id = ?", (player_id,)).fetchone()
    return {"player": serialize_player(row, include_rating=True)}


@app.delete("/api/admin/players/{player_id}")
async def admin_delete_player(player_id: int, _admin: None = Depends(require_admin)):
    with db_session() as conn:
        used = conn.execute("SELECT 1 FROM room_players WHERE player_id = ? LIMIT 1", (player_id,)).fetchone()
        if used:
            conn.execute("UPDATE players SET is_active = 0 WHERE id = ?", (player_id,))
            return {"ok": True, "mode": "deactivated"}
        conn.execute("DELETE FROM players WHERE id = ?", (player_id,))
    return {"ok": True, "mode": "deleted"}


@app.get("/api/admin/settings")
async def admin_get_settings(_admin: None = Depends(require_admin)):
    with db_session() as conn:
        return get_settings(conn)


@app.put("/api/admin/settings")
async def admin_update_settings(body: SettingsBody, _admin: None = Depends(require_admin)):
    with db_session() as conn:
        for key, value in body.model_dump().items():
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                (key, str(value)),
            )
    return {"ok": True, "settings": body.model_dump()}


@app.get("/api/admin/rooms")
async def admin_list_rooms(_admin: None = Depends(require_admin)):
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT r.id, r.room_code, r.name, r.auction_type, r.max_players_per_team,
                   r.team_count, r.purse_override_cr, r.status, r.created_at,
                   (SELECT COUNT(*) FROM room_participants rp WHERE rp.room_id = r.id AND rp.is_bot = 0) AS humans,
                   (SELECT COUNT(*) FROM room_participants rp WHERE rp.room_id = r.id AND rp.is_bot = 1) AS bots
            FROM rooms r
            ORDER BY r.created_at DESC
            """
        ).fetchall()
    return {
        "rooms": [
            {
                "id": r["id"],
                "room_code": r["room_code"],
                "name": r["name"],
                "auction_type": r["auction_type"],
                "max_players_per_team": r["max_players_per_team"],
                "team_count": r["team_count"],
                "purse_override_cr": r["purse_override_cr"],
                "status": r["status"],
                "humans": r["humans"],
                "bots": r["bots"],
            }
            for r in rows
        ]
    }


@app.delete("/api/admin/rooms/{room_id}")
async def admin_delete_room(room_id: int, _admin: None = Depends(require_admin)):
    with db_session() as conn:
        row = conn.execute("SELECT room_code FROM rooms WHERE id = ?", (room_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Room not found")
        code = row["room_code"]
        conn.execute("DELETE FROM rooms WHERE id = ?", (room_id,))
    rt = auction_manager.runtimes.pop(code, None)
    if rt and rt.task:
        rt.task.cancel()
    return {"ok": True}


@app.post("/api/admin/upload")
async def admin_upload_image(file: UploadFile = File(...), _admin: None = Depends(require_admin)):
    filename = Path(file.filename or "").name
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Only PNG, JPG, WEBP, or GIF images are allowed")
    raw = await file.read()
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="Image must be under 4 MB")
    try:
        with Image.open(BytesIO(raw)) as img:
            fmt = (img.format or "").upper()
            w, h = img.size
            if fmt not in {"PNG", "JPEG", "WEBP", "GIF"}:
                raise HTTPException(status_code=400, detail="Unsupported image format")
            if w > 4096 or h > 4096:
                raise HTTPException(status_code=400, detail="Image dimensions must be under 4096x4096")
            img.verify()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid image")
    safe_name = f"{secrets.token_hex(12)}{ext}"
    dest = UPLOAD_DIR / safe_name
    dest.write_bytes(raw)
    return {"url": f"/static/uploads/{safe_name}"}
