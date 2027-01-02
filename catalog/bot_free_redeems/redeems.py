"""
HexCast - Bot-Free Redeems
==========================

Twitch channel point redeems, chat commands (`!airhorn`) and bits play soundboard clips - straight from Twitch to
the soundboard, with no bot or AI in between. A row can also throw things at the streamer (the Throw plugin, when it
is installed): so many a redeem, or one for every N bits. For a streamer who has no bot of their own: everything is set up in
the tab, and the clips play on the Soundboard overlay (/overlay) like any other soundboard clip.

A row can also (or only) say a line in the Twitch chat: `!discord` answers with the Discord address. That line is
posted by the account Hexcast is signed in as, so it needs a sign-in.

    http://localhost:4747/redeems     -> the tab

The connection to Twitch is the shared twitch_core library (the same sign-in and channels as the Twitch plugin).
Chat commands and bits come from the chat, so they work with only a channel name (anonymous chat); redeems need a
sign-in as the channel's own account.

Every command has its own "who can use it": everyone, followers, subscribers, VIPs, mods or only the broadcaster, each
level letting the ones above it in. Somebody it is not for can get a line in chat. A bot (or any other program) with
commands of its own can ask the same question: POST /redeems/api/may, or {"cmd": "may"} on the socket /redeems/ws.
Those two are the only routes meant for bots; the others are the tab's.

The followers level, the line in chat and the question for bots come from the Command Permissions plugin by JocTeev
(https://www.twitch.tv/jocteev), who shared it with Hexcast.

The Twitch plugin asks `claims()` before an alert fires its own clip, so a redeem or a cheer with a sound here never
plays two.
"""

from __future__ import annotations

import asyncio
import json
import math
import random
import re
import secrets
import time
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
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
CONFIG_PATH = paths.CONFIG_DIR / "bot_free_redeems.json"

REDEEM = "channel.channel_points_custom_reward_redemption.add"

# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------

MAX_TRIGGERS = 200
MAX_CLIPS = 10                  # sounds on one row (one of them plays, at random)
MAX_WORDS = 5                   # commands on one row ("!airhorn !horn")
MAX_MESSAGE = 500               # a chat line, as long as Twitch takes one
KINDS = ("redeem", "command", "bits")
WHO = ("everyone", "followers", "subs", "vips", "mods", "broadcaster")       # each level lets the later ones in too
RANK = {w: i for i, w in enumerate(WHO)}
WHO_SAYS = {"followers": "followers", "subs": "subscribers", "vips": "VIPs", "mods": "moderators",
            "broadcaster": "the broadcaster"}
MAX_OUTSIDE = 50                # commands of other programs in the tab
DEFAULT_CONFIG: dict[str, Any] = {
    "on": True,
    "tell": True,               # somebody a command is not for gets a line in chat ({user}, {command}, {who}, {channel})
    "say_followers": "@{user} that one is for followers. Hit follow and try it again, it works right away!",
    "say_others": "@{user} that one is for {who}.",
    "triggers": [],
    "outside": [],              # commands a bot answers itself and asks about: {command, what, by, who}
}
TRIGGER_DEFAULTS: dict[str, Any] = {
    "id": "",
    "kind": "redeem",           # redeem | command | bits
    "on": True,
    "reward_id": "",            # redeem: the reward's Twitch id (set when it is picked from the list) ...
    "reward": "",               # ... and its title - a reward found by neither does not play
    "command": "",              # command: "!airhorn", or a few at once: "!airhorn !horn"
    "bits": 100,                # bits: a cheer of at least this many (the biggest row that fits wins)
    "clips": [],                # soundboard clip names; with several, one at random
    "message": "",              # a line said in the Twitch chat ({user}, {channel}, {uptime}, {bits}, {reward})
    "throw": 0,                 # things thrown at the streamer (the Throw plugin); 0 = none
    "throw_per_bits": 0,        # bits: one thing for every so many bits, up to `throw` (0 = always `throw`)
    "throw_items": [],          # which of the Throw tab's objects (their ids) and groups ("@id"); empty = the Throw tab's own
    "throw_how": "throw",       # throw (each flies at the streamer) | rain (from above; the ones that land hit) |
                                # stream (a jet from one side) | drop (they land on the streamer and slide off) |
                                # giant (one big one) | bullseye (starts a round)
    "who": "everyone",          # command: who may use it (everyone | followers | subs | vips | mods | broadcaster)
    "cooldown": 30,             # command: seconds before anyone can use it again
    "user_cooldown": 0,         # command: seconds before the same viewer can use it again
    "channel": "primary",       # primary | all | a channel's login
}
LIMITS = {"bits": (1, 1_000_000), "cooldown": (0, 86400), "user_cooldown": (0, 86400),
          "throw": (0, 150), "throw_per_bits": (0, 1_000_000)}
MAX_THROW_ITEMS = 40
THROW_HOW = ("throw", "rain", "stream", "drop", "giant", "bullseye")
TRIGGER_ID = re.compile(r"^[a-z0-9]{4,16}$")
REWARD_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")
REWARD_TITLE_MAX = 45           # what Twitch allows for a reward's title


class Problem(Exception):
    """A setting that cannot be taken, said for the person who typed it."""


def _int(value: Any, key: str) -> int:
    lo, hi = LIMITS[key]
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        raise Problem(f"{key.replace('_', ' ')} is a number") from None
    if not lo <= n <= hi:
        raise Problem(f"{key.replace('_', ' ')} is {lo} to {hi}")
    return n


def clean_command(value: Any) -> str:
    """'!Airhorn, horn' -> '!airhorn !horn': lower case, a `!` in front of a word that starts with a letter or digit."""
    words: list[str] = []
    for w in re.split(r"[\s,]+", str(value or "").strip().lower()):
        if not w:
            continue
        if w[0].isalnum():
            w = "!" + w
        w = w[:40]
        if len(w) > 1 and w not in words:
            words.append(w)
    if len(words) > MAX_WORDS:
        raise Problem(f"at most {MAX_WORDS} commands on one row")
    return " ".join(words)


