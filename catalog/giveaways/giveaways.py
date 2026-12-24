"""
HexCast - Giveaways
===================

Prizes with a picture, a description and rules of their own; a draw from those who type a word in chat (!enter)
while entries are open - or from everyone in your Twitch chat right now - or only your followers (for at least some
time) and/or subscribers among them, with a countdown and a jumble of names on an OBS overlay before the winner
shows, then a chat message for them.

    http://localhost:4747/giveaways           -> the tab
    http://localhost:4747/giveaways/overlay   -> the OBS browser source (1920x1080)

The connection to Twitch is the shared twitch_core library: who is in chat is Twitch's own list (lurkers too), and
the follower and subscriber checks are Twitch's. Bots get every call as REST and over the socket /giveaways/ws.
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import APIRouter, File, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse

from hexcast_core import paths
try:
    from hexcast_core.sockets import send as ws_send          # Hexcast 2.3+: gives up on a client that stopped reading
except ImportError:                                          # an older Hexcast: a plain send, as before
    async def ws_send(ws, data):
        await (ws.send_bytes(data) if isinstance(data, bytes) else ws.send_text(data))
from hexcast_plugins.twitch_core import core as tc

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
CONFIG_PATH = paths.CONFIG_DIR / "giveaways.json"
IMAGE_DIR = paths.MEDIA_DIR / "giveaways"           # prize pictures, served by the core at /media/giveaways/
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".apng"}
IMAGE_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif", "image/apng": ".apng"}
MAX_IMAGE_BYTES = 25 * 1024 * 1024
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")

def _version() -> str:
    try:
        return str(json.loads((STATIC_DIR.parent / "plugin.json").read_text(encoding="utf-8")).get("version", ""))
    except (OSError, ValueError):
        return ""


# OBS keeps a page open for days, through updates of this plugin. The overlay says which version it is (?v=) and
# loads itself again when this one is another; one from before it could (1.3 and older) is pointed out in the tab.
VERSION = _version()

# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------

MAX_PRIZES = 100
MAX_CODES = 500
MAX_HISTORY = 200
MAX_FOLLOW_CHECKS = 500             # followers are checked one by one, in the order names are drawn
MAX_ENTRANTS = 20000
KEEP_ROUNDS = 20                    # the entrants of the latest rounds are kept (a reroll draws from them again)
JUMBLE_NAMES = 40
BOTS = "nightbot, streamelements, streamlabs, moobot, fossabot, wizebot, sery_bot, soundalerts, commanderroot, " \
       "streamlootsbot, kofistreambot, botrixoficial"

DEFAULT_LOOK: dict[str, Any] = {
    "title": "GIVEAWAY",
    "accent": "#ff3b30",
    "accent2": "#a970ff",
    "text_color": "#ffffff",
    "font_title": "Bungee",
    "font_text": "Inter",
    "position": "center",           # center | top | bottom | left | right
    "scale": 100,                   # % of the card's size
    "confetti": True,
    "show_description": True,
}
DEFAULT_CONFIG: dict[str, Any] = {
    "channel": "primary",           # whose chat the winner comes from: primary | a channel's login
    "draw_from": "entries",         # what the tab's button does: entries (open entries: who types the word is in) |
                                    # chat (draw now from everyone in chat)
    "enter_word": "!enter",         # what people type to enter (the first word of their line, any case)
    "enter_seconds": 60,            # how long entries stay open
    "enter_posts": 3,               # times Hexcast says how to enter in chat while entries are open (0 = never)
    "enter_message": "Giveaway: {prize}! Type {word} in chat to enter - {left} left. {rules}",
    "enter_closed": "Entries are closed: {entries} entered. Good luck!",
    "eligible": {"everyone": True, "followers": False, "follow_seconds": 0, "subs": False},
    "show_qualified": True,         # while entries are open and not everyone can win: check who enters, show how many can
    "exclude": BOTS,                # never win (the broadcaster and Hexcast's own accounts never do either)
    "exclude_winners": True,        # someone already in the winners list cannot win again (until it is cleared)
    "countdown": 10,                # seconds of names jumbling before the winner shows
    "hold": 15,                     # seconds the winner stays on screen (0 = until Hide)
    "announce": True,
    "announce_delay": 5,            # seconds after the reveal: about your stream delay, so chat does not spoil it
    "message": "Congratulations @{winner}, you won {prize}!",
    "sound_start": "",              # soundboard clips: when the draw starts (a drumroll) ...
    "sound_win": "",                # ... and when the winner shows
    "look": DEFAULT_LOOK,
    "prizes": [],
    "history": [],
}
PRIZE_DEFAULTS: dict[str, Any] = {"id": "", "name": "", "description": "", "rules": "", "image": "", "quantity": 1,
                                  "codes": [], "pic": {}, "cut": None}
# How the picture sits in its square on the card: cover (fills the square, edges cropped) or contain (all of it), then
# zoom (%) and x / y (% of the square, from its middle). `size`: the square's side on the 1920x1080 card. Without the
# frame there is no tile behind the picture, and what is bigger than the square is not cropped.
PIC_DEFAULTS: dict[str, Any] = {"fit": "cover", "zoom": 100, "x": 0, "y": 0, "size": 300, "frame": True}
PIC_NUMBERS = {"zoom": (10, 400), "x": (-150, 150), "y": (-150, 150), "size": (120, 500)}
MAX_SPOTS = 60
NUMBERS = {"countdown": (3, 60), "hold": (0, 600), "announce_delay": (0, 60), "quantity": (0, 9999),
           "follow_seconds": (0, 10 * 365 * 86400), "scale": (40, 200), "enter_seconds": (10, 600), "enter_posts": (0, 5)}
DRAW_FROM = ("entries", "chat")
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
PRIZE_ID = re.compile(r"^[a-z0-9]{4,16}$")


class Problem(Exception):
    """Something that cannot be done, said for the person who asked."""

    def __init__(self, message: str, code: int = 400) -> None:
        super().__init__(message)
        self.code = code


def _num(value: Any, key: str) -> int:
    lo, hi = NUMBERS[key]
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        raise Problem(f"{key} is a number") from None
    if not lo <= n <= hi:
        raise Problem(f"{key} is {lo} to {hi}")
    return n


def _text(value: Any, limit: int) -> str:
    return str(value if value is not None else "").strip()[:limit]


def clean_prize(raw: Any, base: dict | None = None) -> dict:
    if not isinstance(raw, dict):
        raise Problem("a prize is an object")
    p = {**PRIZE_DEFAULTS, **(base or {})}
    if "id" in raw:
        p["id"] = _text(raw["id"], 16).lower()
    if "name" in raw:
        p["name"] = _text(raw["name"], 80)
    if "description" in raw:
        p["description"] = _text(raw["description"], 400)
    if "rules" in raw:                              # who may enter, in the streamer's words ("lower 48 US only")
        p["rules"] = " ".join(_text(raw["rules"], 300).split())
    if "image" in raw:
        image = _image_url(raw["image"])
        if image != p["image"]:
            p["cut"] = None                         # how the old picture was cut out says nothing about this one
        p["image"] = image
    p["pic"] = clean_pic(raw.get("pic"), p["pic"])
    if "cut" in raw:
        p["cut"] = clean_cut(raw["cut"])
    if "quantity" in raw:
        p["quantity"] = _num(raw["quantity"], "quantity")
    if "codes" in raw:
        codes = raw["codes"]
        if isinstance(codes, str):
            codes = codes.splitlines()
        if not isinstance(codes, list):
            raise Problem("codes is a list (or one per line)")
        codes = [c for c in (_text(x, 200) for x in codes) if c]
        if len(codes) > MAX_CODES:
            raise Problem(f"at most {MAX_CODES} codes for one prize")
        p["codes"] = codes
    if not PRIZE_ID.match(str(p.get("id") or "")):
        p["id"] = secrets.token_hex(4)
    return {k: p[k] for k in PRIZE_DEFAULTS}


def clean_pic(raw: Any, base: dict | None = None) -> dict:
    """How the picture sits on the card (PIC_DEFAULTS); what is left out stays as in `base`."""
    pic = {**PIC_DEFAULTS, **(base or {})}
    if raw is None:
        return pic
    if not isinstance(raw, dict):
        raise Problem("pic is an object: fit, zoom, x, y, size, frame")
    if "fit" in raw:
        if raw["fit"] not in ("cover", "contain"):
            raise Problem("pic.fit is cover or contain")
        pic["fit"] = raw["fit"]
    for key, (lo, hi) in PIC_NUMBERS.items():
        if key in raw:
            try:
                n = round(float(raw[key]))
            except (TypeError, ValueError, OverflowError):
                raise Problem(f"pic.{key} is a number") from None
            if not lo <= n <= hi:
                raise Problem(f"pic.{key} is {lo} to {hi}")
            pic[key] = n
    if "frame" in raw:
        pic["frame"] = bool(raw["frame"])
    return pic


def clean_cut(raw: Any) -> dict | None:
    """How the tab cut the background out of the picture (the picture itself is the finished PNG), so that it can be
    changed later from the original: {src, tolerance, shadows, everywhere, spots: [[x, y], ...]}; None: not cut out."""
    if not raw:
        return None
    try:
        src = _image_url(raw["src"])
        tolerance = max(0, min(100, round(float(raw.get("tolerance", 20)))))
        spots = [[max(0.0, min(1.0, round(float(x), 4))), max(0.0, min(1.0, round(float(y), 4)))]
                 for x, y in (raw.get("spots") or [])[:MAX_SPOTS]]
    except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
        raise Problem("cut is an object: src, tolerance, shadows, everywhere, spots") from None
    return {"src": src, "tolerance": tolerance, "shadows": raw.get("shadows") is not False,
            "everywhere": bool(raw.get("everywhere")), "spots": spots} if src else None


def _image_url(value: Any) -> str:
    """A prize picture: one from the library (/media/giveaways/...) or any http(s) address; '' for none."""
    url = _text(value, 500)
    if not url:
        return ""
    if url.startswith("/media/") and ".." not in url:
        return url
    if re.match(r"^https?://", url):
        return url
    raise Problem("the picture is one from the library or an http(s) address")


def clean_word(value: Any) -> str:
    """The word people type to enter: one word (!enter, ticket ...), kept as written."""
    word = _text(value, 30)
    if not word or len(word.split()) != 1:
        raise Problem("the entry word is one word, like !enter")
    return word


def clean_eligible(raw: Any) -> dict:
    e = dict(DEFAULT_CONFIG["eligible"])
    if isinstance(raw, dict):
        for key in ("everyone", "followers", "subs"):
            if key in raw:
                e[key] = bool(raw[key])
        if "follow_seconds" in raw:
            e["follow_seconds"] = _num(raw["follow_seconds"], "follow_seconds")
    return e


def clean_look(raw: Any) -> dict:
    look = dict(DEFAULT_LOOK)
    if not isinstance(raw, dict):
        return look
    for key in ("accent", "accent2", "text_color"):
        if key in raw:
            if not COLOR.match(str(raw[key])):
                raise Problem(f"{key} is a colour like #ff3b30")
            look[key] = str(raw[key]).lower()
    for key in ("title", "font_title", "font_text"):
        if key in raw:
            look[key] = re.sub(r"[^\w '\-!?.&]+", "", _text(raw[key], 40))
    if "position" in raw:
        if raw["position"] not in ("center", "top", "bottom", "left", "right"):
            raise Problem("position is center, top, bottom, left or right")
        look["position"] = raw["position"]
    if "scale" in raw:
        look["scale"] = _num(raw["scale"], "scale")
    for key in ("confetti", "show_description"):
        if key in raw:
            look[key] = bool(raw[key])
    return look


def clean_config(raw: Any, keep_history: list | None = None) -> dict:
    """The settings checked. `history` is the server's own (only kept from `keep_history`, or the file)."""
    if not isinstance(raw, dict):
        raw = {}
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if "channel" in raw:
        ch = tc.clean_login(raw["channel"]) or "primary"
        if ch != "primary" and not tc.CHANNEL_LOGIN.match(ch):
            raise Problem(f"'{raw['channel']}' is not a channel")
        cfg["channel"] = ch
    cfg["eligible"] = clean_eligible(raw.get("eligible"))
    if "exclude" in raw:
        names = raw["exclude"] if isinstance(raw["exclude"], list) else str(raw["exclude"] or "").replace("\n", ",").split(",")
        cfg["exclude"] = ", ".join(dict.fromkeys(n for n in (tc.clean_login(x).lstrip("@") for x in names) if n))[:2000]
    if "draw_from" in raw:
        if raw["draw_from"] not in DRAW_FROM:
            raise Problem("draw_from is entries or chat")
        cfg["draw_from"] = raw["draw_from"]
    if "enter_word" in raw:
        cfg["enter_word"] = clean_word(raw["enter_word"])
    for key in ("countdown", "hold", "announce_delay", "enter_seconds", "enter_posts"):
        if key in raw:
            cfg[key] = _num(raw[key], key)
    for key in ("exclude_winners", "announce", "show_qualified"):
        if key in raw:
            cfg[key] = bool(raw[key])
    for key in ("message", "enter_message", "enter_closed"):
        if key in raw:
            cfg[key] = _text(raw[key], tc.CHAT_LIMIT)
    for key in ("sound_start", "sound_win"):
        if key in raw:
            cfg[key] = _text(raw[key], 120)
    cfg["look"] = clean_look(raw.get("look"))
    prizes = raw.get("prizes", [])
    if not isinstance(prizes, list):
        raise Problem("prizes is a list")
    if len(prizes) > MAX_PRIZES:
        raise Problem(f"at most {MAX_PRIZES} prizes")
    seen: set[str] = set()
    for row in prizes:
        p = clean_prize(row)
        while p["id"] in seen:
            p["id"] = secrets.token_hex(4)
        seen.add(p["id"])
        cfg["prizes"].append(p)
    history = keep_history if keep_history is not None else raw.get("history", [])
    cfg["history"] = [h for h in history if isinstance(h, dict)][:MAX_HISTORY] if isinstance(history, list) else []
    return cfg


