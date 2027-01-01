import json
from pathlib import Path
from typing import Any

from .config import STATIC_DIR
from .db import db_session, now_ts

TEAMS_SVG_DIR = STATIC_DIR / "assets" / "teams"
PLAYERS_SVG_DIR = STATIC_DIR / "assets" / "players"


def _make_team_svg(short: str, primary: str, secondary: str, accent: str, motif: str) -> str:
    motif_svg = {
        "lion": f'<path d="M50 28 L57 38 L68 35 L62 46 L68 57 L57 54 L50 64 L43 54 L32 57 L38 46 L32 35 L43 38 Z" fill="{accent}" opacity="0.95"/><circle cx="50" cy="46" r="6" fill="{secondary}"/>',
        "bolt": f'<path d="M55 24 L37 50 H49 L44 70 L64 43 H51 Z" fill="{accent}"/>',
        "flame": f'<path d="M50 24 C63 36 67 50 58 63 C55 67 45 67 42 63 C33 50 37 36 50 24 Z" fill="{accent}"/><path d="M50 37 C56 44 58 51 53 58 C51 60 49 60 47 58 C42 51 44 44 50 37 Z" fill="{secondary}"/>',
        "crown": f'<path d="M29 58 L32 35 L43 45 L50 29 L57 45 L68 35 L71 58 Z" fill="{accent}"/><rect x="31" y="61" width="38" height="5" rx="2.5" fill="{accent}"/>',
        "wing": f'<path d="M28 54 Q42 26 72 30 Q58 40 66 50 Q50 48 42 62 Z" fill="{accent}"/>',
        "star": f'<polygon points="50,24 57,41 75,42 61,54 66,71 50,61 34,71 39,54 25,42 43,41" fill="{accent}"/>',
        "crest": f'<path d="M35 30 H65 V48 C65 60 50 68 50 68 C50 68 35 60 35 48 Z" fill="{accent}"/><circle cx="50" cy="47" r="7" fill="{secondary}"/>',
        "diamond": f'<polygon points="50,24 72,46 50,68 28,46" fill="{accent}"/><polygon points="50,34 62,46 50,58 38,46" fill="{secondary}"/>',
        "sun": f'<circle cx="50" cy="47" r="13" fill="{accent}"/><path d="M50 25 V31 M50 63 V69 M28 47 H34 M66 47 H72 M34 31 L39 36 M61 58 L66 63 M66 31 L61 36 M39 58 L34 63" stroke="{accent}" stroke-width="4" stroke-linecap="round"/>',
        "wave": f'<path d="M26 52 Q38 36 50 52 T74 52" fill="none" stroke="{accent}" stroke-width="7" stroke-linecap="round"/><path d="M28 40 Q40 28 50 40 T72 40" fill="none" stroke="{accent}" stroke-width="4" stroke-linecap="round" opacity="0.75"/>',
    }.get(motif, f'<circle cx="50" cy="47" r="14" fill="{accent}"/>')

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 108" role="img" aria-label="{short} crest">
  <defs>
    <linearGradient id="bg_{short}" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{primary}"/>
      <stop offset="100%" stop-color="{secondary}"/>
    </linearGradient>
    <linearGradient id="rim_{short}" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#f8fafc" stop-opacity="0.7"/>
      <stop offset="50%" stop-color="{accent}"/>
      <stop offset="100%" stop-color="#0f172a" stop-opacity="0.8"/>
    </linearGradient>
  </defs>
  <path d="M50 4 L92 18 V52 C92 78 72 95 50 104 C28 95 8 78 8 52 V18 Z" fill="url(#rim_{short})"/>
  <path d="M50 9 L87 21.5 V52 C87 74.5 69.5 90 50 98.5 C30.5 90 13 74.5 13 52 V21.5 Z" fill="url(#bg_{short})"/>
  <path d="M50 15 L81 26 V50 C81 69.5 66.5 83.5 50 91 C33.5 83.5 19 69.5 19 50 V26 Z" fill="none" stroke="{accent}" stroke-width="1.2" stroke-opacity="0.45"/>
  {motif_svg}
  <rect x="20" y="72" width="60" height="16" rx="4" fill="#090f1a" fill-opacity="0.86" stroke="{accent}" stroke-width="1"/>
  <text x="50" y="83.6" text-anchor="middle" font-family="Arial, sans-serif" font-weight="800" font-size="11.5" letter-spacing="1.6" fill="#f8fafc">{short}</text>
