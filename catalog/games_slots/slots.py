"""Slot Machine - three reels, five win lines, your own pictures (Games add-on).
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import re
import secrets
import subprocess
import tempfile
import time
import wave
from collections import OrderedDict
from fractions import Fraction
from functools import lru_cache
from itertools import combinations
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import Response

from hexcast_core import paths
from hexcast_plugins.games.core import (
    COMMANDS_TEXT_MAX,
    HUB,
    ROUND_PLAYERS_MAX,
    ROUND_TITLE_MAX,
    RoundGame,
    _CTRL,
    _RNG,
    _aggregate_credits,
    _as_bool,
    _as_float,
    _clean_user,
    _client,
    _cut,
    _debits,
    _err,
    _ev,
    _fire_clip,
    _flag,
    _floor,
    _ledger_reply,
    _num,
    _params,
    _round_common,
    _round_players,
    _round_request,
    _soon,
    _strict_int,
    log,
)

# paths + limits that belong to this game
from hexcast_plugins.games.core import CONFIG_DIR

SLOTS_PATH = CONFIG_DIR / "games_slots.json"             # the running roll + history
FILES_DIR = paths.MEDIA_DIR / "slots"                    # uploaded pictures and voices, served by the core at /media/slots/
FILES_URL = "/media/slots/"
STATIC_URL = "/plugins/games_slots/static/"

SYMBOLS_MIN = 3                  # pictures that must be on for the reels to turn
SYMBOLS_ON_MAX = 20              # pictures on the reels at once
SYMBOLS_MAX = 200                # pictures in the library (on or off)
NAME_MAX = 24
LINES_MAX, LINE_MAX = 12, 140    # things a picture says when it wins
SOUNDS_MAX = 12                  # voice clips per picture
ODDS_MIN, ODDS_MAX = 1.5, 1_000_000
PAYS_MAX = 10_000
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
SOUND_TYPES = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg", ".opus": "audio/ogg", ".m4a": "audio/mp4",
               ".aac": "audio/aac", ".flac": "audio/flac", ".webm": "audio/webm"}
IMAGE_MAX_BYTES = 15 * 1024 * 1024
IMAGE_SIDE = 384                 # pictures are kept this big at most: a place on the reels is about 170 px, full size only costs smoothness
SOUND_MAX_BYTES = 20 * 1024 * 1024
RESULT_MAX = 45.0                # a voice keeps the result on screen until it is done, at most this long

# --------------------------------------------------------------------------
# the machine
# --------------------------------------------------------------------------
# Three reels of three pictures, five win lines (three rows, two diagonals). Everybody who bet rides the SAME
# roll. A bet starts it: the first one opens a short window (bet_seconds), whoever bets in that time is in, then
# the reels turn once. Bets made while they turn are for the next roll.
#
# The odds are set per PICTURE and they are the odds: "1 in 24" means that picture wins one roll in 24. The
# server draws which picture wins (or none) from exactly that list, then how many lines it fills, then lays out
# the nine pictures so that those lines - and no others - are complete; every other place is a random picture.
# So the return is a plain sum: chance x payout x the average number of lines. Nothing else is nudged, and
# nothing in the API can pick the result of a real roll.
#
# A win pays stake x the picture's payout for EACH line it fills, rounded down to whole coins.

LINES: tuple[tuple[tuple[int, int], ...], ...] = (       # (row, column)
    ((1, 0), (1, 1), (1, 2)),                            # 0 middle row
    ((0, 0), (0, 1), (0, 2)),                            # 1 top row
    ((2, 0), (2, 1), (2, 2)),                            # 2 bottom row
    ((0, 0), (1, 1), (2, 2)),                            # 3 diagonal down
    ((2, 0), (1, 1), (0, 2)),                            # 4 diagonal up
)
LINE_NAMES = ("middle row", "top row", "bottom row", "diagonal down", "diagonal up")
# How many lines a win fills. Five = the picture fills the whole board. (Four cannot be told from five at a glance:
# only two places differ, so it is left out.)
LINE_ODDS: dict[int, Fraction] = {1: Fraction(84, 100), 2: Fraction(13, 100), 3: Fraction(2, 100), 5: Fraction(1, 100)}
AVG_LINES = sum((n * p for n, p in LINE_ODDS.items()), Fraction(0))       # 1.21


def _complete(cells: frozenset) -> tuple[int, ...]:
    return tuple(i for i, ln in enumerate(LINES) if all(c in cells for c in ln))


def _shapes() -> dict[int, list[tuple[int, ...]]]:
    """Line sets a win can fill, by how many lines: only those whose places do not complete another line too."""
    out: dict[int, list[tuple[int, ...]]] = {}
    for n in LINE_ODDS:
        out[n] = [combo for combo in combinations(range(len(LINES)), n)
                  if _complete(frozenset(c for i in combo for c in LINES[i])) == combo]
    return out


SHAPES = _shapes()


def won_lines(grid: list[list[str]]) -> dict[int, str]:
    """{line: picture} of every complete line of a 3x3 grid."""
    out = {}
    for i, ln in enumerate(LINES):
        a, b, c = (grid[r][k] for r, k in ln)
        if a == b == c:
            out[i] = a
    return out


def chance(s: dict) -> Fraction:
    """The chance that this picture wins a roll."""
    return 1 / Fraction(str(s["odds"]))


def pay_frac(s: dict) -> Fraction:
    return Fraction(str(s["pays"]))


def table_rtp(symbols: list[dict]) -> Fraction:
    """Return to player: the sum of chance x payout x the average number of lines (1 = 100%)."""
    return sum((chance(s) * pay_frac(s) for s in symbols), Fraction(0)) * AVG_LINES


def table_hit(symbols: list[dict]) -> Fraction:
    """The chance that a roll wins at all."""
    return sum((chance(s) for s in symbols), Fraction(0))


def rtp_pct(rtp: Fraction) -> float:
    """In percent, rounded DOWN to 2 decimals: the return is never overstated."""
    return _floor(rtp * 10000) / 100


def edge_pct(rtp: Fraction) -> float:
    return round(100 - rtp_pct(rtp), 2)


def table_problem(symbols: list[dict]) -> str | None:
    """Why the reels cannot turn with these pictures, or None."""
    if len(symbols) < SYMBOLS_MIN:
        return f"the reels need at least {SYMBOLS_MIN} pictures switched on"
    if table_hit(symbols) > Fraction(95, 100):
        return "the odds add up to more than 95% - make some pictures rarer"
    return None


_DRAW = 10 ** 12


def roll_grid(symbols: list[dict], rng=None, force: tuple[str | None, int] | None = None) -> list[list[str]]:
    """One roll: which picture wins (or none) by its odds, how many lines it fills, then the nine pictures.
    `force` = (picture id or None, lines): test rolls only."""
    rng = rng or _RNG
    by_id = {s["id"]: s for s in symbols}
    win, count = None, 1
    if force is not None:
        win, count = force
        win = win if win in by_id else None
        count = count if count in LINE_ODDS else 1
    else:
        u, acc = rng.randrange(_DRAW), Fraction(0)
        for s in symbols:
            acc += chance(s)
            if u < acc * _DRAW:
                win = s["id"]
                break
        if win is not None:
            u, acc = rng.randrange(_DRAW), Fraction(0)
            for n, p in LINE_ODDS.items():
                acc += p
                if u < acc * _DRAW:
                    count = n
                    break
    want = rng.choice(SHAPES[count]) if win is not None else ()
    held = {c for i in want for c in LINES[i]}
    ids = [s["id"] for s in symbols]
    weights = [float(chance(s)) ** 0.5 for s in symbols]       # what fills the other places: the rare ones show up too, less often
    target = {i: win for i in want}
    for _ in range(2000):
        grid = [[win if (r, c) in held else rng.choices(ids, weights)[0] for c in range(3)] for r in range(3)]
        if won_lines(grid) == target:
            return grid
    # (practically unreachable) three different pictures per row and diagonal around the held places
    other = [i for i in ids if i != win][:3] or ids[:3]
    pattern = [[0, 0, 1], [1, 1, 0], [0, 0, 1]]
    return [[win if (r, c) in held else other[pattern[r][c] % len(other)] for c in range(3)] for r in range(3)]


def pays(stake: int, mult: Fraction) -> int:
    """What a stake is paid: stake x payout x lines, rounded down to whole coins."""
    return _floor(stake * mult)


# ---- odds and payouts worked out for a list of pictures ----------------------------------------

def _nice_odds(x: float) -> float:
    step = 0.5 if x < 10 else 1 if x < 100 else 5 if x < 500 else 10 if x < 2000 else 100
    return _num(max(ODDS_MIN, round(x / step) * step))


def _pay_step(x: Fraction) -> Fraction:
    return Fraction(1, 10) if x < 5 else Fraction(1, 2) if x < 10 else Fraction(1) if x < 50 else Fraction(5)


@lru_cache(maxsize=256)
def spread(n: int, hit: float = 33.0, rtp: float = 95.0) -> tuple[tuple[float, float], ...]:
    """(odds, payout) for `n` pictures, the first the most common and the last the rarest: about `hit` % of the
    rolls win, and the machine returns just under `rtp` %. Every picture gives back about the same share, so
    a rarer one pays more; the commonest pay at least x1.2."""
    n = max(1, n)
    hit_f, goal = min(90.0, max(5.0, hit)) / 100, Fraction(str(round(min(200.0, max(10.0, rtp)), 2))) / 100
    r = max(0.45, 125 ** (-1 / max(1, n - 1)))
    w = [r ** i for i in range(n)]
    odds = [_nice_odds(sum(w) / (hit_f * x)) for x in w]
    c = [1 / Fraction(str(o)) for o in odds]
    floor = Fraction(12, 10)
    budget = goal / AVG_LINES
    pay = [Fraction(0)] * n
    left, held = list(range(n)), Fraction(0)
    while left:                                             # pictures whose fair share is under the floor get the floor; the rest share what is left
        share = max(Fraction(0), budget - held) / len(left)
        low = [i for i in left if share / c[i] < floor]
        if not low:
            for i in left:
                pay[i] = share / c[i]
            break
        for i in low:
            pay[i] = floor
            held += floor * c[i]
            left.remove(i)
    pay = [max(Fraction(1), _floor(p / _pay_step(p)) * _pay_step(p)) for p in pay]
    pay = [min(Fraction(PAYS_MAX), p) for p in pay]
    for _ in range(200):                                    # rounding down left a little over: give it back in small steps
        room = budget - sum((a * b for a, b in zip(c, pay)), Fraction(0))
        fit = [i for i in range(n) if c[i] * _pay_step(pay[i]) <= room and pay[i] + _pay_step(pay[i]) <= PAYS_MAX]
        if not fit:
            break
        i = max(fit, key=lambda k: _pay_step(pay[k]) / pay[k] * -1)     # where the step changes the payout the least
        pay[i] += _pay_step(pay[i])
    return tuple((o, _num(float(p))) for o, p in zip(odds, pay))


# --------------------------------------------------------------------------
# pictures
# --------------------------------------------------------------------------

_SLUG = re.compile(r"[^a-z0-9]+")
_URL_OK = re.compile(r"^(?:https?://|/media/|/plugins/|/avatar/lib/|/games/api/slots/)[^\s\"'<>\\]*$", re.I)


def slug(v: Any) -> str:
    return _SLUG.sub("-", str(v or "").lower()).strip("-")[:40]


def _text(v: Any, limit: int) -> str:
    if v is None or isinstance(v, (dict, list, bool)):
        return ""
    return _cut(_CTRL.sub("", str(v)).strip(), limit).strip()


def _url(v: Any) -> str:
    s = str(v or "").strip()[:500] if isinstance(v, str) else ""
    return s if _URL_OK.match(s) and ".." not in s else ""


def _clamped(v: Any, lo: float, hi: float, default: float) -> float:
    f = _as_float(v)
    return _num(default if f is None else round(min(hi, max(lo, f)), 4))


def clean_symbol(raw: Any, taken: set[str] | None = None) -> dict | None:
    """A picture of the reels, every field present and in range (None: not one)."""
    if not isinstance(raw, dict):
        return None
    name = _text(raw.get("name"), NAME_MAX)
    base = slug(raw.get("id")) or slug(name)
    if not base:
        return None
    sid, n = base, 2
    while taken is not None and sid in taken:
        sid, n = f"{base[:36]}-{n}", n + 1
    lines = raw.get("lines")
    if isinstance(lines, str):
        lines = lines.splitlines()
    sounds = []
    for s in raw.get("sounds") if isinstance(raw.get("sounds"), list) else []:
        s = {"url": s} if isinstance(s, str) else s
        u = _url(s.get("url")) if isinstance(s, dict) else ""
        if u:
            sounds.append({"url": u, "seconds": _clamped(s.get("seconds"), 0, RESULT_MAX, 0), "name": _text(s.get("name"), 60)})
    on = _as_bool(raw.get("on", True))
    return {
        "id": sid, "name": name or sid, "on": on if isinstance(on, bool) else True,
        "image": _url(raw.get("image")), "talk": _url(raw.get("talk")),
        "odds": _clamped(raw.get("odds"), ODDS_MIN, ODDS_MAX, 50), "pays": _clamped(raw.get("pays"), 1, PAYS_MAX, 5),
        "zoom": _clamped(raw.get("zoom"), 0.3, 5, 1), "dx": _clamped(raw.get("dx"), -1.5, 1.5, 0), "dy": _clamped(raw.get("dy"), -1.5, 1.5, 0),
        "lines": [t for t in (_text(x, LINE_MAX) for x in (lines if isinstance(lines, list) else [])) if t][:LINES_MAX],
        "sounds": sounds[:SOUNDS_MAX], "clip": _text(raw.get("clip"), 200), "avatar": _text(raw.get("avatar"), 60),
    }


def clean_symbols(raw: Any) -> list[dict]:
    out, taken, on = [], set(), 0
    for r in raw if isinstance(raw, list) else []:
        s = clean_symbol(r, taken)
        if s is None:
            continue
        if s["on"] and on >= SYMBOLS_ON_MAX:
            s["on"] = False
        on += s["on"]
        taken.add(s["id"])
        out.append(s)
        if len(out) >= SYMBOLS_MAX:
            break
    return out


def balance(symbols: list[dict], hit: float, rtp: float) -> None:
    """Odds and payouts for the pictures that are on, by their place in the list (the first is the commonest)."""
    on = [s for s in symbols if s["on"]]
    if len(on) >= SYMBOLS_MIN:
        for s, (odds, pay) in zip(on, spread(len(on), float(hit), float(rtp))):
            s["odds"], s["pays"] = odds, pay


# What a new machine starts with: eight drawn pictures (static/symbols), the commonest first.
_STARTER = (
    ("cherries", "Cherries", ("Sweet. Sticky. Yours.", "A cherry on top for {user}!")),
    ("clover", "Clover", ("Lucky you, {user}.", "Four leaves, one winner.")),
    ("horseshoe", "Horseshoe", ("Straight off the horse.", "Somebody shoed a winner!")),
    ("bell", "Bell", ("Ding ding ding!", "Rung by {user}!")),
    ("diamond", "Diamond", ("Now that is a rock.", "Shine on, {user}.")),
    ("crown", "Crown", ("Bow to {user}!", "Heavy is the head that wins.")),
    ("seven", "Lucky Seven", ("Seven! Seven! SEVEN!", "The house hates this one.")),
    ("skull", "Skull", ("Death pays very well tonight.", "{win} for {user}. Take it to the grave.")),
)


def starter_symbols() -> list[dict]:
    rows = spread(len(_STARTER))
    return [clean_symbol({"id": i, "name": n, "image": f"{STATIC_URL}symbols/{i}.svg", "odds": o, "pays": p, "lines": list(t)})
            for (i, n, t), (o, p) in zip(_STARTER, rows)]


STARTER = starter_symbols()


@lru_cache(maxsize=32)
def _table_view(key: tuple) -> tuple[tuple[dict, ...], float, float, float]:
    """((id, odds, pays), ...) -> (rows with exact chances, return %, house edge %, winning rolls %)."""
    syms = [{"id": i, "odds": o, "pays": p} for i, o, p in key]
    rows = []
    for s in syms:
        c = chance(s)
        rows.append({"id": s["id"], "odds": s["odds"], "pays": s["pays"], "probability": round(float(c), 9), "pct": round(float(c) * 100, 4),
                     "rtp_pct": round(float(c * pay_frac(s) * AVG_LINES) * 100, 4)})
    rtp = table_rtp(syms)
    return tuple(rows), rtp_pct(rtp), edge_pct(rtp), round(float(table_hit(syms)) * 100, 2)


def table_view(symbols: list[dict]) -> tuple[tuple[dict, ...], float, float, float]:
    return _table_view(tuple((s["id"], s["odds"], s["pays"]) for s in symbols))


def mult_label(m: Any) -> str:
    f = Fraction(str(m))
    return "×" + (str(int(f)) if f.denominator == 1 else f"{float(f):g}")


# --------------------------------------------------------------------------
# voices
# --------------------------------------------------------------------------
# A picture can say something when it wins: a line of text (a bubble on the machine) and a voice. The voice is
# one of its own sound files, or one the bot sends for this roll: what will be said is already in the STATE when
# the reels start (game.roll.say), so a bot with a text-to-speech has the whole spin to answer POST /voice.

VOICES: "OrderedDict[str, tuple[bytes, str]]" = OrderedDict()      # the bot's voices of the last few rolls (memory only)
VOICES_KEPT = 6


def _sniff(data: bytes) -> str:
    if data[:4] == b"RIFF":
        return ".wav"
    if data[:4] == b"OggS":
        return ".ogg"
    if data[:4] == b"fLaC":
        return ".flac"
    if data[4:8] == b"ftyp":
        return ".m4a"
    if data[:4] == b"\x1aE\xdf\xa3":
        return ".webm"
    return ".mp3" if data[:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0) else ""


def audio_seconds(data: bytes, ext: str) -> float:
    """How long a sound is: ffprobe when it is there, a wav's own header, else a guess from its size."""
    try:
        with tempfile.NamedTemporaryFile(suffix=ext or ".bin", delete=False) as f:
            f.write(data)
        try:
            r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", f.name],
                               capture_output=True, text=True, timeout=10)
            v = _as_float(r.stdout.strip())
            if v and v > 0:
                return round(v, 2)
        finally:
            Path(f.name).unlink(missing_ok=True)
    except (OSError, subprocess.SubprocessError):
        pass
    if ext == ".wav":
        try:
            with wave.open(io.BytesIO(data)) as w:
                return round(w.getnframes() / w.getframerate(), 2)
        except (wave.Error, EOFError, ZeroDivisionError):
            pass
    return round(max(1.0, len(data) / 16000), 2)