def load_config() -> dict:
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    try:
        return clean_config(raw)
    except Problem:
        return clean_config({"history": raw.get("history", []) if isinstance(raw, dict) else []})


def save_config(cfg: dict) -> dict:
    cfg = clean_config(cfg, cfg.get("history", []))
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return cfg


CONFIG = load_config()


def find_prize(prize_id: str) -> dict:
    for p in CONFIG["prizes"]:
        if p["id"] == str(prize_id):
            return p
    raise Problem(f"no prize '{prize_id}'", 404)


def public_prize(p: dict) -> dict:
    """A prize as the overlay and bots see it: never its codes."""
    return {"id": p.get("id", ""), "name": p.get("name", ""), "description": p.get("description", ""),
            "rules": p.get("rules", ""), "image": p.get("image", ""), "pic": clean_pic(p.get("pic")),
            "quantity": p.get("quantity", 0), "codes": len(p.get("codes") or [])}


# --------------------------------------------------------------------------
# who can win
# --------------------------------------------------------------------------

def draw_channel(channel: Any = "") -> str:
    """The channel a draw comes from: the one asked for, else the configured one, else the primary."""
    login = tc.clean_login(channel) or CONFIG["channel"]
    return tc.primary_login() if login == "primary" else login


def excluded(channel: str, extra: set[str] | None = None) -> set[str]:
    out = {channel} | tc.own_logins() | set(extra or ())
    out |= {n.strip().lower() for n in CONFIG["exclude"].split(",") if n.strip()}
    if CONFIG["exclude_winners"]:
        out |= {str((h.get("winner") or {}).get("login", "")).lower() for h in CONFIG["history"] if not h.get("rerolled")}
    return out - {""}


async def pool(channel: str, extra: set[str] | None = None) -> tuple[list[dict], int]:
    """Who is in chat right now, less who never wins: ([{id, login, name}], how many were in chat)."""
    roster = await tc.chatters(channel)
    skip = excluded(channel, extra)
    out = []
    for u in roster:
        login = str(u.get("user_login") or "").lower()
        if login and login not in skip:
            out.append({"id": str(u.get("user_id") or ""), "login": login, "name": u.get("user_name") or login})
    return out, len(roster)


def _groups(eligible: dict, entered: bool = False) -> str:
    if eligible["everyone"]:
        return "everyone who entered" if entered else "everyone in chat"
    parts = []
    if eligible["followers"]:
        parts.append("followers" + (f" (for {_span(eligible['follow_seconds'])})" if eligible["follow_seconds"] else ""))
    if eligible["subs"]:
        parts.append("subscribers")
    return " or ".join(parts)


def who_can_win(eligible: dict) -> str:
    """The groups said to viewers: "followers of 7+ days or subscribers"; '' when everyone can win."""
    if eligible["everyone"]:
        return ""
    parts = []
    if eligible["followers"]:
        secs = eligible["follow_seconds"]
        n, _, unit = _span(secs).partition(" ")
        parts.append(f"followers of {n}+ {unit if unit.endswith('s') else unit + 's'}" if secs else "followers")
    if eligible["subs"]:
        parts.append("subscribers")
    return " or ".join(parts)


def _span(seconds: int) -> str:
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if seconds >= size and seconds % size == 0:
            n = seconds // size
            return f"{n} {unit}{'s' if n != 1 else ''}"
    return f"{seconds} seconds"


def _some_group(eligible: dict) -> None:
    if not (eligible["everyone"] or eligible["followers"] or eligible["subs"]):
        raise Problem("tick who can win: everyone in chat, followers or subscribers")