</svg>'''


def _make_role_portrait_svg(key: str, bg1: str, bg2: str, accent: str, label: str, icon: str) -> str:
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 280" role="img" aria-label="{label}">
  <defs>
    <linearGradient id="pbg_{key}" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{bg1}"/>
      <stop offset="100%" stop-color="{bg2}"/>
    </linearGradient>
    <radialGradient id="spot_{key}" cx="50%" cy="32%" r="60%">
      <stop offset="0%" stop-color="{accent}" stop-opacity="0.28"/>
      <stop offset="100%" stop-color="{bg2}" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect width="240" height="280" fill="url(#pbg_{key})"/>
  <rect width="240" height="280" fill="url(#spot_{key})"/>
  <!-- subtle diagonal jersey stripes -->
  <path d="M-20 200 L260 60 L260 95 L-20 235 Z" fill="{accent}" opacity="0.06"/>
  <path d="M-20 245 L260 105 L260 120 L-20 260 Z" fill="#ffffff" opacity="0.04"/>
  <!-- athlete silhouette -->
  <circle cx="120" cy="100" r="34" fill="#0d1526" stroke="{accent}" stroke-width="2" stroke-opacity="0.55"/>
  <path d="M52 260 C54 188 82 156 120 156 C158 156 186 188 188 260 Z" fill="#0d1526" stroke="{accent}" stroke-width="2" stroke-opacity="0.45"/>
  <path d="M98 158 L120 186 L142 158" fill="none" stroke="{accent}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" opacity="0.75"/>
  {icon}
  <rect x="70" y="218" width="100" height="28" rx="6" fill="#070c16" fill-opacity="0.82" stroke="{accent}" stroke-width="1.2"/>
  <text x="120" y="236" text-anchor="middle" font-family="Arial, sans-serif" font-weight="800" font-size="11.5" letter-spacing="1.8" fill="{accent}">{label}</text>
</svg>'''