def clean_clips(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        raise Problem("clips is a list of soundboard clip names")
    out: list[str] = []
    for c in value:
        c = str(c if c is not None else "").strip()[:120]
        if c and c.lower() not in (x.lower() for x in out):
            out.append(c)
    if len(out) > MAX_CLIPS:
        raise Problem(f"at most {MAX_CLIPS} sounds on one row")
    return out


def clean_trigger(raw: Any, base: dict | None = None) -> dict:
    """A row's settings checked (and `base` - the row as it was - filled in for what `raw` leaves out)."""
    if not isinstance(raw, dict):
        raise Problem("a row is an object")
    t = {**TRIGGER_DEFAULTS, **(base or {})}
    t["clips"] = list(t["clips"])
    t["throw_items"] = list(t["throw_items"])
    if "id" in raw:
        t["id"] = str(raw["id"] or "").strip().lower()
    if "kind" in raw:
        t["kind"] = str(raw["kind"] or "").strip().lower()
    if t["kind"] not in KINDS:
        raise Problem(f"'{t['kind']}' is not a kind of row (redeem, command or bits)")
    if "on" in raw:
        t["on"] = bool(raw["on"])
    if "reward_id" in raw:
        t["reward_id"] = str(raw["reward_id"] or "").strip()
    if t["reward_id"] and not REWARD_ID.match(t["reward_id"]):
        raise Problem("that is not a Twitch reward id")
    if "reward" in raw:
        t["reward"] = " ".join(str(raw["reward"] or "").split())[:REWARD_TITLE_MAX]
    if "command" in raw:
        t["command"] = clean_command(raw["command"])
    for key in ("bits", "cooldown", "user_cooldown", "throw", "throw_per_bits"):
        if key in raw:
            t[key] = _int(raw[key], key)
    if "throw_how" in raw:
        t["throw_how"] = str(raw["throw_how"] or "throw").strip().lower()
    elif raw.get("throw_rain"):                     # (1.4.0's switch)
        t["throw_how"] = "rain"
    if t["throw_how"] not in THROW_HOW:
        raise Problem(f"'{t['throw_how']}' is not one of {', '.join(THROW_HOW)}")
    if "throw_items" in raw:
        items = raw["throw_items"]
        if isinstance(items, str):
            items = re.split(r"[,\s]+", items)
        if not isinstance(items, list):
            raise Problem("throw items is a list of the Throw tab's object names (and @groups)")
        t["throw_items"] = list(dict.fromkeys(str(i).strip().lower()[:48] for i in items if str(i).strip()))
        if len(t["throw_items"]) > MAX_THROW_ITEMS:
            raise Problem(f"at most {MAX_THROW_ITEMS} objects on one row")
    if "clips" in raw:
        t["clips"] = clean_clips(raw["clips"])
    if "message" in raw:
        t["message"] = " ".join(str(raw["message"] if raw["message"] is not None else "").split())
    if len(t["message"]) > MAX_MESSAGE:
        raise Problem(f"a chat message is at most {MAX_MESSAGE} characters")
    t["who"] = clean_who(raw["who"] if "who" in raw else t["who"])
    if "channel" in raw:
        t["channel"] = str(raw["channel"] if raw["channel"] is not None else "").strip()
    channel = tc.clean_login(t["channel"]) or "primary"
    if channel not in ("primary", "all") and not tc.CHANNEL_LOGIN.match(channel):
        raise Problem(f"'{t['channel']}' is not a channel (primary, all, or a channel name)")
    t["channel"] = channel
    if not TRIGGER_ID.match(str(t.get("id") or "")):
        t["id"] = secrets.token_hex(4)
    return {k: t[k] for k in TRIGGER_DEFAULTS}


def clean_who(value: Any) -> str:
    who = str(value or "everyone").strip().lower()
    if who not in WHO:
        raise Problem(f"'{who}' is not one of {', '.join(WHO)}")
    return who


def clean_outside(raw: Any) -> dict:
    """A command of another program: {"command": "!shame", "what": "the wall", "by": "My bot", "who": "followers"}."""
    if not isinstance(raw, dict):
        raise Problem("a command is an object")
    words = clean_command(str(raw.get("command") or "").strip()[:200]).split()
    if not words:
        raise Problem("which command? send {\"command\": \"shame\"}")
    text = {k: " ".join(str(raw.get(k) or "").split()) for k in ("what", "by")}
    return {"command": words[0], "what": text["what"][:80], "by": text["by"][:40] or "Another program",
            "who": clean_who(raw.get("who"))}


def clean_config(raw: Any) -> dict:
    if not isinstance(raw, dict):
        raw = {}
    cfg = dict(DEFAULT_CONFIG)
    for key in ("on", "tell"):
        if key in raw:
            cfg[key] = bool(raw[key])
    for key in ("say_followers", "say_others"):
        if key in raw:
            cfg[key] = " ".join(str(raw[key] if raw[key] is not None else "").split()) or DEFAULT_CONFIG[key]
            if len(cfg[key]) > MAX_MESSAGE:
                raise Problem(f"a chat message is at most {MAX_MESSAGE} characters")
    outside = raw.get("outside", [])
    if not isinstance(outside, list):
        raise Problem("outside is a list")
    if len(outside) > MAX_OUTSIDE:
        raise Problem(f"at most {MAX_OUTSIDE} commands of other programs")
    cfg["outside"] = list({o["command"]: o for o in map(clean_outside, outside)}.values())
    rows = raw.get("triggers", [])
    if not isinstance(rows, list):
        raise Problem("triggers is a list")
    if len(rows) > MAX_TRIGGERS:
        raise Problem(f"at most {MAX_TRIGGERS} rows")
    seen: set[str] = set()
    cfg["triggers"] = []
    for row in rows:
        t = clean_trigger(row)
        while t["id"] in seen:
            t["id"] = secrets.token_hex(4)
        seen.add(t["id"])
        cfg["triggers"].append(t)
    return cfg


def load_config() -> dict:
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    try:
        return clean_config(raw)
    except Problem:
        return clean_config({})


def save_config(cfg: dict) -> dict:
    cfg = clean_config(cfg)
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return cfg


CONFIG = load_config()


# --------------------------------------------------------------------------
# which row a redeem / command / cheer plays
# --------------------------------------------------------------------------

def does(t: dict) -> bool:
    """A row does something: it plays a sound, says a line or throws things."""
    return bool(t["clips"] or t["message"] or t["throw"])


def throw_count(t: dict, bits: int = 0) -> int:
    """How many things a row throws: its `throw` - or, on a bits row that counts by the cheer, one for every
    `throw_per_bits` bits (at least one), never more than `throw`."""
    if not t["throw"]:
        return 0
    if t["kind"] == "bits" and t["throw_per_bits"] > 0:
        return max(1, min(t["throw"], bits // t["throw_per_bits"]))
    return t["throw"]


def _here(t: dict, login: str) -> bool:
    """A row listens in this channel: the primary, every channel, or the one it names."""
    if t["channel"] == "all":
        return True
    if t["channel"] == "primary":
        return login == tc.primary_login()
    return t["channel"] == login


def _live_rows(kind: str, login: str) -> list[dict]:
    """The rows of a kind that can play in a channel right now: switched on, with a sound, a chat message or
    a throw."""
    if not CONFIG["on"]:
        return []
    return [t for t in CONFIG["triggers"]
            if t["kind"] == kind and t["on"] and does(t) and _here(t, login)]


def match_redeem(reward_id: str, title: str, login: str) -> dict | None:
    """The row for a reward: by its Twitch id first, else by its title (a reward deleted and made again keeps
    working by name)."""
    title = " ".join(str(title or "").split()).lower()
    by_title = None
    for t in _live_rows("redeem", login):
        if t["reward_id"] and t["reward_id"] == reward_id:
            return t
        if by_title is None and title and t["reward"].lower() == title:
            by_title = t
    return by_title


def match_bits(bits: int, login: str) -> dict | None:
    """The row for a cheer: the biggest amount it reaches (100 and 1000 set, 500 bits plays the 100 row)."""
    best = None
    for t in _live_rows("bits", login):
        if bits >= t["bits"] and (best is None or t["bits"] > best["bits"]):
            best = t
    return best


def command_word(text: str) -> str:
    """The first word of a chat line, lower case - a reply's leading @name skipped."""
    words = str(text or "").split()
    if len(words) > 1 and words[0].startswith("@"):
        words = words[1:]
    return words[0].lower() if words else ""


def match_command(text: str, login: str) -> dict | None:
    word = command_word(text)
    if not word:
        return None
    return next((t for t in _live_rows("command", login) if word in t["command"].split()), None)


def rank(msg: dict, login: str) -> int:
    """Where a chatter stands by what the chat line says: a RANK, from everyone to the broadcaster. Nothing in a line
    says who follows: a follower is "everyone" here, and follows() asks Twitch when it matters."""
    f = msg.get("flags") or {}
    user, ch = msg.get("user") or {}, tc.STATE.channel(login)
    who, uid = str(user.get("login") or "").lower(), str(user.get("id") or "")
    if f.get("broadcaster") or (who and who == login) or (uid and ch is not None and uid == str(ch.id or "")):
        return RANK["broadcaster"]
    if f.get("mod"):
        return RANK["mods"]
    if f.get("vip"):
        return RANK["vips"]
    if f.get("sub") or any((b or {}).get("set_id") == "founder" for b in msg.get("badges") or []):
        return RANK["subs"]
    return RANK["everyone"]


def claims(kind: str, ev: dict, login: str) -> bool:
    """For the Twitch plugin: does this redeem / cheer play a sound here? Then its alert's own clip stays quiet, so
    one redeem never plays two sounds. `kind` is the EventSub type, `ev` the event as Twitch sent it. (A row that
    only says a line in chat plays no sound: the alert keeps its clip.)"""
    t = None
    try:
        if kind == REDEEM:
            reward = ev.get("reward") or {}
            t = match_redeem(str(reward.get("id") or ""), str(reward.get("title") or ""), login)
        elif kind == "channel.cheer":
            t = match_bits(int(ev.get("bits") or 0), login)
    except (TypeError, ValueError, AttributeError):
        pass
    return bool(t and t["clips"])


# --------------------------------------------------------------------------
# playing, cooldowns, what happened
# --------------------------------------------------------------------------

APP = None                                  # the app: the soundboard is called in-process, never over loopback


async def soundboard(path: str, body: dict | None = None) -> tuple[int, dict]:
    """One of the soundboard's own routes, called in-process (a loopback socket can be taken over by a port forward
    and land on another Hexcast) -> (status code, its JSON or {})."""
    if APP is None:
        return 503, {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=APP), base_url="http://hexcast", timeout=6) as c:
        r = await (c.get(path) if body is None else c.post(path, json=body))
    try:
        body = r.json()
    except ValueError:
        body = {}
    return r.status_code, body if isinstance(body, dict) else {}


async def soundboard_clips() -> list[str] | None:
    """The soundboard's clip names (sounds, then videos), or None when it cannot say."""
    try:
        code, body = await soundboard("/api/list")
    except Exception:
        return None
    if code != 200:
        return None
    return [str(n) for n in (body.get("audio") or [])] + [str(n) for n in (body.get("video") or [])]


LAST_CLIP: dict[str, str] = {}              # row id -> the clip it played last (not the same one twice running)


def pick(t: dict) -> str:
    clips = t["clips"]
    if len(clips) > 1:
        clips = [c for c in clips if c != LAST_CLIP.get(t["id"])] or clips
    return random.choice(clips)


async def play(clip: str) -> str:
    """Play a soundboard clip on the Soundboard overlay. '' when it played, else why nobody heard it."""
    try:
        code, body = await soundboard(f"/api/play/{quote(clip, safe='')}")
    except Exception as exc:
        return f"the soundboard did not answer ({exc})"
    if code == 404:
        return f"there is no clip '{clip}' on the Soundboard"
    if code >= 400:
        return f"the soundboard refused '{clip}' ({code})"
    if body.get("suppressed"):
        left = math.ceil(int(body.get("next_in_ms") or 0) / 1000)
        return f"'{clip}' is still in its Soundboard cooldown ({left} s left)"
    if not body.get("delivered"):
        return "nobody heard it - the Soundboard overlay (/overlay) is not open in OBS"
    return ""


async def throw_objects() -> list[dict] | None:
    """The Throw plugin's groups and objects ({id, name, url, on}), or None when the plugin is not running. A group
    (Throw 1.5+) comes first, named the way a row names it: {id: "@food", name, group: True, items, url (its first
    object's picture)}."""
    try:
        code, body = await soundboard("/throw/api/objects")
    except Exception:
        return None
    if code != 200 or not isinstance(body.get("objects"), list):
        return None
    objs = [o for o in body["objects"] if isinstance(o, dict)]
    pics = {o.get("id"): o.get("url", "") for o in objs}
    groups = []
    for g in body.get("groups") if isinstance(body.get("groups"), list) else []:
        if isinstance(g, dict) and g.get("id"):
            items = [i for i in g.get("items") or [] if isinstance(i, str)]
            groups.append({"id": "@" + str(g["id"]), "name": str(g.get("name") or g["id"]), "group": True,
                           "items": items, "url": pics.get(items[0], "") if items else ""})
    return groups + objs


async def throw_now(count: int, items: list[str], how: str = "throw", user: str = "") -> str:
    """Throw `count` things - or rain them, stream them, drop them, throw one giant, or start a bullseye round (the Throw
    plugin). `user`: who set it off, for a bullseye round's score. '' when they flew, else why nobody saw them."""
    try:
        if how == "bullseye":
            code, body = await soundboard("/throw/api/bullseye", {})
        else:
            code, body = await soundboard("/throw/api/throw", {
                "count": count, **({"items": items} if items else {}), **({"mode": how} if how != "throw" else {}),
                **({"user": user} if user else {})})
    except Exception as exc:
        return f"the Throw plugin did not answer ({exc})"
    if code == 404 and "error" not in body:
        return "nothing was thrown - the Throw plugin is not installed (the + tab)"
    if code >= 400:
        return "nothing was thrown - " + str(body.get("error") or f"the Throw plugin answered {code}")
    return str(body.get("note") or "")


class Seen:
    """The last few hundred chat lines / redemptions handled: Twitch can send one twice."""

    def __init__(self, size: int = 500) -> None:
        self.order: deque[str] = deque()
        self.ids: set[str] = set()
        self.size = size

    def first(self, key: str) -> bool:
        if not key or key.endswith(":"):
            return True
        if key in self.ids:
            return False
        self.ids.add(key)
        self.order.append(key)
        if len(self.order) > self.size:
            self.ids.discard(self.order.popleft())
        return True


SEEN = Seen()
RECENT: deque[dict] = deque(maxlen=40)      # what happened, newest last
STATS: dict[str, dict] = {}                 # row id -> {played, last, by}
LAST_USED: dict[tuple[str, str], float] = {}          # (row id, channel) -> when its command last played
LAST_BY: dict[tuple[str, str, str], float] = {}       # (row id, channel, viewer) -> when that viewer last played it
MAX_LAST_BY = 2000


def _forget_old_viewers(now: float) -> None:
    """Keep the per-viewer cooldowns small: drop the ones that ran out (or whose row is gone)."""
    if len(LAST_BY) <= MAX_LAST_BY:
        return
    waits = {t["id"]: t["user_cooldown"] for t in CONFIG["triggers"]}
    for key in [k for k, ts in LAST_BY.items() if now - ts >= waits.get(k[0], 0)]:
        LAST_BY.pop(key, None)


def log(kind: str, what: str, user: str, login: str, result: str, note: str = "", t: dict | None = None,
        clip: str = "", said: bool = False) -> dict:
    """One line of the tab's Recent list. result: played | skipped | failed. `clip` is the sound (played, or the
    one that failed), `said` whether its chat message went out."""
    entry = {"ts": time.time(), "kind": kind, "what": what, "user": user, "channel": login, "result": result,
             "note": note, "trigger": t["id"] if t else "", "clip": clip, "said": said}
    RECENT.append(entry)
    return entry


def _uptime(login: str) -> str:
    ch = tc.STATE.channel(login)
    if not ch or ch.live is not True or not ch.live_since:
        return "offline"
    mins = int((time.time() - ch.live_since) // 60)
    return f"{mins // 60}h {mins % 60:02d}m" if mins >= 60 else f"{mins}m"


def fill(text: str, login: str, **values: Any) -> str:
    """{user}, {channel}, {uptime} (and {bits}, {reward} where there is one) filled in; any other {...} is left
    as it is typed."""
    values = {"channel": login, "uptime": _uptime(login), **{k: str(v) for k, v in values.items()}}
    return re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1).lower(), m.group(0)), text)