async def _follows(user: dict, eligible: dict, channel: str, now: float) -> bool:
    """Do they follow the channel, for long enough?"""
    since = await tc.followed_at(user["id"], channel)
    return since is not None and now - since >= eligible["follow_seconds"]


async def pick(candidates: list[dict], eligible: dict, channel: str) -> dict | None:
    """A winner, every eligible viewer with the same chance: shuffle, then take the first who qualifies (a
    subscriber, or a follower for long enough - whichever groups are ticked). Followers are looked up one at a
    time in that order, so a big chat costs a few lookups, not thousands."""
    order = list(candidates)
    secrets.SystemRandom().shuffle(order)
    if eligible["everyone"]:
        return order[0] if order else None
    _some_group(eligible)
    subs = await tc.subscribers([u["id"] for u in order], channel) if eligible["subs"] and order else {}
    checks = 0
    now = time.time()
    for u in order:
        if u["id"] in subs:
            return u
        if eligible["followers"]:
            if checks >= MAX_FOLLOW_CHECKS:
                raise Problem(f"none of the first {MAX_FOLLOW_CHECKS} names drawn follows long enough - "
                              f"try again, or loosen who can win")
            checks += 1
            if await _follows(u, eligible, channel, now):
                return u
    return None


# --------------------------------------------------------------------------
# the show on the overlay
# --------------------------------------------------------------------------

SHOW: dict[str, Any] = {"state": "idle"}        # idle | showing {prize} | drawing / revealed {the draw}
TASK: asyncio.Task | None = None
LOCK = asyncio.Lock()
TEST_NAMES = ["PixelPanda", "NightOwl_42", "CaffeineQueen", "LagWizard", "MossyBoots", "TurboTurnip", "SirClutch",
              "GlitchGoblin", "Waffle_Knight", "LunaLurker", "BitBandit", "CosmicCrumb", "HypeHippo", "Snackrifice"]


def overlay_view(show: dict) -> dict:
    """What an overlay needs: never the codes, never who was excluded; how far a draw is (for one that joins late)."""
    out = {k: v for k, v in show.items() if k not in ("reroll_of", "entry", "entrants")}
    if show.get("state") in ("drawing", "revealed", "entries"):
        out["elapsed"] = round(time.time() - show["started"], 3)
    return out


def public_show(show: dict) -> dict:
    """The show as the tab and bots see it: the winner only once the overlay has shown them. While the names roll,
    neither the winner nor the names (everyone but the winner) are in it, so nobody can give it away early."""
    view = overlay_view(show)
    if view.get("state") == "drawing":
        view.pop("winner", None)
        view.pop("names", None)
    return view


async def play(clip: str) -> None:
    """A soundboard clip by name, the way a bot would trigger it (in-process); a missing one only logs."""
    if not clip or APP is None:
        return
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=APP), base_url="http://hexcast", timeout=6) as c:
            r = await c.get(f"/api/play/{quote(clip, safe='')}")
        if r.status_code >= 400:
            tc.note(f"giveaways: no soundboard clip '{clip}'")
    except Exception as exc:
        tc.note(f"giveaways: clip '{clip}' failed: {exc}")


def fill(text: str, values: dict) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1).lower(), m.group(0))), text)


def record(draw: dict) -> dict:
    """The winner goes in the list, the prize has one fewer (and gives up a code, if it has any). A reroll first
    gives back what the winner it replaces got."""
    prize = next((p for p in CONFIG["prizes"] if p["id"] == draw["prize"]["id"]), None)
    old = next((h for h in CONFIG["history"] if h.get("id") == draw.get("reroll_of")), None)
    if old is not None and not old.get("rerolled"):
        old["rerolled"] = True
        if prize is not None:
            prize["quantity"] = min(NUMBERS["quantity"][1], prize["quantity"] + 1)
            if old.get("code"):
                prize["codes"].insert(0, old["code"])
    code = ""
    if prize is not None:
        prize["quantity"] = max(0, prize["quantity"] - 1)
        code = prize["codes"].pop(0) if prize["codes"] else ""
    entrants = draw.get("entrants")
    entry = {"id": secrets.token_hex(4), "at": time.time(), "prize_id": draw["prize"]["id"], "prize": draw["prize"]["name"],
             "winner": draw["winner"], "channel": draw["channel"], "code": code, "rerolled": False,
             "groups": draw.get("groups", ""), "pool": draw.get("pool", 0), "how": "chat" if entrants is None else "entries"}
    if entrants is not None:
        entry["entries"] = len(entrants)
        keep_entrants(entry["id"], entrants)
    CONFIG["history"].insert(0, entry)
    del CONFIG["history"][MAX_HISTORY:]
    try:
        save_config(CONFIG)
    except (OSError, Problem) as exc:               # the winner stands; only the file could not be written
        tc.note(f"giveaways: could not save the winners list: {exc}")
    return entry


async def announce(draw: dict) -> None:
    await asyncio.sleep(CONFIG["announce_delay"])
    text = fill(CONFIG["message"], {"winner": draw["winner"]["name"], "login": draw["winner"]["login"],
                                    "prize": draw["prize"]["name"], "channel": draw["channel"],
                                    "rules": draw["prize"].get("rules", "")})
    try:
        await tc.send_chat(text, draw["channel"])
    except tc.TwitchError as exc:
        tc.note(f"giveaways: could not announce the winner in chat: {exc}")


async def _sequence(draw: dict) -> None:
    try:
        await _show(draw)
    except asyncio.CancelledError:
        raise
    except Exception as exc:                        # (a task nobody awaits: say what went wrong)
        tc.note(f"giveaways: the draw failed: {type(exc).__name__}: {exc}")


async def _show(draw: dict) -> None:
    """The countdown, the reveal (the winner recorded, announced, the sound), then - after `hold` - away again."""
    global SHOW
    await asyncio.sleep(draw["countdown"])
    if SHOW.get("id") != draw["id"]:
        return
    SHOW = {**SHOW, "state": "revealed", "revealed_at": time.time()}
    if not draw.get("test"):
        entry = record(draw)
        SHOW["entry"] = entry["id"]
        await HUB.event({"event": "winner", "winner": draw["winner"], "prize": draw["prize"],
                         "channel": draw["channel"], "entry": entry["id"]})
        if CONFIG["announce"] and CONFIG["message"]:
            asyncio.create_task(announce(draw))
        tc.note(f"giveaways: {draw['winner']['name']} won {draw['prize']['name']} (#{draw['channel']})")
    await play(CONFIG["sound_win"])
    await HUB.overlays()
    await HUB.status()
    if draw["hold"] > 0:
        await asyncio.sleep(draw["hold"])
        if SHOW.get("id") == draw["id"]:
            SHOW = {"state": "idle"}
            await HUB.overlays()
            await HUB.status()


def _jumble(order: list[dict], winner: dict) -> list[str]:
    names = [u["name"] for u in order if u["login"] != winner["login"]][:JUMBLE_NAMES]
    return names or [winner["name"]]


async def start_show(draw: dict) -> None:
    global SHOW, TASK
    await _stop_task()
    SHOW = draw
    TASK = asyncio.create_task(_sequence(draw))
    await play(CONFIG["sound_start"])
    await HUB.overlays()
    await HUB.status()


async def _stop_task() -> None:
    global TASK
    if TASK is not None and not TASK.done() and TASK is not asyncio.current_task():
        TASK.cancel()
        try:
            await TASK
        except (asyncio.CancelledError, Exception):
            pass
    TASK = None


def busy(from_round: bool = False) -> None:
    """Refuses (409) while a draw counts down, or while entries are open (but for that round's own draw)."""
    if SHOW.get("state") == "drawing":
        raise Problem("a draw is running - wait for it, or cancel it", 409)
    if ROUND is not None and not from_round:
        raise Problem("entries are open - close them (the draw follows) or cancel them", 409)