SEED_TEAMS: list[dict[str, Any]] = [
    {"name": "Chennai Super Kings", "short_name": "CSK", "city": "Chennai", "primary": "#eab308", "secondary": "#854d0e", "accent": "#0f2d5e", "motif": "crown", "purse_cr": 130.0},
    {"name": "Mumbai Indians", "short_name": "MI", "city": "Mumbai", "primary": "#1d4ed8", "secondary": "#0c2461", "accent": "#d4a024", "motif": "wave", "purse_cr": 130.0},
    {"name": "Royal Challengers Bengaluru", "short_name": "RCB", "city": "Bengaluru", "primary": "#b91c1c", "secondary": "#1e1b18", "accent": "#e5b84b", "motif": "lion", "purse_cr": 130.0},
    {"name": "Kolkata Knight Riders", "short_name": "KKR", "city": "Kolkata", "primary": "#33294d", "secondary": "#141024", "accent": "#eab308", "motif": "crest", "purse_cr": 130.0},
    {"name": "Sunrisers Hyderabad", "short_name": "SRH", "city": "Hyderabad", "primary": "#ea580c", "secondary": "#2b160c", "accent": "#fbbf24", "motif": "sun", "purse_cr": 130.0},
    {"name": "Rajasthan Royals", "short_name": "RR", "city": "Jaipur", "primary": "#be185d", "secondary": "#1e2952", "accent": "#f9a8d4", "motif": "star", "purse_cr": 130.0},
    {"name": "Delhi Capitals", "short_name": "DC", "city": "Delhi", "primary": "#1e40af", "secondary": "#7f1d1d", "accent": "#93c5fd", "motif": "bolt", "purse_cr": 130.0},
    {"name": "Punjab Kings", "short_name": "PBKS", "city": "Chandigarh", "primary": "#dc2626", "secondary": "#450a0a", "accent": "#e5e7eb", "motif": "wing", "purse_cr": 130.0},
    {"name": "Gujarat Titans", "short_name": "GT", "city": "Ahmedabad", "primary": "#1e3a5f", "secondary": "#0a1628", "accent": "#c8a951", "motif": "diamond", "purse_cr": 130.0},
    {"name": "Lucknow Super Giants", "short_name": "LSG", "city": "Lucknow", "primary": "#0e7490", "secondary": "#082f49", "accent": "#fb923c", "motif": "flame", "purse_cr": 130.0},
    {"name": "Deccan Chargers", "short_name": "DCH", "city": "Hyderabad", "primary": "#1e3a5f", "secondary": "#0f172a", "accent": "#cbd5e1", "motif": "crest", "purse_cr": 130.0},
    {"name": "Kochi Tuskers Kerala", "short_name": "KTK", "city": "Kochi", "primary": "#5b21b6", "secondary": "#1e1b4b", "accent": "#f59e0b", "motif": "diamond", "purse_cr": 130.0},
    {"name": "Pune Warriors India", "short_name": "PWI", "city": "Pune", "primary": "#0f172a", "secondary": "#082f49", "accent": "#38bdf8", "motif": "bolt", "purse_cr": 130.0},
    {"name": "Gujarat Lions", "short_name": "GL", "city": "Rajkot", "primary": "#c2410c", "secondary": "#431407", "accent": "#facc15", "motif": "lion", "purse_cr": 130.0},
    {"name": "Rising Pune Supergiant", "short_name": "RPS", "city": "Pune", "primary": "#86198f", "secondary": "#3b0764", "accent": "#f59e0b", "motif": "wing", "purse_cr": 130.0},
]


def _p(
    name: str,
    country: str,
    role: str,
    bowl_style: str,
    auction_set: str,
    base_price_cr: float,
    rating: int,
    last_year_team: str,
    matches: int,
    runs: int = 0,
    avg: float = 0.0,
    sr: float = 0.0,
    wickets: int = 0,
    econ: float = 0.0,
    best: str = "-",
    note: str = "",
) -> dict[str, Any]:
    photo_key = {
        "Marquee": "marquee",
        "Bat": "bat",
        "All": "all",
        "WK": "wk",
        "Fast": "fast",
        "Spin": "spin",
    }.get(auction_set, "bat")
    return {
        "name": name,
        "country": country,
        "is_overseas": 0 if country == "India" else 1,
        "role": role,
        "bowl_style": bowl_style,
        "auction_set": auction_set,
        "base_price_cr": base_price_cr,
        "rating": rating,
        "photo_url": f"/static/assets/players/{photo_key}.svg",
        "last_year_team": last_year_team,
        "stats": {
            "matches": matches,
            "runs": runs,
            "avg": avg,
            "sr": sr,
            "wickets": wickets,
            "econ": econ,
            "best": best,
            "note": note,
        },
    }