# --------------------------------------------------------------------------
# the game
# --------------------------------------------------------------------------

_SL_THEMES = ("infernal", "vegas", "neon", "cyberpunk", "royal", "frost")
_SL_OUTCOMES = {"no_bets": "No bets - no roll", "stopped": "Stopped - bets refunded",
                "restart": "Settled after a restart", "error": "Settled after an error"}


AUTO_KEYS = ("auto_odds", "auto_hit", "auto_return")


class Slots(RoundGame):
    key = "slots"
    title = "Slot Machine"
    id_prefix = "sl"
    PHASES = ("betting", "spinning", "over")
    STAT_KEYS = ("rolls", "wins", "stopped", "total_bet", "total_paid", "house_net")

    DEFAULTS: dict[str, Any] = {
        # placement: scene centre in % of the 1920x1080 stage; scale x the 1300x980 scene
        "x": 50, "y": 50, "scale": 0.85,
        "theme": "infernal",            # infernal | vegas | neon | royal | frost
        "color_body": "", "color_trim": "", "color_light": "",     # your own colours over the theme's ("" = the theme's)
        "title": "Hell Slots",          # the sign on top (your branding)
        "show_rules": True,             # how to play, while bets are open
        "show_players": True, "players_max": 8,
        "show_pays": True,              # the pay table: every picture, its payout and odds
        "show_history": True,           # the strip of the last rolls
        "show_say": True,               # the bubble with what the winner says
        "sfx": True, "sfx_volume": 0.6,
        "voice_volume": 1.0,            # the winner's voice on the overlay
        "hide_when_idle": True,
        "commands_text": "",            # e.g. "!slots 100" (your bot's commands)
        "bet_seconds": 15,              # from the first bet to the roll; 0 = roll at once
        "spin_seconds": 6.5,            # lever to the last reel
        "result_seconds": 8,            # a win stays up (longer while its voice plays)
        "lose_seconds": 4,              # nothing: stays up shorter
        "currency": "coins",            # your bot's coin name, shown after amounts
        "min_bet": 1, "max_bet": 250,   # per player per roll; 0 = no max
        "big_win": 15,                  # from this many times the stake it is a BIG WIN
        "spin_clip": "", "win_clip": "", "big_clip": "", "lose_clip": "",      # soundboard clips
        # odds and payouts worked out from the order of the pictures (first = commonest) whenever that changes:
        # about auto_hit % of the rolls win, about auto_return % comes back. Off = every picture keeps its own numbers
        "auto_odds": True, "auto_hit": 33, "auto_return": 95,
        "symbols": STARTER,             # the pictures (GET/POST /games/api/slots/symbols)
    }
    SCHEMA: dict[str, tuple] = {
        "x": ("num", 0, 100), "y": ("num", 0, 100), "scale": ("num", 0.2, 5),
        "theme": ("enum", _SL_THEMES), "color_body": ("color",), "color_trim": ("color",), "color_light": ("color",),
        "title": ("name", ROUND_TITLE_MAX),
        "show_rules": ("bool",), "show_players": ("bool",), "players_max": ("int", 1, 20),
        "show_pays": ("bool",), "show_history": ("bool",), "show_say": ("bool",), "sfx": ("bool",), "sfx_volume": ("num", 0, 1),
        "voice_volume": ("num", 0, 1),
        "hide_when_idle": ("bool",), "commands_text": ("str", COMMANDS_TEXT_MAX),
        "bet_seconds": ("num", 0, 300), "spin_seconds": ("num", 4, 15), "result_seconds": ("num", 3, 40),
        "lose_seconds": ("num", 2, 40),
        "currency": ("name", 24), "min_bet": ("int", 1, 1e9), "max_bet": ("int", 0, 1e12), "big_win": ("num", 1, 100000),
        "spin_clip": ("str", 200), "win_clip": ("str", 200), "big_clip": ("str", 200), "lose_clip": ("str", 200),
        "auto_odds": ("bool",), "auto_hit": ("num", 5, 50), "auto_return": ("num", 70, 120),
        "symbols": ("str", 1),                              # (read by validate_config, which keeps it as a list)
    }
    APPEARANCE = ("x", "y", "scale", "theme", "color_body", "color_trim", "color_light", "title", "show_rules", "show_players",
                  "players_max", "show_pays", "show_history", "show_say", "sfx", "sfx_volume")

    def default_path(self) -> Path:
        return SLOTS_PATH

    def validate_config(self, raw: Any) -> dict:
        raw = dict(raw) if isinstance(raw, dict) else {}
        symbols = raw.pop("symbols", None)
        out = super().validate_config(raw)
        if out["max_bet"] and out["max_bet"] < out["min_bet"]:
            out["max_bet"] = 0
        if isinstance(symbols, list):
            out["symbols"] = clean_symbols(symbols)
        if out["auto_odds"]:
            out["symbols"] = json.loads(json.dumps(out["symbols"]))      # (never the shared defaults)
            balance(out["symbols"], out["auto_hit"], out["auto_return"])
        return out

    def reels(self) -> list[dict]:
        """The pictures that are switched on now (the next roll's)."""
        return [s for s in self.cfg["symbols"] if s["on"]]

    # ---- a roll -----------------------------------------------------------------

    def _new(self, *, test: bool = False) -> dict:
        now = round(time.time(), 3)
        return {"id": f"sl-{secrets.token_hex(4)}", "test": test, "phase": "betting", "started_at": now, "phase_at": now, "ends_at": None,
                "bets": {}, "puller": None, "symbols": json.loads(json.dumps(self.reels())), "roll": None, "next": None, "force": None,
                "debits": 0, "credits": 0, "totals": {}, "log": [], "ever_bet": False, "outcome": None, "summary": None,
                "last": None, "currency": self.cfg["currency"]}

    def clean_game(self, raw: Any) -> dict | None:
        if isinstance(raw, dict):
            raw = dict(raw)                              # (a hand-edited file: the shared reader wants a list and a dict here)
            if not isinstance(raw.get("log"), list):
                raw["log"] = []
            if not isinstance(raw.get("totals"), dict):
                raw["totals"] = {}
        g = _round_common(raw, self.PHASES)
        if g is None:
            return None

        def stake(v):
            a = _strict_int(v)
            return a if a and a > 0 else None

        symbols = clean_symbols(raw.get("symbols"))
        ids = {s["id"] for s in symbols}
        roll, rr = None, raw.get("roll")
        if isinstance(rr, dict) and isinstance(rr.get("grid"), list) and len(rr["grid"]) == 3 \
                and all(isinstance(r, list) and len(r) == 3 and all(isinstance(x, str) and x in ids for x in r) for r in rr["grid"]):
            roll = self._roll_of(symbols, [list(r) for r in rr["grid"]], _strict_int(rr.get("seed")) or 0,
                                 min(20000, max(1000, _strict_int(rr.get("ms")) or 6500)))
            roll["resolved"] = bool(rr.get("resolved"))
        nxt = self.clean_game({**raw["next"], "next": None}) if isinstance(raw.get("next"), dict) else None
        g.update({"bets": _round_players(raw.get("bets"), stake), "puller": _clean_user(raw.get("puller")), "symbols": symbols,
                  "roll": roll, "next": nxt, "force": None})
        return g

    @staticmethod
    def _roll_of(symbols: list[dict], grid: list[list[str]], seed: int, ms: int) -> dict:
        """A roll's record: everything about the win is read off the nine pictures."""
        won = won_lines(grid)
        win = next(iter(won.values()), None)
        lines = sorted(i for i, s in won.items() if s == win)
        sym = next((s for s in symbols if s["id"] == win), None)
        mult = pay_frac(sym) * len(lines) if sym else Fraction(0)
        return {"grid": grid, "win": win, "lines": lines, "pays": sym["pays"] if sym else 0, "mult": _num(float(mult)),
                "seed": seed, "ms": ms, "say": None, "resolved": False}

    def _log(self, events: list[dict]) -> None:
        """Coin movements go to the roll they belong to: bets for the next one are kept apart."""
        g = self.g
        nxt = g.get("next") if g else None
        if nxt is None:
            return super()._log(events)
        super()._log([e for e in events if e.get("roll_id") != nxt["id"]])
        self.g = nxt
        try:
            super()._log([e for e in events if e.get("roll_id") == nxt["id"]])
        finally:
            self.g = g

    # ---- money ----------------------------------------------------------------

    def _top(self, g: dict) -> Fraction:
        return max((pay_frac(s) for s in g["symbols"]), default=Fraction(0)) * max(LINE_ODDS)

    def _player(self, g: dict, user: str) -> dict:
        bet = g["bets"].get(user, 0)
        return {"user": user, "bet": bet, "max_win": _floor(bet * self._top(g))}

    def players_view(self, g: dict) -> list[dict]:
        rows = [self._player(g, u) for u in g["bets"]]
        rows.sort(key=lambda p: (-p["bet"], p["user"].lower()))
        return rows

    def table_bets(self) -> list[dict]:
        g = self.g
        if g is None:
            return []
        out = [{"user": u, "amount": a} for u, a in g["bets"].items()]
        if g["next"]:
            out += [{"user": u, "amount": a, "next": True} for u, a in g["next"]["bets"].items()]
        return out

    # ---- API actions -------------------------------------------------------------

    def _open(self, seconds: float | None, *, test: bool = False) -> None:
        self.g = self._new(test=test)
        self.hidden = False
        self._set_phase("betting", float(self.cfg["bet_seconds"]) if seconds is None else seconds)

    def start_game(self, params: dict) -> tuple[int, dict]:
        """Open the bets without one (a bet does that by itself)."""
        if self.g is not None:
            return 409, {"error": "the machine is busy", "phase": self.phase}
        why = table_problem(self.reels())
        if why:
            return 400, {"error": why}
        secs = _as_float(params.get("seconds"))
        secs = max(5.0, float(self.cfg["bet_seconds"])) if secs is None else min(300.0, max(5.0, secs))
        self._open(secs, test=_flag(params.get("test")))
        self.save()
        return 200, {"started": self.g["id"], "rtp_pct": table_view(self.g["symbols"])[1]}

    def place(self, params: dict) -> tuple[int, dict]:
        user = _clean_user(params.get("user"))
        if not user:
            return 400, {"error": "user required"}
        g = self.g
        why = table_problem(self.reels()) if g is None or g["phase"] != "betting" else None
        if why:
            return 400, {"error": why}
        later = g is not None and g["phase"] != "betting"            # the reels are turning: this one is for the next roll
        table = (g["next"] if later else g) or {"bets": {}}
        if user not in table["bets"] and len(table["bets"]) >= ROUND_PLAYERS_MAX:
            return 400, {"error": f"the machine is full ({ROUND_PLAYERS_MAX} players)"}
        have = table["bets"].get(user, 0)
        amt, err = self._coins(params.get("amount"), have)
        if err:
            return 400, {"error": err}
        opened = g is None
        if opened:
            self._open(None)
            g = self.g
        if later and g["next"] is None:
            g["next"] = self._new()
        t = g["next"] if later else g
        t["bets"][user] = have + amt
        t["puller"] = t["puller"] or user
        t["ever_bet"] = True
        logged = self._persist([_ev("debit", user, amt, "add" if have else "bet", t["id"], "Slots", t["id"])])
        if opened and self.cfg["bet_seconds"] <= 0:
            self.step()                                               # no window: the lever goes down with the bet
        return 200, {"amount": amt, "total": t["bets"][user], "roll": t["id"], "next": later,
                     "rolls_in_ms": self.timing(time.time())["ends_in_ms"] if self.phase == "betting" else None,
                     "debits": _debits(logged), "player": self._player(t, user)}

    def remove(self, params: dict) -> tuple[int, dict]:
        """Take a bet back: from the open window, or the one waiting for the next roll."""
        g = self.g
        user = _clean_user(params.get("user"))
        if not user:
            return 400, {"error": "user required"}
        if g is None:
            return self._closed()
        t = g if g["phase"] == "betting" else g["next"]
        amt = t["bets"].pop(user, 0) if t else 0
        if not amt:
            if g["phase"] != "betting" and user in g["bets"]:
                return self._closed()
            return 400, {"error": f"@{user} has no bet to take back"}
        logged = self._persist([_ev("credit", user, amt, "refund", t["id"], "Bet (taken back)", t["id"])])
        if t is g["next"] and not t["bets"]:
            g["next"] = None
            self.save()
        elif t["puller"] == user:
            t["puller"] = next(iter(t["bets"]), None)
            self.save()
        return 200, {"credits": _aggregate_credits(logged, "amount"), "ledger": logged}

    def test_roll(self, params: dict) -> tuple[int, dict]:
        """A roll for show: made-up bets, nothing in the ledger. `symbol` picks the winner (that is what it is for:
        hearing a picture's voice), "none" a losing roll, `lines` how many it fills."""
        if self.g is not None:
            return 409, {"error": "the machine is busy", "phase": self.phase}
        why = table_problem(self.reels())
        if why:
            return 400, {"error": why}
        want = str(params.get("symbol") or "").strip().lower()
        ids = [s["id"] for s in self.reels()]
        if want and want not in ("none", "random") and want not in ids:
            return 404, {"error": f"no picture {want!r} on the reels"}
        self._open(1.0, test=True)
        g = self.g
        n = _strict_int(_as_float(params.get("lines")) or 0) or 1
        if want == "none":
            g["force"] = [None, 1]
        elif want and want != "random":
            g["force"] = [want, n if n in LINE_ODDS else 1]
        g["bets"] = {"alice": 100, "bob": 25, "carol": 60}
        g["puller"], g["ever_bet"] = "alice", True
        for u, a in g["bets"].items():
            g["totals"][u] = {"bet": a, "paid": 0}
            g["debits"] += a
        self.step()
        return 200, {"started": g["id"], "test": True}

    def user_view(self, name: Any) -> dict:
        user = _clean_user(name)
        g = self.g
        here = self._player(g, user) if g and user in g["bets"] else None
        nxt = self._player(g["next"], user) if g and g["next"] and user in g["next"]["bets"] else None
        return {"user": user, "player": here, "next": nxt, "session": self.ledger.session(user, self.key)}

    # ---- the roll ---------------------------------------------------------------

    def advance(self) -> None:
        ph = self.g["phase"]
        if ph == "betting":
            self._spin()
        elif ph == "spinning":
            self._land()
        else:
            self._after()

    def _spin(self) -> None:
        """The window closed: the server rolls, the overlay turns the reels to it."""
        g = self.g
        if not g["bets"]:
            self._to_idle()                                 # nobody bet (or everybody took it back)
            return
        force = tuple(g["force"]) if g["test"] and g["force"] else None
        grid = roll_grid(g["symbols"], force=force)
        secs = float(self.cfg["spin_seconds"])
        g["roll"] = self._roll_of(g["symbols"], grid, secrets.randbits(31), int(round(secs * 1000)))
        g["roll"]["say"] = self._say(g)
        self._set_phase("spinning", secs)
        self._clip("spin_clip")
        self.save()

    def _symbol(self, sid: str | None) -> dict | None:
        return next((s for s in self.g["symbols"] if s["id"] == sid), None) if self.g and sid else None

    def _say(self, g: dict) -> dict | None:
        """What the winning picture will say when the reels stop (None: nothing won, or it has nothing to say)."""
        roll = g["roll"]
        s = next((x for x in g["symbols"] if x["id"] == roll["win"]), None)
        if s is None:
            return None
        top = max(g["bets"], key=lambda u: g["bets"][u])
        text = _RNG.choice(s["lines"]) if s["lines"] else ""
        for k, v in (("{user}", f"@{top}"), ("{win}", f"{pays(g['bets'][top], pay_frac(s) * len(roll['lines'])):,} {g['currency']}"),
                     ("{name}", s["name"])):
            text = text.replace(k, v)
        snd = _RNG.choice(s["sounds"]) if s["sounds"] else None
        return {"symbol": s["id"], "name": s["name"], "text": _cut(text, 200), "url": snd["url"] if snd else "",
                "seconds": snd["seconds"] if snd else 0, "by": "avatar" if s["avatar"] else "overlay", "avatar": s["avatar"],
                "needs_voice": snd is None, "at_ms": 0}

    def _resolve(self) -> list[dict]:
        """Settle the roll (once): every stake is paid stake x payout x lines, rounded down."""
        g = self.g
        r = g["roll"]
        if r is None or r["resolved"]:
            return []
        r["resolved"] = True
        s = self._symbol(r["win"])
        mult = pay_frac(s) * len(r["lines"]) if s else Fraction(0)
        n = len(r["lines"])
        label = f"{s['name']} {mult_label(s['pays'])}" + (f" on {n} lines" if n > 1 else "") if s else ""
        events, results = [], []
        for u, stake in g["bets"].items():
            pay = pays(stake, mult)
            if pay > 0:
                events.append(_ev("credit", u, pay, "payout", g["id"], label, g["id"]))
            results.append({"user": u, "bet": stake, "paid": pay, "net": pay - stake})
        g["bets"] = {}
        results.sort(key=lambda x: (-x["paid"], -x["bet"], x["user"].lower()))
        g["last"] = {"win": s["id"] if s else None, "name": s["name"] if s else "", "lines": r["lines"], "mult": r["mult"],
                     "big": bool(s) and r["mult"] >= self.cfg["big_win"], "results": results,
                     "total_bet": sum(x["bet"] for x in results), "total_paid": sum(x["paid"] for x in results)}
        return events

    def _land(self) -> None:
        g = self.g
        if g["roll"] is None:                                # (a damaged file: no roll to land - the stakes go back)
            self._persist(self.open_settlement())
            self._to_idle()
            return
        events = self._resolve()
        won, big = g["last"]["win"], g["last"]["big"]
        say = g["roll"]["say"]
        secs = float(self.cfg["result_seconds"] if won else self.cfg["lose_seconds"])
        if say and say["seconds"]:
            secs = min(RESULT_MAX, max(secs, say["seconds"] + 1.2))
        self._set_phase("over", secs)
        self._persist(events)
        g["outcome"] = "win" if won else "lose"
        g["summary"] = self.summary(g["outcome"])
        self._record_game(g["summary"])
        self.save()
        self._clip(("big_clip" if big and self.cfg["big_clip"] else "win_clip") if won else "lose_clip")
        s = self._symbol(won)
        if s and s["clip"]:
            _soon(_fire_clip(s["clip"], "slots picture"))    # (in a test roll too: hearing it is what the test is for)
        if say and say["url"] and say["by"] == "avatar":
            _soon(self._speak(g["id"], say))

    def _after(self) -> None:
        nxt = self.g["next"]
        if nxt and nxt["bets"]:
            nxt["symbols"] = json.loads(json.dumps(self.reels())) if table_problem(self.reels()) is None else nxt["symbols"]
            self.g = nxt
            secs = float(self.cfg["bet_seconds"])
            self._set_phase("betting", secs)
            if secs <= 0:
                self._spin()
            else:
                self.save()
            return
        self._to_idle()

    def _refund_next(self) -> list[dict]:
        nxt = self.g["next"]
        if not nxt:
            return []
        events = [_ev("credit", u, a, "refund", nxt["id"], "Bet (stopped)", nxt["id"]) for u, a in nxt["bets"].items()]
        nxt["bets"] = {}
        return events

    def open_settlement(self) -> list[dict]:
        g = self.g
        events = self._refund_next()
        if g["phase"] == "spinning":
            events = self._resolve() + events                # the reels are turning: what was rolled counts
        for u, amt in list(g["bets"].items()):
            events.append(_ev("credit", u, amt, "refund", g["id"], "Bet (stopped)", g["id"]))
        g["bets"] = {}
        return events

    def summary(self, outcome: str) -> dict:
        g = self.g
        r, last = g["roll"], g["last"]
        out = {"outcome": outcome, "text": _SL_OUTCOMES.get(outcome, outcome), "win": None, "grid": r["grid"] if r else None,
               "total_bet": g["debits"], "total_paid": g["credits"], "house_net": g["debits"] - g["credits"],
               "players": self.players_summary(), "puller": g["puller"], "test": bool(g.get("test")), "currency": g["currency"]}
        if last:
            s = self._symbol(last["win"])
            n = len(last["lines"])
            if s:
                out["win"] = {k: s[k] for k in ("id", "name", "image", "pays", "zoom", "dx", "dy")}
                out["text"] = f"{s['name']} {mult_label(s['pays'])}" + (f" on {n} lines = {mult_label(last['mult'])}" if n > 1 else "")
            else:
                out["text"] = "No win"
            out.update({"lines": last["lines"], "mult": last["mult"], "big": last["big"],
                        "total_bet": last["total_bet"], "total_paid": last["total_paid"]})      # (without bets that were taken back)
        return out

    def record(self, s: dict) -> None:
        st = self._st
        if s["outcome"] in ("win", "lose") or s.get("lines") is not None:
            st["rolls"] += 1
            st["wins"] += bool(s.get("win"))
        else:
            st["stopped"] += 1
        st["total_bet"] += s["total_bet"]
        st["total_paid"] += s["total_paid"]
        st["house_net"] += s["house_net"]

    # ---- the winner's voice -------------------------------------------------------

    def set_voice(self, url: str, seconds: float, text: str) -> tuple[int, dict]:
        """The bot's voice (and / or words) for the roll that is on: it plays when the reels stop, or right away
        when they already have."""
        g = self.g
        r = g["roll"] if g else None
        if r is None or g["phase"] not in ("spinning", "over"):
            return 409, {"error": "no roll is on"}
        s = self._symbol(r["win"])
        if s is None:
            return 409, {"error": "nothing won this roll"}
        say = r["say"]
        if text:
            say["text"] = _cut(text, 200)
        if url:
            say.update({"url": url, "seconds": seconds, "needs_voice": False, "by": "avatar" if s["avatar"] else "overlay"})
        if g["phase"] == "over":
            now = time.time()
            say["at_ms"] = max(0, int(round((now - g["phase_at"]) * 1000)))
            ends = min(g["phase_at"] + RESULT_MAX, now + (seconds + 1.2 if url else 3.0))
            if ends > g["ends_at"]:
                g["ends_at"] = round(ends, 3)
                self._arm(g["ends_at"])
            if url and say["by"] == "avatar":
                _soon(self._speak(g["id"], say))
        self.save()
        return 200, {"roll": g["id"], "say": dict(say)}

    async def _speak(self, gid: str, say: dict) -> None:
        """Have an avatar of the Avatars module say it, mouth and all. When that does not work out (not installed,
        no such avatar) the overlay plays it instead."""
        ok, why = False, "the Avatars module is not running"
        try:
            client = _client()
            if client is not None:
                url, kw = say["url"], {}
                local = await asyncio.to_thread(_sound_bytes, url)
                if local is not None:
                    kw = {"content": local[0], "headers": {"content-type": local[1]}}
                elif re.match(r"^https?://", url):
                    kw = {"json": {"url": url}}
                if kw:
                    async with client as c:
                        r = await c.post(f"/avatar/api/avatars/{quote(say['avatar'], safe='')}/speak", **kw)
                        ok, why = r.status_code == 200, f"HTTP {r.status_code}"
        except Exception as exc:
            why = str(exc) or type(exc).__name__
        if ok:
            return
        log.info("[games] slots: avatar %r could not say it (%s) - the overlay plays it", say["avatar"], why)
        g = self.g
        if g is not None and g["id"] == gid and g["roll"] and g["roll"]["say"] is say:
            say["by"] = "overlay"
            say["at_ms"] = max(0, int(round((time.time() - g["phase_at"]) * 1000)))
            await HUB.broadcast_state(self)

    # ---- views --------------------------------------------------------------------

    @staticmethod
    def _faces(symbols: list[dict]) -> tuple[list[dict], float, float, float]:
        rows, rtp, edge, hit = table_view(symbols)
        return [{**{k: s[k] for k in ("id", "name", "image", "talk", "odds", "pays", "zoom", "dx", "dy")}, "pct": r["pct"]}
                for s, r in zip(symbols, rows)], rtp, edge, hit

    def _recent(self, limit: int = 10) -> list[dict]:
        """The last rolls, newest first (not the one whose reels are still turning)."""
        out = []
        for e in self.history:
            res = e.get("result") or {}
            if res.get("lines") is None:
                continue
            out.append({"id": e["id"], "win": res.get("win"), "mult": res.get("mult") or 0})
            if len(out) >= limit:
                break
        return out

    def _last_grid(self) -> list | None:
        return next(((e.get("result") or {}).get("grid") for e in self.history if (e.get("result") or {}).get("grid")), None)

    def game_view(self, now: float) -> dict:
        g, cfg = self.g, self.cfg
        faces, rtp, edge, hit = self._faces(g["symbols"])
        roll = None
        if g["roll"] is not None and g["phase"] in ("spinning", "over"):
            roll = {k: g["roll"][k] for k in ("grid", "win", "lines", "pays", "mult", "seed", "ms", "say")}
        players, nxt = self.players_view(g), g["next"]
        return {"id": g["id"], "test": g["test"], "phase": g["phase"], **self.timing(now), "puller": g["puller"],
                "symbols": faces, "rtp_pct": rtp, "house_edge_pct": edge, "hit_pct": hit, "roll": roll,
                "players": players, "on_the_line": sum(p["bet"] for p in players) or (g["last"] or {}).get("total_bet", 0),
                "next": {"players": self.players_view(nxt), "total": sum(nxt["bets"].values())} if nxt and nxt["bets"] else None,
                "last": g["last"], "outcome": g.get("outcome"), "summary": g.get("summary"), "recent": self._recent(),
                "before": self._last_grid() if g["phase"] != "over" else None, "currency": g["currency"],
                "min_bet": cfg["min_bet"], "max_bet": cfg["max_bet"], "commands_text": cfg["commands_text"]}

    def idle_view(self) -> dict:
        cfg = self.cfg
        faces, rtp, edge, hit = self._faces(self.reels())
        return {"symbols": faces, "rtp_pct": rtp, "house_edge_pct": edge, "hit_pct": hit, "recent": self._recent(),
                "before": self._last_grid(), "currency": cfg["currency"], "problem": table_problem(self.reels())}

    def symbols_payload(self) -> dict:
        """GET /symbols: the whole library and what the pictures that are on add up to."""
        on = self.reels()
        rows, rtp, edge, hit = table_view(on)
        by = {r["id"]: r for r in rows}
        return {"symbols": [{**s, "pct": by.get(s["id"], {}).get("pct"), "return_pct": by.get(s["id"], {}).get("rtp_pct")}
                            for s in self.cfg["symbols"]],
                "on": len(on), "rtp_pct": rtp, "house_edge_pct": edge, "hit_pct": hit, "problem": table_problem(on),
                **{k: self.cfg[k] for k in AUTO_KEYS},
                "limits": {"on_min": SYMBOLS_MIN, "on_max": SYMBOLS_ON_MAX, "max": SYMBOLS_MAX}}

    def bets_payload(self) -> dict:
        cfg = self.cfg
        on = self.reels()
        rows, rtp, edge, hit = table_view(on)
        notes = [n for n in (table_problem(on), "this machine pays back more than 100%: the house loses on average" if rtp > 100 else None) if n]
        return {"ok": True, "game": self.key, "currency": cfg["currency"], "min_bet": cfg["min_bet"], "max_bet": cfg["max_bet"],
                "symbols": [{"id": s["id"], "name": s["name"], **{k: v for k, v in r.items() if k != "id"}} for s, r in zip(on, rows)],
                "lines": [{"lines": n, "probability": float(p), "pct": round(float(p) * 100, 2)} for n, p in LINE_ODDS.items()],
                "average_lines": float(AVG_LINES), "win_lines": list(LINE_NAMES),
                "rtp_pct": rtp, "house_edge_pct": edge, "hit_pct": hit, "notes": notes,
                "rules": [
                    f"Three reels, three rows, five win lines (three rows, two diagonals). A bet starts the machine: "
                    f"{_num(cfg['bet_seconds'])} s later the reels turn once for everybody who bet.",
                    "The server draws which picture wins (or none) from the odds above with secrets.SystemRandom, then how many "
                    "lines it fills (`lines`), then lays out the nine pictures so that only those lines are complete.",
                    "A win pays stake x the picture's payout for each line it fills, rounded down to whole coins; anything else loses.",
                    f"Return = the sum of chance x payout x {float(AVG_LINES)} lines on average = {rtp}%, so the house edge is {edge}%. "
                    "There is no hidden setting: the list above IS the odds.",
                    "Every bet is against the bank: POST /bet debits, a win credits (reason payout). A bet is for one roll. A bet "
                    "made while the reels turn is for the next roll (`next`: true).",
                    "/remove takes a bet back while its window is open (or while it waits for the next roll)."]}

    def validate(self, params: dict) -> dict:
        amt, err = self._coins(params.get("amount")) if params.get("amount") not in (None, "") else (None, "amount required")
        on = self.g["symbols"] if self.g and self.g["phase"] == "betting" else self.reels()
        err = err or table_problem(on)
        out: dict[str, Any] = {"valid": err is None, "amount": amt, "rtp_pct": table_view(on)[1]}
        if err:
            out["error"] = err
        else:
            out["pays"] = [{"id": s["id"], "name": s["name"], "pays": s["pays"], "one_line": pays(amt, pay_frac(s)),
                            "full_board": pays(amt, pay_frac(s) * max(LINE_ODDS))} for s in on]
        return out