async def draw(prize_id: str, channel: Any = "", eligible: Any = None, reroll_of: str = "",
               entrants: list[dict] | None = None, from_round: bool = False) -> dict:
    """Draw a winner for a prize - from `entrants` (who typed the word while entries were open), else from who is
    in chat now - and start the show. A reroll draws from the same entrants as the draw it replaces. Raises Problem."""
    busy(from_round)
    prize = find_prize(prize_id)
    if prize["quantity"] <= 0 and not reroll_of:
        raise Problem(f"no {prize['name'] or 'prize'} left - raise its quantity first")
    login = draw_channel(channel)
    if not login:
        raise Problem("no Twitch channel set - add your channel in the Twitch connection box")
    elig = clean_eligible({**CONFIG["eligible"], **(eligible if isinstance(eligible, dict) else {})})
    extra: set[str] = set()
    if reroll_of:
        old = next((h for h in CONFIG["history"] if h.get("id") == reroll_of), None)
        if old:
            extra.add(str((old.get("winner") or {}).get("login", "")).lower())
        if entrants is None:
            entrants = ENTRANTS.get(reroll_of)
    try:
        if entrants is None:
            candidates, in_chat = await pool(login, extra)
        else:
            skip = excluded(login, extra)
            candidates, in_chat = [u for u in entrants if u["login"] not in skip], len(entrants)
        winner = await pick(candidates, elig, login)
    except tc.TwitchError as exc:
        raise Problem(str(exc)) from None
    if winner is None:
        if entrants is not None and not entrants:
            raise Problem("nobody entered")
        who, where = _groups(elig, entrants is not None), f"{in_chat} {'in chat' if entrants is None else 'entered'}"
        raise Problem(f"nobody can win: {where}, {len(candidates)} after the exclusions, none of them {who}"
                      if candidates else f"nobody to draw from: {where}, none left after the exclusions")
    order = list(candidates)
    secrets.SystemRandom().shuffle(order)
    d = {"state": "drawing", "id": secrets.token_hex(6), "test": False, "prize": public_prize(prize),
         "winner": winner, "names": _jumble(order, winner), "countdown": CONFIG["countdown"], "hold": CONFIG["hold"],
         "started": time.time(), "channel": login, "pool": len(candidates), "groups": _groups(elig, entrants is not None),
         "reroll_of": reroll_of}
    if entrants is None:
        d["in_chat"] = in_chat
    else:
        d["entries"], d["entrants"] = in_chat, entrants
    await start_show(d)
    return d


async def test_draw(prize_id: str = "", where: str = "stream", entries: bool = False) -> dict:
    """The show with made-up names: nothing is drawn from chat, recorded or announced. `where`: stream (every
    overlay) or preview (only the tab's preview). `entries`: first a few seconds of entries, names coming in."""
    global SHOW, TASK, PREVIEW_TASK
    prize = public_prize(find_prize(prize_id)) if prize_id else (
        public_prize(CONFIG["prizes"][0]) if CONFIG["prizes"] else
        {"id": "", "name": "Mystery prize", "description": "A sample prize, to try the look", "rules": "", "image": "",
         "quantity": 1, "codes": 0})
    names = list(TEST_NAMES)
    secrets.SystemRandom().shuffle(names)
    winner = {"id": "", "login": names[0].lower(), "name": names[0]}
    d = {"state": "drawing", "id": secrets.token_hex(6), "test": True, "prize": prize, "winner": winner,
         "names": names[1:], "countdown": CONFIG["countdown"], "hold": CONFIG["hold"] or 8, "started": time.time(),
         "channel": tc.primary_login(), "pool": len(names), "in_chat": len(names), "groups": "a test"}
    if where != "preview":
        busy()
    if entries:
        e = {"state": "entries", "id": secrets.token_hex(6), "test": True, "prize": prize, "word": CONFIG["enter_word"],
             "seconds": TEST_ENTRY_SECONDS, "started": time.time(), "count": 0, "closed": False,
             "channel": d["channel"], "groups": "a test", "who": who_can_win(CONFIG["eligible"])}
        if e["who"] and CONFIG["show_qualified"]:
            e["qualified"] = 0
        if where == "preview":
            await _stop_preview()
            PREVIEW_TASK = asyncio.create_task(_test_round(e, d, True))
        else:
            await _stop_task()
            SHOW = e
            TASK = asyncio.create_task(_test_round(e, d, False))
            await HUB.status()
        return e
    if where == "preview":
        await _stop_preview()
        await HUB.overlays(d, preview_only=True)
    else:
        await start_show(d)
    return d


TEST_ENTRY_SECONDS = 8
PREVIEW_TASK: asyncio.Task | None = None


async def _stop_preview() -> None:
    global PREVIEW_TASK
    if PREVIEW_TASK is not None and not PREVIEW_TASK.done():
        PREVIEW_TASK.cancel()
        try:
            await PREVIEW_TASK
        except (asyncio.CancelledError, Exception):
            pass
    PREVIEW_TASK = None


async def _test_round(e: dict, d: dict, preview_only: bool) -> None:
    """A test's entries: made-up names coming in for a few seconds, the close, then the test draw."""
    global SHOW

    async def push(show: dict) -> bool:
        if preview_only:
            await HUB.overlays(show, preview_only=True)
            return True
        if SHOW is not show:                        # something real took over the overlay
            return False
        await HUB.overlays()
        return True

    try:
        rng = secrets.SystemRandom()
        if not await push(e):
            return
        for _ in range(int(e["seconds"] * 2)):
            await asyncio.sleep(0.5)
            more = rng.choice((0, 1, 1, 2, 3))
            e["count"] += more
            if "qualified" in e:
                e["qualified"] += rng.randint(0, more)
            if not await push(e):
                return
        e["closed"] = True
        if not await push(e):
            return
        await asyncio.sleep(1.5)
        d.update(started=time.time(), pool=e["count"] or 1, entries=e["count"] or 1)
        d.pop("in_chat", None)
        if preview_only:
            await HUB.overlays(d, preview_only=True)
            return
        if SHOW is not e:
            return
        SHOW = d
        await play(CONFIG["sound_start"])
        await HUB.overlays()
        await HUB.status()
        await _show(d)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        tc.note(f"giveaways: the test failed: {type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------
# entries: who types the word while they are open is in the draw
# --------------------------------------------------------------------------

ROUND: dict | None = None           # the open round: {id, prize_id, prize, channel, word, key, eligible, seconds,
                                    # started, entrants {login: user}, skip, taking, close (an asyncio.Event)}
ENTRANTS_PATH = CONFIG_PATH.with_name("giveaways_entries.json")
TALK: set[asyncio.Task] = set()     # chat lines on their way
_NUDGE: asyncio.Task | None = None


def load_entrants() -> dict:
    try:
        raw = json.loads(ENTRANTS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): [u for u in v if isinstance(u, dict) and u.get("login")] for k, v in raw.items() if isinstance(v, list)}


ENTRANTS = load_entrants()          # a winners-list entry's id -> who had entered (a reroll draws from them again)


def keep_entrants(entry_id: str, entrants: list[dict]) -> None:
    ENTRANTS[entry_id] = entrants
    for old in list(ENTRANTS)[:-KEEP_ROUNDS]:
        del ENTRANTS[old]
    try:
        ENTRANTS_PATH.write_text(json.dumps(ENTRANTS), encoding="utf-8")
    except OSError as exc:
        tc.note(f"giveaways: could not save who entered: {exc}")


def post_times(seconds: float, posts: int) -> list[float]:
    """When the how-to-enter line goes to chat: as entries open, then spread out to a last call about 10 seconds
    before they close (60 seconds, 3 times: at 0, 25 and 50)."""
    if posts <= 0:
        return []
    if posts == 1:
        return [0.0]
    last = seconds - min(10.0, seconds / 3)
    return [round(last * i / (posts - 1), 3) for i in range(posts)]


async def say(text: str, channel: str) -> None:
    """A line in chat; one Twitch does not take is only noted."""
    if not text.strip():
        return
    try:
        await tc.send_chat(text, channel)
    except tc.TwitchError as exc:
        tc.note(f"giveaways: could not post in chat: {exc}")


def _say_soon(text: str, channel: str) -> None:
    task = asyncio.create_task(say(text, channel))
    TALK.add(task)
    task.add_done_callback(TALK.discard)


def _values(r: dict, **more: Any) -> dict:
    return {"prize": r["prize"]["name"], "word": r["word"], "rules": r["prize"].get("rules", ""), "channel": r["channel"],
            **more}


def how_to_enter(r: dict, left: int) -> str:
    """The how-to-enter line. When not everyone can win it always says who can: where the message has {who}, else
    at its end (cut to fit, so the rule is never what falls off)."""
    who, message = who_can_win(r["eligible"]), CONFIG["enter_message"]
    text = " ".join(fill(message, _values(r, left=_seconds(left), who=who or "everyone")).split())
    if not text or not who or "{who}" in message.lower():
        return text
    note = f" Only {who} can win."
    return text[:tc.CHAT_LIMIT - len(note)].rstrip() + note


CHECK_PAUSE = 0.1                   # seconds between follower lookups: Twitch's limit is shared with everything else