SENT: deque[tuple[str, str, float]] = deque(maxlen=20)    # (channel, text, when): the lines posted a moment ago
ECHO_FOR = 30.0


def own_echo(msg: dict, login: str) -> bool:
    """A chat line that is one Hexcast just posted itself, coming back from Twitch like anyone's: a message that
    starts with a command ("!discord is ...") must not set that command off again."""
    if str((msg.get("user") or {}).get("login") or "").lower() not in tc.own_logins():
        return False
    text, now = " ".join(str(msg.get("text") or "").split()), time.time()
    return any(c == login and s == text and now - ts < ECHO_FOR for c, s, ts in SENT)


async def say(text: str, login: str) -> str:
    """Post a line in a channel's chat. '' when Twitch took it, else why not."""
    text = " ".join(text.split())[:tc.CHAT_LIMIT]
    if not text:
        return "the chat message is empty"
    SENT.append((login, text, time.time()))
    try:
        await tc.send_chat(text, login)
    except tc.TwitchError as exc:
        return f"chat message: {exc}"
    except httpx.HTTPError as exc:
        return f"chat message: Twitch did not answer ({exc})"
    return ""


async def fire(t: dict, kind: str, what: str, user: str, login: str, **values: Any) -> str:
    """Play a row's sound, throw its things and say its chat message, and note it. '' when any of them went
    out, else why not."""
    clip, played, said, heard, errs = "", False, False, False, []
    n = throw_count(t, int(values.get("bits") or 0))
    if n:
        err = await throw_now(n, t["throw_items"], t["throw_how"], user)
        played = not err                            # (a throw counts as the row having played)
        if err:
            errs.append(err)
    if t["clips"]:
        clip = pick(t)
        LAST_CLIP[t["id"]] = clip
        err = await play(clip)
        heard = not err
        played = played or heard
        if err:
            errs.append(err)
    if t["message"]:
        err = await say(fill(t["message"], login, user=user, **values), login)
        said = not err
        if err:
            errs.append(err)
    note = "; ".join(errs)
    if errs:
        tc.note(f"bot-free redeems: {what} in #{login}: {note}")
    if not (played or said):
        log(kind, what, user, login, "failed", note, t, clip)
    else:
        log(kind, what, user, login, "played", note, t, clip if heard else "", said)
        s = STATS.setdefault(t["id"], {"played": 0, "last": 0.0, "by": ""})
        s["played"] += 1
        s["last"], s["by"] = time.time(), user
    await HUB.status()
    return "" if played or said else note