SLOTS = Slots()          # restores a running roll from games_slots.json (settled by the plugin)


# --------------------------------------------------------------------------
# what the Games pages need to load this game (see core.register_game)
# --------------------------------------------------------------------------

OVERLAY = {
    "script": "slots.js",
    "stateful": True,
    "appearance": list(Slots.APPEARANCE),
    # mirrors the defaults of the game's config section, for a renderer that runs before its first config message
    "defaults": {k: v for k, v in Slots.DEFAULTS.items()
                 if k not in ("symbols", "min_bet", "max_bet", "spin_clip", "win_clip", "big_clip", "lose_clip", *AUTO_KEYS)},
}


# --------------------------------------------------------------------------
# pictures: saving, uploads, the Avatars module
# --------------------------------------------------------------------------

async def _save_symbols(symbols: list[dict], **settings) -> None:
    from hexcast_plugins.games import core
    section = {**SLOTS.cfg, **settings, "symbols": symbols}
    core.CONFIG = core.save_config({**core.CONFIG, "slots": section})
    await HUB.broadcast_config()
    await HUB.broadcast_state(SLOTS)


def _symbols_reply(**extra) -> dict:
    return {"ok": True, **extra, **SLOTS.symbols_payload()}


_SAFE = re.compile(r"[^A-Za-z0-9_-]+")
_MAGIC = ((b"\x89PNG", {".png"}), (b"\xff\xd8", {".jpg", ".jpeg"}), (b"GIF8", {".gif"}), (b"RIFF", {".webp"}))