async def _check_entrants(r: dict) -> None:
    """While entries are open: how many of those who entered can win, kept in SHOW["qualified"]. Only for showing -
    the draw checks for itself. More than MAX_FOLLOW_CHECKS lookups, or a refusal by Twitch: no number is shown."""
    elig, done, can, checks = r["eligible"], set(), 0, 0

    def tell(n: int | None) -> None:
        r["qualified"] = n
        if SHOW.get("id") == r["id"]:
            SHOW["qualified"] = n
        _nudge()

    try:
        while True:
            new = [u for login, u in list(r["entrants"].items()) if login not in done][:100]
            if not new:
                await asyncio.sleep(0.3)
                continue
            subs = await tc.subscribers([u["id"] for u in new], r["channel"]) if elig["subs"] else {}
            for u in new:
                done.add(u["login"])
                ok = u["id"] in subs
                if not ok and elig["followers"]:
                    if checks >= MAX_FOLLOW_CHECKS:
                        tell(None)
                        return
                    checks += 1
                    ok = await _follows(u, elig, r["channel"], time.time())
                    await asyncio.sleep(CHECK_PAUSE)
                if ok:
                    can += 1
                    tell(can)
    except asyncio.CancelledError:
        raise
    except Exception as exc:                        # (only the number is lost)
        tc.note(f"giveaways: could not check who can win: {exc}")
        tell(None)


def _seconds(n: int) -> str:
    return f"{n} second{'' if n == 1 else 's'}"


async def open_entries(prize_id: str, channel: Any = "", seconds: Any = None, eligible: Any = None) -> dict:
    """Open entries for a prize: the overlay shows it with the word to type and a countdown, Hexcast says so in chat
    (`enter_posts` times), and everyone who types the word is in - once, however often they type it. When time is
    up, and the stream delay after it (what viewers typed in time still counts), the draw starts by itself."""
    global SHOW, ROUND, TASK
    busy()
    prize = find_prize(prize_id)
    if prize["quantity"] <= 0:
        raise Problem(f"no {prize['name'] or 'prize'} left - raise its quantity first")
    login = draw_channel(channel)
    if not login:
        raise Problem("no Twitch channel set - add your channel in the Twitch connection box")
    try:
        tc.channel_for(login)
    except tc.TwitchError as exc:
        raise Problem(str(exc)) from None
    secs = CONFIG["enter_seconds"] if seconds in (None, "") else _num(seconds, "enter_seconds")
    elig = clean_eligible({**CONFIG["eligible"], **(eligible if isinstance(eligible, dict) else {})})
    _some_group(elig)
    await tc.ensure_started()                       # chat is read from now on
    await _stop_task()
    now, word = time.time(), CONFIG["enter_word"]
    ROUND = {"id": secrets.token_hex(6), "prize_id": prize["id"], "prize": public_prize(prize), "channel": login,
             "word": word, "key": word.lower(), "eligible": elig, "seconds": secs, "started": now, "entrants": {},
             "skip": excluded(login), "taking": True, "close": asyncio.Event(),
             "qualified": 0 if CONFIG["show_qualified"] and not elig["everyone"] else None}
    SHOW = {"state": "entries", "id": ROUND["id"], "test": False, "prize": ROUND["prize"], "word": word, "seconds": secs,
            "started": now, "count": 0, "closed": False, "channel": login, "groups": _groups(elig, True),
            "who": who_can_win(elig), "qualified": ROUND["qualified"]}
    TASK = asyncio.create_task(_round_sequence(ROUND))
    await HUB.overlays()
    await HUB.status()
    await HUB.event({"event": "entries_open", "prize": ROUND["prize"], "word": word, "seconds": secs, "channel": login,
                     "who": who_can_win(elig)})
    tc.note(f"giveaways: entries open for {prize['name']} (#{login}, {word}, {secs} s)")
    return SHOW


def enter(user: dict) -> str:
    """Someone typed the word (or a bot entered them): in, once. '' when they are in now, else why not."""
    r = ROUND
    if r is None or not r["taking"]:
        return "no entries are open"
    login = tc.clean_login(user.get("login")).lstrip("@")
    if not login:
        return "no login"
    if login in r["skip"]:
        return f"{login} never wins (the broadcaster, Hexcast, Never win, or already a winner)"
    if login in r["entrants"]:
        return f"{login} is in already"
    if len(r["entrants"]) >= MAX_ENTRANTS:
        return f"the entries are full ({MAX_ENTRANTS})"
    r["entrants"][login] = {"id": str(user.get("id") or ""), "login": login, "name": str(user.get("name") or login)[:60]}
    if SHOW.get("id") == r["id"]:
        SHOW["count"] = len(r["entrants"])
    _nudge()
    return ""


async def on_chat(msg: dict, ch: Any) -> None:
    """A chat line: the entry word, as the first word of a line in the channel whose entries are open, enters them."""
    r = ROUND
    if r is None or not r["taking"] or getattr(ch, "login", "") != r["channel"]:
        return
    words = str(msg.get("text") or "").split()
    if words and words[0].lower() == r["key"]:
        enter(msg.get("user") or {})


def _nudge() -> None:
    """The overlay and the tab hear about new entries - a few times a second at most, however fast chat is."""
    global _NUDGE
    if _NUDGE is None or _NUDGE.done():
        _NUDGE = asyncio.create_task(_push_entries())


async def _push_entries() -> None:
    await asyncio.sleep(0.4)
    await HUB.overlays()
    await HUB.status()


async def _until(r: dict, when: float) -> bool:
    """Wait until `when`; True as soon as the entries are closed early instead."""
    if r["close"].is_set():
        return True
    left = when - time.time()
    if left <= 0:
        return False
    try:
        await asyncio.wait_for(r["close"].wait(), left)
        return True
    except asyncio.TimeoutError:
        return False


async def _round_sequence(r: dict) -> None:
    global ROUND, SHOW
    checker = asyncio.create_task(_check_entrants(r)) if r["qualified"] is not None else None
    try:
        await _round(r)
    except asyncio.CancelledError:
        raise
    except Exception as exc:                        # (a task nobody awaits: say what went wrong, clear the overlay)
        tc.note(f"giveaways: the entries failed: {type(exc).__name__}: {exc}")
        if SHOW.get("id") == r["id"]:
            SHOW = {"state": "idle"}
            await HUB.overlays()
    finally:
        if checker is not None:
            checker.cancel()
        if ROUND is r:
            ROUND = None
            await HUB.status()


async def _round(r: dict) -> None:
    global SHOW
    for at in post_times(r["seconds"], CONFIG["enter_posts"]):
        if await _until(r, r["started"] + at):
            break
        _say_soon(how_to_enter(r, max(1, round(r["seconds"] - at))), r["channel"])
    else:
        await _until(r, r["started"] + r["seconds"])
    r["closed_at"] = time.time()
    if SHOW.get("id") == r["id"]:
        SHOW = {**SHOW, "closed": True, "count": len(r["entrants"])}
        await HUB.overlays()
        await HUB.status()
    await asyncio.sleep(CONFIG["announce_delay"])   # the stream is that far behind: what viewers typed in time counts
    r["taking"] = False
    entrants = list(r["entrants"].values())
    await HUB.event({"event": "entries_closed", "entries": len(entrants), "prize": r["prize"], "channel": r["channel"]})
    if entrants and CONFIG["enter_closed"]:
        _say_soon(fill(CONFIG["enter_closed"], _values(r, entries=len(entrants))), r["channel"])
    try:
        async with LOCK:
            await draw(r["prize_id"], r["channel"], r["eligible"], entrants=entrants, from_round=True)
    except Problem as exc:
        tc.note(f"giveaways: no winner for {r['prize']['name']}: {exc}")
        if SHOW.get("id") == r["id"]:
            SHOW = {"state": "showing", "id": secrets.token_hex(6), "prize": r["prize"]}
        await HUB.overlays()
        await HUB.event({"event": "entries_failed", "error": str(exc), "entries": len(entrants), "prize": r["prize"],
                         "channel": r["channel"]})


def entries_view() -> dict | None:
    """The open entries, for the tab and bots: None when none are open."""
    r = ROUND
    if r is None:
        return None
    names = [u["name"] for u in r["entrants"].values()]
    return {"prize": r["prize"], "word": r["word"], "channel": r["channel"], "seconds": r["seconds"],
            "left": max(0.0, round(r["started"] + r["seconds"] - time.time(), 1)), "closed": "closed_at" in r,
            "taking": r["taking"], "count": len(names), "latest": names[-8:][::-1],
            "who": who_can_win(r["eligible"]), "qualified": r["qualified"]}


# --------------------------------------------------------------------------
# status, the sockets
# --------------------------------------------------------------------------

def connection_problem() -> str:
    """Why a draw cannot work in the configured channel, or ''."""
    try:
        ch = tc.channel_for("" if CONFIG["channel"] == "primary" else CONFIG["channel"])
        if CONFIG["draw_from"] == "chat":
            tc.acting_account(ch, "moderator:read:chatters")
        elif CONFIG["enter_posts"] or CONFIG["enter_closed"]:
            tc.acting_account(ch, "user:write:chat")    # (who types the word is seen without it; saying how is not)
        if CONFIG["eligible"]["subs"] and not CONFIG["eligible"]["everyone"]:
            tc.acting_account(ch, "channel:read:subscriptions", own=True)
    except tc.TwitchError as exc:
        return str(exc)
    return ""