def _secs(n: float) -> str:
    n = max(1, math.ceil(n))
    return f"{n} s" if n < 120 else f"{math.ceil(n / 60)} min"


# --------------------------------------------------------------------------
# who may use a command (from Command Permissions, by JocTeev - https://www.twitch.tv/jocteev)
# --------------------------------------------------------------------------

FOLLOWS_FOR = 1800.0            # how long "follows" is believed
NOT_FOR = 20.0                  # "does not follow": soon asked again (a new follow also arrives as an event, at once)
ASK_MAX = 4.0                   # longer than this without an answer from Twitch: they may
TELL_ONE = 120.0                # the line in chat: this far apart for one viewer ...
TELL_ALL = 6.0                  # ... and this far apart in one channel
MAX_KNOWN = 5000
KNOWN: dict[tuple[str, str], tuple[bool, float]] = {}     # (channel, user id) -> (follows, since when that is known)
TOLD: dict[tuple[str, str], float] = {}                   # (channel, viewer; "" = anybody) -> when they were told
FOLLOW_ERR: dict[str, str] = {}                           # channel -> why Twitch did not say who follows, the last time
JOBS: set[asyncio.Task] = set()                           # commands waiting for Twitch to say who follows


def _follow_setup(login: str) -> str:
    """What keeps Hexcast from asking Twitch who follows a channel, or ''."""
    ch = tc.STATE.channel(login)
    if ch is None:
        return (f"#{login} is not a channel Hexcast watches - add it in the Twitch connection box" if login
                else "no channel - add yours in the Twitch connection box")
    try:
        acct = tc.acting_account(ch, "moderator:read:followers")
    except tc.TwitchError as exc:
        return str(exc)
    # Twitch shows the followers to the channel and its mods only. Whether this account is one, the follow events say:
    # they need the same.
    if any(re.match(r"channel\.follow \(40[13]\b", f) for f in ch.subs_failed):
        if acct.user_login.lower() == login:
            return f"Twitch refused to show who follows #{login} - connect {login} again in the Twitch connection box"
        return f"Twitch does not show {acct.user_login} who follows - make it a moderator of #{login}, or sign in as {login}"
    return ""