def _store(stem: str, ext: str, data: bytes) -> str:
    """Write an upload under a name of its own -> its URL (never over another one: a picture may be on the reels twice)."""
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    name = (_SAFE.sub("_", stem).strip("_-")[:40] or "file") + f"-{secrets.token_hex(3)}{ext}"
    (FILES_DIR / name).write_bytes(data)
    return FILES_URL + name


def _picture_size(data: bytes, ext: str) -> tuple[int, int] | None:
    """(width, height) of a png / gif / webp / jpg from its header."""
    try:
        if ext == ".png":
            return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        if ext == ".gif":
            return int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")
        if ext == ".webp":
            kind = data[12:16]
            if kind == b"VP8X":
                return int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
            if kind == b"VP8L":
                b = int.from_bytes(data[21:25], "little")
                return (b & 0x3FFF) + 1, ((b >> 14) & 0x3FFF) + 1
            return int.from_bytes(data[26:28], "little") & 0x3FFF, int.from_bytes(data[28:30], "little") & 0x3FFF
        i = 2
        while i + 9 < len(data) and data[i] == 0xFF:                  # jpg: the frame header holds it
            if 0xC0 <= data[i + 1] <= 0xCF and data[i + 1] not in (0xC4, 0xC8, 0xCC):
                return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
            i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    except IndexError:
        pass
    return None