def status() -> dict:
    hist = [{k: v for k, v in h.items() if k != "code"} | {"has_code": bool(h.get("code"))} for h in CONFIG["history"][:25]]
    show = public_show(SHOW)
    if SHOW.get("entry"):                           # the winners-list row of the winner on screen: the tab shows their code
        show["entry"] = SHOW["entry"]
    return {"show": show, "prizes": [public_prize(p) for p in CONFIG["prizes"]], "entries": entries_view(),
            "eligible": CONFIG["eligible"], "who": who_can_win(CONFIG["eligible"]), "channel": draw_channel(), "problem": connection_problem(),
            "history": hist, "overlays": len(HUB.overlay), "old_overlays": len(HUB.old), "channels": [r["login"] for r in tc.configured_channels()]}


# A place per OBS scene (with the OBS Link plugin): in a scene the card can sit somewhere else, be another size,
# or stay hidden. {scene name: {"position"?, "scale"?, "hidden"?}} in config/giveaways_scenes.json; what a scene
# does not have is the Look's. An overlay shows the place of the scene that is live; one opened with ?scene=Name
# always shows that scene's.
SCENES_PATH = CONFIG_PATH.with_name("giveaways_scenes.json")
SCENE_KEYS = ("position", "scale", "hidden")
POSITIONS = ("center", "top", "bottom", "left", "right")
MAX_SCENES = 100
LIVE_SCENE = ""                                      # the scene that is live in OBS, as OBS Link last said


def clean_scenes(raw: Any) -> dict:
    out: dict[str, dict] = {}
    for name, over in (raw.items() if isinstance(raw, dict) else ()):
        name = str(name)[:200]
        if not name or not isinstance(over, dict) or len(out) >= MAX_SCENES:
            continue
        keep: dict[str, Any] = {}
        if over.get("position") in POSITIONS:
            keep["position"] = over["position"]
        if over.get("scale") is not None:
            try:
                lo, hi = NUMBERS["scale"]
                keep["scale"] = int(max(lo, min(hi, float(over["scale"]))))
            except (TypeError, ValueError):
                pass
        if over.get("hidden"):
            keep["hidden"] = True
        if keep:
            out[name] = keep
    return out


def load_scenes() -> dict:
    try:
        return clean_scenes(json.loads(SCENES_PATH.read_text(encoding="utf-8")))
    except Exception:
        return {}


def save_scenes(scenes: Any) -> dict:
    clean = clean_scenes(scenes)
    if clean or SCENES_PATH.exists():
        SCENES_PATH.write_text(json.dumps(clean, indent=2), encoding="utf-8")
    return clean


SCENES = load_scenes()


def look_for(scene: str | None) -> dict:
    """The look as it is in `scene` (None or "": the shared one)."""
    own = SCENES.get(scene or "")
    return {**CONFIG["look"], **own} if own else CONFIG["look"]


def _obs_scene() -> str:
    """The scene that is live in OBS, when the OBS Link plugin is running and connected."""
    try:
        from hexcast_core import running_plugin
        link = running_plugin("obs_link")
        return str(link.scene() or "") if link and hasattr(link, "scene") else ""
    except Exception:
        return ""


class Hub:
    def __init__(self) -> None:
        self.overlay: dict[WebSocket, bool] = {}     # overlay socket -> is it the tab's preview?
        self.panels: set[WebSocket] = set()
        self.old: set[WebSocket] = set()             # overlays running a page of another version
        self.fixed: dict[WebSocket, str] = {}        # overlays opened with ?scene=: they do not follow OBS

    def look_of(self, ws: WebSocket) -> dict:
        """The look an overlay gets: its scene's (the tab's preview: the shared one, the tab sends it the rest)."""
        return CONFIG["look"] if self.overlay.get(ws) else look_for(self.fixed.get(ws, LIVE_SCENE))

    @staticmethod
    async def _send(ws: WebSocket, text: str) -> bool:
        try:
            await ws_send(ws, text)
            return True
        except Exception:
            return False

    async def overlays(self, show: dict | None = None, preview_only: bool = False) -> None:
        view = overlay_view(SHOW if show is None else show)
        for ws, preview in list(self.overlay.items()):
            text = json.dumps({"type": "show", "show": view, "look": self.look_of(ws), "preview_only": preview_only})
            if (preview or not preview_only) and not await self._send(ws, text):
                self.overlay.pop(ws, None)

    async def look(self) -> None:
        for ws in list(self.overlay):
            if not await self._send(ws, json.dumps({"type": "look", "look": self.look_of(ws)})):
                self.overlay.pop(ws, None)

    async def _panels(self, payload: dict) -> None:
        text = json.dumps(payload)
        for ws in list(self.panels):
            if not await self._send(ws, text):
                self.panels.discard(ws)

    async def status(self) -> None:
        if self.panels:
            await self._panels({"type": "status", "status": status()})

    async def event(self, payload: dict) -> None:
        await self._panels({"type": "event", **payload})


HUB = Hub()


async def refresh_shown() -> None:
    """A prize's picture was changed while it is on the overlay: it changes there too (the draw goes on as it was)."""
    shown = SHOW.get("prize") or {}
    now = next((p for p in CONFIG["prizes"] if p["id"] == shown.get("id")), None)
    if now is None or (now["image"], now["pic"]) == (shown.get("image"), shown.get("pic")):
        return
    shown.update(image=now["image"], pic=dict(now["pic"]))
    await HUB.overlays()


async def scene_changed(scene: str) -> None:
    """OBS switched scene (the OBS Link plugin says so): the overlay moves to that scene's place."""
    global LIVE_SCENE
    scene = str(scene or "")
    if scene == LIVE_SCENE:
        return
    before, LIVE_SCENE = look_for(LIVE_SCENE), scene
    if look_for(scene) != before:
        await HUB.look()


# --------------------------------------------------------------------------
# routes
# --------------------------------------------------------------------------

router = APIRouter(prefix="/giveaways", tags=["giveaways"])
_NOCACHE = {"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"}
APP = None                                  # the app: soundboard clips and socket commands run in-process


def _bad(exc: Problem) -> JSONResponse:
    return JSONResponse({"ok": False, "error": str(exc)}, status_code=getattr(exc, "code", 400))


async def _body(request: Request) -> dict:
    if not await request.body():
        return {}
    data = await request.json()
    if not isinstance(data, dict):
        raise Problem("send a JSON object")
    return data


def _page(name: str) -> HTMLResponse:
    return HTMLResponse((STATIC_DIR / name).read_text(encoding="utf-8").replace("__GIVEAWAYS_VERSION__", VERSION),
                        headers=_NOCACHE)


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def panel():
    await tc.ensure_started()
    return _page("giveaways_panel.html")


@router.get("/overlay", response_class=HTMLResponse)
async def overlay():
    return _page("giveaways_overlay.html")


@router.get("/api/status")
async def api_status():
    """What the overlay shows now, the prizes (without their codes), who can win, the latest winners, and why a
    draw cannot work (if so)."""
    return status()


@router.get("/api/config")
async def api_config():
    """Every setting, the prizes WITH their codes, and the winners list (with the codes they got)."""
    return CONFIG


@router.post("/api/config")
async def api_set_config(request: Request):
    """Any settings ({channel, eligible, exclude, exclude_winners, countdown, hold, announce, announce_delay, message,
    sound_start, sound_win, look, prizes}); what is left out stays. The winners list is not set here."""
    global CONFIG, SCENES
    try:
        body = await _body(request)
        if body.get("scene"):
            # one scene's own place: {"scene": "Gaming", "position": "top", "scale": 80, "hidden": true}. A key sent
            # as null goes back to the Look's; "reset": true gives the scene the Look's place back.
            scene = str(body["scene"])[:200]
            own = {} if body.get("reset") else {**SCENES.get(scene, {}), **{k: body[k] for k in SCENE_KEYS if k in body}}
            if own.get("position") is not None and own["position"] not in POSITIONS:
                raise Problem(f"position is one of {', '.join(POSITIONS)}")
            SCENES = save_scenes({**{k: v for k, v in SCENES.items() if k != scene}, scene: {k: v for k, v in own.items() if v is not None}})
            await HUB.look()
            return {"ok": True, "scene": scene, "own": SCENES.get(scene, {}), "look": look_for(scene), "scenes": SCENES}
        merged = {**CONFIG, **{k: v for k, v in body.items() if k in DEFAULT_CONFIG and k != "history"}}
        if isinstance(body.get("eligible"), dict):
            merged["eligible"] = {**CONFIG["eligible"], **body["eligible"]}
        if isinstance(body.get("look"), dict):
            merged["look"] = {**CONFIG["look"], **body["look"]}
        CONFIG = save_config(merged)
    except Problem as exc:
        return _bad(exc)
    await HUB.look()
    await refresh_shown()
    await HUB.status()
    return {"ok": True, "config": CONFIG}