def _follow_problem(login: str) -> str:
    return _follow_setup(login) or FOLLOW_ERR.get(login, "")


def _known(uid: str, login: str) -> bool | None:
    """Whether they follow, when Twitch said so not long ago."""
    got = KNOWN.get((login, uid))
    if got is None or time.time() - got[1] > (FOLLOWS_FOR if got[0] else NOT_FOR):
        return None
    return got[0]


async def follows(uid: str, login: str) -> bool:
    """Whether a viewer follows the channel. No answer from Twitch counts as yes: a hiccup must not lock people out
    (the row's status line says so meanwhile)."""
    known = _known(uid, login)
    if known is not None:
        return known
    if not uid or _follow_setup(login):
        return True
    asked = time.time()
    try:
        since = await asyncio.wait_for(tc.followed_at(uid, login), ASK_MAX)
    except Exception as exc:
        quiet = isinstance(exc, (asyncio.TimeoutError, httpx.HTTPError))
        why = "Twitch did not answer when asked who follows" if quiet else str(exc) or type(exc).__name__
        if FOLLOW_ERR.get(login) != why:
            tc.note(f"bot-free redeems: #{login}: {why} - everybody can use the followers commands meanwhile")
        FOLLOW_ERR[login] = why
        return True
    FOLLOW_ERR.pop(login, None)
    got = KNOWN.get((login, uid))
    if since is None and got is not None and got[0] and got[1] >= asked:
        return True                                 # they followed while Twitch was being asked
    if len(KNOWN) >= MAX_KNOWN:
        KNOWN.clear()
    KNOWN[(login, uid)] = (since is not None, time.time())
    return since is not None


async def tell(who: str, viewer: str, name: str, word: str, login: str) -> bool:
    """Say in chat who a command is for, to somebody it is not for - not too often. True when the line went out.
    (A command only the broadcaster may use stays a secret.)"""
    if not CONFIG["on"] or not CONFIG["tell"] or who not in ("followers", "subs", "vips", "mods"):
        return False
    now = time.time()
    if now - TOLD.get((login, viewer), -1e18) < TELL_ONE or now - TOLD.get((login, ""), -1e18) < TELL_ALL:
        return False
    TOLD[(login, viewer)] = TOLD[(login, "")] = now
    if len(TOLD) > MAX_LAST_BY:
        for key in [k for k, ts in TOLD.items() if now - ts >= TELL_ONE]:
            TOLD.pop(key, None)
    line = CONFIG["say_followers" if who == "followers" else "say_others"]
    err = await say(fill(line, login, user=name, command=word, who=WHO_SAYS[who]), login)
    if err:
        tc.note(f"bot-free redeems: {word} in #{login}: {err}")
    return not err


async def turn_away(who: str, viewer: str, name: str, word: str, login: str, t: dict | None = None) -> bool:
    """A command that is not for them: noted in Recent, and said in chat (True when it was)."""
    entry = log("command", word, name, login, "skipped", f"only {WHO_SAYS[who]} can use it", t)
    entry["said"] = await tell(who, viewer, name, word, login)
    await HUB.status()
    return entry["said"]


def _held(t: dict, viewer: str, name: str, login: str, standing: int) -> str:
    """Which cooldown holds a command back, or ''."""
    if standing >= RANK["broadcaster"]:             # the broadcaster is never held up (testing on stream)
        return ""
    now = time.time()
    wait = t["cooldown"] - (now - LAST_USED.get((t["id"], login), -1e18))
    if wait > 0:
        return f"on cooldown ({_secs(wait)} left)"
    wait = t["user_cooldown"] - (now - LAST_BY.get((t["id"], login, viewer), -1e18))
    return f"{name} used it - wait {_secs(wait)}" if wait > 0 else ""


async def use_command(t: dict, word: str, user: dict, login: str, standing: int) -> None:
    """A command row somebody typed: who may and the cooldowns checked, then it plays."""
    name = str(user.get("name") or user.get("login") or "someone")
    viewer = str(user.get("login") or name).lower()
    may = standing >= RANK[t["who"]]
    if not may and t["who"] != "followers":
        await turn_away(t["who"], viewer, name, word, login, t)
        return
    why = _held(t, viewer, name, login, standing)
    if not why and not may:
        if not await follows(str(user.get("id") or ""), login):
            await turn_away(t["who"], viewer, name, word, login, t)
            return
        why = _held(t, viewer, name, login, standing)          # (somebody else may have used it meanwhile)
    if why:
        log("command", word, name, login, "skipped", why, t)
        await HUB.status()
        return
    row, mine = (t["id"], login), (t["id"], login, viewer)
    before = LAST_USED.get(row), LAST_BY.get(mine)
    LAST_USED[row] = LAST_BY[mine] = time.time()    # from before it plays: one that comes in meanwhile is held
    err = "stopped"
    try:
        err = await fire(t, "command", word, name, login)
    finally:
        if err:                                     # a sound nobody heard does not start the cooldown
            for d, key, was in ((LAST_USED, row, before[0]), (LAST_BY, mine, before[1])):
                d.pop(key, None)
                if was is not None:
                    d[key] = was
    _forget_old_viewers(time.time())