def shrink(data: bytes, ext: str) -> tuple[bytes, str]:
    """A picture at most IMAGE_SIDE wide and high. The tab shrinks what it uploads itself (in the browser); this is for
    a bot's uploads. Needs ffmpeg - without it, or when it cannot, the picture stays as it is (the overlay still draws
    it only once, into a small tile)."""
    size = _picture_size(data, ext)
    if size is None or max(size) <= IMAGE_SIDE or ext == ".gif":
        return data, ext
    try:
        r = subprocess.run(["ffmpeg", "-v", "error", "-i", "pipe:0", "-frames:v", "1",
                            "-vf", f"scale={IMAGE_SIDE}:{IMAGE_SIDE}:force_original_aspect_ratio=decrease:flags=lanczos",
                            "-f", "image2pipe", "-c:v", "png", "pipe:1"], input=data, capture_output=True, timeout=20)
        if r.returncode == 0 and r.stdout.startswith(b"\x89PNG"):
            return r.stdout, ".png"
    except (OSError, subprocess.SubprocessError):
        pass
    return data, ext


def _local_file(url: str) -> Path | None:
    if not url.startswith(FILES_URL):
        return None
    p = FILES_DIR / Path(url[len(FILES_URL):]).name           # .name: a crafted path cannot leave the folder
    return p if p.is_file() else None