@router.get("/api/scenes")
async def api_scenes():
    """The place per OBS scene: {scene: {position?, scale?, hidden?}}, and the scene that is live."""
    return {"ok": True, "scenes": SCENES, "scene_keys": list(SCENE_KEYS), "scene": LIVE_SCENE}


@router.post("/api/prizes")
async def api_add_prize(request: Request):
    """A new prize: {name, description?, rules?, image?, pic?, quantity?, codes?}."""
    global CONFIG
    try:
        body = await _body(request)
        if len(CONFIG["prizes"]) >= MAX_PRIZES:
            raise Problem(f"at most {MAX_PRIZES} prizes")
        p = clean_prize({k: v for k, v in body.items() if k != "id"})
        if not p["name"]:
            raise Problem("a prize needs its name")
        CONFIG = save_config({**CONFIG, "prizes": CONFIG["prizes"] + [p]})
    except Problem as exc:
        return _bad(exc)
    await HUB.status()
    return {"ok": True, "prize": CONFIG["prizes"][-1]}


@router.post("/api/prizes/{prize_id}")
async def api_update_prize(prize_id: str, request: Request):
    """Change some of a prize's settings (only the fields you send)."""
    global CONFIG
    try:
        p = clean_prize({k: v for k, v in (await _body(request)).items() if k != "id"}, find_prize(prize_id))
        CONFIG = save_config({**CONFIG, "prizes": [p if x["id"] == prize_id else x for x in CONFIG["prizes"]]})
    except Problem as exc:
        return _bad(exc)
    await refresh_shown()
    await HUB.status()
    return {"ok": True, "prize": find_prize(prize_id)}


@router.post("/api/prizes/{prize_id}/delete")
async def api_delete_prize(prize_id: str):
    global CONFIG
    try:
        find_prize(prize_id)
    except Problem as exc:
        return _bad(exc)
    CONFIG = save_config({**CONFIG, "prizes": [x for x in CONFIG["prizes"] if x["id"] != prize_id]})
    await HUB.status()
    return {"ok": True}


@router.post("/api/show")
async def api_show(request: Request):
    """{"prize": id} - put the prize on the overlay (up for grabs) until a draw or Hide."""
    global SHOW
    try:
        body = await _body(request)
        prize = find_prize(str(body.get("prize") or ""))
        busy()
    except Problem as exc:
        return _bad(exc)
    await _stop_task()
    SHOW = {"state": "showing", "id": secrets.token_hex(6), "prize": public_prize(prize)}
    await HUB.overlays()
    await HUB.status()
    return {"ok": True, "show": overlay_view(SHOW)}


@router.post("/api/hide")
async def api_hide():
    """Take the overlay down (the prize shown, or a winner on screen). A draw still counting down, or entries open:
    use cancel."""
    global SHOW
    if SHOW.get("state") in ("drawing", "entries") or ROUND is not None:
        return _bad(Problem("a draw is running - cancel it to stop it" if SHOW.get("state") == "drawing"
                            else "entries are open - cancel them to stop them", 409))
    await _stop_task()
    SHOW = {"state": "idle"}
    await HUB.overlays()
    await HUB.status()
    return {"ok": True}


@router.post("/api/draw")
async def api_draw(request: Request):
    """{"prize": id, "channel"?: login, "eligible"?: {everyone, followers, follow_seconds, subs}} - draw a winner from
    who is in chat now (the settings' groups unless `eligible` says otherwise for this draw) and start the show.
    The answer does not say who won: the `winner` event and the status do, once the overlay shows them."""
    try:
        body = await _body(request)
        async with LOCK:
            d = await draw(str(body.get("prize") or ""), body.get("channel"), body.get("eligible"))
    except Problem as exc:
        return _bad(exc)
    return {"ok": True, "draw": public_show(d)}


@router.post("/api/reroll")
async def api_reroll(request: Request):
    """Draw again for the last winner's prize (or {"entry": id} for an earlier one), without them: the winner
    replaced gives the prize (and its code) back when the new one shows."""
    try:
        body = await _body(request)
        entry_id = str(body.get("entry") or SHOW.get("entry") or "")
        entry = next((h for h in CONFIG["history"] if h.get("id") == entry_id), None) if entry_id else \
            next((h for h in CONFIG["history"] if not h.get("rerolled")), None)
        if entry is None:
            raise Problem("no winner to draw again for")
        if entry.get("rerolled"):
            raise Problem("that winner was already drawn again")
        async with LOCK:
            d = await draw(entry["prize_id"], entry.get("channel"), body.get("eligible"), reroll_of=entry["id"])
    except Problem as exc:
        return _bad(exc)
    return {"ok": True, "draw": public_show(d)}


@router.post("/api/open")
async def api_open(request: Request):
    """{"prize": id, "channel"?: login, "seconds"?: 10-600, "eligible"?: {...}} - open entries: who types the entry
    word in chat in that time is in the draw, which then starts by itself (from them only)."""
    try:
        body = await _body(request)
        async with LOCK:
            show = await open_entries(str(body.get("prize") or ""), body.get("channel"), body.get("seconds"),
                                      body.get("eligible"))
    except Problem as exc:
        return _bad(exc)
    return {"ok": True, "show": overlay_view(show), "entries": entries_view()}


@router.post("/api/close")
async def api_close():
    """Close the open entries now: the draw follows (after the stream delay, like at the end of the time)."""
    r = ROUND
    if r is None:
        return _bad(Problem("no entries are open"))
    if "closed_at" in r:
        return _bad(Problem("the entries are closed already - the draw is about to start"))
    r["close"].set()
    return {"ok": True, "entries": len(r["entrants"])}


@router.post("/api/enter")
async def api_enter(request: Request):
    """{"login": name, "name"?: shown name, "id"?: Twitch user id} - put someone in the open entries, as if they had
    typed the word (a bot that reads chat itself, or another command). Without an id Hexcast looks it up when the
    draw needs one (followers, subscribers)."""
    try:
        body = await _body(request)
        r = ROUND
        if r is None or not r["taking"]:
            raise Problem("no entries are open")
        login = tc.clean_login(body.get("login")).lstrip("@")
        if not login:
            raise Problem("login: who enters")
        uid = str(body.get("id") or "").strip()
        if not uid and not r["eligible"]["everyone"]:
            uid = await _user_id(login, r["channel"])
            if not uid:
                raise Problem(f"Twitch has no user '{login}'")
        why = enter({"id": uid, "login": login, "name": _text(body.get("name"), 60) or login})
    except Problem as exc:
        return _bad(exc)
    r = ROUND
    return {"ok": True, "entered": not why, "why": why, "count": len(r["entrants"]) if r else 0}


async def _user_id(login: str, channel: str) -> str:
    try:
        u = await tc.lookup_user(login, tc.acting_account(tc.channel_for(channel)))
    except (tc.TwitchError, httpx.HTTPError):
        return ""
    return str((u or {}).get("id") or "")


@router.get("/api/entries")
async def api_entries():
    """The open entries: the prize, the word, seconds left, how many are in and the latest names ({"open": false}
    when none are open)."""
    view = entries_view()
    return {"ok": True, "open": view is not None, **(view or {})}


@router.post("/api/cancel")
async def api_cancel():
    """Stop a draw that is counting down, or the open entries: nobody wins, the overlay clears."""
    global SHOW, ROUND
    if SHOW.get("state") not in ("drawing", "entries") and ROUND is None:
        return _bad(Problem("no draw is counting down"))
    await _stop_task()
    ROUND = None
    SHOW = {"state": "idle"}
    await HUB.overlays()
    await HUB.status()
    return {"ok": True}


@router.post("/api/test")
async def api_test(request: Request):
    """{"prize"?: id, "where"?: "stream" | "preview", "entries"?: true} - the whole show with made-up names, to try the
    look (entries: first a few seconds of entries)."""
    try:
        body = await _body(request)
        d = await test_draw(str(body.get("prize") or ""), "preview" if body.get("where") == "preview" else "stream",
                            bool(body.get("entries")))
    except Problem as exc:
        return _bad(exc)
    return {"ok": True, "draw": public_show(d)}


@router.get("/api/pool")
async def api_pool(channel: str = ""):
    """How many could win right now: in chat, and after the exclusions (and how many subscribe, when subscribers
    are one of the groups). Followers are only checked as names are drawn."""
    login = draw_channel(channel)
    try:
        if not login:
            raise Problem("no Twitch channel set - add your channel in the Twitch connection box")
        candidates, in_chat = await pool(login)
        e = CONFIG["eligible"]
        subs = None
        if e["subs"] and not e["everyone"]:
            subs = len(await tc.subscribers([u["id"] for u in candidates], login))
    except tc.TwitchError as exc:
        return _bad(Problem(str(exc)))
    except Problem as exc:
        return _bad(exc)
    return {"ok": True, "channel": login, "in_chat": in_chat, "pool": len(candidates), "subs": subs,
            "groups": _groups(CONFIG["eligible"])}