SEED_PLAYERS: list[dict[str, Any]] = [
    # --- MARQUEE SET (10) ---
    _p("Virat Kohli", "India", "BAT", "NA", "Marquee", 2.0, 97, "RCB", 15, runs=741, avg=61.8, sr=154.7, best="113*", note="Orange Cap winner"),
    _p("Jasprit Bumrah", "India", "BOWL", "FAST", "Marquee", 2.0, 98, "MI", 13, wickets=20, econ=6.48, best="5/21", note="Elite death-overs pace"),
    _p("Rishabh Pant", "India", "WK", "NA", "Marquee", 2.0, 94, "DC", 13, runs=446, avg=40.5, sr=155.4, best="88*", note="Explosive captain-keeper"),
    _p("Hardik Pandya", "India", "ALL", "FAST", "Marquee", 2.0, 93, "MI", 14, runs=216, avg=18.0, sr=143.0, wickets=11, econ=10.7, best="3/31", note="Finisher & seam option"),
    _p("Rashid Khan", "Afghanistan", "BOWL", "SPIN", "Marquee", 2.0, 96, "GT", 12, runs=102, sr=145.7, wickets=10, econ=8.40, best="2/25", note="World-class leg spinner"),
    _p("Travis Head", "Australia", "BAT", "NA", "Marquee", 2.0, 95, "SRH", 15, runs=567, avg=40.5, sr=191.6, best="102", note="Powerplay destroyer"),
    _p("Shreyas Iyer", "India", "BAT", "NA", "Marquee", 2.0, 92, "KKR", 14, runs=351, avg=39.0, sr=146.9, best="58*", note="Title-winning skipper"),
    _p("Pat Cummins", "Australia", "BOWL", "FAST", "Marquee", 2.0, 92, "SRH", 16, runs=136, sr=143.2, wickets=18, econ=9.27, best="3/43", note="Tactical leader & paceman"),
    _p("Jos Buttler", "England", "WK", "NA", "Marquee", 2.0, 94, "RR", 11, runs=359, avg=39.9, sr=140.8, best="107*", note="Two centuries last season"),
    _p("Arshdeep Singh", "India", "BOWL", "FAST", "Marquee", 2.0, 91, "PBKS", 14, wickets=19, econ=10.0, best="4/29", note="Left-arm swing & yorkers"),

    # --- BATTERS SET (12) ---
    _p("Suryakumar Yadav", "India", "BAT", "NA", "Bat", 2.0, 95, "MI", 11, runs=345, avg=34.5, sr=167.5, best="102*", note="360-degree strokeplay"),
    _p("Shubman Gill", "India", "BAT", "NA", "Bat", 2.0, 92, "GT", 12, runs=426, avg=38.7, sr=147.4, best="104", note="Consistent top-order anchor"),
    _p("Ruturaj Gaikwad", "India", "BAT", "NA", "Bat", 1.5, 91, "CSK", 14, runs=583, avg=53.0, sr=141.2, best="108*", note="Second-highest run getter"),
    _p("Yashasvi Jaiswal", "India", "BAT", "NA", "Bat", 1.5, 92, "RR", 15, runs=435, avg=31.1, sr=155.9, best="104*", note="Fearless left-hand opener"),
    _p("Rohit Sharma", "India", "BAT", "NA", "Bat", 2.0, 91, "MI", 14, runs=417, avg=32.1, sr=150.0, best="105*", note="Aggressive powerplay starts"),
    _p("Rinku Singh", "India", "BAT", "NA", "Bat", 1.5, 88, "KKR", 14, runs=168, avg=18.7, sr=148.7, best="26", note="Clutch finisher"),
    _p("Tilak Varma", "India", "BAT", "NA", "Bat", 1.0, 87, "MI", 13, runs=416, avg=41.6, sr=149.6, best="65", note="Middle-order dynamo"),
    _p("Abhishek Sharma", "India", "BAT", "SPIN", "Bat", 1.0, 90, "SRH", 16, runs=484, avg=32.3, sr=204.2, best="75*", note="Most sixes last season"),
    _p("Sai Sudharsan", "India", "BAT", "NA", "Bat", 1.0, 86, "GT", 12, runs=527, avg=47.9, sr=141.3, best="103", note="Elegant run machine"),
    _p("David Miller", "South Africa", "BAT", "NA", "Bat", 1.5, 86, "GT", 9, runs=210, avg=35.0, sr=151.1, best="55*", note="Proven death-overs hitter"),
    _p("Faf du Plessis", "South Africa", "BAT", "NA", "Bat", 1.5, 85, "RCB", 15, runs=438, avg=29.2, sr=161.6, best="64", note="Fast opener & field ace"),
    _p("Riyan Parag", "India", "BAT", "SPIN", "Bat", 1.0, 85, "RR", 16, runs=573, avg=52.1, sr=149.2, best="84*", note="Breakout #4 season"),

    # --- ALL-ROUNDERS SET (12) ---
    _p("Andre Russell", "West Indies", "ALL", "FAST", "All", 2.0, 93, "KKR", 14, runs=222, avg=31.7, sr=185.0, wickets=19, econ=10.1, best="64* / 3/19", note="Match-winning power"),
    _p("Sunil Narine", "West Indies", "ALL", "SPIN", "All", 2.0, 95, "KKR", 14, runs=488, avg=34.9, sr=180.7, wickets=17, econ=6.69, best="109 / 2/22", note="MVP of last season"),
    _p("Ravindra Jadeja", "India", "ALL", "SPIN", "All", 2.0, 90, "CSK", 14, runs=267, avg=44.5, sr=142.8, wickets=8, econ=7.85, best="57* / 3/18", note="3-dimensional veteran"),
    _p("Glenn Maxwell", "Australia", "ALL", "SPIN", "All", 1.5, 87, "RCB", 10, runs=52, avg=5.8, sr=120.9, wickets=6, econ=8.06, best="2/23", note="Big-match wildcard"),
    _p("Marcus Stoinis", "Australia", "ALL", "FAST", "All", 1.5, 87, "LSG", 14, runs=388, avg=32.3, sr=147.5, wickets=4, econ=9.12, best="124*", note="Century vs CSK"),
    _p("Sam Curran", "England", "ALL", "FAST", "All", 1.5, 86, "PBKS", 13, runs=270, avg=27.0, sr=123.3, wickets=16, econ=10.1, best="63* / 3/28", note="Left-arm all-round grit"),
    _p("Liam Livingstone", "England", "ALL", "SPIN", "All", 1.5, 86, "PBKS", 7, runs=111, avg=22.2, sr=142.3, wickets=3, econ=8.8, best="38*", note="Long-ball specialist"),
    _p("Axar Patel", "India", "ALL", "SPIN", "All", 1.5, 89, "DC", 14, runs=235, avg=29.4, sr=131.3, wickets=11, econ=7.65, best="66 / 2/25", note="Reliable control & bat"),
    _p("Shivam Dube", "India", "ALL", "FAST", "All", 1.0, 88, "CSK", 14, runs=396, avg=36.0, sr=162.3, wickets=1, econ=9.0, best="66*", note="Spin-bashing southpaw"),
    _p("Venkatesh Iyer", "India", "ALL", "FAST", "All", 1.0, 86, "KKR", 14, runs=370, avg=46.3, sr=158.8, best="70", note="Big-game knockout star"),
    _p("Nitish Reddy", "India", "ALL", "FAST", "All", 0.5, 84, "SRH", 13, runs=303, avg=33.7, sr=142.9, wickets=3, econ=11.0, best="76*", note="Emerging Player winner"),
    _p("Washington Sundar", "India", "ALL", "SPIN", "All", 0.75, 80, "SRH", 2, runs=0, sr=0.0, wickets=1, econ=10.8, best="1/46", note="Powerplay off-spin value"),

    # --- WICKETKEEPERS SET (10) ---
    _p("Heinrich Klaasen", "South Africa", "WK", "NA", "WK", 2.0, 94, "SRH", 16, runs=479, avg=39.9, sr=171.1, best="80*", note="Destructive spin hitter"),
    _p("Nicholas Pooran", "West Indies", "WK", "NA", "WK", 2.0, 93, "LSG", 14, runs=499, avg=62.4, sr=178.2, best="75", note="Electric finisher"),
    _p("Sanju Samson", "India", "WK", "NA", "WK", 1.5, 92, "RR", 16, runs=531, avg=48.3, sr=153.5, best="86", note="Career-best IPL season"),
    _p("KL Rahul", "India", "WK", "NA", "WK", 2.0, 91, "LSG", 14, runs=520, avg=37.1, sr=136.1, best="82", note="Consistent 500+ scorer"),
    _p("Ishan Kishan", "India", "WK", "NA", "WK", 1.5, 87, "MI", 14, runs=320, avg=22.9, sr=148.8, best="69", note="Explosive lefty opener"),
    _p("Phil Salt", "England", "WK", "NA", "WK", 1.5, 90, "KKR", 12, runs=435, avg=39.5, sr=182.0, best="89*", note="Blazing powerplay keeper"),
    _p("Quinton de Kock", "South Africa", "WK", "NA", "WK", 1.5, 86, "LSG", 11, runs=250, avg=22.7, sr=134.4, best="81", note="Experienced gloveman"),
    _p("Jitesh Sharma", "India", "WK", "NA", "WK", 0.75, 82, "PBKS", 14, runs=187, avg=17.0, sr=131.7, best="32*", note="Lower-order striker"),
    _p("Dhruv Jurel", "India", "WK", "NA", "WK", 0.5, 83, "RR", 14, runs=195, avg=24.4, sr=138.3, best="56*", note="Calm under pressure"),
    _p("Dinesh Karthik", "India", "WK", "NA", "WK", 0.75, 84, "RCB", 15, runs=326, avg=36.2, sr=187.4, best="83", note="Veteran death specialist"),

    # --- FAST BOWLERS SET (14) ---
    _p("Mitchell Starc", "Australia", "BOWL", "FAST", "Fast", 2.0, 92, "KKR", 13, wickets=17, econ=10.6, best="4/33", note="Playoff player of match"),
    _p("Mohammed Shami", "India", "BOWL", "FAST", "Fast", 2.0, 91, "GT", 0, wickets=0, econ=0.0, best="4/11 (2023)", note="2023 Purple Cap winner"),
    _p("Trent Boult", "New Zealand", "BOWL", "FAST", "Fast", 1.5, 91, "RR", 16, wickets=16, econ=8.31, best="3/22", note="First-over wicket threat"),
    _p("Mohammed Siraj", "India", "BOWL", "FAST", "Fast", 1.5, 88, "RCB", 14, wickets=15, econ=9.19, best="3/29", note="FIery new-ball pace"),
    _p("Kagiso Rabada", "South Africa", "BOWL", "FAST", "Fast", 1.5, 89, "PBKS", 11, wickets=11, econ=8.85, best="2/18", note="Hit-the-deck speedster"),
    _p("Harshal Patel", "India", "BOWL", "FAST", "Fast", 1.5, 89, "PBKS", 14, wickets=24, econ=9.73, best="3/15", note="Purple Cap winner"),
    _p("Matheesha Pathirana", "Sri Lanka", "BOWL", "FAST", "Fast", 1.0, 90, "CSK", 6, wickets=13, econ=7.68, best="4/28", note="Slingy yorker prodigy"),
    _p("T Natarajan", "India", "BOWL", "FAST", "Fast", 1.0, 88, "SRH", 14, wickets=19, econ=9.05, best="4/19", note="Pinpoint yorker lefty"),
    _p("Avesh Khan", "India", "BOWL", "FAST", "Fast", 1.0, 86, "RR", 16, wickets=19, econ=9.59, best="3/27", note="Hard-lengths death bowler"),
    _p("Bhuvneshwar Kumar", "India", "BOWL", "FAST", "Fast", 1.5, 86, "SRH", 16, wickets=11, econ=9.35, best="3/41", note="Swing master & veteran"),
    _p("Deepak Chahar", "India", "BOWL", "FAST", "Fast", 1.0, 84, "CSK", 8, wickets=5, econ=8.60, best="2/28", note="Powerplay swing bowler"),
    _p("Khaleel Ahmed", "India", "BOWL", "FAST", "Fast", 0.75, 85, "DC", 14, wickets=17, econ=9.58, best="2/21", note="Consistent left-arm seam"),
    _p("Mayank Yadav", "India", "BOWL", "FAST", "Fast", 0.5, 86, "LSG", 4, wickets=7, econ=6.98, best="3/14", note="156 km/h sensation"),
    _p("Sandeep Sharma", "India", "BOWL", "FAST", "Fast", 0.75, 86, "RR", 11, wickets=13, econ=8.18, best="5/18", note="Underrated death bowler"),

    # --- SPIN BOWLERS SET (12) ---
    _p("Yuzvendra Chahal", "India", "BOWL", "SPIN", "Spin", 2.0, 92, "RR", 15, wickets=18, econ=9.41, best="3/11", note="All-time IPL wicket leader"),
    _p("Kuldeep Yadav", "India", "BOWL", "SPIN", "Spin", 2.0, 92, "DC", 11, wickets=16, econ=8.69, best="4/55", note="Wicket-taking wrist spin"),
    _p("Varun Chakravarthy", "India", "BOWL", "SPIN", "Spin", 1.5, 92, "KKR", 14, wickets=21, econ=8.04, best="3/16", note="Mystery spin spearhead"),
    _p("Ravi Bishnoi", "India", "BOWL", "SPIN", "Spin", 1.0, 87, "LSG", 14, wickets=10, econ=8.77, best="2/25", note="Sharp wrong'un threat"),
    _p("R Ashwin", "India", "BOWL", "SPIN", "Spin", 1.5, 86, "RR", 15, wickets=9, econ=8.49, best="2/19", note="Tactical genius off-spin"),
    _p("Noor Ahmad", "Afghanistan", "BOWL", "SPIN", "Spin", 1.0, 87, "GT", 10, wickets=8, econ=8.33, best="2/29", note="Left-arm wrist spin"),
    _p("Wanindu Hasaranga", "Sri Lanka", "BOWL", "SPIN", "Spin", 1.5, 88, "SRH", 0, wickets=0, econ=0.0, best="5/18 (2022)", note="Googly & handy lower bat"),
    _p("Maheesh Theekshana", "Sri Lanka", "BOWL", "SPIN", "Spin", 1.0, 84, "CSK", 5, wickets=2, econ=8.75, best="1/27", note="Powerplay carrom ball"),
    _p("Rahul Chahar", "India", "BOWL", "SPIN", "Spin", 0.75, 82, "PBKS", 9, wickets=10, econ=9.00, best="2/16", note="Middle-overs leg break"),
    _p("Piyush Chawla", "India", "BOWL", "SPIN", "Spin", 0.5, 83, "MI", 11, wickets=13, econ=8.92, best="3/33", note="Veteran flighted leggie"),
    _p("Harpreet Brar", "India", "BOWL", "SPIN", "Spin", 0.5, 82, "PBKS", 13, wickets=7, econ=7.65, best="2/20", note="Tight left-arm orthodox"),
    _p("R Sai Kishore", "India", "BOWL", "SPIN", "Spin", 0.5, 82, "GT", 5, wickets=7, econ=9.19, best="4/33", note="Tall left-arm spinner"),
]


