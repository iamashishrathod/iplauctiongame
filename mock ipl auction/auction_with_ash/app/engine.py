import asyncio
import json
import random
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from fastapi import WebSocket

from .config import (
    AUCTION_MODES,
    BOT_DIFFICULTIES,
    JUDGES_DEFAULT,
    MARQUEE_BASE_PRICE_CR,
    MARQUEE_SET_01_NAMES,
    MAX_OVERSEAS_PER_TEAM,
    MEGA_RETENTION_SLABS_CR,
    MIN_BAT_RECOMMENDED,
    MIN_BOWL_ALL_PER_TEAM,
    MIN_WK_PER_TEAM,
    MINI_MAX_RETENTIONS,
    MINI_RETENTION_SLABS_CR,
    REAL_IPL_OWNERS,
    SET_BATCH_SIZE,
    SET_ORDER,
    get_mode_max_overseas,
    TRADE_WINDOW_SECONDS,
)
from .db import compute_player_potentials, compute_player_strength, db_session, now_ts

BOT_STYLES = ["aggressive", "balanced", "value", "pace_hunter", "allround_focus"]


def bid_step_for(amount_cr: float) -> float:
    if amount_cr < 1.0:
        return 0.05  # 30L to 1 Cr -> +5L
    if amount_cr < 5.0:
        return 0.20  # 1 Cr to 5 Cr -> +20L
    return 0.25      # 5 Cr and above -> +25L


def compute_next_bid(current_bid_cr: Optional[float], base_price_cr: float) -> float:
    if current_bid_cr is None:
        return round(float(base_price_cr), 2)
    step = bid_step_for(current_bid_cr)
    return round(float(current_bid_cr) + step, 2)


def _set_rank(auction_set: str) -> int:
    try:
        return SET_ORDER.index(auction_set)
    except ValueError:
        return 99


@dataclass
class ActiveAuctionRuntime:
    room_code: str
    room_id: int
    current_player_id: Optional[int] = None
    current_bid_cr: Optional[float] = None
    highest_team_id: Optional[int] = None
    highest_team_short: Optional[str] = None
    highest_team_name: Optional[str] = None
    highest_is_bot: bool = False
    deadline_ts: float = 0.0
    timer_seconds: int = 15
    paused_remaining: float = 0.0
    phase: str = "lobby"  # lobby, intro, bidding, hammer_sold, hammer_unsold, paused, completed
    intro_until_ts: float = 0.0
    hammer_text: str = ""
    hammer_until_ts: float = 0.0
    last_event: Optional[dict[str, Any]] = None
    recent_bids: list[dict[str, Any]] = field(default_factory=list)
    bid_count_current_player: int = 0
    bot_next_check_ts: float = 0.0
    bot_max_prices: dict[int, float] = field(default_factory=dict)  # team_id -> max bid for current player
    skipped_team_ids: set[int] = field(default_factory=set)  # teams that skipped the current player only
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    task: Optional[asyncio.Task] = None