def _sound_bytes(url: str) -> tuple[bytes, str] | None:
    """A sound of ours: (bytes, type). None = somebody else's address."""
    m = re.match(r"^/games/api/slots/voice/([\w-]+)$", url)
    if m:
        return VOICES.get(m.group(1))
    p = _local_file(url)
    return (p.read_bytes(), SOUND_TYPES.get(p.suffix.lower(), "application/octet-stream")) if p else None


def _sweep(before: list[dict], after: list[dict]) -> None:
    """Delete the uploads that no picture uses any more."""
    def used(symbols):
        return {u for s in symbols for u in (s["image"], s["talk"], *(x["url"] for x in s["sounds"])) if u}
    keep = used(after) | (used(SLOTS.g["symbols"]) if SLOTS.g else set())
    for u in used(before) - keep:
        p = _local_file(u)
        if p is not None:
            try:
                p.unlink()
            except OSError:
                pass


async def _avatar_models() -> list[dict] | None:
    """The Avatars module's models as pictures for the reels, or None when it is not installed. A PNGtuber gives its
    idle and its talking picture; other models give their icon, or nothing (the tab then takes a picture of the
    avatar that wears it)."""
    client = _client()
    if client is None:
        return None
    try:
        async with client as c:
            r = await c.get("/avatar/api/models")
            a = await c.get("/avatar/api/avatars")
            if r.status_code != 200 or a.status_code != 200:
                return None
            models, avatars = [m for m in r.json().get("models") or [] if isinstance(m, dict) and m.get("id")], a.json().get("avatars") or []
            rigs = {}
            for m in models:
                if m.get("type") == "png" and str(m.get("url") or "").startswith("/"):
                    f = await c.get(m["url"])
                    rigs[m["id"]] = f.json() if f.status_code == 200 else None
    except Exception:
        return None
    worn: dict[str, list[dict]] = {}
    for x in avatars:
        worn.setdefault(str(x.get("model") or ""), []).append({"name": x.get("name"), "overlay": x.get("overlay") or "main"})
    out = []
    for m in models:
        image, talk = _url(m.get("icon")), ""
        if m["id"] in rigs:
            image, talk = _png_faces(rigs[m["id"]], str(m["url"]), image)
        out.append({"id": m["id"], "name": m.get("name") or m["id"], "type": m.get("type") or "live2d", "image": image, "talk": talk,
                    "avatars": worn.get(m["id"], [])})
    return out