def ensure_assets() -> None:
    TEAMS_SVG_DIR.mkdir(parents=True, exist_ok=True)
    PLAYERS_SVG_DIR.mkdir(parents=True, exist_ok=True)

    for team in SEED_TEAMS:
        path = TEAMS_SVG_DIR / f"{team['short_name'].lower()}.svg"
        if not path.exists():
            path.write_text(
                _make_team_svg(
                    team["short_name"],
                    team["primary"],
                    team["secondary"],
                    team["accent"],
                    team["motif"],
                ),
                encoding="utf-8",
            )

    role_defs = [
        ("marquee", "#1b2845", "#090f1d", "#e5b84b", "MARQUEE", '<polygon points="120,42 125,54 138,55 128,64 131,77 120,70 109,77 112,64 102,55 115,54" fill="#e5b84b" opacity="0.9"/>'),
        ("bat", "#13293d", "#081320", "#38bdf8", "BATTER", '<rect x="164" y="92" width="12" height="58" rx="3" transform="rotate(28 170 120)" fill="#38bdf8" opacity="0.75"/>'),
        ("all", "#16302b", "#091714", "#22c55e", "ALL-ROUND", '<circle cx="170" cy="112" r="10" fill="#22c55e" opacity="0.75"/><rect x="64" y="102" width="10" height="44" rx="2" transform="rotate(-24 69 124)" fill="#22c55e" opacity="0.7"/>'),
        ("wk", "#332418", "#120c08", "#f59e0b", "KEEPER", '<path d="M158 100 C158 88 182 88 182 100 V126 C182 135 158 135 158 126 Z" fill="none" stroke="#f59e0b" stroke-width="4" opacity="0.78"/>'),
        ("fast", "#33161c", "#14080b", "#ef4444", "FAST BOWL", '<circle cx="168" cy="112" r="11" fill="#ef4444" opacity="0.82"/><path d="M136 112 H152 M140 122 H154 M142 102 H155" stroke="#ef4444" stroke-width="3" stroke-linecap="round" opacity="0.6"/>'),
        ("spin", "#1c2a3a", "#0a111a", "#2dd4bf", "SPIN BOWL", '<circle cx="168" cy="112" r="11" fill="#2dd4bf" opacity="0.82"/><path d="M154 96 Q170 84 184 96 M184 128 Q168 140 154 128" fill="none" stroke="#2dd4bf" stroke-width="2.6" stroke-linecap="round" opacity="0.75"/>'),
    ]
    for key, bg1, bg2, accent, label, icon in role_defs:
        path = PLAYERS_SVG_DIR / f"{key}.svg"
        if not path.exists():
            path.write_text(_make_role_portrait_svg(key, bg1, bg2, accent, label, icon), encoding="utf-8")