async def _in_its_own_time(t: dict, word: str, user: dict, login: str, standing: int) -> None:
    try:
        await use_command(t, word, user, login, standing)
    except Exception as exc:
        tc.note(f"bot-free redeems: {word} in #{login} failed: {type(exc).__name__}: {exc}")


def stop_jobs() -> None:
    for job in list(JOBS):
        job.cancel()


async def on_chat(msg: dict, ch: tc.ChannelRT) -> None:
    """A chat line: a cheer plays its bits row, a command its command row (who may, and the cooldowns, checked)."""
    if not CONFIG["on"]:
        return
    login = ch.login
    user = msg.get("user") or {}
    name = str(user.get("name") or user.get("login") or "someone")
    mid = str(msg.get("id") or "")
    try:
        bits = int(msg.get("bits") or 0)
    except (TypeError, ValueError):
        bits = 0
    if bits > 0 and SEEN.first(f"cheer:{mid}"):
        t = match_bits(bits, login)
        if t is not None:
            await fire(t, "bits", f"{bits} bits", name, login, bits=bits)
        elif _live_rows("bits", login):
            log("bits", f"{bits} bits", name, login, "skipped", "less than the smallest bits sound")
            await HUB.status()
    t = match_command(str(msg.get("text") or ""), login)
    if t is None or own_echo(msg, login) or not SEEN.first(f"chat:{mid}"):
        return
    word = command_word(str(msg.get("text") or ""))
    standing = rank(msg, login)
    if (t["who"] == "followers" and standing < RANK["followers"]
            and _known(str(user.get("id") or ""), login) is None and not _follow_setup(login)):
        job = asyncio.get_running_loop().create_task(_in_its_own_time(t, word, user, login, standing))
        JOBS.add(job)                               # Twitch has to be asked: the rest of chat does not wait for it
        job.add_done_callback(JOBS.discard)
        return
    await use_command(t, word, user, login, standing)


async def on_event(kind: str, ev: dict, msg_id: str | None, ch: tc.ChannelRT) -> None:
    """A channel point redemption plays its reward's row. Cooldowns and limits are the reward's own, on Twitch:
    the viewer has spent the points by now, so nothing here holds a redeem back. (And a new follower is one from
    now on: the followers commands work for them right away.)"""
    if kind == "channel.follow" and ev.get("user_id"):
        KNOWN[(ch.login, str(ev["user_id"]))] = (True, time.time())
    if kind != REDEEM or not CONFIG["on"]:
        return
    if not SEEN.first(f"redeem:{ev.get('id') or msg_id or ''}"):
        return
    reward = ev.get("reward") or {}
    title = str(reward.get("title") or "a reward")
    name = str(ev.get("user_name") or ev.get("user_login") or "someone")
    t = match_redeem(str(reward.get("id") or ""), title, ch.login)
    if t is None:
        log("redeem", title, name, ch.login, "skipped", "no sound set for this reward")
        await HUB.status()
        return
    await fire(t, "redeem", title, name, ch.login, reward=title)


async def on_status() -> None:
    """The connection changed (a channel connected, a sign-in...): the tab's problems may have too."""
    await HUB.status()


# --------------------------------------------------------------------------
# what the tab shows
# --------------------------------------------------------------------------

def _redeem_problem(login: str) -> str:
    """Why redeems cannot reach Hexcast in a channel, or ''."""
    ch = tc.STATE.channel(login)
    if ch is None:
        return f"#{login} is not a channel Hexcast watches - add it in the Twitch connection box"
    try:
        tc.acting_account(ch, "channel:read:redemptions", own=True)
    except tc.TwitchError as exc:
        return f"redeems: {exc}"
    failed = next((f for f in ch.subs_failed if f.startswith(REDEEM)), "")
    if failed:
        return (f"Twitch refused the redeem events ({failed[len(REDEEM):].strip(' ()')}). "
                "Channel points need an Affiliate or Partner channel.")
    return ""


def _chat_problem(login: str) -> str:
    ch = tc.STATE.channel(login)
    if ch is None:
        return f"#{login} is not a channel Hexcast watches - add it in the Twitch connection box"
    if not ch.enabled:
        return f"#{login} is switched off in the Twitch connection box"
    if not ch.connected:
        return f"not connected to #{login}'s chat yet"
    return ""


def where(t: dict) -> list[str]:
    """The watched channels a row listens in."""
    rows = [r for r in tc.configured_channels() if r.get("enabled", True)]
    if t["channel"] == "all":
        return [r["login"] for r in rows]
    if t["channel"] == "primary":
        p = tc.primary_login()
        return [p] if p else []
    return [t["channel"]]


def _say_problem(login: str) -> str:
    """Why Hexcast cannot post in a channel's chat, or ''."""
    ch = tc.STATE.channel(login)
    if ch is None:
        return f"#{login} is not a channel Hexcast watches - add it in the Twitch connection box"
    try:
        tc.acting_account(ch, "user:write:chat")
    except tc.TwitchError as exc:
        return f"chat message: {exc}"
    return ""


def problem(t: dict, earlier: list[dict], clips: list[str] | None, things: list[dict] | None | bool = True) -> str:
    """What stops a row from playing, said for the streamer, or ''."""
    if t["kind"] == "redeem" and not (t["reward_id"] or t["reward"]):
        return "pick a reward"
    if t["kind"] == "command" and not t["command"]:
        return "type a command, like !airhorn"
    if not does(t):
        return ("pick a sound, type a chat message or set a throw" if isinstance(things, list)
                else "pick a sound or type a chat message")
    if t["throw"] and things is None:
        return "the Throw plugin is not installed - add it in the + tab (or set the throw to 0)"
    if t["throw"] and isinstance(things, list):
        known = {o.get("id") for o in things}
        gone = [i for i in t["throw_items"] if i not in known]
        if gone:
            return "not in the Throw tab (renamed or deleted?): " + ", ".join(gone)
    if clips is not None:
        names = {c.lower() for c in clips}
        gone = [c for c in t["clips"] if c.lower() not in names]
        if gone:
            return "not on the Soundboard (renamed or deleted?): " + ", ".join(gone)
    for e in earlier:                               # the same trigger on a row above wins
        if (e["kind"] != t["kind"] or not e["on"] or not does(e)
                or not set(where(e)) & set(where(t))):
            continue
        if t["kind"] == "command" and set(e["command"].split()) & set(t["command"].split()):
            return "a row above uses the same command - that one plays"
        if t["kind"] == "redeem" and ((t["reward_id"] and e["reward_id"] == t["reward_id"])
                                      or (t["reward"] and e["reward"].lower() == t["reward"].lower())):
            return "a row above has the same reward - that one plays"
        if t["kind"] == "bits" and e["bits"] == t["bits"]:
            return "a row above has the same bits amount - that one plays"
    logins = where(t)
    if not logins:
        return "no channel - add yours in the Twitch connection box"
    why = _redeem_problem(logins[0]) if t["kind"] == "redeem" else _chat_problem(logins[0])
    if not why and t["message"]:
        why = next((w for w in map(_say_problem, logins) if w), "")
    if not why and t["kind"] == "command" and t["who"] == "followers":
        why = _open_to_all(logins)
    return why