@router.post("/api/history/clear")
async def api_clear_history():
    """Empty the winners list (and with it who counts as a past winner)."""
    global CONFIG
    CONFIG = save_config({**CONFIG, "history": []})
    ENTRANTS.clear()
    ENTRANTS_PATH.unlink(missing_ok=True)
    await HUB.status()
    return {"ok": True}


def _list_images() -> list[dict]:
    if not IMAGE_DIR.is_dir():
        return []
    return [{"name": p.name, "url": f"/media/giveaways/{p.name}"} for p in sorted(IMAGE_DIR.iterdir())
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS]


@router.get("/api/images")
async def api_images():
    """The prize pictures uploaded so far."""
    return {"images": _list_images()}


@router.post("/api/images")
async def api_upload_image(file: UploadFile = File(...)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in IMAGE_EXTS:
        return _bad(Problem(f"use png, jpg, gif, webp or apng (got {ext or 'no extension'})"))
    content = await file.read()
    if len(content) > MAX_IMAGE_BYTES:
        return _bad(Problem("file too big (max 25 MB)"))
    stem = _SAFE_NAME.sub("_", Path(file.filename or "prize").stem).strip("._-") or "prize"
    name = stem[:60] + ext
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    (IMAGE_DIR / name).write_bytes(content)
    return {"ok": True, "name": name, "url": f"/media/giveaways/{name}", "images": _list_images()}


def _free_name(stem: str, ext: str) -> str:
    stem = _SAFE_NAME.sub("_", stem).strip("._-")[:60] or "prize"
    name = stem + ext
    while (IMAGE_DIR / name).exists():
        name = f"{stem}-{secrets.token_hex(2)}{ext}"
    return name


@router.post("/api/images/fetch")
async def api_fetch_image(request: Request):
    """{"url": "https://..."} - copy a linked picture into the library. (The tab cannot read the pixels of a picture
    on another site, so one whose background is to be cut out has to be here.)"""
    try:
        url = _image_url((await _body(request)).get("url"))
        if not re.match(r"^https?://", url):
            raise Problem("url is an http(s) address")
        content = b""
        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=20) as cl:
                async with cl.stream("GET", url, headers={"User-Agent": "Mozilla/5.0 (Hexcast)", "Accept": ",".join(IMAGE_TYPES)}) as r:
                    if r.status_code >= 400:
                        raise Problem(f"that site answered {r.status_code} - save the picture and upload it instead")
                    ext = IMAGE_TYPES.get(r.headers.get("content-type", "").split(";")[0].strip().lower())
                    if not ext:
                        raise Problem("that link is not a png, jpg, gif or webp picture - save the picture and upload it instead")
                    async for part in r.aiter_bytes():
                        content += part
                        if len(content) > MAX_IMAGE_BYTES:
                            raise Problem("file too big (max 25 MB)")
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise Problem(f"could not get the picture ({type(exc).__name__}) - save it and upload it instead") from None
    except Problem as exc:
        return _bad(exc)
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    name = _free_name(Path(httpx.URL(url).path).stem, ext)
    (IMAGE_DIR / name).write_bytes(content)
    return {"ok": True, "name": name, "url": f"/media/giveaways/{name}", "images": _list_images()}


@router.post("/api/images/delete")
async def api_delete_image(request: Request):
    try:
        body = await _body(request)
    except Problem as exc:
        return _bad(exc)
    name = Path(str(body.get("name") or "")).name           # .name: a crafted path cannot leave the folder
    if not name:
        return _bad(Problem("name required"))
    (IMAGE_DIR / name).unlink(missing_ok=True)
    return {"ok": True, "images": _list_images()}


# The socket does what the REST API does: each of these IS its REST call, run in-process ({id} comes from the
# message's `id`; the rest of the message is the body).
SOCKET_CALLS: dict[str, tuple[str, str]] = {
    "status": ("GET", "/api/status"),
    "config": ("GET", "/api/config"),
    "set_config": ("POST", "/api/config"),
    "add_prize": ("POST", "/api/prizes"),
    "update_prize": ("POST", "/api/prizes/{id}"),
    "delete_prize": ("POST", "/api/prizes/{id}/delete"),
    "show": ("POST", "/api/show"),
    "hide": ("POST", "/api/hide"),
    "draw": ("POST", "/api/draw"),
    "reroll": ("POST", "/api/reroll"),
    "cancel": ("POST", "/api/cancel"),
    "open": ("POST", "/api/open"),
    "close": ("POST", "/api/close"),
    "enter": ("POST", "/api/enter"),
    "entries": ("GET", "/api/entries"),
    "test": ("POST", "/api/test"),
    "pool": ("GET", "/api/pool"),
    "clear_history": ("POST", "/api/history/clear"),
}


async def socket_call(kind: str, msg: dict) -> dict:
    method, route = SOCKET_CALLS[kind]
    fields = {k: v for k, v in msg.items() if k not in ("cmd", "rid")}
    path = route
    for p in re.findall(r"\{(\w+)\}", route):
        v = str(fields.pop(p, "") or "").strip()
        if not v:
            return {"ok": False, "error": f"`{kind}` needs `{p}`"}
        path = path.replace("{" + p + "}", quote(v, safe=""))
    params = {k: v for k, v in fields.items() if isinstance(v, (str, int, float))} if method == "GET" else None
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=APP), base_url="http://hexcast", timeout=60) as cl:
        r = await cl.request(method, router.prefix + path, json=fields if method == "POST" else None, params=params)
    try:
        j = r.json()
    except ValueError:
        j = None
    if r.status_code >= 400:
        err = (j.get("error") or j.get("detail")) if isinstance(j, dict) else None
        return {"ok": False, "error": str(err or f"{kind} failed ({r.status_code})")}
    return {**j, "ok": True} if isinstance(j, dict) else {"ok": True, "result": j}


@router.websocket("/ws/overlay")
async def ws_overlay(ws: WebSocket, preview: str = ""):
    """The overlay's socket (?preview=1: the tab's preview, which also gets the tab's preview-only tests)."""
    await ws.accept()
    HUB.overlay[ws] = preview in ("1", "true", "yes")
    if VERSION and not HUB.overlay[ws] and ws.query_params.get("v") != VERSION:
        HUB.old.add(ws)
        await HUB.status()
    if "scene" in ws.query_params:                   # ?scene=Name: that scene's place, whatever is live in OBS
        HUB.fixed[ws] = ws.query_params["scene"]
    try:
        await ws.send_text(json.dumps({"type": "show", "show": overlay_view(SHOW), "look": HUB.look_of(ws),
                                       "version": VERSION}))
        while True:
            await ws.receive_text()
    except (WebSocketDisconnect, Exception):
        pass
    finally:
        HUB.overlay.pop(ws, None)
        HUB.fixed.pop(ws, None)
        if ws in HUB.old:
            HUB.old.discard(ws)
            await HUB.status()


@router.websocket("/ws")
async def ws_giveaways(ws: WebSocket):
    """The tab's live status and events, and for bots every REST call by name: {"cmd": "draw", "prize": "...",
    "rid": 1}. Replies carry the `rid` you sent. {"type": "event", "event": "winner", ...} arrives when a winner
    shows; entries_open, entries_closed and entries_failed (nobody could win: the prize is shown again) with entries."""
    await ws.accept()
    HUB.panels.add(ws)
    try:
        await ws.send_text(json.dumps({"type": "hello", "commands": list(SOCKET_CALLS)}))
        await ws.send_text(json.dumps({"type": "status", "status": status()}))
        while True:
            text = await ws.receive_text()
            try:
                msg = json.loads(text)
            except ValueError:
                await ws.send_text(json.dumps({"ok": False, "error": "not JSON"}))
                continue
            if not isinstance(msg, dict):
                continue
            kind = str(msg.get("cmd") or "")
            if kind in SOCKET_CALLS:
                res = await socket_call(kind, msg)
            else:
                res = {"ok": False, "error": f"unknown cmd '{kind}' - one of {', '.join(SOCKET_CALLS)}"}
            if msg.get("rid") is not None:
                res["rid"] = msg["rid"]
            await ws.send_text(json.dumps({"type": "result", "cmd": kind, **res}))
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        HUB.panels.discard(ws)


async def shutdown() -> None:
    global SHOW, ROUND
    await _stop_task()
    await _stop_preview()
    ROUND = None
    SHOW = {"state": "idle"}


def attach(app, port: int = 4747) -> None:
    global APP, LIVE_SCENE
    APP = app
    LIVE_SCENE = _obs_scene()
    app.include_router(router)
    print(f"  Giveaways:           http://localhost:{port}/giveaways", flush=True)
    print(f"  Giveaway source:     http://localhost:{port}/giveaways/overlay", flush=True)