def _png_faces(rig: Any, rig_url: str, fallback: str) -> tuple[str, str]:
    """A PNGtuber's idle and talking picture, from its rig file."""
    states = rig.get("states") if isinstance(rig, dict) else None
    if not isinstance(states, dict) or not states:
        return fallback, ""
    st = states.get(rig.get("default_state")) or next(iter(states.values()))
    folder = rig_url.split("?")[0].rsplit("/", 1)[0]
    idle, talk = (st.get("idle"), st.get("talk")) if isinstance(st, dict) else (None, None)
    return (_url(f"{folder}/{quote(idle)}") if isinstance(idle, str) and idle else fallback,
            _url(f"{folder}/{quote(talk)}") if isinstance(talk, str) and talk else "")


# --------------------------------------------------------------------------
# routes
# --------------------------------------------------------------------------

router = APIRouter(prefix="/games", tags=["games"])


@router.api_route("/api/slots/start", methods=["GET", "POST"])
async def api_sl_start(request: Request):
    return await _round_request(SLOTS, request, SLOTS.start_game)


@router.api_route("/api/slots/bet", methods=["GET", "POST"])
async def api_sl_bet(request: Request):
    return await _round_request(SLOTS, request, SLOTS.place)


@router.api_route("/api/slots/remove", methods=["GET", "POST"])
async def api_sl_remove(request: Request):
    return await _round_request(SLOTS, request, SLOTS.remove)


@router.api_route("/api/slots/next", methods=["GET", "POST"])
@router.api_route("/api/slots/pull", methods=["GET", "POST"])
async def api_sl_next(request: Request):
    return await _round_request(SLOTS, request, lambda _p: SLOTS.skip())


@router.api_route("/api/slots/test", methods=["GET", "POST"])
async def api_sl_test(request: Request):
    return await _round_request(SLOTS, request, SLOTS.test_roll)


@router.get("/api/slots/table")
async def api_sl_table():
    return {"ok": True, **SLOTS.state_view()}


@router.get("/api/slots/user/{name}")
async def api_sl_user(name: str):
    return {"ok": True, **SLOTS.user_view(name)}


@router.get("/api/slots/ledger")
async def api_sl_ledger(since: str | None = None, limit: str | None = None):
    return _ledger_reply(since, limit, "slots")


@router.get("/api/slots/symbols")
async def api_sl_symbols():
    return _symbols_reply()


@router.post("/api/slots/symbols")
async def api_sl_set_symbols(request: Request):
    """{"symbols": [...], auto_odds, auto_hit, auto_return}: the whole list, in order (the commonest first - with
    auto_odds on, the default, odds and payouts are worked out from that order and the ones sent are ignored)."""
    params, err = await _params(request)
    if err is not None:
        return err
    settings = {k: params[k] for k in AUTO_KEYS if k in params}
    raw = params.get("symbols", SLOTS.cfg["symbols"] if settings else None)
    if not isinstance(raw, list):
        return _err("symbols: a list of pictures")
    if len(raw) > SYMBOLS_MAX:
        return _err(f"at most {SYMBOLS_MAX} pictures")
    if sum(1 for s in raw if isinstance(s, dict) and _as_bool(s.get("on", True)) is not False) > SYMBOLS_ON_MAX:
        return _err(f"at most {SYMBOLS_ON_MAX} pictures on the reels at once")
    before, after = SLOTS.cfg["symbols"], clean_symbols(raw)
    await _save_symbols(after, **settings)
    _sweep(before, after)
    return _symbols_reply()


@router.post("/api/slots/symbols/spread")
async def api_sl_spread(request: Request):
    """Work out odds and payouts for the pictures that are on, in the order of the list, once: {hit: 33, return: 95}
    (with auto_odds on the numbers are kept and used from then on)."""
    params, err = await _params(request)
    if err is not None:
        return err
    symbols = json.loads(json.dumps(SLOTS.cfg["symbols"]))
    on = [s for s in symbols if s["on"]]
    if len(on) < SYMBOLS_MIN:
        return _err(f"the reels need at least {SYMBOLS_MIN} pictures switched on")
    hit, ret = _as_float(params.get("hit")), _as_float(params.get("return"))
    hit, ret = _clamped(hit, 5, 50, SLOTS.cfg["auto_hit"]), _clamped(ret, 70, 120, SLOTS.cfg["auto_return"])
    balance(symbols, hit, ret)
    await _save_symbols(symbols, auto_hit=hit, auto_return=ret)
    return _symbols_reply()


@router.post("/api/slots/symbols/reset")
async def api_sl_reset_symbols():
    """Back to the pictures the machine came with."""
    before = SLOTS.cfg["symbols"]
    after = starter_symbols()
    await _save_symbols(after, **{k: Slots.DEFAULTS[k] for k in AUTO_KEYS})
    _sweep(before, after)
    return _symbols_reply()