def seed_database() -> None:
    ensure_assets()
    ts = now_ts()
    with db_session() as conn:
        for t in SEED_TEAMS:
            conn.execute(
                """
                INSERT OR IGNORE INTO teams
                (name, short_name, logo_url, primary_color, secondary_color, purse_cr, city, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    t["name"],
                    t["short_name"],
                    (
                        f"/static/assets/teams/{t['short_name'].lower()}.png"
                        if (TEAMS_SVG_DIR / f"{t['short_name'].lower()}.png").exists()
                        else f"/static/assets/teams/{t['short_name'].lower()}.svg"
                    ),
                    t["primary"],
                    t["secondary"],
                    t["purse_cr"],
                    t["city"],
                    ts,
                ),
            )

        player_count = conn.execute("SELECT COUNT(*) FROM players").fetchone()[0]
        if player_count == 0:
            master_path = Path(__file__).resolve().parent / "ipl_2026_master.json"
            source_players = (
                json.loads(master_path.read_text(encoding="utf-8"))
                if master_path.exists()
                else SEED_PLAYERS
            )
            for p in source_players:
                conn.execute(
                    """
                    INSERT INTO players
                    (name, country, is_overseas, role, bowl_style, auction_set, base_price_cr, rating, photo_url, last_year_team, stats_json, is_active, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (
                        p["name"],
                        p["country"],
                        p["is_overseas"],
                        p["role"],
                        p["bowl_style"],
                        p["auction_set"],
                        p["base_price_cr"],
                        p["rating"],
                        p["photo_url"],
                        p["last_year_team"],
                        json.dumps(p["stats"]),
                        ts,
                    ),
                )