class AuctionManager:
    def __init__(self) -> None:
        self.connections: dict[str, set[WebSocket]] = {}
        self.runtimes: dict[str, ActiveAuctionRuntime] = {}

    def _get_or_create_runtime(self, room_code: str, room_id: int, timer_seconds: int, status: str) -> ActiveAuctionRuntime:
        rt = self.runtimes.get(room_code)
        if rt is not None and rt.room_id != room_id:
            if rt.task and not rt.task.done():
                rt.task.cancel()
            rt = None
        if rt is None:
            rt = ActiveAuctionRuntime(
                room_code=room_code,
                room_id=room_id,
                timer_seconds=timer_seconds,
                phase=status if status in {"lobby", "paused", "completed"} else "lobby",
            )
            self.runtimes[room_code] = rt
        return rt

    async def connect(self, room_code: str, ws: WebSocket) -> None:
        await ws.accept()
        self.connections.setdefault(room_code, set()).add(ws)
        state = self.get_room_state(room_code)
        if state:
            await ws.send_text(json.dumps({"type": "state", "data": state}))

    def disconnect(self, room_code: str, ws: WebSocket) -> None:
        conns = self.connections.get(room_code)
        if conns and ws in conns:
            conns.discard(ws)
            if not conns:
                self.connections.pop(room_code, None)

    async def broadcast(self, room_code: str, message: dict[str, Any]) -> None:
        conns = list(self.connections.get(room_code, ()))
        if not conns:
            return
        payload = json.dumps(message)
        dead: list[WebSocket] = []
        for ws in conns:
            try:
                await ws.send_text(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(room_code, ws)

    async def broadcast_state(self, room_code: str, event: Optional[dict[str, Any]] = None) -> None:
        state = self.get_room_state(room_code)
        if not state:
            return
        if event:
            state["event"] = event
        await self.broadcast(room_code, {"type": "state", "data": state})

    def get_online_stats(self) -> dict[str, Any]:
        ws_players = sum(len(conns) for conns in self.connections.values())
        with db_session() as conn:
            live_rows = conn.execute(
                """
                SELECT r.id, r.room_code, r.name, r.auction_type, r.team_count,
                       r.is_public, r.bot_difficulty, r.max_players_per_team,
                       COALESCE(SUM(CASE WHEN rp.is_bot = 0 THEN 1 ELSE 0 END), 0) AS human_count
                FROM rooms r
                LEFT JOIN room_participants rp ON rp.room_id = r.id
                WHERE r.status = 'live'
                GROUP BY r.id
                ORDER BY r.id DESC
                LIMIT 25
                """
            ).fetchall()
            live_rooms = conn.execute("SELECT COUNT(*) FROM rooms WHERE status = 'live'").fetchone()[0]
            lobby_rooms = conn.execute("SELECT COUNT(*) FROM rooms WHERE status = 'lobby' AND is_public = 1").fetchone()[0]
            total_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        live_room_list = [
            {
                "room_code": r["room_code"] if r["is_public"] else "",
                "name": r["name"],
                "auction_type": r["auction_type"],
                "team_count": int(r["team_count"]),
                "human_count": int(r["human_count"] or 0),
                "max_players_per_team": int(r["max_players_per_team"]),
                "is_public": bool(r["is_public"]),
                "bot_difficulty": r["bot_difficulty"] or "medium",
                "active_viewers": len(self.connections.get(r["room_code"], set())),
            }
            for r in live_rows
        ]
        return {
            "online_players": max(ws_players, 1 if live_rooms > 0 else 0),
            "ws_connections": ws_players,
            "live_auctions": int(live_rooms),
            "public_lobbies": int(lobby_rooms),
            "registered_players": int(total_users),
            "live_room_list": live_room_list,
        }

    def _restore_live_runtime_from_db(self, rt: ActiveAuctionRuntime) -> None:
        with db_session() as conn:
            live_row = conn.execute(
                """
                SELECT rp.player_id, p.*
                FROM room_players rp
                JOIN players p ON p.id = rp.player_id
                WHERE rp.room_id = ? AND rp.status = 'live'
                LIMIT 1
                """,
                (rt.room_id,),
            ).fetchone()
            if not live_row:
                return
            if rt.current_player_id is None:
                rt.current_player_id = int(live_row["player_id"])
            if rt.phase not in {"intro", "bidding", "hammer_sold", "hammer_unsold", "paused"}:
                rt.phase = "bidding"
            if rt.deadline_ts <= 0 and rt.phase == "bidding":
                rt.deadline_ts = time.time() + float(rt.timer_seconds)
            if not rt.bot_max_prices:
                rt.bot_max_prices = self._compute_bot_valuations(rt, live_row)
            # Restore highest bid & recent bids from SQLite if RAM was cleared (e.g., server restart)
            if rt.highest_team_id is None:
                bid_rows = conn.execute(
                    """
                    SELECT b.team_id, b.amount_cr, b.is_bot, b.created_at,
                           t.short_name, t.name AS team_name, t.primary_color
                    FROM bids b
                    JOIN teams t ON t.id = b.team_id
                    WHERE b.room_id = ? AND b.player_id = ?
                    ORDER BY b.id DESC
                    LIMIT 8
                    """,
                    (rt.room_id, rt.current_player_id),
                ).fetchall()
                if bid_rows:
                    top = bid_rows[0]
                    rt.current_bid_cr = round(float(top["amount_cr"]), 2)
                    rt.highest_team_id = int(top["team_id"])
                    rt.highest_team_short = top["short_name"]
                    rt.highest_team_name = top["team_name"]
                    rt.highest_is_bot = bool(top["is_bot"])
                    rt.recent_bids = [
                        {
                            "team_id": int(r["team_id"]),
                            "short_name": r["short_name"],
                            "team_name": r["team_name"],
                            "color": r["primary_color"],
                            "amount_cr": round(float(r["amount_cr"]), 2),
                            "is_bot": bool(r["is_bot"]),
                            "ts": int(r["created_at"]),
                        }
                        for r in bid_rows
                    ]
                    rt.bid_count_current_player = len(bid_rows)

    def ensure_loop_running(self, room_code: str) -> None:
        with db_session() as conn:
            room = conn.execute(
                "SELECT id, bid_timer_seconds, status FROM rooms WHERE room_code = ?",
                (room_code,),
            ).fetchone()
            if not room:
                return
            rt = self._get_or_create_runtime(room_code, room["id"], int(room["bid_timer_seconds"]), room["status"])
            status = room["status"]
        if status == "live":
            self._restore_live_runtime_from_db(rt)
            if rt.task is None or rt.task.done():
                rt.task = asyncio.create_task(self._room_loop(room_code))

    def build_room_players_queue(self, room_id: int) -> None:
        with db_session() as conn:
            existing = conn.execute("SELECT COUNT(*) FROM room_players WHERE room_id = ?", (room_id,)).fetchone()[0]
            if existing > 0:
                return

            room = conn.execute("SELECT auction_type FROM rooms WHERE id = ?", (room_id,)).fetchone()
            mode_cfg = AUCTION_MODES.get(room["auction_type"] if room else "mega", AUCTION_MODES["mega"])
            target_pool = int(mode_cfg.get("pool_size", 240))

            # Commit pre-auction retentions straight into team squads (excluded from bidding queue)
            ret_rows = conn.execute(
                "SELECT team_id, player_id, salary_cr FROM room_retentions WHERE room_id = ? ORDER BY team_id ASC, slot_order ASC",
                (room_id,),
            ).fetchall()
            retained_ids: set[int] = set()
            order_idx = 1
            for rr in ret_rows:
                retained_ids.add(int(rr["player_id"]))
                conn.execute(
                    """
                    INSERT OR IGNORE INTO room_players
                    (room_id, player_id, auction_order, status, sold_price_cr, sold_to_team_id, round_num, is_retained, base_override_cr, set_wave_label)
                    VALUES (?, ?, ?, 'sold', ?, ?, 0, 1, NULL, 'Retained')
                    """,
                    (room_id, rr["player_id"], order_idx, round(float(rr["salary_cr"]), 2), rr["team_id"]),
                )
                order_idx += 1

            all_players = conn.execute(
                "SELECT id, name, role, bowl_style, auction_set, base_price_cr, rating FROM players WHERE is_active = 1"
            ).fetchall()
            avail = [p for p in all_players if int(p["id"]) not in retained_ids]

            # 1) Exact Marquee Set 01 (10 stars at ₹5.00 Cr base price!)
            marquee_order = [n.lower() for n in MARQUEE_SET_01_NAMES]
            marquee_players: list[Any] = []
            used_ids: set[int] = set()
            for target_name in marquee_order:
                parts = target_name.split()
                first_k, last_k = parts[0], parts[-1]
                for p in avail:
                    pid = int(p["id"])
                    if pid in used_ids:
                        continue
                    pnm = str(p["name"]).lower()
                    if first_k in pnm and last_k in pnm:
                        marquee_players.append(p)
                        used_ids.add(pid)
                        break

            # 2) Bucket remaining players by cricket role/style so EVERY mode stays balanced (BAT, WK, ALL, FAST, SPIN)
            rest = [p for p in avail if int(p["id"]) not in used_ids]
            buckets: dict[str, list[Any]] = {
                "BAT": [],
                "ALL": [],
                "WK": [],
                "FAST": [],
                "SPIN": [],
                "SPIN_ALL": [],
            }
            for p in rest:
                role = p["role"]
                bstyle = p["bowl_style"]
                if role == "WK":
                    buckets["WK"].append(p)
                elif role == "ALL" and bstyle == "SPIN":
                    buckets["SPIN_ALL"].append(p)
                elif role == "ALL":
                    buckets["ALL"].append(p)
                elif role == "BOWL" and bstyle == "SPIN":
                    buckets["SPIN"].append(p)
                elif role == "BOWL":
                    buckets["FAST"].append(p)
                else:
                    buckets["BAT"].append(p)

            # Sort each bucket best-first with slight jitter for fresh excitement every room
            for k in buckets:
                buckets[k].sort(
                    key=lambda r: (float(r["rating"]) + random.uniform(-3.0, 3.0), float(r["base_price_cr"])),
                    reverse=True,
                )

            # 3) Select up to target_pool players (accounting for retained count? Keep target auction pool size!)
            rem_needed = max(0, target_pool - len(marquee_players))
            if rem_needed >= len(rest):
                selected_buckets = {k: list(v) for k, v in buckets.items()}
            else:
                # Guarantee rich WK + BOWL/ALL ratios (so every team easily meets 1 WK + 5 BOWL/ALL!)
                shares = {
                    "BAT": 0.22,
                    "ALL": 0.16,
                    "WK": 0.16,
                    "FAST": 0.26,
                    "SPIN": 0.10,
                    "SPIN_ALL": 0.10,
                }
                selected_buckets = {k: [] for k in buckets}
                picked_ids: set[int] = set()
                for k, frac in shares.items():
                    quota = max(1, round(rem_needed * frac))
                    take = buckets[k][:quota]
                    selected_buckets[k].extend(take)
                    picked_ids.update(int(x["id"]) for x in take)
                # Fill any shortfall from highest-rated remaining players across all buckets
                current_total = sum(len(v) for v in selected_buckets.values())
                if current_total < rem_needed:
                    leftovers = [p for p in rest if int(p["id"]) not in picked_ids]
                    leftovers.sort(key=lambda r: (float(r["rating"]), float(r["base_price_cr"])), reverse=True)
                    for p in leftovers[: rem_needed - current_total]:
                        role = p["role"]
                        bstyle = p["bowl_style"]
                        bk = "WK" if role == "WK" else ("SPIN_ALL" if (role == "ALL" and bstyle == "SPIN") else ("ALL" if role == "ALL" else ("SPIN" if (role == "BOWL" and bstyle == "SPIN") else ("FAST" if role == "BOWL" else "BAT"))))
                        selected_buckets[bk].append(p)
                elif current_total > rem_needed:
                    # Trim excess from largest bucket safely
                    while current_total > rem_needed:
                        largest = max(selected_buckets.keys(), key=lambda k: len(selected_buckets[k]))
                        selected_buckets[largest].pop()
                        current_total -= 1

            # 4) Insert Marquee Set 01 (₹5.00 Cr default; ₹2.00 Cr in ₹30/40 Cr budget modes)
            marquee_base_cr = float(mode_cfg.get("marquee_base_cr", MARQUEE_BASE_PRICE_CR))
            for p in marquee_players:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO room_players
                    (room_id, player_id, auction_order, status, round_num, is_retained, base_override_cr, set_wave_label)
                    VALUES (?, ?, ?, 'pending', 1, 0, ?, 'Marquee Set 01')
                    """,
                    (room_id, p["id"], order_idx, marquee_base_cr),
                )
                order_idx += 1

            # 5) Interleave remaining in rotating waves of SET_BATCH_SIZE (10 players per set!)
            wave_order = [
                ("BAT", "Batters"),
                ("ALL", "All-Rounders"),
                ("WK", "Wicketkeepers"),
                ("FAST", "Fast Bowlers"),
                ("SPIN", "Spin Bowlers"),
                ("SPIN_ALL", "Spin All-Rounders"),
            ]
            cursors = {k: 0 for k, _ in wave_order}
            wave_num = 1
            while True:
                added_any = False
                for bk, label in wave_order:
                    items = selected_buckets[bk]
                    cur = cursors[bk]
                    chunk = items[cur : cur + SET_BATCH_SIZE]
                    if chunk:
                        added_any = True
                        cursors[bk] = cur + len(chunk)
                        wave_label = f"{label} Set {wave_num:02d}"
                        for p in chunk:
                            conn.execute(
                                """
                                INSERT OR IGNORE INTO room_players
                                (room_id, player_id, auction_order, status, round_num, is_retained, base_override_cr, set_wave_label)
                                VALUES (?, ?, ?, 'pending', 1, 0, NULL, ?)
                                """,
                                (room_id, p["id"], order_idx, wave_label),
                            )
                            order_idx += 1
                if not added_any:
                    break
                wave_num += 1

    def fill_ai_bots(self, room_id: int) -> list[dict[str, Any]]:
        added: list[dict[str, Any]] = []
        with db_session() as conn:
            room = conn.execute(
                "SELECT team_count, purse_override_cr FROM rooms WHERE id = ?", (room_id,)
            ).fetchone()
            if not room:
                return added
            target = int(room["team_count"])
            existing_rows = conn.execute(
                "SELECT team_id FROM room_participants WHERE room_id = ?", (room_id,)
            ).fetchall()
            taken_ids = {r["team_id"] for r in existing_rows}
            needed = max(0, target - len(taken_ids))
            if needed == 0:
                return added
            teams = conn.execute(
                "SELECT id, short_name, name, purse_cr FROM teams WHERE is_active = 1 ORDER BY id ASC"
            ).fetchall()
            available = [t for t in teams if t["id"] not in taken_ids][:needed]
            ts = now_ts()
            for idx, t in enumerate(available):
                purse = float(room["purse_override_cr"]) if room["purse_override_cr"] else float(t["purse_cr"])
                style = BOT_STYLES[(t["id"] + idx) % len(BOT_STYLES)]
                owner = REAL_IPL_OWNERS.get(t["short_name"], t["short_name"])
                bot_label = f"{owner} (AI)"
                conn.execute(
                    """
                    INSERT OR IGNORE INTO room_participants
                    (room_id, user_id, team_id, is_bot, label, bot_style, remaining_purse_cr, joined_at)
                    VALUES (?, NULL, ?, 1, ?, ?, ?, ?)
                    """,
                    (room_id, t["id"], bot_label, style, round(purse, 2), ts),
                )
                added.append({"team_id": t["id"], "short_name": t["short_name"], "label": bot_label, "style": style})
        return added

    async def start_auction(self, room_code: str) -> dict[str, Any]:
        with db_session() as conn:
            room = conn.execute("SELECT * FROM rooms WHERE room_code = ?", (room_code,)).fetchone()
            if not room:
                return {"ok": False, "error": "Room not found"}
            room_id = room["id"]
            timer_s = int(room["bid_timer_seconds"])
            status = room["status"]

        if status not in {"lobby", "paused"}:
            return {"ok": False, "error": "Auction already started"}

        bots_added = self.fill_ai_bots(room_id)
        self.build_room_players_queue(room_id)

        with db_session() as conn:
            conn.execute("UPDATE rooms SET status = 'live' WHERE id = ?", (room_id,))

        rt = self._get_or_create_runtime(room_code, room_id, timer_s, "live")
        async with rt.lock:
            rt.timer_seconds = timer_s
            if status == "paused" and rt.current_player_id is not None:
                rt.phase = "bidding"
                rt.deadline_ts = time.time() + max(5.0, rt.paused_remaining or float(timer_s))
                rt.hammer_text = ""
                rt.bot_next_check_ts = time.time() + random.uniform(1.0, 2.2)
            else:
                self._load_next_player_locked(rt)
                if rt.current_player_id is not None:
                    rt.phase = "intro"
                    rt.intro_until_ts = time.time() + 14.0
                    rt.deadline_ts = 0.0
                    rt.hammer_text = "WELCOME INTRO"

        self.ensure_loop_running(room_code)
        msg = "Auction started — welcome intro playing!"
        if bots_added:
            msg = f"Welcome! {len(bots_added)} AI bot team(s) filled open slots. Auction starts after the intro."
        ev_kind = "auction_start" if status == "lobby" else "info"
        await self.broadcast_state(room_code, {"kind": ev_kind, "message": msg})
        return {"ok": True, "bots_added": len(bots_added), "phase": rt.phase}

    async def skip_intro(self, room_code: str) -> dict[str, Any]:
        rt = self.runtimes.get(room_code)
        if not rt:
            return {"ok": False, "error": "Room not active"}
        started = False
        async with rt.lock:
            if rt.phase == "intro":
                rt.phase = "bidding"
                rt.intro_until_ts = 0.0
                rt.deadline_ts = time.time() + float(rt.timer_seconds)
                rt.hammer_text = ""
                rt.bot_next_check_ts = time.time() + random.uniform(1.0, 2.2)
                started = True
        if started:
            await self.broadcast_state(room_code, {"kind": "next_player", "message": "Intro skipped — bidding begins!"})
        return {"ok": True, "skipped": started}

    async def remove_participant(self, room_code: str, actor_user_id: int, team_id: int) -> dict[str, Any]:
        with db_session() as conn:
            room = conn.execute("SELECT * FROM rooms WHERE room_code = ?", (room_code,)).fetchone()
            if not room:
                return {"ok": False, "error": "Room not found"}
            if int(room["host_user_id"]) != int(actor_user_id):
                return {"ok": False, "error": "Only the room host can remove players"}
            part = conn.execute(
                """
                SELECT rp.*, t.short_name
                FROM room_participants rp
                JOIN teams t ON t.id = rp.team_id
                WHERE rp.room_id = ? AND rp.team_id = ?
                """,
                (room["id"], team_id),
            ).fetchone()
            if not part:
                return {"ok": False, "error": "Team not found in this room"}
            if int(part["is_bot"] or 0) == 1 or part["user_id"] is None:
                return {"ok": False, "error": "Only joined human players can be removed"}
            if int(part["user_id"]) == int(room["host_user_id"]):
                return {"ok": False, "error": "Host cannot remove themselves"}

            removed_name = str(part["label"] or part["short_name"])
            if room["status"] == "lobby":
                conn.execute(
                    "DELETE FROM room_participants WHERE room_id = ? AND team_id = ?",
                    (room["id"], team_id),
                )
                msg = f"{removed_name} ({part['short_name']}) was removed from the lobby by the host"
            else:
                ai_label = f"{part['short_name']} (AI)"
                conn.execute(
                    """
                    UPDATE room_participants
                    SET user_id = NULL, is_bot = 1, label = ?, bot_style = 'balanced'
                    WHERE room_id = ? AND team_id = ?
                    """,
                    (ai_label, room["id"], team_id),
                )
                msg = f"{removed_name} was removed by the host — {part['short_name']} is now AI Bot managed"
                rt = self.runtimes.get(room_code)
                if rt is not None:
                    rt.skipped_team_ids.discard(int(team_id))

        await self.broadcast_state(room_code, {"kind": "info", "message": msg})
        return {"ok": True, "message": msg, "team_id": team_id}

    async def set_ai_bidding(self, room_code: str, enabled: bool) -> dict[str, Any]:
        val = 1 if enabled else 0
        with db_session() as conn:
            room = conn.execute("SELECT id FROM rooms WHERE room_code = ?", (room_code,)).fetchone()
            if not room:
                return {"ok": False, "error": "Room not found"}
            conn.execute("UPDATE rooms SET ai_bidding_enabled = ? WHERE id = ?", (val, room["id"]))
        msg = "AI Team Bidding turned ON (Yes)" if enabled else "AI Team Bidding turned OFF (No — humans only)"
        await self.broadcast_state(room_code, {"kind": "info", "message": msg})
        return {"ok": True, "ai_bidding_enabled": bool(enabled), "message": msg}

    async def pause_auction(self, room_code: str) -> dict[str, Any]:
        with db_session() as conn:
            room = conn.execute("SELECT id, bid_timer_seconds FROM rooms WHERE room_code = ?", (room_code,)).fetchone()
            if not room:
                return {"ok": False, "error": "Room not found"}
            conn.execute("UPDATE rooms SET status = 'paused' WHERE id = ?", (room["id"],))
            rt = self._get_or_create_runtime(room_code, room["id"], int(room["bid_timer_seconds"]), "paused")
        async with rt.lock:
            if rt.phase == "bidding":
                rt.paused_remaining = max(3.0, rt.deadline_ts - time.time())
            elif rt.phase == "intro":
                rt.paused_remaining = float(rt.timer_seconds)
                rt.intro_until_ts = 0.0
            rt.phase = "paused"
            rt.hammer_text = "PAUSED"
        await self.broadcast_state(room_code, {"kind": "info", "message": "Auction paused by host"})
        return {"ok": True}

    async def resume_auction(self, room_code: str) -> dict[str, Any]:
        with db_session() as conn:
            room = conn.execute("SELECT id, bid_timer_seconds FROM rooms WHERE room_code = ?", (room_code,)).fetchone()
            if not room:
                return {"ok": False, "error": "Room not found"}
            conn.execute("UPDATE rooms SET status = 'live' WHERE id = ?", (room["id"],))
            rt = self._get_or_create_runtime(room_code, room["id"], int(room["bid_timer_seconds"]), "live")
        async with rt.lock:
            if rt.current_player_id is None:
                self._load_next_player_locked(rt)
            else:
                rt.phase = "bidding"
                rt.deadline_ts = time.time() + max(5.0, rt.paused_remaining or float(rt.timer_seconds))
                rt.hammer_text = ""
                rt.bot_next_check_ts = time.time() + random.uniform(1.0, 2.2)
        self.ensure_loop_running(room_code)
        await self.broadcast_state(room_code, {"kind": "info", "message": "Auction resumed"})
        return {"ok": True}

    async def force_hammer(self, room_code: str) -> dict[str, Any]:
        rt = self.runtimes.get(room_code)
        if not rt:
            return {"ok": False, "error": "Auction is not running"}
        event = None
        async with rt.lock:
            if rt.phase == "bidding" and rt.current_player_id is not None:
                event = self._finalize_current_player_locked(rt)
        if event:
            await self.broadcast_state(room_code, event)
            return {"ok": True}
        return {"ok": False, "error": "No active bidding round"}

    async def skip_player_for_team(self, room_code: str, team_id: int) -> dict[str, Any]:
        rt = self.runtimes.get(room_code)
        if not rt:
            return {"ok": False, "error": "Auction is not running"}
        event = None
        finalized = False
        async with rt.lock:
            if rt.phase != "bidding" or rt.current_player_id is None:
                return {"ok": False, "error": "No active bidding round to skip"}
            if rt.highest_team_id == team_id:
                return {"ok": False, "error": "You hold the highest bid — you cannot skip right now"}

            with db_session() as conn:
                part = conn.execute(
                    """
                    SELECT rp.team_id, t.short_name
                    FROM room_participants rp
                    JOIN teams t ON t.id = rp.team_id
                    WHERE rp.room_id = ? AND rp.team_id = ?
                    """,
                    (rt.room_id, team_id),
                ).fetchone()
                if not part:
                    return {"ok": False, "error": "Team not found in this room"}
                rt.skipped_team_ids.add(team_id)

                # Check if any other eligible team can still bid on this player
                player = conn.execute("SELECT base_price_cr FROM players WHERE id = ?", (rt.current_player_id,)).fetchone()
                room = conn.execute("SELECT max_players_per_team FROM rooms WHERE id = ?", (rt.room_id,)).fetchone()
                max_players = int(room["max_players_per_team"]) if room else 18
                next_bid = compute_next_bid(rt.current_bid_cr, float(player["base_price_cr"])) if player else 9999.0
                others = conn.execute(
                    "SELECT team_id, remaining_purse_cr, is_bot FROM room_participants WHERE room_id = ?",
                    (rt.room_id,),
                ).fetchall()
                any_active_other = False
                for o in others:
                    otid = int(o["team_id"])
                    if otid in rt.skipped_team_ids or otid == rt.highest_team_id:
                        continue
                    if float(o["remaining_purse_cr"]) < next_bid:
                        continue
                    cnt = conn.execute(
                        "SELECT COUNT(*) FROM room_players WHERE room_id = ? AND sold_to_team_id = ? AND status = 'sold'",
                        (rt.room_id, otid),
                    ).fetchone()[0]
                    if cnt >= max_players:
                        continue
                    if int(o["is_bot"]) == 1 and next_bid > rt.bot_max_prices.get(otid, 0.0):
                        continue
                    any_active_other = True
                    break

                if not any_active_other:
                    event = self._finalize_current_player_locked(rt)
                    finalized = True
                else:
                    event = {
                        "kind": "info",
                        "message": f"{part['short_name']} skipped this player",
                    }
        self.ensure_loop_running(room_code)
        await self.broadcast_state(room_code, event)
        return {"ok": True, "finalized": finalized, "skipped_team_ids": sorted(rt.skipped_team_ids)}

    async def start_accelerated_round(self, room_code: str) -> dict[str, Any]:
        with db_session() as conn:
            room = conn.execute("SELECT id, bid_timer_seconds FROM rooms WHERE room_code = ?", (room_code,)).fetchone()
            if not room:
                return {"ok": False, "error": "Room not found"}
            room_id = room["id"]
            unsold_count = conn.execute(
                "SELECT COUNT(*) FROM room_players WHERE room_id = ? AND status = 'unsold'",
                (room_id,),
            ).fetchone()[0]
            if unsold_count == 0:
                return {"ok": False, "error": "No unsold players remaining"}
            conn.execute(
                "UPDATE room_players SET status = 'pending', round_num = round_num + 1 WHERE room_id = ? AND status = 'unsold'",
                (room_id,),
            )
            conn.execute("UPDATE rooms SET status = 'live' WHERE id = ?", (room_id,))
            rt = self._get_or_create_runtime(room_code, room_id, int(room["bid_timer_seconds"]), "live")
        async with rt.lock:
            self._load_next_player_locked(rt)
        self.ensure_loop_running(room_code)
        await self.broadcast_state(room_code, {"kind": "info", "message": f"Accelerated round started with {unsold_count} unsold player(s)!"})
        return {"ok": True, "count": unsold_count}

    async def place_bid(self, room_code: str, team_id: int, is_bot: bool = False, custom_amount_cr: Optional[float] = None) -> dict[str, Any]:
        rt = self.runtimes.get(room_code)
        if not rt:
            return {"ok": False, "error": "Auction is not live"}
        event = None
        async with rt.lock:
            if rt.phase == "intro":
                return {"ok": False, "error": "Auctioneer welcome intro is playing — bidding starts right after!"}
            if rt.phase != "bidding" or rt.current_player_id is None:
                return {"ok": False, "error": "Bidding is not open right now"}
            if rt.highest_team_id == team_id:
                return {"ok": False, "error": "Your team already holds the highest bid"}
            if team_id in rt.skipped_team_ids:
                return {"ok": False, "error": "Your team skipped this player"}

            with db_session() as conn:
                room = conn.execute("SELECT max_players_per_team FROM rooms WHERE id = ?", (rt.room_id,)).fetchone()
                part = conn.execute(
                    """
                    SELECT rp.*, t.name AS team_name, t.short_name, t.primary_color, t.logo_url
                    FROM room_participants rp
                    JOIN teams t ON t.id = rp.team_id
                    WHERE rp.room_id = ? AND rp.team_id = ?
                    """,
                    (rt.room_id, team_id),
                ).fetchone()
                player = conn.execute(
                    """
                    SELECT p.id, p.name, p.base_price_cr, p.is_overseas, p.role, p.bowl_style,
                           rp.base_override_cr
                    FROM players p
                    JOIN room_players rp ON rp.player_id = p.id AND rp.room_id = ?
                    WHERE p.id = ?
                    """,
                    (rt.room_id, rt.current_player_id),
                ).fetchone()
                if not room or not part or not player:
                    return {"ok": False, "error": "Invalid team or player"}

                bought_count = conn.execute(
                    "SELECT COUNT(*) FROM room_players WHERE room_id = ? AND sold_to_team_id = ? AND status = 'sold'",
                    (rt.room_id, team_id),
                ).fetchone()[0]
                max_players = int(room["max_players_per_team"])
                if bought_count >= max_players:
                    return {"ok": False, "error": f"Squad limit reached ({max_players}/{max_players})"}

                if bool(player["is_overseas"]):
                    mode_max_os = get_mode_max_overseas(room["auction_type"])
                    if mode_max_os is not None:
                        os_count = conn.execute(
                            """
                            SELECT COUNT(*) FROM room_players rp
                            JOIN players p ON p.id = rp.player_id
                            WHERE rp.room_id = ? AND rp.sold_to_team_id = ? AND rp.status = 'sold' AND p.is_overseas = 1
                            """,
                            (rt.room_id, team_id),
                        ).fetchone()[0]
                        if os_count >= mode_max_os:
                            return {"ok": False, "error": f"Overseas limit reached ({mode_max_os}/{mode_max_os} OS)"}

                eff_base = float(player["base_override_cr"] if player["base_override_cr"] is not None else player["base_price_cr"])
                min_next = compute_next_bid(rt.current_bid_cr, eff_base)
                if custom_amount_cr is not None:
                    bid_amount = round(float(custom_amount_cr), 2)
                    if bid_amount < min_next:
                        return {"ok": False, "error": f"Bid must be at least ₹{min_next:.2f} Cr"}
                else:
                    bid_amount = min_next

                remaining = round(float(part["remaining_purse_cr"]), 2)
                if bid_amount > remaining:
                    return {"ok": False, "error": f"Insufficient purse (₹{remaining:.2f} Cr left)"}

                conn.execute(
                    "INSERT INTO bids (room_id, player_id, team_id, amount_cr, is_bot, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (rt.room_id, player["id"], team_id, bid_amount, 1 if is_bot else 0, now_ts()),
                )

                rt.current_bid_cr = bid_amount
                rt.highest_team_id = team_id
                rt.highest_team_short = part["short_name"]
                rt.highest_team_name = part["team_name"]
                rt.highest_is_bot = is_bot
                rt.deadline_ts = time.time() + float(rt.timer_seconds)
                rt.hammer_text = ""
                rt.bot_next_check_ts = time.time() + random.uniform(1.0, 2.3)

                bid_entry = {
                    "team_id": team_id,
                    "short_name": part["short_name"],
                    "team_name": part["team_name"],
                    "color": part["primary_color"],
                    "amount_cr": bid_amount,
                    "is_bot": is_bot,
                    "ts": now_ts(),
                }
                rt.recent_bids = ([bid_entry] + rt.recent_bids)[:8]
                rt.bid_count_current_player += 1
                is_big_bid = custom_amount_cr is not None and (bid_amount - min_next) >= 0.30
                is_war = rt.bid_count_current_player >= 5 or bid_amount >= eff_base * 2.5 or is_big_bid
                event = {
                    "kind": "bid",
                    "team_short": part["short_name"],
                    "team_name": part["team_name"],
                    "player_name": player["name"],
                    "amount_cr": bid_amount,
                    "is_bot": is_bot,
                    "is_big_bid": is_big_bid,
                    "bid_count": rt.bid_count_current_player,
                    "is_bidding_war": is_war,
                    "message": (
                        f"BIG BID! {part['short_name']} jumped to ₹{bid_amount:.2f} Cr"
                        if is_big_bid
                        else f"{part['short_name']} bid ₹{bid_amount:.2f} Cr"
                    ),
                }

        await self.broadcast_state(room_code, event)
        return {"ok": True, "amount_cr": rt.current_bid_cr}

    def _compute_bot_valuations(self, rt: ActiveAuctionRuntime, player_row: Any) -> dict[int, float]:
        valuations: dict[int, float] = {}
        with db_session() as conn:
            room = conn.execute("SELECT auction_type, max_players_per_team, bot_difficulty FROM rooms WHERE id = ?", (rt.room_id,)).fetchone()
            max_players = int(room["max_players_per_team"]) if room else 25
            mode_max_os = get_mode_max_overseas(room["auction_type"] if room else "mega")
            diff_key = str((room["bot_difficulty"] if room else "medium") or "medium").lower()
            diff = BOT_DIFFICULTIES.get(diff_key, BOT_DIFFICULTIES["medium"])
            bots = conn.execute(
                "SELECT * FROM room_participants WHERE room_id = ? AND is_bot = 1",
                (rt.room_id,),
            ).fetchall()
            if not bots:
                return valuations

            stats = json.loads(player_row["stats_json"] or "{}")
            rating = int(player_row["rating"] or 78)
            base = float(
                player_row["base_override_cr"]
                if ("base_override_cr" in player_row.keys() and player_row["base_override_cr"] is not None)
                else (player_row["base_price_cr"] or 0.5)
            )
            p_set = player_row["auction_set"]
            p_role = player_row["role"]
            p_bowl = player_row["bowl_style"]
            p_is_os = bool(player_row["is_overseas"])

            # Base fair value curve driven by rating & last-year stats
            rating_factor = max(0.0, (rating - 74) / 24.0)
            stat_bonus = 0.0
            runs = int(stats.get("runs") or 0)
            wickets = int(stats.get("wickets") or 0)
            sr = float(stats.get("sr") or 0.0)
            econ = float(stats.get("econ") or 0.0)
            if runs >= 450:
                stat_bonus += 2.2
            elif runs >= 280:
                stat_bonus += 1.0
            if sr >= 165 and runs >= 150:
                stat_bonus += 1.2
            if wickets >= 17:
                stat_bonus += 2.2
            elif wickets >= 11:
                stat_bonus += 1.0
            if 0 < econ <= 7.8 and wickets >= 6:
                stat_bonus += 1.0

            set_mult = {
                "2Cr": 1.38,
                "1.5Cr": 1.22,
                "Marquee": 1.45,
                "All": 1.16,
                "WK": 1.14,
                "Bat": 1.08,
                "Fast": 1.10,
                "Spin": 1.02,
            }.get(p_set, 1.0)
            if base >= 5.0:
                set_mult = max(set_mult, 1.45)

            base_fair = (base + (rating_factor ** 1.65) * 14.0 + stat_bonus) * set_mult * diff["val_mult"]

            for bot in bots:
                team_id = bot["team_id"]
                purse = float(bot["remaining_purse_cr"])
                squad_rows = conn.execute(
                    """
                    SELECT p.role, p.bowl_style, p.is_overseas
                    FROM room_players rp
                    JOIN players p ON p.id = rp.player_id
                    WHERE rp.room_id = ? AND rp.sold_to_team_id = ? AND rp.status = 'sold'
                    """,
                    (rt.room_id, team_id),
                ).fetchall()
                bought = len(squad_rows)
                slots_left = max_players - bought
                if slots_left <= 0 or purse < base:
                    continue
                os_count = sum(1 for sr_row in squad_rows if sr_row["is_overseas"])
                if p_is_os and mode_max_os is not None and os_count >= mode_max_os:
                    continue

                # Role balance need multiplier (prioritize required 1 WK & 5 BOWL+ALL!)
                role_counts = {"BAT": 0, "WK": 0, "ALL": 0, "FAST": 0, "SPIN": 0}
                bowl_all_cnt = 0
                for sr_row in squad_rows:
                    if sr_row["role"] in {"BOWL", "ALL"}:
                        bowl_all_cnt += 1
                    if sr_row["role"] == "BOWL":
                        role_counts[sr_row["bowl_style"] if sr_row["bowl_style"] in {"FAST", "SPIN"} else "FAST"] += 1
                    else:
                        role_counts[sr_row["role"]] = role_counts.get(sr_row["role"], 0) + 1

                need_mult = 1.0
                if p_role == "WK" and role_counts["WK"] < MIN_WK_PER_TEAM:
                    need_mult = 1.38
                elif p_role == "WK" and role_counts["WK"] >= 2:
                    need_mult = 0.72
                elif p_role in {"BOWL", "ALL"} and bowl_all_cnt < MIN_BOWL_ALL_PER_TEAM:
                    need_mult = 1.30 if slots_left <= (MIN_BOWL_ALL_PER_TEAM - bowl_all_cnt + 2) else 1.20
                elif p_role == "ALL" and role_counts["ALL"] < 2:
                    need_mult = 1.20
                elif p_role == "BAT" and role_counts["BAT"] < 3:
                    need_mult = 1.15
                elif p_role == "BOWL" and p_bowl == "FAST" and role_counts["FAST"] < 3:
                    need_mult = 1.18
                elif p_role == "BOWL" and p_bowl == "SPIN" and role_counts["SPIN"] < 2:
                    need_mult = 1.15

                style = bot["bot_style"] or "balanced"
                style_mult = diff["aggression"]
                if style == "aggressive":
                    style_mult *= 1.14
                elif style == "value":
                    style_mult *= 0.86
                elif style == "pace_hunter" and p_bowl == "FAST":
                    style_mult *= 1.20
                elif style == "allround_focus" and p_role == "ALL":
                    style_mult *= 1.20

                # Reserve money so bot can keep filling roster
                reserve_per_slot = 0.5 if slots_left > 1 else 0.0
                max_spendable = max(0.0, purse - (slots_left - 1) * reserve_per_slot)
                ratio_cap = 0.45 if (p_set == "Marquee" or base >= 5.0) else (0.30 if bought < 4 else 0.55)
                if max_spendable <= 10.0:
                    ratio_cap = 0.78
                cap = min(max_spendable, max(base, purse * ratio_cap))

                n_lo, n_hi = diff["noise"]
                noise = random.uniform(n_lo, n_hi)
                fair = base_fair * need_mult * style_mult * noise
                if random.random() < diff["pass_prob"] and base < 5.0 and rating < 86:
                    fair = base * random.uniform(0.7, 1.05)

                valuations[team_id] = round(min(cap, fair), 2)
        return valuations

    def _complete_auction_locked(self, conn: Any, rt: ActiveAuctionRuntime) -> None:
        rt.current_player_id = None
        rt.current_bid_cr = None
        rt.highest_team_id = None
        rt.highest_team_short = None
        rt.highest_team_name = None
        rt.highest_is_bot = False
        rt.phase = "completed"
        rt.hammer_text = "AUCTION COMPLETE"
        rt.recent_bids = []
        trade_until = now_ts() + TRADE_WINDOW_SECONDS
        conn.execute(
            "UPDATE rooms SET status = 'completed', trade_until_ts = COALESCE(trade_until_ts, ?) WHERE id = ?",
            (trade_until, rt.room_id),
        )
        # Auto-score with all 5 legend judges immediately so winner is declared!
        try:
            self._auto_score_judges_conn(conn, rt.room_id)
        except Exception:
            pass

    async def end_auction_now(self, room_code: str) -> dict[str, Any]:
        with db_session() as conn:
            room = conn.execute("SELECT id, bid_timer_seconds FROM rooms WHERE room_code = ?", (room_code,)).fetchone()
            if not room:
                return {"ok": False, "error": "Room not found"}
            rt = self._get_or_create_runtime(room_code, room["id"], int(room["bid_timer_seconds"]), "completed")
            async_needed = True
        if async_needed:
            async with rt.lock:
                with db_session() as conn:
                    self._complete_auction_locked(conn, rt)
        await self.broadcast_state(room_code, {"kind": "auction_end", "message": "Auction closed! 5-minute Trade Window is open & 5 Judges have scored all squads."})
        return {"ok": True}

    def _load_next_player_locked(self, rt: ActiveAuctionRuntime) -> bool:
        with db_session() as conn:
            # Auto-end immediately if EVERY participating team filled its squad!
            room = conn.execute("SELECT max_players_per_team FROM rooms WHERE id = ?", (rt.room_id,)).fetchone()
            max_pl = int(room["max_players_per_team"]) if room else 18
            parts = conn.execute("SELECT team_id FROM room_participants WHERE room_id = ?", (rt.room_id,)).fetchall()
            if parts:
                all_full = True
                for pr in parts:
                    cnt = conn.execute(
                        "SELECT COUNT(*) FROM room_players WHERE room_id = ? AND sold_to_team_id = ? AND status = 'sold'",
                        (rt.room_id, pr["team_id"]),
                    ).fetchone()[0]
                    if cnt < max_pl:
                        all_full = False
                        break
                if all_full:
                    self._complete_auction_locked(conn, rt)
                    return False

            nxt = conn.execute(
                """
                SELECT rp.player_id, rp.base_override_cr, rp.set_wave_label, p.*
                FROM room_players rp
                JOIN players p ON p.id = rp.player_id
                WHERE rp.room_id = ? AND rp.status = 'pending'
                ORDER BY rp.auction_order ASC
                LIMIT 1
                """,
                (rt.room_id,),
            ).fetchone()
            if not nxt:
                self._complete_auction_locked(conn, rt)
                return False

            conn.execute(
                "UPDATE room_players SET status = 'live' WHERE room_id = ? AND player_id = ?",
                (rt.room_id, nxt["player_id"]),
            )
            rt.current_player_id = int(nxt["player_id"])
            rt.current_bid_cr = None
            rt.highest_team_id = None
            rt.highest_team_short = None
            rt.highest_team_name = None
            rt.highest_is_bot = False
            rt.phase = "bidding"
            rt.hammer_text = ""
            rt.deadline_ts = time.time() + float(rt.timer_seconds)
            rt.bot_next_check_ts = time.time() + random.uniform(1.2, 2.5)
            rt.recent_bids = []
            rt.bid_count_current_player = 0
            rt.skipped_team_ids.clear()
            rt.bot_max_prices = self._compute_bot_valuations(rt, nxt)
            return True

    def _finalize_current_player_locked(self, rt: ActiveAuctionRuntime) -> dict[str, Any]:
        with db_session() as conn:
            player = conn.execute("SELECT name, base_price_cr FROM players WHERE id = ?", (rt.current_player_id,)).fetchone()
            p_name = player["name"] if player else "Player"

            if rt.highest_team_id is not None and rt.current_bid_cr is not None:
                price = round(float(rt.current_bid_cr), 2)
                team_id = rt.highest_team_id
                conn.execute(
                    """
                    UPDATE room_players
                    SET status = 'sold', sold_price_cr = ?, sold_to_team_id = ?
                    WHERE room_id = ? AND player_id = ?
                    """,
                    (price, team_id, rt.room_id, rt.current_player_id),
                )
                # Automatic purse deduction!
                conn.execute(
                    """
                    UPDATE room_participants
                    SET remaining_purse_cr = ROUND(MAX(0.0, remaining_purse_cr - ?), 2)
                    WHERE room_id = ? AND team_id = ?
                    """,
                    (price, rt.room_id, team_id),
                )
                rt.phase = "hammer_sold"
                rt.hammer_text = f"Sold to {rt.highest_team_short}"
                rt.hammer_until_ts = time.time() + 3.8
                return {
                    "kind": "sold",
                    "player_name": p_name,
                    "team_short": rt.highest_team_short,
                    "team_name": rt.highest_team_name,
                    "price_cr": price,
                    "message": f"Sold to {rt.highest_team_short} — {p_name} (₹{price:.2f} Cr)",
                }
            else:
                conn.execute(
                    "UPDATE room_players SET status = 'unsold' WHERE room_id = ? AND player_id = ?",
                    (rt.room_id, rt.current_player_id),
                )
                rt.phase = "hammer_unsold"
                rt.hammer_text = "UNSOLD"
                rt.hammer_until_ts = time.time() + 2.6
                return {
                    "kind": "unsold",
                    "player_name": p_name,
                    "message": f"UNSOLD — {p_name}",
                }

    async def _maybe_trigger_bot_bid(self, room_code: str, rt: ActiveAuctionRuntime) -> None:
        now = time.time()
        if rt.phase != "bidding" or rt.current_player_id is None:
            return
        if now < rt.bot_next_check_ts:
            return
        if (rt.deadline_ts - now) < 0.8:
            return

        candidate_team_id: Optional[int] = None
        async with rt.lock:
            if rt.phase != "bidding" or rt.current_player_id is None:
                return
            with db_session() as conn:
                player = conn.execute(
                    """
                    SELECT p.base_price_cr, p.is_overseas, rp.base_override_cr
                    FROM players p
                    JOIN room_players rp ON rp.player_id = p.id AND rp.room_id = ?
                    WHERE p.id = ?
                    """,
                    (rt.room_id, rt.current_player_id),
                ).fetchone()
                if not player:
                    return
                eff_base = float(player["base_override_cr"] if player["base_override_cr"] is not None else player["base_price_cr"])
                p_is_os = bool(player["is_overseas"])
                next_bid = compute_next_bid(rt.current_bid_cr, eff_base)
                room = conn.execute("SELECT auction_type, max_players_per_team, ai_bidding_enabled FROM rooms WHERE id = ?", (rt.room_id,)).fetchone()
                if room and not bool(room["ai_bidding_enabled"] if room["ai_bidding_enabled"] is not None else 1):
                    return
                max_players = int(room["max_players_per_team"]) if room else 25
                mode_max_os = get_mode_max_overseas(room["auction_type"] if room else "mega")
                eligible: list[int] = []
                bots = conn.execute(
                    "SELECT team_id, remaining_purse_cr FROM room_participants WHERE room_id = ? AND is_bot = 1",
                    (rt.room_id,),
                ).fetchall()
                for b in bots:
                    tid = int(b["team_id"])
                    if tid == rt.highest_team_id or tid in rt.skipped_team_ids:
                        continue
                    max_val = rt.bot_max_prices.get(tid, 0.0)
                    if next_bid > max_val:
                        rt.skipped_team_ids.add(tid)
                        continue
                    if float(b["remaining_purse_cr"]) < next_bid:
                        continue
                    cnt = conn.execute(
                        "SELECT COUNT(*) FROM room_players WHERE room_id = ? AND sold_to_team_id = ? AND status = 'sold'",
                        (rt.room_id, tid),
                    ).fetchone()[0]
                    if cnt >= max_players:
                        continue
                    if p_is_os and mode_max_os is not None:
                        os_cnt = conn.execute(
                            """
                            SELECT COUNT(*) FROM room_players rp
                            JOIN players p ON p.id = rp.player_id
                            WHERE rp.room_id = ? AND rp.sold_to_team_id = ? AND rp.status = 'sold' AND p.is_overseas = 1
                            """,
                            (rt.room_id, tid),
                        ).fetchone()[0]
                        if os_cnt >= mode_max_os:
                            rt.skipped_team_ids.add(tid)
                            continue
                    eligible.append(tid)

            if eligible:
                candidate_team_id = random.choice(eligible)
            else:
                rt.bot_next_check_ts = now + 1.5

        if candidate_team_id is not None:
            await self.place_bid(room_code, candidate_team_id, is_bot=True)

    async def advance_if_overdue(self, room_code: str) -> Optional[dict[str, Any]]:
        """Safety net: finalize overdue bidding or advance finished hammer phase even if loop lagged."""
        rt = self.runtimes.get(room_code)
        if not rt:
            return None
        now = time.time()
        event = None
        if rt.phase == "intro" and rt.intro_until_ts > 0 and now >= rt.intro_until_ts:
            async with rt.lock:
                if rt.phase == "intro" and time.time() >= rt.intro_until_ts:
                    rt.phase = "bidding"
                    rt.intro_until_ts = 0.0
                    rt.deadline_ts = time.time() + float(rt.timer_seconds)
                    rt.hammer_text = ""
                    rt.bot_next_check_ts = time.time() + random.uniform(1.0, 2.2)
                    event = {"kind": "next_player", "message": "Bidding begins now!"}
        elif rt.phase == "bidding" and rt.current_player_id is not None and rt.deadline_ts > 0 and now >= rt.deadline_ts:
            async with rt.lock:
                if rt.phase == "bidding" and rt.current_player_id is not None and time.time() >= rt.deadline_ts:
                    event = self._finalize_current_player_locked(rt)
        elif rt.phase in {"hammer_sold", "hammer_unsold"} and rt.hammer_until_ts > 0 and now >= rt.hammer_until_ts:
            async with rt.lock:
                if rt.phase in {"hammer_sold", "hammer_unsold"} and time.time() >= rt.hammer_until_ts:
                    loaded = self._load_next_player_locked(rt)
                    event = {"kind": "next_player"} if loaded else {"kind": "completed", "message": "Auction completed!"}
        if event:
            await self.broadcast_state(room_code, event)
        return event

    async def _room_loop(self, room_code: str) -> None:
        import logging
        logger = logging.getLogger("auction_with_ash.engine")
        try:
            while True:
                try:
                    rt = self.runtimes.get(room_code)
                    if not rt:
                        break
                    if rt.phase in {"completed", "lobby", "paused"}:
                        if rt.phase == "completed":
                            break
                        await asyncio.sleep(0.5)
                        continue

                    now = time.time()
                    if rt.phase == "intro":
                        if rt.intro_until_ts > 0 and now >= rt.intro_until_ts:
                            started = False
                            async with rt.lock:
                                if rt.phase == "intro" and time.time() >= rt.intro_until_ts:
                                    rt.phase = "bidding"
                                    rt.intro_until_ts = 0.0
                                    rt.deadline_ts = time.time() + float(rt.timer_seconds)
                                    rt.hammer_text = ""
                                    rt.bot_next_check_ts = time.time() + random.uniform(1.0, 2.2)
                                    started = True
                            if started:
                                await self.broadcast_state(room_code, {"kind": "next_player", "message": "Bidding begins now!"})
                        await asyncio.sleep(0.35)
                        continue

                    if rt.phase == "bidding":
                        if rt.current_player_id is None:
                            self._restore_live_runtime_from_db(rt)
                        remaining = rt.deadline_ts - now
                        if rt.deadline_ts > 0 and remaining <= 0:
                            event = None
                            async with rt.lock:
                                if rt.phase == "bidding" and rt.current_player_id is not None:
                                    event = self._finalize_current_player_locked(rt)
                            if event:
                                await self.broadcast_state(room_code, event)
                        else:
                            new_hammer = ""
                            once_at = min(5.5, max(2.2, float(rt.timer_seconds) * 0.48))
                            twice_at = min(2.5, max(1.1, float(rt.timer_seconds) * 0.24))
                            if remaining <= twice_at and rt.highest_team_id is not None:
                                new_hammer = "GOING TWICE..."
                            elif remaining <= once_at and rt.highest_team_id is not None:
                                new_hammer = "GOING ONCE..."
                            if new_hammer != rt.hammer_text:
                                rt.hammer_text = new_hammer
                                await self.broadcast_state(room_code)
                            await self._maybe_trigger_bot_bid(room_code, rt)

                    elif rt.phase in {"hammer_sold", "hammer_unsold"}:
                        if now >= rt.hammer_until_ts:
                            loaded = False
                            async with rt.lock:
                                if rt.phase in {"hammer_sold", "hammer_unsold"} and time.time() >= rt.hammer_until_ts:
                                    loaded = self._load_next_player_locked(rt)
                                else:
                                    loaded = None
                            if loaded is not None:
                                await self.broadcast_state(
                                    room_code,
                                    {"kind": "next_player"} if loaded else {"kind": "completed", "message": "Auction completed!"},
                                )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Auction loop error in room %s: %s", room_code, exc)
                await asyncio.sleep(0.35)
        except asyncio.CancelledError:
            pass

    def get_room_state(self, room_code: str) -> Optional[dict[str, Any]]:
        with db_session() as conn:
            room = conn.execute(
                """
                SELECT r.id, r.room_code, r.name, r.auction_type, r.max_players_per_team,
                       r.team_count, r.purse_override_cr, r.bid_timer_seconds,
                       r.host_user_id, r.status, r.created_at,
                       r.is_public, r.bot_difficulty, r.ai_bidding_enabled, r.trade_until_ts
                FROM rooms r
                WHERE r.room_code = ?
                """,
                (room_code,),
            ).fetchone()
            if not room:
                return None

            room_id = room["id"]
            rt = self._get_or_create_runtime(room_code, room_id, int(room["bid_timer_seconds"]), room["status"])

            # Load participants with team details and squad counts
            parts = conn.execute(
                """
                SELECT rp.team_id, rp.user_id, rp.is_bot, rp.label, rp.remaining_purse_cr,
                       rp.retention_spent_cr, rp.captain_player_id, rp.vice_captain_player_id,
                       t.name AS team_name, t.short_name, t.logo_url, t.primary_color, t.secondary_color, t.purse_cr AS initial_purse_cr
                FROM room_participants rp
                JOIN teams t ON t.id = rp.team_id
                WHERE rp.room_id = ?
                ORDER BY rp.is_bot ASC, t.id ASC
                """,
                (room_id,),
            ).fetchall()

            # Load lobby retentions per team
            ret_rows = conn.execute(
                """
                SELECT rr.team_id, rr.player_id, rr.slot_order, rr.salary_cr,
                       p.name, p.role, p.bowl_style, p.auction_set, p.photo_url, p.country
                FROM room_retentions rr
                JOIN players p ON p.id = rr.player_id
                WHERE rr.room_id = ?
                ORDER BY rr.team_id ASC, rr.slot_order ASC
                """,
                (room_id,),
            ).fetchall()
            retentions_by_team: dict[int, list[dict[str, Any]]] = {}
            all_retained_player_ids: list[int] = []
            for rr in ret_rows:
                all_retained_player_ids.append(int(rr["player_id"]))
                retentions_by_team.setdefault(int(rr["team_id"]), []).append({
                    "player_id": rr["player_id"],
                    "slot_order": rr["slot_order"],
                    "salary_cr": round(float(rr["salary_cr"]), 2),
                    "name": rr["name"],
                    "role": rr["role"],
                    "bowl_style": rr["bowl_style"],
                    "auction_set": rr["auction_set"],
                    "photo_url": rr["photo_url"] or "",
                    "country": rr["country"],
                })

            # Load all room_players joined with player & sold team
            rp_rows = conn.execute(
                """
                SELECT rp.player_id, rp.auction_order, rp.status, rp.sold_price_cr, rp.sold_to_team_id,
                       rp.round_num, rp.is_retained, rp.base_override_cr, rp.set_wave_label,
                       p.name, p.country, p.is_overseas, p.role, p.bowl_style, p.auction_set,
                       p.base_price_cr, p.rating, p.photo_url, p.last_year_team, p.stats_json,
                       t.short_name AS sold_team_short, t.name AS sold_team_name, t.primary_color AS sold_team_color, t.logo_url AS sold_team_logo
                FROM room_players rp
                JOIN players p ON p.id = rp.player_id
                LEFT JOIN teams t ON t.id = rp.sold_to_team_id
                WHERE rp.room_id = ?
                ORDER BY rp.auction_order ASC
                """,
                (room_id,),
            ).fetchall()

            squads_map: dict[int, list[dict[str, Any]]] = {}
            sold_players: list[dict[str, Any]] = []
            unsold_players: list[dict[str, Any]] = []
            pending_players: list[dict[str, Any]] = []
            current_player: Optional[dict[str, Any]] = None

            for row in rp_rows:
                try:
                    stats = json.loads(row["stats_json"] or "{}")
                except json.JSONDecodeError:
                    stats = {}
                eff_base = round(float(row["base_override_cr"] if row["base_override_cr"] is not None else row["base_price_cr"]), 2)
                strength = compute_player_strength(row["role"], row["bowl_style"], stats, row["name"])
                bat_pot, bowl_pot = compute_player_potentials(
                    row["role"], row["bowl_style"], stats, int(row["rating"] or 78), eff_base, row["name"]
                )
                p_obj = {
                    "id": row["player_id"],
                    "auction_order": row["auction_order"],
                    "name": row["name"],
                    "country": row["country"],
                    "is_overseas": bool(row["is_overseas"]),
                    "role": row["role"],
                    "bowl_style": row["bowl_style"],
                    "auction_set": row["auction_set"],
                    "set_wave_label": row["set_wave_label"] or row["auction_set"],
                    "base_price_cr": eff_base,
                    "photo_url": row["photo_url"] or "",
                    "last_year_team": row["last_year_team"] or "",
                    "stats": stats,
                    "strength": strength,
                    "bat_potential": bat_pot,
                    "bowl_potential": bowl_pot,
                    "rating": int(row["rating"] or 78),
                    "status": row["status"],
                    "round_num": row["round_num"],
                    "is_retained": bool(row["is_retained"]),
                    "sold_price_cr": round(float(row["sold_price_cr"]), 2) if row["sold_price_cr"] is not None else None,
                    "sold_to_team_id": row["sold_to_team_id"],
                    "sold_team_short": row["sold_team_short"],
                    "sold_team_name": row["sold_team_name"],
                    "sold_team_color": row["sold_team_color"],
                    "sold_team_logo": row["sold_team_logo"],
                }
                if row["status"] == "sold" and row["sold_to_team_id"] is not None:
                    squads_map.setdefault(row["sold_to_team_id"], []).append(p_obj)
                    if not p_obj["is_retained"]:
                        sold_players.append(p_obj)
                elif row["status"] == "unsold":
                    unsold_players.append(p_obj)
                elif row["status"] == "live":
                    current_player = p_obj
                else:
                    pending_players.append(p_obj)

            # Fallback if server restarted while room had a live player
            if rt.current_player_id is None and current_player is not None and room["status"] == "live":
                rt.current_player_id = current_player["id"]
                if rt.phase != "intro":
                    rt.phase = "bidding"
                    rt.deadline_ts = time.time() + float(rt.timer_seconds)
                need_db_restore = rt.phase != "intro"
            else:
                need_db_restore = (
                    room["status"] == "live"
                    and current_player is not None
                    and rt.highest_team_id is None
                    and rt.phase != "intro"
                )
            if need_db_restore and rt.current_player_id is not None:
                bid_rows = conn.execute(
                    """
                    SELECT b.team_id, b.amount_cr, b.is_bot, b.created_at,
                           t.short_name, t.name AS team_name, t.primary_color
                    FROM bids b
                    JOIN teams t ON t.id = b.team_id
                    WHERE b.room_id = ? AND b.player_id = ?
                    ORDER BY b.id DESC
                    LIMIT 8
                    """,
                    (room_id, rt.current_player_id),
                ).fetchall()
                if bid_rows:
                    top = bid_rows[0]
                    rt.current_bid_cr = round(float(top["amount_cr"]), 2)
                    rt.highest_team_id = int(top["team_id"])
                    rt.highest_team_short = top["short_name"]
                    rt.highest_team_name = top["team_name"]
                    rt.highest_is_bot = bool(top["is_bot"])
                    rt.recent_bids = [
                        {
                            "team_id": int(r["team_id"]),
                            "short_name": r["short_name"],
                            "team_name": r["team_name"],
                            "color": r["primary_color"],
                            "amount_cr": round(float(r["amount_cr"]), 2),
                            "is_bot": bool(r["is_bot"]),
                            "ts": int(r["created_at"]),
                        }
                        for r in bid_rows
                    ]
                    rt.bid_count_current_player = len(bid_rows)
            if current_player is None and rt.current_player_id is not None:
                for row in rp_rows:
                    if row["player_id"] == rt.current_player_id:
                        try:
                            stats = json.loads(row["stats_json"] or "{}")
                        except json.JSONDecodeError:
                            stats = {}
                        eff_base = round(float(row["base_override_cr"] if row["base_override_cr"] is not None else row["base_price_cr"]), 2)
                        current_player = {
                            "id": row["player_id"],
                            "name": row["name"],
                            "country": row["country"],
                            "is_overseas": bool(row["is_overseas"]),
                            "role": row["role"],
                            "bowl_style": row["bowl_style"],
                            "auction_set": row["auction_set"],
                            "set_wave_label": row["set_wave_label"] or row["auction_set"],
                            "base_price_cr": eff_base,
                            "photo_url": row["photo_url"] or "",
                            "last_year_team": row["last_year_team"] or "",
                            "stats": stats,
                            "strength": compute_player_strength(row["role"], row["bowl_style"], stats, row["name"]),
                            "status": row["status"],
                        }
                        break

            def _build_likely_xi(
                sq: list[dict[str, Any]], cap_id: Any, vc_id: Any, limit: int = 11, max_os_xi: Optional[int] = 4
            ) -> tuple[list[dict[str, Any]], Optional[dict[str, Any]]]:
                target_n = min(limit, len(sq))
                if not target_n:
                    return [], None
                ranked = sorted(
                    sq,
                    key=lambda x: (
                        1 if x["id"] == cap_id else 0,
                        1 if x["id"] == vc_id else 0,
                        float(x.get("rating") or 78),
                        float(x.get("sold_price_cr") or 0),
                    ),
                    reverse=True,
                )
                xi: list[dict[str, Any]] = []
                used: set[int] = set()
                os_in_xi = 0

                def _can_add(pl: dict[str, Any], enforce_os: bool = True) -> bool:
                    if pl["id"] in used or len(xi) >= target_n:
                        return False
                    if enforce_os and max_os_xi is not None and pl.get("is_overseas") and os_in_xi >= max_os_xi:
                        return False
                    return True

                def _add(pl: dict[str, Any]) -> None:
                    nonlocal os_in_xi
                    xi.append(pl)
                    used.add(pl["id"])
                    if pl.get("is_overseas"):
                        os_in_xi += 1

                # 1) Include Captain & Vice-Captain first
                for leader_id in (cap_id, vc_id):
                    if not leader_id:
                        continue
                    for pl in ranked:
                        if pl["id"] == leader_id and _can_add(pl, enforce_os=False):
                            _add(pl)
                            break

                # 2) Guarantee at least 1 Wicketkeeper (OS-safe first)
                if not any(x["role"] == "WK" for x in xi):
                    picked_wk = False
                    for pl in ranked:
                        if pl["role"] == "WK" and _can_add(pl, enforce_os=True):
                            _add(pl); picked_wk = True; break
                    if not picked_wk:
                        for pl in ranked:
                            if pl["role"] == "WK" and _can_add(pl, enforce_os=False):
                                _add(pl); break

                # 3) Balance bowling options: up to 5 BOWL/ALL (prefer 1 FAST + 1 SPIN when available)
                ba_target = min(5, target_n)
                ba_cnt = sum(1 for x in xi if x["role"] in {"BOWL", "ALL"})
                if target_n >= 7 and ba_cnt < ba_target:
                    for style in ("FAST", "SPIN"):
                        if not any(x["role"] in {"BOWL", "ALL"} and x.get("bowl_style") == style for x in xi):
                            for pl in ranked:
                                if pl["role"] in {"BOWL", "ALL"} and pl.get("bowl_style") == style and _can_add(pl, enforce_os=True):
                                    _add(pl); ba_cnt += 1; break
                for pl in ranked:
                    if ba_cnt >= ba_target or len(xi) >= target_n:
                        break
                    if pl["role"] in {"BOWL", "ALL"} and _can_add(pl, enforce_os=True):
                        _add(pl); ba_cnt += 1

                # 4) Fill remaining slots respecting overseas limit
                for pl in ranked:
                    if len(xi) >= target_n:
                        break
                    if _can_add(pl, enforce_os=True):
                        _add(pl)

                # 5) Only if squad lacks enough Indian players, allow extra OS to finish XI
                for pl in ranked:
                    if len(xi) >= target_n:
                        break
                    if _can_add(pl, enforce_os=False):
                        _add(pl)

                # 6) Pick +1 Impact Player from unused squad (prefer Indian if XI hit OS limit)
                impact_pl: Optional[dict[str, Any]] = None
                remaining = [pl for pl in ranked if pl["id"] not in used]
                if remaining:
                    if max_os_xi is not None and os_in_xi >= max_os_xi:
                        ind_rem = [pl for pl in remaining if not pl.get("is_overseas")]
                        impact_pl = ind_rem[0] if ind_rem else remaining[0]
                    else:
                        impact_pl = remaining[0]

                return xi, impact_pl

            def _strip_rating(pl: dict[str, Any]) -> dict[str, Any]:
                return {k: v for k, v in pl.items() if k != "rating"}

            teams_state: list[dict[str, Any]] = []
            max_players = int(room["max_players_per_team"])
            mode_max_os = get_mode_max_overseas(room["auction_type"])
            is_completed = room["status"] == "completed"
            for p in parts:
                tid = p["team_id"]
                raw_squad = list(squads_map.get(tid, []))
                # After auction ends, show squads sorted High Price -> Low Price!
                if is_completed:
                    raw_squad.sort(key=lambda x: float(x.get("sold_price_cr") or 0.0), reverse=True)
                ret_list = retentions_by_team.get(tid, [])
                spent = round(sum(float(x["sold_price_cr"] or 0.0) for x in raw_squad if not x.get("is_retained")), 2)
                ret_spent = round(float(p["retention_spent_cr"] or 0.0), 2)
                base_purse = float(room["purse_override_cr"]) if room["purse_override_cr"] else float(p["initial_purse_cr"])
                wk_cnt = sum(1 for x in raw_squad if x["role"] == "WK")
                bat_cnt = sum(1 for x in raw_squad if x["role"] == "BAT")
                all_cnt = sum(1 for x in raw_squad if x["role"] == "ALL")
                bowl_cnt = sum(1 for x in raw_squad if x["role"] == "BOWL")
                fast_cnt = sum(1 for x in raw_squad if x["role"] in {"BOWL", "ALL"} and x["bowl_style"] == "FAST")
                spin_cnt = sum(1 for x in raw_squad if x["role"] in {"BOWL", "ALL"} and x["bowl_style"] == "SPIN")
                bowl_all_cnt = bowl_cnt + all_cnt
                os_cnt = sum(1 for x in raw_squad if x["is_overseas"])

                # Team Weakness Analyzer
                weaknesses: list[str] = []
                if wk_cnt < MIN_WK_PER_TEAM:
                    weaknesses.append(f"Missing Wicketkeeper (need min {MIN_WK_PER_TEAM} WK)")
                if bowl_all_cnt < MIN_BOWL_ALL_PER_TEAM:
                    weaknesses.append(f"Short on Bowling options ({bowl_all_cnt}/{MIN_BOWL_ALL_PER_TEAM} BOWL+ALL)")
                if max_players >= 11 and bat_cnt < MIN_BAT_RECOMMENDED:
                    weaknesses.append(f"Thin Batting depth ({bat_cnt}/{MIN_BAT_RECOMMENDED} BAT)")
                if max_players >= 11 and all_cnt < 2:
                    weaknesses.append(f"Needs more All-Rounders ({all_cnt}/2)")
                if fast_cnt < 2 and max_players >= 10:
                    weaknesses.append("Low pace attack (<2 fast options)")
                if spin_cnt < 1 and max_players >= 7:
                    weaknesses.append("No specialist spin option")
                if mode_max_os is not None and os_cnt >= mode_max_os:
                    weaknesses.append(f"Overseas quota full ({os_cnt}/{mode_max_os} OS)")

                xi_os_limit = None if mode_max_os is None else min(4, mode_max_os)
                xi_raw, imp_raw = _build_likely_xi(
                    raw_squad, p["captain_player_id"], p["vice_captain_player_id"], min(11, max_players), xi_os_limit
                )
                xi_os_cnt = sum(1 for x in xi_raw if x["is_overseas"])
                teams_state.append({
                    "team_id": tid,
                    "user_id": p["user_id"],
                    "is_bot": bool(p["is_bot"]),
                    "label": p["label"],
                    "name": p["team_name"],
                    "short_name": p["short_name"],
                    "logo_url": p["logo_url"] or "",
                    "primary_color": p["primary_color"],
                    "secondary_color": p["secondary_color"],
                    "initial_purse_cr": round(base_purse, 2),
                    "retention_spent_cr": ret_spent,
                    "remaining_purse_cr": round(float(p["remaining_purse_cr"]), 2),
                    "spent_cr": spent,
                    "squad_count": len(raw_squad),
                    "max_players": max_players,
                    "overseas_count": os_cnt,
                    "max_overseas": mode_max_os,
                    "wk_count": wk_cnt,
                    "bat_count": bat_cnt,
                    "all_count": all_cnt,
                    "bowl_count": bowl_cnt,
                    "bowl_all_count": bowl_all_cnt,
                    "fast_count": fast_cnt,
                    "spin_count": spin_cnt,
                    "needs_wk": wk_cnt < MIN_WK_PER_TEAM,
                    "needs_bowl": bowl_all_cnt < MIN_BOWL_ALL_PER_TEAM,
                    "weaknesses": weaknesses,
                    "likely_xi": [_strip_rating(x) for x in xi_raw],
                    "xi_overseas_count": xi_os_cnt,
                    "xi_max_overseas": xi_os_limit,
                    "impact_player": _strip_rating(imp_raw) if imp_raw else None,
                    "captain_player_id": p["captain_player_id"],
                    "vice_captain_player_id": p["vice_captain_player_id"],
                    "retentions": ret_list,
                    "squad": [_strip_rating(x) for x in raw_squad],
                })

            # Set progress counts (skip retained players)
            set_counts: dict[str, dict[str, int]] = {}
            for sc in SET_ORDER:
                set_counts[sc] = {"total": 0, "done": 0, "pending": 0}
            for row in rp_rows:
                if row["is_retained"]:
                    continue
                sc = row["auction_set"]
                if sc not in set_counts:
                    set_counts[sc] = {"total": 0, "done": 0, "pending": 0}
                set_counts[sc]["total"] += 1
                if row["status"] in {"sold", "unsold"}:
                    set_counts[sc]["done"] += 1
                else:
                    set_counts[sc]["pending"] += 1

            # Also expose available franchise options for lobby joiners
            all_active_teams = conn.execute(
                "SELECT id, name, short_name, logo_url, primary_color, purse_cr FROM teams WHERE is_active = 1 ORDER BY id ASC"
            ).fetchall()
            taken_ids = {t["team_id"] for t in teams_state}
            open_teams = [
                {
                    "id": t["id"],
                    "name": t["name"],
                    "short_name": t["short_name"],
                    "logo_url": t["logo_url"] or "",
                    "primary_color": t["primary_color"],
                    "purse_cr": round(float(room["purse_override_cr"]) if room["purse_override_cr"] else float(t["purse_cr"]), 2),
                }
                for t in all_active_teams
                if t["id"] not in taken_ids
            ]

            next_bid = None
            bid_step = None
            is_bidding_war = False
            if current_player and rt.phase == "bidding":
                next_bid = compute_next_bid(rt.current_bid_cr, current_player["base_price_cr"])
                if rt.current_bid_cr is not None:
                    bid_step = bid_step_for(rt.current_bid_cr)
                    is_bidding_war = rt.bid_count_current_player >= 5 or rt.current_bid_cr >= current_player["base_price_cr"] * 2.5

            time_left = 0.0
            intro_seconds_left = 0
            if rt.phase == "intro":
                intro_seconds_left = max(0, int((rt.intro_until_ts - time.time()) + 0.999))
                time_left = float(intro_seconds_left)
            elif rt.phase == "bidding":
                time_left = max(0.0, round(rt.deadline_ts - time.time(), 1))
            elif rt.phase == "paused":
                time_left = max(0.0, round(rt.paused_remaining, 1))

            judging = self._build_judging_summary(conn, room_id, room, teams_state)
            mode_cfg = AUCTION_MODES.get(room["auction_type"], AUCTION_MODES["mega"])
            slabs = mode_cfg["retention_slabs"]
            retention_rules = {
                "allow_retentions": mode_cfg["allow_retentions"],
                "max_retentions": len(slabs),
                "fixed_slabs": slabs,
                "retained_player_ids": all_retained_player_ids,
            }

            # Trade window info (5-min post-auction trade window)
            trade_until = int(room["trade_until_ts"] or 0)
            trade_secs_left = max(0, trade_until - now_ts()) if (is_completed and trade_until) else 0
            trade_rows = conn.execute(
                "SELECT id, from_team_id, to_team_id, cash_cr, summary, created_at FROM room_trades WHERE room_id = ? ORDER BY id DESC LIMIT 20",
                (room_id,),
            ).fetchall()
            trades_list = [
                {
                    "id": tr["id"],
                    "from_team_id": tr["from_team_id"],
                    "to_team_id": tr["to_team_id"],
                    "cash_cr": round(float(tr["cash_cr"] or 0.0), 2),
                    "summary": tr["summary"],
                    "created_at": tr["created_at"],
                }
                for tr in trade_rows
            ]

            sold_sorted_recent = [_strip_rating(x) for x in sorted(sold_players, key=lambda x: x["auction_order"], reverse=True)]
            biggest_buys = [_strip_rating(x) for x in sorted(sold_players, key=lambda x: float(x.get("sold_price_cr") or 0.0), reverse=True)[:10]]

            return {
                "room": {
                    "room_code": room["room_code"],
                    "name": room["name"],
                    "auction_type": room["auction_type"],
                    "mode_label": mode_cfg["label"],
                    "min_players_per_team": mode_cfg["min_players"],
                    "max_players_per_team": max_players,
                    "max_overseas": mode_max_os,
                    "pool_size": mode_cfg.get("pool_size", len(rp_rows)),
                    "team_count": int(room["team_count"]),
                    "purse_override_cr": round(float(room["purse_override_cr"]), 2) if room["purse_override_cr"] else None,
                    "bid_timer_seconds": int(room["bid_timer_seconds"]),
                    "host_user_id": room["host_user_id"],
                    "status": room["status"],
                    "is_public": bool(room["is_public"] or 0),
                    "bot_difficulty": room["bot_difficulty"] or "medium",
                    "ai_bidding_enabled": bool(room["ai_bidding_enabled"] if room["ai_bidding_enabled"] is not None else 1),
                },
                "rules_summary": {
                    "min_wk": MIN_WK_PER_TEAM,
                    "min_bowl_all": MIN_BOWL_ALL_PER_TEAM,
                    "max_os": mode_max_os,
                },
                "trade_window": {
                    "active": trade_secs_left > 0,
                    "seconds_left": trade_secs_left,
                    "until_ts": trade_until,
                    "trades": trades_list,
                },
                "phase": rt.phase,
                "hammer_text": rt.hammer_text,
                "time_left": time_left,
                "intro_seconds_left": intro_seconds_left,
                "server_ts": time.time(),
                "current_player": _strip_rating(current_player) if current_player else None,
                "current_bid_cr": round(float(rt.current_bid_cr), 2) if rt.current_bid_cr is not None else None,
                "next_bid_cr": next_bid,
                "bid_step_cr": bid_step,
                "bid_count": rt.bid_count_current_player,
                "is_bidding_war": is_bidding_war,
                "highest_team_id": rt.highest_team_id,
                "highest_team_short": rt.highest_team_short,
                "highest_team_name": rt.highest_team_name,
                "highest_is_bot": rt.highest_is_bot,
                "skipped_team_ids": sorted(rt.skipped_team_ids),
                "recent_bids": rt.recent_bids,
                "teams": teams_state,
                "open_teams": open_teams,
                "sold_players": sold_sorted_recent,
                "sold_history": sold_sorted_recent[:20],
                "biggest_buys": biggest_buys,
                "unsold_players": [_strip_rating(x) for x in unsold_players],
                "pending_preview": [_strip_rating(x) for x in pending_players[:30]],
                "upcoming_players": [_strip_rating(x) for x in pending_players],
                "counts": {
                    "total_players": len(rp_rows),
                    "sold": len(sold_players),
                    "unsold": len(unsold_players),
                    "pending": len(pending_players),
                    "humans": sum(1 for t in teams_state if not t["is_bot"]),
                    "bots": sum(1 for t in teams_state if t["is_bot"]),
                    "retained": len(all_retained_player_ids),
                },
                "set_progress": set_counts,
                "retention_rules": retention_rules,
                "judging": judging,
            }

    # ---- 5 Legend Judges System (Aakash Chopra, ABD, Suresh Raina, Irfan Pathan, Sachin Tendulkar) ----
    def _ensure_judges(self, conn: Any, room_id: int) -> list[dict[str, Any]]:
        ts = now_ts()
        for idx, name, focus in JUDGES_DEFAULT:
            conn.execute(
                """
                INSERT INTO room_judges (room_id, judge_index, judge_name, judge_focus, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(room_id, judge_index) DO UPDATE SET
                    judge_name = CASE
                        WHEN room_judges.judge_name LIKE 'Judge %' THEN excluded.judge_name
                        ELSE room_judges.judge_name
                    END,
                    judge_focus = CASE
                        WHEN room_judges.judge_name LIKE 'Judge %' THEN excluded.judge_focus
                        ELSE room_judges.judge_focus
                    END
                """,
                (room_id, idx, name, focus, ts),
            )
        rows = conn.execute(
            "SELECT judge_index, judge_name, judge_focus FROM room_judges WHERE room_id = ? ORDER BY judge_index ASC",
            (room_id,),
        ).fetchall()
        return [{"judge_index": r["judge_index"], "judge_name": r["judge_name"], "judge_focus": r["judge_focus"]} for r in rows]

    def _build_judging_summary(self, conn: Any, room_id: int, room: Any, teams_state: list[dict[str, Any]]) -> dict[str, Any]:
        judges = self._ensure_judges(conn, room_id)
        mode_cfg = AUCTION_MODES.get(room["auction_type"], AUCTION_MODES["mega"])
        max_total = int(mode_cfg["judge_max_total"])
        max_others_cap = int(mode_cfg["judge_max_others"])

        score_rows = conn.execute(
            """
            SELECT judge_index, team_id, player_id, role_tag, points, max_points
            FROM judge_scores
            WHERE room_id = ?
            """,
            (room_id,),
        ).fetchall()

        # map: team_id -> judge_index -> player_id -> dict
        by_team: dict[int, dict[int, dict[int, dict[str, Any]]]] = {}
        for sr in score_rows:
            by_team.setdefault(sr["team_id"], {}).setdefault(sr["judge_index"], {})[sr["player_id"]] = {
                "role_tag": sr["role_tag"],
                "points": round(float(sr["points"]), 1),
                "max_points": round(float(sr["max_points"]), 1),
            }

        leaderboard: list[dict[str, Any]] = []
        has_any_scores = len(score_rows) > 0

        for t in teams_state:
            tid = t["team_id"]
            judge_totals: dict[int, float] = {}
            team_player_scores: dict[int, dict[str, Any]] = {}
            scored_j_totals: list[float] = []

            for j in judges:
                jidx = j["judge_index"]
                pmap = by_team.get(tid, {}).get(jidx, {})
                if pmap:
                    # Cap total cleanly at max_total (Mega 200, Mini 170, Playing 11 140, Playing 5 80)
                    cap_pts = sum(v["points"] for v in pmap.values() if v["role_tag"] == "C")
                    vc_pts = sum(v["points"] for v in pmap.values() if v["role_tag"] == "VC")
                    other_pts = sorted((v["points"] for v in pmap.values() if v["role_tag"] not in {"C", "VC"}), reverse=True)
                    max_others = max_others_cap
                    total_j = round(min(float(max_total), cap_pts + vc_pts + sum(other_pts[:max_others])), 1)
                    judge_totals[jidx] = total_j
                    scored_j_totals.append(total_j)
                else:
                    judge_totals[jidx] = 0.0

            # Build per-player merged table
            for pl in t["squad"]:
                pid = pl["id"]
                role_tag = "C" if pid == t["captain_player_id"] else ("VC" if pid == t["vice_captain_player_id"] else "P")
                max_pts = 30 if role_tag == "C" else (20 if role_tag == "VC" else 10)
                j_pts = {}
                for j in judges:
                    jidx = j["judge_index"]
                    entry = by_team.get(tid, {}).get(jidx, {}).get(pid)
                    j_pts[str(jidx)] = round(float(entry["points"]), 1) if entry else 0.0
                vals = [v for v in j_pts.values() if v > 0]
                avg_p = round(sum(vals) / len(vals), 1) if vals else 0.0
                team_player_scores[str(pid)] = {
                    "role_tag": role_tag,
                    "max_points": max_pts,
                    "judges": j_pts,
                    "avg_points": avg_p,
                }

            final_score = round(sum(scored_j_totals) / len(scored_j_totals), 1) if scored_j_totals else 0.0
            final_score_int = int(round(final_score))
            leaderboard.append({
                "team_id": tid,
                "short_name": t["short_name"],
                "name": t["name"],
                "logo_url": t["logo_url"],
                "label": t["label"],
                "is_bot": t["is_bot"],
                "squad_count": t["squad_count"],
                "captain_player_id": t["captain_player_id"],
                "vice_captain_player_id": t["vice_captain_player_id"],
                "judge_totals": {str(k): v for k, v in judge_totals.items()},
                "final_score": final_score,
                "final_score_display": final_score_int,
                "max_total": max_total,
                "player_scores": team_player_scores,
            })

        leaderboard.sort(key=lambda x: (x["final_score"], x["squad_count"]), reverse=True)
        for rank, item in enumerate(leaderboard, start=1):
            item["rank"] = rank

        winner = leaderboard[0] if has_any_scores and leaderboard and leaderboard[0]["final_score"] > 0 else None
        return {
            "max_total": max_total,
            "rules": {"captain": 30, "vice_captain": 20, "other": 10},
            "judges": judges,
            "has_scores": has_any_scores,
            "leaderboard": leaderboard,
            "winner": winner,
        }

    async def set_team_leadership(
        self, room_code: str, team_id: int, captain_player_id: Optional[int], vice_captain_player_id: Optional[int]
    ) -> dict[str, Any]:
        if captain_player_id and vice_captain_player_id and captain_player_id == vice_captain_player_id:
            return {"ok": False, "error": "Captain and Vice-Captain must be different players"}
        with db_session() as conn:
            room = conn.execute("SELECT id FROM rooms WHERE room_code = ?", (room_code,)).fetchone()
            if not room:
                return {"ok": False, "error": "Room not found"}
            room_id = room["id"]
            for pid in (captain_player_id, vice_captain_player_id):
                if pid is not None:
                    owns = conn.execute(
                        "SELECT 1 FROM room_players WHERE room_id = ? AND sold_to_team_id = ? AND player_id = ? AND status = 'sold'",
                        (room_id, team_id, pid),
                    ).fetchone()
                    if not owns:
                        return {"ok": False, "error": "Selected player is not in this team's squad"}
            conn.execute(
                """
                UPDATE room_participants
                SET captain_player_id = ?, vice_captain_player_id = ?
                WHERE room_id = ? AND team_id = ?
                """,
                (captain_player_id, vice_captain_player_id, room_id, team_id),
            )
            # Re-tag existing judge scores if any, scaling proportionally when C/VC changes
            conn.execute("DELETE FROM judge_scores WHERE room_id = ? AND team_id = ?", (room_id, team_id))
        await self.broadcast_state(room_code, {"kind": "info", "message": "Captain / Vice-Captain updated"})
        return {"ok": True}

    def _auto_score_judges_conn(self, conn: Any, room_id: int) -> int:
        judges = self._ensure_judges(conn, room_id)
        parts = conn.execute(
            "SELECT team_id, captain_player_id, vice_captain_player_id FROM room_participants WHERE room_id = ?",
            (room_id,),
        ).fetchall()
        ts = now_ts()
        scored_teams = 0

        for part in parts:
            tid = part["team_id"]
            squad = conn.execute(
                """
                SELECT p.id, p.name, p.role, p.bowl_style, p.rating, p.stats_json, rp.sold_price_cr
                FROM room_players rp
                JOIN players p ON p.id = rp.player_id
                WHERE rp.room_id = ? AND rp.sold_to_team_id = ? AND rp.status = 'sold'
                ORDER BY p.rating DESC, rp.sold_price_cr DESC
                """,
                (room_id, tid),
            ).fetchall()
            if not squad:
                continue
            scored_teams += 1

            # Auto-assign C / VC if user or AI bot hasn't picked yet
            cap_id = part["captain_player_id"]
            vc_id = part["vice_captain_player_id"]
            squad_ids = {p["id"] for p in squad}
            if cap_id not in squad_ids:
                cap_id = squad[0]["id"]
            if vc_id not in squad_ids or vc_id == cap_id:
                vc_id = squad[1]["id"] if len(squad) > 1 else None
            conn.execute(
                "UPDATE room_participants SET captain_player_id = ?, vice_captain_player_id = ? WHERE room_id = ? AND team_id = ?",
                (cap_id, vc_id, room_id, tid),
            )

            for j in judges:
                jidx = j["judge_index"]
                for pl in squad:
                    pid = pl["id"]
                    try:
                        stats = json.loads(pl["stats_json"] or "{}")
                    except json.JSONDecodeError:
                        stats = {}
                    rating = float(pl["rating"] or 80)
                    runs = float(stats.get("runs") or 0)
                    avg = float(stats.get("avg") or 0)
                    sr = float(stats.get("sr") or 0)
                    wkts = float(stats.get("wickets") or 0)
                    econ = float(stats.get("econ") or 0)

                    # Normalized quality 0.45 .. 0.99 per legend judge personality
                    q = (rating - 55.0) / 46.0
                    if jidx == 1:  # Aakash Chopra — Strategy Expert
                        q += (0.08 if avg >= 34 else 0.0) + (0.07 if 0 < econ <= 8.2 else 0.0) + (0.06 if pl["role"] in {"ALL", "WK"} else 0.0)
                    elif jidx == 2:  # AB de Villiers (ABD) — Squad Expert (360° power & versatility)
                        q += (0.10 if sr >= 152 else 0.0) + (0.08 if runs >= 380 else 0.0) + (0.06 if pl["role"] == "ALL" else 0.0)
                    elif jidx == 3:  # Suresh Raina — Management Expert (leadership & team vibe)
                        q += (0.09 if pl["role"] in {"ALL", "WK"} else 0.0) + (0.07 if runs >= 280 or wkts >= 12 else 0.0)
                    elif jidx == 4:  # Irfan Pathan — Bowling Coach (pace, spin & death overs)
                        q += (0.11 if pl["role"] in {"BOWL", "ALL"} and wkts >= 12 else 0.0) + (0.09 if 0 < econ <= 8.3 else 0.0) + (0.05 if pl["bowl_style"] in {"FAST", "SPIN"} else 0.0)
                    else:  # Sachin Tendulkar — Batting Coach (consistency & big-match batting)
                        q += (0.11 if runs >= 350 else 0.0) + (0.09 if avg >= 35 else 0.0) + (0.05 if pl["role"] in {"BAT", "WK"} else 0.0)
                    q += random.uniform(-0.07, 0.06)
                    q = max(0.45, min(0.99, q))

                    if pid == cap_id:
                        role_tag, max_pts = "C", 30.0
                    elif pid == vc_id:
                        role_tag, max_pts = "VC", 20.0
                    else:
                        role_tag, max_pts = "P", 10.0

                    pts = round(max(1.0, min(max_pts, q * max_pts)), 1)
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO judge_scores
                        (room_id, judge_index, team_id, player_id, role_tag, points, max_points, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (room_id, jidx, tid, pid, role_tag, pts, max_pts, ts),
                    )
        return scored_teams

    async def auto_score_judges(self, room_code: str) -> dict[str, Any]:
        with db_session() as conn:
            room = conn.execute("SELECT id FROM rooms WHERE room_code = ?", (room_code,)).fetchone()
            if not room:
                return {"ok": False, "error": "Room not found"}
            scored_teams = self._auto_score_judges_conn(conn, int(room["id"]))

        if scored_teams == 0:
            return {"ok": False, "error": "No teams have bought players yet"}
        await self.broadcast_state(room_code, {"kind": "info", "message": "All 5 Legend Judges evaluated every squad!"})
        return {"ok": True, "teams_scored": scored_teams}

    async def save_judge_player_score(
        self, room_code: str, judge_index: int, team_id: int, player_id: int, points: float
    ) -> dict[str, Any]:
        if judge_index not in {1, 2, 3, 4, 5}:
            return {"ok": False, "error": "Judge must be 1 to 5"}
        with db_session() as conn:
            room = conn.execute("SELECT id FROM rooms WHERE room_code = ?", (room_code,)).fetchone()
            if not room:
                return {"ok": False, "error": "Room not found"}
            room_id = room["id"]
            part = conn.execute(
                "SELECT captain_player_id, vice_captain_player_id FROM room_participants WHERE room_id = ? AND team_id = ?",
                (room_id, team_id),
            ).fetchone()
            if not part:
                return {"ok": False, "error": "Team not found in this room"}
            owns = conn.execute(
                "SELECT 1 FROM room_players WHERE room_id = ? AND sold_to_team_id = ? AND player_id = ? AND status = 'sold'",
                (room_id, team_id, player_id),
            ).fetchone()
            if not owns:
                return {"ok": False, "error": "Player not in this team's squad"}
            role_tag = "C" if player_id == part["captain_player_id"] else ("VC" if player_id == part["vice_captain_player_id"] else "P")
            max_pts = 30.0 if role_tag == "C" else (20.0 if role_tag == "VC" else 10.0)
            clamped = round(max(0.0, min(max_pts, float(points))), 1)
            conn.execute(
                """
                INSERT OR REPLACE INTO judge_scores
                (room_id, judge_index, team_id, player_id, role_tag, points, max_points, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (room_id, judge_index, team_id, player_id, role_tag, clamped, max_pts, now_ts()),
            )
        await self.broadcast_state(room_code)
        return {"ok": True, "points": clamped, "max_points": max_pts}

    async def rename_judge(self, room_code: str, judge_index: int, judge_name: str) -> dict[str, Any]:
        return {"ok": False, "error": "Judge names are locked and cannot be edited"}

    async def execute_trade(
        self,
        room_code: str,
        actor_team_id: Optional[int],
        is_host: bool,
        from_team_id: int,
        to_team_id: int,
        player_given_id: Optional[int] = None,
        player_received_id: Optional[int] = None,
        cash_cr: float = 0.0,
        cash_direction: str = "to_to_from",
        deal_mode: str = "notebook",
    ) -> dict[str, Any]:
        if from_team_id == to_team_id:
            return {"ok": False, "error": "Choose two different teams to trade"}
        if not player_given_id and not player_received_id:
            return {"ok": False, "error": "Select at least one player to trade"}
        if not is_host and actor_team_id != from_team_id:
            return {"ok": False, "error": "You can only propose trades from your own team"}
        cash_amt = round(float(cash_cr or 0.0), 2)
        if cash_amt < 0 or cash_amt > 200.0:
            return {"ok": False, "error": "Cash amount must be between ₹0 and ₹200 Cr"}
        direction = (cash_direction or "to_to_from").strip().lower()
        if direction not in {"to_to_from", "from_to_to"}:
            direction = "to_to_from"
        mode = (deal_mode or "notebook").strip().lower()
        if mode not in {"notebook", "direct_cash"}:
            mode = "notebook"

        with db_session() as conn:
            room = conn.execute("SELECT * FROM rooms WHERE room_code = ?", (room_code,)).fetchone()
            if not room:
                return {"ok": False, "error": "Room not found"}
            if room["status"] != "completed":
                return {"ok": False, "error": "Trade window opens only after the auction ends"}
            trade_until = int(room["trade_until_ts"] or 0)
            if trade_until <= now_ts():
                return {"ok": False, "error": "The 5-minute Trade Window has closed"}

            room_id = int(room["id"])
            max_players = int(room["max_players_per_team"])
            t_from = conn.execute(
                """
                SELECT rp.*, t.short_name FROM room_participants rp
                JOIN teams t ON t.id = rp.team_id
                WHERE rp.room_id = ? AND rp.team_id = ?
                """,
                (room_id, from_team_id),
            ).fetchone()
            t_to = conn.execute(
                """
                SELECT rp.*, t.short_name FROM room_participants rp
                JOIN teams t ON t.id = rp.team_id
                WHERE rp.room_id = ? AND rp.team_id = ?
                """,
                (room_id, to_team_id),
            ).fetchone()
            if not t_from or not t_to:
                return {"ok": False, "error": "Both teams must belong to this room"}

            p_given = None
            p_recv = None
            if player_given_id:
                p_given = conn.execute(
                    """
                    SELECT rp.player_id, rp.sold_price_cr, p.name, p.is_overseas
                    FROM room_players rp JOIN players p ON p.id = rp.player_id
                    WHERE rp.room_id = ? AND rp.player_id = ? AND rp.sold_to_team_id = ? AND rp.status = 'sold'
                    """,
                    (room_id, player_given_id, from_team_id),
                ).fetchone()
                if not p_given:
                    return {"ok": False, "error": f"Offered player is not in {t_from['short_name']}'s squad"}
            if player_received_id:
                p_recv = conn.execute(
                    """
                    SELECT rp.player_id, rp.sold_price_cr, p.name, p.is_overseas
                    FROM room_players rp JOIN players p ON p.id = rp.player_id
                    WHERE rp.room_id = ? AND rp.player_id = ? AND rp.sold_to_team_id = ? AND rp.status = 'sold'
                    """,
                    (room_id, player_received_id, to_team_id),
                ).fetchone()
                if not p_recv:
                    return {"ok": False, "error": f"Requested player is not in {t_to['short_name']}'s squad"}

            # Purse adjustment:
            # - cash_direction == "to_to_from": To team pays cash to From team (From +, To -)
            # - cash_direction == "from_to_to": From team pays cash to To team (From -, To +)
            # - deal_mode == "notebook": net_to_from = (recv_price - given_price) + signed_cash
            #     Ex1: RCB(65) gives Tim David(15), CSK(45) gives Ruturaj(15)+10Cr -> (15-15)+10 = +10 -> RCB 75, CSK 35
            #     Ex2: SRH(100) gives Ishan(20), To(90) gives None+30Cr -> (0-20)+30 = +10 -> SRH 110, To 80
            # - deal_mode == "direct_cash": net_to_from = signed_cash (extra cash only)
            given_price = round(float(p_given["sold_price_cr"] or 0.0), 2) if p_given else 0.0
            recv_price = round(float(p_recv["sold_price_cr"] or 0.0), 2) if p_recv else 0.0
            signed_cash = cash_amt if direction == "to_to_from" else -cash_amt
            if mode == "notebook":
                net_to_from = round((recv_price - given_price) + signed_cash, 2)
            else:
                net_to_from = round(signed_cash, 2)

            old_from_purse = round(float(t_from["remaining_purse_cr"]), 2)
            old_to_purse = round(float(t_to["remaining_purse_cr"]), 2)
            new_from_purse = round(old_from_purse + net_to_from, 2)
            new_to_purse = round(old_to_purse - net_to_from, 2)
            if new_from_purse < 0:
                return {
                    "ok": False,
                    "error": f"{t_from['short_name']} needs ₹{abs(new_from_purse):.2f} Cr more purse (₹{old_from_purse:.2f} → ₹{new_from_purse:.2f} Cr)",
                }
            if new_to_purse < 0:
                return {
                    "ok": False,
                    "error": f"{t_to['short_name']} needs ₹{abs(new_to_purse):.2f} Cr more purse (₹{old_to_purse:.2f} → ₹{new_to_purse:.2f} Cr)",
                }

            # Squad size & Overseas max-8 checks
            def _counts(tid: int) -> tuple[int, int]:
                row_c = conn.execute(
                    """
                    SELECT COUNT(*) AS cnt, COALESCE(SUM(CASE WHEN p.is_overseas = 1 THEN 1 ELSE 0 END), 0) AS os_cnt
                    FROM room_players rp JOIN players p ON p.id = rp.player_id
                    WHERE rp.room_id = ? AND rp.sold_to_team_id = ? AND rp.status = 'sold'
                    """,
                    (room_id, tid),
                ).fetchone()
                return int(row_c["cnt"]), int(row_c["os_cnt"])

            from_cnt, from_os = _counts(from_team_id)
            to_cnt, to_os = _counts(to_team_id)
            delta_from = (1 if p_recv else 0) - (1 if p_given else 0)
            delta_to = -delta_from
            if from_cnt + delta_from > max_players:
                return {"ok": False, "error": f"{t_from['short_name']} would exceed {max_players} players"}
            if to_cnt + delta_to > max_players:
                return {"ok": False, "error": f"{t_to['short_name']} would exceed {max_players} players"}

            mode_max_os = get_mode_max_overseas(room["auction_type"])
            os_delta_from = (1 if (p_recv and p_recv["is_overseas"]) else 0) - (1 if (p_given and p_given["is_overseas"]) else 0)
            if mode_max_os is not None:
                if from_os + os_delta_from > mode_max_os:
                    return {"ok": False, "error": f"{t_from['short_name']} would exceed max {mode_max_os} overseas players"}
                if to_os - os_delta_from > mode_max_os:
                    return {"ok": False, "error": f"{t_to['short_name']} would exceed max {mode_max_os} overseas players"}

            # Execute swap atomically
            if p_given:
                conn.execute(
                    "UPDATE room_players SET sold_to_team_id = ? WHERE room_id = ? AND player_id = ?",
                    (to_team_id, room_id, p_given["player_id"]),
                )
                conn.execute(
                    """
                    UPDATE room_participants
                    SET captain_player_id = CASE WHEN captain_player_id = ? THEN NULL ELSE captain_player_id END,
                        vice_captain_player_id = CASE WHEN vice_captain_player_id = ? THEN NULL ELSE vice_captain_player_id END
                    WHERE room_id = ? AND team_id = ?
                    """,
                    (p_given["player_id"], p_given["player_id"], room_id, from_team_id),
                )
            if p_recv:
                conn.execute(
                    "UPDATE room_players SET sold_to_team_id = ? WHERE room_id = ? AND player_id = ?",
                    (from_team_id, room_id, p_recv["player_id"]),
                )
                conn.execute(
                    """
                    UPDATE room_participants
                    SET captain_player_id = CASE WHEN captain_player_id = ? THEN NULL ELSE captain_player_id END,
                        vice_captain_player_id = CASE WHEN vice_captain_player_id = ? THEN NULL ELSE vice_captain_player_id END
                    WHERE room_id = ? AND team_id = ?
                    """,
                    (p_recv["player_id"], p_recv["player_id"], room_id, to_team_id),
                )

            conn.execute(
                "UPDATE room_participants SET remaining_purse_cr = ? WHERE room_id = ? AND team_id = ?",
                (new_from_purse, room_id, from_team_id),
            )
            conn.execute(
                "UPDATE room_participants SET remaining_purse_cr = ? WHERE room_id = ? AND team_id = ?",
                (new_to_purse, room_id, to_team_id),
            )

            parts_txt = []
            if p_given:
                parts_txt.append(f"{t_from['short_name']} sends {p_given['name']} (₹{given_price:.2f}Cr) → {t_to['short_name']}")
            if p_recv:
                parts_txt.append(f"{t_to['short_name']} sends {p_recv['name']} (₹{recv_price:.2f}Cr) → {t_from['short_name']}")
            if cash_amt > 0:
                if direction == "to_to_from":
                    parts_txt.append(f"Cash: {t_to['short_name']} pays {t_from['short_name']} ₹{cash_amt:.2f}Cr")
                else:
                    parts_txt.append(f"Cash: {t_from['short_name']} pays {t_to['short_name']} ₹{cash_amt:.2f}Cr")
            parts_txt.append(
                f"Purse: {t_from['short_name']} ₹{old_from_purse:.2f}→₹{new_from_purse:.2f}Cr, "
                f"{t_to['short_name']} ₹{old_to_purse:.2f}→₹{new_to_purse:.2f}Cr"
            )
            summary = " | ".join(parts_txt)

            conn.execute(
                """
                INSERT INTO room_trades (room_id, from_team_id, to_team_id, player_given_id, player_received_id, cash_cr, summary, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    room_id,
                    from_team_id,
                    to_team_id,
                    p_given["player_id"] if p_given else None,
                    p_recv["player_id"] if p_recv else None,
                    net_to_from,
                    summary,
                    now_ts(),
                ),
            )
            # Re-run 5 legend judges so scores reflect new squads
            try:
                self._auto_score_judges_conn(conn, room_id)
            except Exception:
                pass

        await self.broadcast_state(room_code, {"kind": "info", "message": f"TRADE COMPLETE: {summary}"})
        return {
            "ok": True,
            "summary": summary,
            "net_to_from": net_to_from,
            "from_purse_after": new_from_purse,
            "to_purse_after": new_to_purse,
        }

    async def save_team_retentions(
        self, room_code: str, team_id: int, items: list[dict[str, Any]]
    ) -> dict[str, Any]:
        with db_session() as conn:
            room = conn.execute("SELECT * FROM rooms WHERE room_code = ?", (room_code,)).fetchone()
            if not room:
                return {"ok": False, "error": "Room not found"}
            if room["status"] != "lobby":
                return {"ok": False, "error": "Retentions can only be changed in the lobby before auction starts"}
            room_id = room["id"]
            part = conn.execute(
                """
                SELECT rp.*, t.purse_cr AS team_base_purse, t.short_name
                FROM room_participants rp
                JOIN teams t ON t.id = rp.team_id
                WHERE rp.room_id = ? AND rp.team_id = ?
                """,
                (room_id, team_id),
            ).fetchone()
            if not part:
                return {"ok": False, "error": "Team not found in this room"}

            mode_cfg = AUCTION_MODES.get(room["auction_type"], AUCTION_MODES["mega"])
            slabs = mode_cfg["retention_slabs"]
            if not mode_cfg["allow_retentions"] and len(items) > 0:
                return {"ok": False, "error": f"Retentions are not allowed in {mode_cfg['label']}. Buy all players in the live auction."}
            max_ret = len(slabs)
            if len(items) > max_ret:
                return {"ok": False, "error": f"Maximum {max_ret} retentions allowed in {mode_cfg['label']}"}

            # Deduplicate while preserving slot order
            seen: set[int] = set()
            clean_items: list[tuple[int, float]] = []
            for idx, raw in enumerate(items):
                pid = int(raw.get("player_id") or 0)
                if not pid or pid in seen:
                    continue
                seen.add(pid)
                exists_p = conn.execute("SELECT id FROM players WHERE id = ? AND is_active = 1", (pid,)).fetchone()
                if not exists_p:
                    return {"ok": False, "error": "One of the selected players does not exist"}
                taken_other = conn.execute(
                    "SELECT team_id FROM room_retentions WHERE room_id = ? AND player_id = ? AND team_id != ?",
                    (room_id, pid, team_id),
                ).fetchone()
                if taken_other:
                    return {"ok": False, "error": "One of the selected players is already retained by another team"}

                salary = slabs[len(clean_items)]
                clean_items.append((pid, salary))

            total_purse = float(room["purse_override_cr"]) if room["purse_override_cr"] else float(part["team_base_purse"])
            total_ret_cost = round(sum(sal for _, sal in clean_items), 2)
            if total_ret_cost >= total_purse:
                return {"ok": False, "error": f"Retention cost (₹{total_ret_cost:.2f} Cr) must be less than total purse (₹{total_purse:.2f} Cr)"}

            conn.execute("DELETE FROM room_retentions WHERE room_id = ? AND team_id = ?", (room_id, team_id))
            ts = now_ts()
            for slot_idx, (pid, salary) in enumerate(clean_items, start=1):
                conn.execute(
                    """
                    INSERT INTO room_retentions (room_id, team_id, player_id, slot_order, salary_cr, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (room_id, team_id, pid, slot_idx, salary, ts),
                )
            remaining = round(total_purse - total_ret_cost, 2)
            conn.execute(
                """
                UPDATE room_participants
                SET retention_spent_cr = ?, remaining_purse_cr = ?
                WHERE room_id = ? AND team_id = ?
                """,
                (total_ret_cost, remaining, room_id, team_id),
            )

        await self.broadcast_state(
            room_code,
            {
                "kind": "info",
                "message": f"{part['short_name']} retained {len(clean_items)} player(s) for ₹{total_ret_cost:.2f} Cr — ₹{remaining:.2f} Cr left!",
            },
        )
        return {
            "ok": True,
            "retained_count": len(clean_items),
            "retention_spent_cr": total_ret_cost,
            "remaining_purse_cr": remaining,
        }


auction_manager = AuctionManager()