@router.api_route("/api/slots/symbols/{sid}", methods=["GET", "POST"])
async def api_sl_symbol(sid: str, request: Request):
    """One picture: any of its fields ({on: false}, {odds: 40, pays: 9}, {lines: [...]}) - the rest stays. Odds or a
    payout of your own switch the automatic ones off."""
    params, err = await _params(request)
    if err is not None:
        return err
    symbols = json.loads(json.dumps(SLOTS.cfg["symbols"]))
    at = next((i for i, s in enumerate(symbols) if s["id"] == sid), None)
    if at is None:
        return _err(f"no picture {sid!r}", 404)
    params.pop("id", None)
    if params:
        new = clean_symbol({**symbols[at], **params})
        if new["on"] and not symbols[at]["on"] and len(SLOTS.reels()) >= SYMBOLS_ON_MAX:
            return _err(f"at most {SYMBOLS_ON_MAX} pictures on the reels at once")
        before, symbols[at] = SLOTS.cfg["symbols"], new
        await _save_symbols(symbols, **({"auto_odds": False} if "odds" in params or "pays" in params else {}))
        _sweep(before, symbols)
    return _symbols_reply(symbol=next(s for s in SLOTS.cfg["symbols"] if s["id"] == sid))


@router.post("/api/slots/symbols/{sid}/delete")
async def api_sl_delete_symbol(sid: str):
    before = SLOTS.cfg["symbols"]
    after = [s for s in before if s["id"] != sid]
    if len(after) == len(before):
        return _err(f"no picture {sid!r}", 404)
    await _save_symbols(after)
    _sweep(before, after)
    return _symbols_reply()


@router.post("/api/slots/upload")
async def api_sl_upload(file: UploadFile = File(...)):
    """A picture or a sound for the reels -> {kind, url, seconds}. It is only stored: put the url in a picture's
    `image`, `talk` or `sounds`."""
    p = Path(file.filename or "")
    ext, data = p.suffix.lower(), await file.read()
    if not data:
        return _err("the file is empty")
    if ext in IMAGE_EXTS:
        if len(data) > IMAGE_MAX_BYTES:
            return _err("the picture is bigger than 15 MB")
        if not any(data.startswith(m) and ext in e for m, e in _MAGIC):
            return _err(f"{p.name} is not really a {ext} picture")
        data, ext = await asyncio.to_thread(shrink, data, ext)
        return {"ok": True, "kind": "image", "url": _store(p.stem, ext, data), "name": p.stem}
    if ext in SOUND_TYPES:
        if len(data) > SOUND_MAX_BYTES:
            return _err("the sound is bigger than 20 MB")
        secs = await asyncio.to_thread(audio_seconds, data, ext)
        return {"ok": True, "kind": "sound", "url": _store(p.stem, ext, data), "name": p.stem, "seconds": min(RESULT_MAX, secs)}
    return _err("a picture (png, jpg, webp, gif) or a sound (mp3, wav, ogg, opus, m4a, aac, flac, webm)")


@router.get("/api/slots/avatars")
async def api_sl_avatars():
    """The Avatars module's models as pictures for the reels ({available: false} when it is not installed)."""
    models = await _avatar_models()
    return {"ok": True, "available": models is not None, "models": models or []}


@router.post("/api/slots/voice")
async def api_sl_voice(request: Request):
    """The winner's voice for the roll that is on: multipart (`audio`), the raw audio, or JSON {url | audio_b64, text}."""
    ctype = (request.headers.get("content-type") or "").lower()
    opts: dict[str, Any] = dict(request.query_params)
    data, ext, url = b"", "", ""
    if ctype.startswith("multipart/form-data"):
        form = await request.form()
        for k, v in form.items():
            if isinstance(v, str):
                opts[k] = v
        up = form.get("audio") or form.get("file")
        if up is not None and not isinstance(up, str):
            data, ext = await up.read(), Path(up.filename or "").suffix.lower()
    elif ctype.startswith("application/json"):
        try:
            body = await request.json()
        except ValueError:
            return _err("body must be JSON")
        if not isinstance(body, dict):
            return _err("body must be a JSON object")
        opts.update({k: v for k, v in body.items() if k != "audio_b64"})
        if body.get("audio_b64"):
            try:
                data = base64.b64decode(str(body["audio_b64"]).split(",")[-1])
            except ValueError:
                return _err("audio_b64 is not base64")
    else:
        data = await request.body()
    text = _text(opts.get("text"), 200)
    if not data and opts.get("url"):
        url = _url(opts.get("url"))
        if not url:
            return _err("url: an http(s) address of a sound")
    if not data and not url and not text:
        return _err("send the audio (a file field `audio`, the raw audio, `url` or `audio_b64`) and / or `text`")
    if len(data) > SOUND_MAX_BYTES:
        return _err("that audio is bigger than 20 MB", 413)
    g = SLOTS.g
    if opts.get("roll") and (g is None or g["id"] != str(opts["roll"])):
        return _err("that roll is over", 409)
    secs = _as_float(opts.get("seconds"))
    if data:
        ext = ext if ext in SOUND_TYPES else _sniff(data)
        if not ext:
            return _err("that is not a sound this plays (mp3, wav, ogg, opus, m4a, aac, flac, webm)")
        if secs is None:
            secs = await asyncio.to_thread(audio_seconds, data, ext)
        vid = secrets.token_hex(6)
        VOICES[vid] = (data, SOUND_TYPES[ext])
        while len(VOICES) > VOICES_KEPT:
            VOICES.popitem(last=False)
        url = f"/games/api/slots/voice/{vid}"
    status, body = SLOTS.set_voice(url, min(RESULT_MAX, max(0.0, secs if secs is not None else 5.0)), text)
    if status != 200:
        return _err(body.pop("error"), status, **body)
    await HUB.broadcast_state(SLOTS)
    return {"ok": True, **body}


@router.get("/api/slots/voice/{vid}")
async def api_sl_voice_file(vid: str):
    v = VOICES.get(vid)
    if v is None:
        return _err("that voice is gone", 404)
    return Response(v[0], media_type=v[1], headers={"Cache-Control": "no-store"})


API_DOC = {
    "about":    "one roll at a time for everybody who bet: betting -> spinning -> over. The first bet starts it; three reels, "
                "five win lines, every picture has its own odds and payout. Bets are against the bank; docs/slots.md",
    "bet":      "GET|POST /games/api/slots/bet   {user, amount} -> {amount, total, roll, next, rolls_in_ms, debits, player, state}; "
                "starts the machine when it is idle; betting again adds; while the reels turn it is for the next roll (next: true)",
    "remove":   "GET|POST /games/api/slots/remove   {user}: take a bet back (refund) before its roll",
    "pull":     "GET|POST /games/api/slots/pull   (alias /next) end the current phase now: roll without waiting",
    "start":    "GET|POST /games/api/slots/start   {seconds, test}: open the bets without one (409 while a roll is on)",
    "test":     "GET|POST /games/api/slots/test   {symbol, lines (1|2|3|5)}: a roll for show with made-up bets, nothing in the ledger; "
                "symbol picks who wins (\"none\" loses, empty rolls the real odds)",
    "voice":    "POST /games/api/slots/voice   the winner's voice for the roll that is on (multipart `audio`, raw audio, {url} or "
                "{audio_b64}; + text, seconds, roll): STATE.game.roll.say tells from the start of the spin who wins and what the "
                "bubble says; it plays when the reels stop",
    "symbols":  "GET|POST /games/api/slots/symbols   the pictures: {symbols: [{id, name, on, image, talk, odds (1 in N), pays, lines, "
                "sounds, clip, avatar, zoom, dx, dy}], auto_odds, auto_hit, auto_return}: with auto_odds (the default) the "
                "order of the list decides odds and payouts, the first is the commonest; POST /symbols/{id} changes some "
                "fields of one ({on: false}; odds or pays switch auto_odds off); /symbols/{id}/delete; /symbols/spread "
                "{hit, return} works them out once; /symbols/reset",
    "upload":   "POST /games/api/slots/upload   multipart `file`: a picture or a sound -> {kind, url, seconds}",
    "avatars":  "GET /games/api/slots/avatars   the Avatars module's models as pictures (available: false without it)",
    "table":    "GET /games/api/slots/table   the STATE (game: phase, symbols + odds, players, roll {grid, win, lines, mult, say}, next, last)",
    "user":     "GET /games/api/slots/user/{name}",
    "ledger":   "GET /games/api/slots/ledger?since=0   reasons: bet, add, payout, refund",
    "bets":     "GET /games/api/slots/bets   every picture's payout, exact odds and share of the return, the line odds, the rules",
    "stop":     "GET|POST /games/api/slots/stop   stop: reels already turning count (the win is paid), open bets are refunded",
    "preview":  "GET|POST /games/api/slots/preview   {overrides:{appearance}, seconds (2-60, default 8)}: the Edit Mode editor's "
                "Test in OBS; /preview/clear ends it",
}