def _open_to_all(logins: list[str]) -> str:
    """Why a followers command is open to everybody at the moment, or ''."""
    why = next((w for w in map(_follow_problem, logins) if w), "")
    return f"everybody can use it for now, Hexcast cannot see who follows: {why}" if why else ""


async def status() -> dict:
    clips = await soundboard_clips()
    things = await throw_objects()
    rows = []
    for i, t in enumerate(CONFIG["triggers"]):
        s = STATS.get(t["id"]) or {"played": 0, "last": 0.0, "by": ""}
        rows.append({**t, "problem": problem(t, CONFIG["triggers"][:i], clips, things), "played": s["played"],
                     "last": s["last"] or None, "by": s["by"]})
    channels = []
    for r in tc.configured_channels():
        channels.append({"login": r["login"], "label": r.get("label", ""), "enabled": r.get("enabled", True),
                         "redeems": _redeem_problem(r["login"]), "chat": _chat_problem(r["login"]),
                         "say": _say_problem(r["login"])})
    p = tc.primary_login()
    outside = [{**o, "problem": _open_to_all([p]) if o["who"] == "followers" else ""} for o in CONFIG["outside"]]
    return {"on": CONFIG["on"], "triggers": rows, "outside": outside, "recent": list(RECENT)[::-1], "channels": channels,
            "clips": clips, "throw": things, "panels": len(HUB.panels), "now": time.time()}


class Hub:
    def __init__(self) -> None:
        self.panels: set[WebSocket] = set()

    async def status(self) -> None:
        if not self.panels:
            return
        text = json.dumps({"type": "status", "status": await status()})
        for ws in list(self.panels):
            try:
                await ws_send(ws, text)
            except Exception:
                self.panels.discard(ws)


HUB = Hub()


async def fetch_rewards(login: str = "") -> list[dict]:
    """The channel's custom rewards, as Twitch lists them to its own account. Raises TwitchError."""
    ch = tc.channel_for(login)
    acct = tc.acting_account(ch, "channel:read:redemptions", own=True)
    broadcaster = await tc._channel_id(ch, acct)
    r = await tc.helix("GET", "/channel_points/custom_rewards", acct=acct, params={"broadcaster_id": broadcaster})
    if r.status_code == 403:
        raise tc.TwitchError(tc._refusal(r, "Twitch would not list the rewards") +
                             " - channel points need an Affiliate or Partner channel")
    if r.status_code != 200:
        raise tc.TwitchError(tc._refusal(r, "Twitch would not list the rewards"))
    out = []
    for w in r.json().get("data") or []:
        img = w.get("image") or w.get("default_image") or {}
        out.append({"id": w.get("id", ""), "title": w.get("title", ""), "cost": w.get("cost", 0),
                    "enabled": bool(w.get("is_enabled", True)), "paused": bool(w.get("is_paused", False)),
                    "image": img.get("url_1x", ""), "color": w.get("background_color", "")})
    out.sort(key=lambda w: (w["cost"], w["title"].lower()))
    return out


# --------------------------------------------------------------------------
# commands of other programs: a bot asks who may use them
# --------------------------------------------------------------------------

def _outside(body: dict) -> dict:
    """The command a program asks about. One that is new gets its place in the tab, with the `who` it came with;
    from then on the tab decides."""
    global CONFIG
    new = clean_outside(body)
    for o in CONFIG["outside"]:
        if o["command"] == new["command"]:
            return o
    if len(CONFIG["outside"]) < MAX_OUTSIDE:
        CONFIG = save_config({**CONFIG, "outside": [*CONFIG["outside"], new]})
    return new


async def hello(body: dict) -> dict:
    """{"command": "shame", "what": "the wall", "by": "My bot", "who": "followers"} - a program tells which command it
    has, when it starts."""
    o = _outside(body)
    if o not in CONFIG["outside"]:
        raise Problem(f"the tab holds {MAX_OUTSIDE} commands of other programs - remove one there first")
    await HUB.status()
    return {"ok": True, "command": o["command"], "who": o["who"]}


async def may(body: dict) -> dict:
    """{"command": "shame", "id": "123", "name": "Ann", "flags": {"sub": false, "vip": false, "mod": false}} - may
    this viewer use it? `told`: they just got the line in chat that says who it is for."""
    login = tc.clean_login(str(body.get("channel") or "")) or tc.primary_login()
    if body.get("channel") and tc.STATE.channel(login) is None:
        raise Problem(f"'{login}' is not a channel Hexcast watches")
    flags = body.get("flags") if isinstance(body.get("flags"), dict) else {}
    uid, name = str(body.get("id") or "").strip(), str(body.get("name") or body.get("login") or "").strip()[:40]
    n = len(CONFIG["outside"])
    o = _outside(body)
    if len(CONFIG["outside"]) != n:
        await HUB.status()
    user = {"id": uid, "login": str(body.get("login") or name).strip().lower(), "name": name or "someone"}
    answer = {"ok": True, "command": o["command"], "who": o["who"], "told": False}
    standing = rank({"flags": flags, "user": user}, login)
    if standing >= RANK[o["who"]]:
        return answer
    if o["who"] == "followers":
        if not uid:
            return {**answer, "note": "send the viewer's Twitch user id: without it nobody can be looked up"}
        if await follows(uid, login):
            why = _follow_problem(login)
            return {**answer, "note": f"Hexcast cannot see who follows, so everybody may: {why}"} if why else answer
    told = await turn_away(o["who"], user["login"] or uid, user["name"], o["command"], login)
    return {**answer, "ok": False, "told": told}


SOCKET_CALLS = {"hello": hello, "may": may}


# --------------------------------------------------------------------------
# routes
# --------------------------------------------------------------------------

