import json
import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Iterator, Optional

from .config import DB_PATH, DEFAULT_MEGA_PURSE_CR, DEFAULT_MINI_PURSE_CR


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000;")
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    conn.execute("PRAGMA cache_size=-16000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


@contextmanager
def db_session() -> Iterator[sqlite3.Connection]:
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with db_session() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mobile TEXT UNIQUE NOT NULL,
                display_name TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                last_login_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS teams (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                short_name TEXT UNIQUE NOT NULL,
                logo_url TEXT NOT NULL DEFAULT '',
                primary_color TEXT NOT NULL DEFAULT '#d4a024',
                secondary_color TEXT NOT NULL DEFAULT '#0f172a',
                purse_cr REAL NOT NULL DEFAULT 120.0,
                city TEXT NOT NULL DEFAULT '',
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS players (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                country TEXT NOT NULL DEFAULT 'India',
                is_overseas INTEGER NOT NULL DEFAULT 0,
                role TEXT NOT NULL,                 -- BAT, WK, ALL, BOWL
                bowl_style TEXT NOT NULL DEFAULT 'NA', -- FAST, SPIN, NA
                auction_set TEXT NOT NULL,          -- Marquee, Bat, All, WK, Fast, Spin
                base_price_cr REAL NOT NULL DEFAULT 0.5,
                rating INTEGER NOT NULL DEFAULT 78, -- 50-99 used subtly for AI bot valuation
                photo_url TEXT NOT NULL DEFAULT '',
                last_year_team TEXT NOT NULL DEFAULT '',
                stats_json TEXT NOT NULL DEFAULT '{}',
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS rooms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_code TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                auction_type TEXT NOT NULL DEFAULT 'mega', -- mega (18) or mini (14)
                max_players_per_team INTEGER NOT NULL DEFAULT 18,
                team_count INTEGER NOT NULL DEFAULT 10,
                purse_override_cr REAL,
                bid_timer_seconds INTEGER NOT NULL DEFAULT 15,
                host_user_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'lobby',      -- lobby, live, paused, completed
                created_at INTEGER NOT NULL,
                FOREIGN KEY (host_user_id) REFERENCES users(id)
            );

            CREATE TABLE IF NOT EXISTS room_participants (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id INTEGER NOT NULL,
                user_id INTEGER,
                team_id INTEGER NOT NULL,
                is_bot INTEGER NOT NULL DEFAULT 0,
                label TEXT NOT NULL,
                bot_style TEXT NOT NULL DEFAULT 'balanced',
                remaining_purse_cr REAL NOT NULL,
                joined_at INTEGER NOT NULL,
                UNIQUE(room_id, team_id),
                FOREIGN KEY (room_id) REFERENCES rooms(id) ON DELETE CASCADE,
                FOREIGN KEY (user_id) REFERENCES users(id),
                FOREIGN KEY (team_id) REFERENCES teams(id)
            );

            CREATE TABLE IF NOT EXISTS room_players (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id INTEGER NOT NULL,
                player_id INTEGER NOT NULL,
                auction_order INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending', -- pending, live, sold, unsold
                sold_price_cr REAL,
                sold_to_team_id INTEGER,
                round_num INTEGER NOT NULL DEFAULT 1,
                UNIQUE(room_id, player_id),
                FOREIGN KEY (room_id) REFERENCES rooms(id) ON DELETE CASCADE,
                FOREIGN KEY (player_id) REFERENCES players(id),
                FOREIGN KEY (sold_to_team_id) REFERENCES teams(id)
            );

            CREATE TABLE IF NOT EXISTS bids (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id INTEGER NOT NULL,
                player_id INTEGER NOT NULL,
                team_id INTEGER NOT NULL,
                amount_cr REAL NOT NULL,
                is_bot INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                FOREIGN KEY (room_id) REFERENCES rooms(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS room_judges (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id INTEGER NOT NULL,
                judge_index INTEGER NOT NULL,
                judge_name TEXT NOT NULL,
                judge_focus TEXT NOT NULL DEFAULT '',
                updated_at INTEGER NOT NULL,
                UNIQUE(room_id, judge_index),
                FOREIGN KEY (room_id) REFERENCES rooms(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS judge_scores (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id INTEGER NOT NULL,
                judge_index INTEGER NOT NULL,
                team_id INTEGER NOT NULL,
                player_id INTEGER NOT NULL,
                role_tag TEXT NOT NULL DEFAULT 'P', -- C (30), VC (20), P (10)
                points REAL NOT NULL DEFAULT 0,
                max_points REAL NOT NULL DEFAULT 10,
                updated_at INTEGER NOT NULL,
                UNIQUE(room_id, judge_index, team_id, player_id),
                FOREIGN KEY (room_id) REFERENCES rooms(id) ON DELETE CASCADE
            );
            """
        )

        # Safe migrations for existing databases
        existing_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(room_participants)").fetchall()
        }
        if "captain_player_id" not in existing_cols:
            conn.execute("ALTER TABLE room_participants ADD COLUMN captain_player_id INTEGER")
        if "vice_captain_player_id" not in existing_cols:
            conn.execute("ALTER TABLE room_participants ADD COLUMN vice_captain_player_id INTEGER")
        if "retention_spent_cr" not in existing_cols:
            conn.execute("ALTER TABLE room_participants ADD COLUMN retention_spent_cr REAL NOT NULL DEFAULT 0.0")

        rp_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(room_players)").fetchall()
        }
        if "is_retained" not in rp_cols:
            conn.execute("ALTER TABLE room_players ADD COLUMN is_retained INTEGER NOT NULL DEFAULT 0")
        if "base_override_cr" not in rp_cols:
            conn.execute("ALTER TABLE room_players ADD COLUMN base_override_cr REAL")
        if "set_wave_label" not in rp_cols:
            conn.execute("ALTER TABLE room_players ADD COLUMN set_wave_label TEXT")

        room_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(rooms)").fetchall()
        }
        if "is_public" not in room_cols:
            conn.execute("ALTER TABLE rooms ADD COLUMN is_public INTEGER NOT NULL DEFAULT 0")
        if "bot_difficulty" not in room_cols:
            conn.execute("ALTER TABLE rooms ADD COLUMN bot_difficulty TEXT NOT NULL DEFAULT 'medium'")
        if "ai_bidding_enabled" not in room_cols:
            conn.execute("ALTER TABLE rooms ADD COLUMN ai_bidding_enabled INTEGER NOT NULL DEFAULT 1")
        if "trade_until_ts" not in room_cols:
            conn.execute("ALTER TABLE rooms ADD COLUMN trade_until_ts INTEGER")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS room_retentions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id INTEGER NOT NULL,
                team_id INTEGER NOT NULL,
                player_id INTEGER NOT NULL,
                slot_order INTEGER NOT NULL,
                salary_cr REAL NOT NULL,
                created_at INTEGER NOT NULL,
                UNIQUE(room_id, player_id),
                FOREIGN KEY (room_id) REFERENCES rooms(id) ON DELETE CASCADE
            );
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS room_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id INTEGER NOT NULL,
                from_team_id INTEGER NOT NULL,
                to_team_id INTEGER NOT NULL,
                player_given_id INTEGER,
                player_received_id INTEGER,
                cash_cr REAL NOT NULL DEFAULT 0.0,
                summary TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL,
                FOREIGN KEY (room_id) REFERENCES rooms(id) ON DELETE CASCADE
            );
            """
        )

        # Performance indexes for fast room lookups, bid history, and live state queries
        conn.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_bids_room_player_id ON bids(room_id, player_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_room_players_room_status_order ON room_players(room_id, status, auction_order);
            CREATE INDEX IF NOT EXISTS idx_room_players_room_team_status ON room_players(room_id, sold_to_team_id, status);
            CREATE INDEX IF NOT EXISTS idx_room_participants_room_user ON room_participants(room_id, user_id);
            CREATE INDEX IF NOT EXISTS idx_room_participants_room_bot ON room_participants(room_id, is_bot);
            CREATE INDEX IF NOT EXISTS idx_rooms_status ON rooms(status);
            CREATE INDEX IF NOT EXISTS idx_room_trades_room_id ON room_trades(room_id, id DESC);
            """
        )

        defaults = {
            "mega_purse_cr": str(DEFAULT_MEGA_PURSE_CR),
            "mini_purse_cr": str(DEFAULT_MINI_PURSE_CR),
            "mega_min_players": "18",
            "mega_max_players": "25",
            "mini_min_players": "14",
            "mini_max_players": "18",
            "default_timer_seconds": "15",
        }
        for key, value in defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (key, value)
            )
        # Upgrade legacy seeded defaults cleanly
        conn.execute("UPDATE settings SET value = '130.0' WHERE key = 'mega_purse_cr' AND value IN ('120', '120.0')")
        conn.execute("UPDATE settings SET value = '130.0' WHERE key = 'mini_purse_cr' AND value IN ('60', '60.0')")
        conn.execute("UPDATE settings SET value = '18' WHERE key = 'mini_max_players' AND value = '14'")
        conn.execute("UPDATE settings SET value = '18' WHERE key = 'mega_min_players' AND value = '14'")
        conn.execute("UPDATE settings SET value = '25' WHERE key = 'mega_max_players' AND value = '18'")
        conn.execute("UPDATE teams SET purse_cr = 130.0 WHERE purse_cr = 120.0")


def get_settings(conn: sqlite3.Connection) -> dict[str, Any]:
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    raw = {r["key"]: r["value"] for r in rows}
    return {
        "mega_purse_cr": float(raw.get("mega_purse_cr", DEFAULT_MEGA_PURSE_CR)),
        "mini_purse_cr": float(raw.get("mini_purse_cr", DEFAULT_MINI_PURSE_CR)),
        "mega_min_players": int(raw.get("mega_min_players", 18)),
        "mega_max_players": int(raw.get("mega_max_players", 25)),
        "mini_min_players": int(raw.get("mini_min_players", 14)),
        "mini_max_players": int(raw.get("mini_max_players", 18)),
        "default_timer_seconds": int(raw.get("default_timer_seconds", 15)),
    }


def compute_player_strength(role: str, bowl_style: str, stats: dict[str, Any], name: str = "") -> str:
    """Derive a crisp main strength label from role, style, and last-year stats."""
    sr = float(stats.get("sr") or 0)
    avg = float(stats.get("avg") or 0)
    runs = float(stats.get("runs") or 0)
    wkts = float(stats.get("wickets") or 0)
    econ = float(stats.get("econ") or 0)
    note = str(stats.get("note") or "").lower()
    nm = str(name or "").lower()

    if "death" in note or nm in {"jasprit bumrah", "matheesha pathirana", "arshdeep singh", "harshal patel", "mohammed shami"}:
        return "Death Over Specialist"
    if "powerplay" in note or nm in {"trent boult", "bhuvneshwar kumar", "deepak chahar", "josh hazlewood", "mohammed siraj"}:
        return "Powerplay Expert"
    if "360" in note or nm in {"suryakumar yadav", "ab de villiers", "glenn maxwell", "nicholas pooran", "heinrich klaasen"}:
        return "360° Power Hitter"
    if nm in {"sunil narine", "rashid khan", "yuzvendra chahal", "kuldeep yadav", "varun chakravarthy", "ravi bishnoi"}:
        return "Spin Wizard"
    if role == "WK":
        if sr >= 150:
            return "Explosive Keeper-Batter"
        return "Powerplay Keeper" if avg >= 34 else "Reliable Finisher WK"
    if role == "ALL":
        if bowl_style == "SPIN":
            return "Spin All-Rounder"
        if sr >= 150 and wkts >= 10:
            return "Match-Winner All-Rounder"
        return "Pace All-Rounder"
    if role == "BOWL":
        if bowl_style == "SPIN":
            return "Middle-Overs Spin Wizard" if (0 < econ <= 7.8 or wkts >= 14) else "Economy Spin Option"
        if wkts >= 15:
            return "Strike Pace Bowler"
        if 0 < econ <= 8.2:
            return "Powerplay Swing Expert"
        return "Death Over Pace Option"
    # BAT
    if sr >= 155:
        return "Explosive Finisher" if avg < 32 else "Powerplay Striker"
    if runs >= 450 or avg >= 40:
        return "Chase Master Anchor"
    return "Middle-Overs Batter"


def compute_player_potentials(
    role: str,
    bowl_style: str,
    stats: dict[str, Any],
    rating: int = 78,
    base_price_cr: float = 0.5,
    name: str = "",
) -> tuple[int, int]:
    """Compute realistic batting & bowling potential ratings (35-97) from player stats & role."""
    r = str(role or "BAT").upper()
    bs = str(bowl_style or "NA").upper()
    runs = max(0.0, float(stats.get("runs") or 0))
    avg = max(0.0, float(stats.get("avg") or 0))
    sr = max(0.0, float(stats.get("sr") or 0))
    wkts = max(0.0, float(stats.get("wickets") or 0))
    econ = float(stats.get("econ") or 0)
    matches = max(1.0, float(stats.get("matches") or 1))
    rtg = max(55.0, min(98.0, float(rating or 78)))
    base = max(0.2, float(base_price_cr or 0.5))

    # Tiny deterministic name spread (-1..+1) so players with identical base stats stay distinct
    nm_sum = sum(ord(ch) for ch in str(name or "").lower())
    nudge_bat = (nm_sum % 3) - 1
    nudge_bowl = ((nm_sum // 3) % 3) - 1

    # Batting score components
    run_score = min(14.0, (runs / 52.0))
    avg_score = min(10.0, (avg / 5.2))
    sr_score = min(8.0, max(0.0, (sr - 115.0) / 9.5))
    base_score = min(5.0, base * 1.4)

    # Bowling score components
    wkt_score = min(15.0, (wkts * 0.72))
    wpm_score = min(6.0, (wkts / matches) * 3.8)
    econ_bonus = 0.0
    if econ > 0:
        econ_bonus = max(-3.0, min(7.0, (9.4 - econ) * 2.6))

    if r in {"BAT", "WK"}:
        bat_raw = 58.0 + (rtg - 70.0) * 0.58 + run_score * 0.92 + avg_score * 0.55 + sr_score * 0.55 + base_score * 0.6 + nudge_bat
        if wkts > 0:
            bowl_raw = 46.0 + wkt_score * 1.4 + econ_bonus + nudge_bowl
        else:
            bowl_raw = 37.0 + (rtg - 72.0) * 0.35 + ((nm_sum % 7) * 1.1) + nudge_bowl
    elif r == "ALL":
        bat_raw = 54.0 + (rtg - 70.0) * 0.52 + run_score * 1.05 + avg_score * 0.55 + sr_score * 0.6 + base_score * 0.55 + nudge_bat
        bowl_raw = 56.0 + (rtg - 70.0) * 0.52 + wkt_score * 0.95 + wpm_score + econ_bonus * 0.9 + base_score * 0.45 + nudge_bowl
        # Pure pace/spin all-rounders with low batting stats still remain solid batters
        if runs < 100:
            bat_raw -= 4.0
        if wkts < 4:
            bowl_raw -= 5.0
    else:  # BOWL
        bowl_raw = 60.0 + (rtg - 70.0) * 0.60 + wkt_score * 0.85 + wpm_score * 0.9 + econ_bonus * 1.0 + base_score * 0.55 + nudge_bowl
        if bs == "SPIN":
            bowl_raw += 0.5
        if runs > 0:
            bat_raw = 46.0 + run_score * 1.2 + sr_score * 0.5 + nudge_bat
        else:
            bat_raw = 38.0 + (rtg - 72.0) * 0.38 + ((nm_sum % 9) * 1.2) + nudge_bat

    bat_pot = int(round(max(35.0, min(97.0, bat_raw))))
    bowl_pot = int(round(max(35.0, min(97.0, bowl_raw))))
    return bat_pot, bowl_pot


def serialize_player(row: sqlite3.Row, include_rating: bool = False) -> dict[str, Any]:
    try:
        stats = json.loads(row["stats_json"] or "{}")
    except json.JSONDecodeError:
        stats = {}
    strength = compute_player_strength(row["role"], row["bowl_style"], stats, row["name"])
    bat_pot, bowl_pot = compute_player_potentials(
        row["role"], row["bowl_style"], stats, int(row["rating"] or 78), float(row["base_price_cr"] or 0.5), row["name"]
    )
    data = {
        "id": row["id"],
        "name": row["name"],
        "country": row["country"],
        "is_overseas": bool(row["is_overseas"]),
        "role": row["role"],
        "bowl_style": row["bowl_style"],
        "auction_set": row["auction_set"],
        "base_price_cr": round(float(row["base_price_cr"]), 2),
        "photo_url": row["photo_url"] or "",
        "last_year_team": row["last_year_team"] or "",
        "stats": stats,
        "strength": strength,
        "bat_potential": bat_pot,
        "bowl_potential": bowl_pot,
        "is_active": bool(row["is_active"]),
    }
    if include_rating:
        data["rating"] = int(row["rating"])
    return data


def serialize_team(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "short_name": row["short_name"],
        "logo_url": row["logo_url"] or "",
        "primary_color": row["primary_color"],
        "secondary_color": row["secondary_color"],
        "purse_cr": round(float(row["purse_cr"]), 2),
        "city": row["city"] or "",
        "is_active": bool(row["is_active"]),
    }


def now_ts() -> int:
    return int(time.time())