router = APIRouter(prefix="/redeems", tags=["bot_free_redeems"])
_NOCACHE = {"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"}


def _bad(exc: Exception, code: int = 400) -> JSONResponse:
    return JSONResponse({"ok": False, "error": str(exc)}, status_code=code)


async def _body(request: Request) -> dict:
    if not await request.body():
        return {}
    data = await request.json()
    if not isinstance(data, dict):
        raise Problem("send a JSON object")
    return data


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def panel():
    await tc.ensure_started()                       # (an older Hexcast connects on the first request)
    return HTMLResponse((STATIC_DIR / "redeems_panel.html").read_text(encoding="utf-8"), headers=_NOCACHE)


@router.get("/api/status")
async def api_status():
    return await status()


@router.get("/api/config")
async def api_config():
    return CONFIG


@router.post("/api/config")
async def api_set_config(request: Request):
    """{on?, triggers?, tell?, say_followers?, say_others?} - what is left out stays; `triggers` replaces the whole
    list. (The commands of other programs are changed one by one: /api/outside.)"""
    global CONFIG
    try:
        body = await _body(request)
        CONFIG = save_config({**CONFIG, **{k: body[k] for k in ("on", "triggers", "tell", "say_followers", "say_others") if k in body}})
    except Problem as exc:
        return _bad(exc)
    keep = {t["id"] for t in CONFIG["triggers"]}
    for d in (STATS, LAST_CLIP):
        for k in [k for k in d if k not in keep]:
            d.pop(k, None)
    await HUB.status()
    return {"ok": True, "config": CONFIG}


@router.post("/api/outside")
async def api_outside(request: Request):
    """The tab's: {"command": "!shame", "who": "subs"} changes who may use a command of another program,
    {"command": "!shame", "remove": true} takes it off the list."""
    global CONFIG
    try:
        body = await _body(request)
        asked = clean_outside(body)
        if not any(o["command"] == asked["command"] for o in CONFIG["outside"]):
            return _bad(Problem(f"{asked['command']} is not in the list"), 404)
        rows = [o if o["command"] != asked["command"] else None if body.get("remove") else {**o, "who": asked["who"]}
                for o in CONFIG["outside"]]
        CONFIG = save_config({**CONFIG, "outside": [o for o in rows if o]})
    except Problem as exc:
        return _bad(exc)
    await HUB.status()
    return {"ok": True, "outside": CONFIG["outside"]}


@router.post("/api/hello")
async def api_hello(request: Request):
    """For bots, see hello()."""
    try:
        return await hello(await _body(request))
    except (Problem, ValueError) as exc:
        return _bad(exc)


@router.post("/api/may")
async def api_may(request: Request):
    """For bots, see may()."""
    try:
        return await may(await _body(request))
    except (Problem, ValueError) as exc:
        return _bad(exc)


@router.get("/api/rewards")
async def api_rewards(channel: str = ""):
    """The rewards of a channel (the primary by default), for the tab's reward picker."""
    try:
        rewards = await fetch_rewards(channel)
    except tc.TwitchError as exc:
        return {"ok": False, "error": str(exc), "rewards": []}
    except httpx.HTTPError as exc:
        return {"ok": False, "error": f"Twitch did not answer ({exc})", "rewards": []}
    return {"ok": True, "rewards": rewards}


@router.post("/api/test")
async def api_test(request: Request):
    """{"clips": [...], "message": "...", "throw": 5, "throw_items": [...], "channel": "primary"} - play one of
    the clips now on the Soundboard overlay, throw the things and post the message in the channel's chat, the way
    a redeem would."""
    try:
        t = clean_trigger({k: v for k, v in (await _body(request)).items() if k in ("clips", "message", "channel", "throw", "throw_items", "throw_how")})
    except Problem as exc:
        return _bad(exc)
    if not does(t):
        return _bad(Problem("pick a sound, type a chat message or set a throw first"))
    logins = where(t)
    login = logins[0] if logins else tc.primary_login()
    clip, said, thrown, errs = "", False, 0, []
    if t["throw"]:
        err = await throw_now(t["throw"], t["throw_items"], t["throw_how"])
        if err:
            errs.append(err)
        else:
            thrown = t["throw"]
    if t["clips"]:
        clip = random.choice(t["clips"])
        err = await play(clip)
        if err:
            errs.append(err)
            clip = ""
    if t["message"]:
        err = await say(fill(t["message"], login, user=login, bits=100, reward="a reward"), login) if login \
            else "chat message: add your channel in the Twitch connection box first"
        said = not err
        if err:
            errs.append(err)
    note = "; ".join(errs)
    log("test", clip or t["message"][:40] or f"throw {t['throw']}", "you (Test button)", login,
        "played" if clip or said or thrown else "failed", note, clip=clip, said=said)
    await HUB.status()
    more = {"thrown": thrown} if t["throw"] else {}
    if errs:
        return JSONResponse({"ok": False, "error": note, "clip": clip, "said": said, **more}, status_code=400)
    return {"ok": True, "clip": clip, "said": said, **more}


@router.websocket("/ws")
async def ws_status(ws: WebSocket):
    """The tab's live status: {"type": "status", "status": {...}} now and after anything changes. And for bots:
    {"cmd": "may", "command": "shame", "id": "123", ..., "rid": 1} (and "hello") like the REST calls; the reply is
    {"type": "result", "cmd": "may", "ok": true, ...} with the `rid` you sent."""
    await ws.accept()
    HUB.panels.add(ws)
    await tc.ensure_started()
    try:
        await ws.send_text(json.dumps({"type": "status", "status": await status()}))
        while True:
            try:
                msg = json.loads(await ws.receive_text())
            except ValueError:
                await ws.send_text(json.dumps({"type": "result", "ok": False, "error": "not JSON"}))
                continue
            if not isinstance(msg, dict):
                continue
            kind = str(msg.get("cmd") or "")
            try:
                res = await SOCKET_CALLS[kind](msg) if kind in SOCKET_CALLS else {
                    "ok": False, "error": f"unknown cmd '{kind}' - one of {', '.join(SOCKET_CALLS)}"}
            except Problem as exc:
                res = {"ok": False, "error": str(exc)}
            if msg.get("rid") is not None:
                res["rid"] = msg["rid"]
            await ws.send_text(json.dumps({"type": "result", "cmd": kind, **res}))
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        HUB.panels.discard(ws)


def attach(app, port: int = 4747) -> None:
    global APP
    APP = app
    app.include_router(router)
    print(f"  Bot-Free Redeems:    http://localhost:{port}/redeems", flush=True)
