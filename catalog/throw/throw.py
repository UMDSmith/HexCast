"""
HexCast - Throw
===============

Things get thrown at the streamer: tomatoes, pies, whatever pictures are in the tab. A Hexcast plugin (see
plugin.py): install it from the + tab and it adds

    http://localhost:4747/throw           -> the tab (who gets hit, the objects, how they fly)
    http://localhost:4747/throw/overlay   -> OBS browser source, laid over whatever shows the streamer

One call throws - `GET /throw/api/throw?count=10` - and who is hit is a setting (`target`):

  spot     a spot on the screen the streamer placed (a webcam, a PNGtuber of another program, anything). The
           objects fly in on the Throw overlay, hit the spot and drop away.
  vts      a VTube Studio model. The same overlay, but the spot is the model's head, read from VTube Studio and
           followed while the model moves; each hit knocks the head through VTube Studio (see vts.py).
  avatar   one of this Hexcast's own avatars (the Avatars plugin). Its `throw` command gets the objects and
           draws them on the avatar's own overlay, where the head is known exactly; the Throw overlay is not used.

Objects are pictures and GIFs: a few come with the plugin (static/starter), the streamer adds their own in the tab
(config/throw_objects). Each has a tick for "in the mix"; a throw that names no objects picks from the ticked ones.

How many: `count` in the call, else the tab's own. Bot-Free Redeems has a "throw" setting on every row (so many a
redeem, or one for every N bits) and calls the same route.

Rain (`/throw/api/rain`, or mode=rain): the things fall from above all over the screen instead, over `seconds`, and
only the ones that land on the streamer hit; the rest fall past. An object marked `splat` bursts on a hit and leaves
a mark that runs down, instead of bouncing off.

Other events: a stream (a jet from one side for a few seconds), a giant (one big slow thing, a hard knock), and
bullseye (a round in which thrown things are aimed loosely and only the ones that land count, with a score).
A mark stays `splat_stay` seconds, so a barrage piles up; an object can have a picture of its own for its mark.

A hit plays a Soundboard clip (`sound`, or `splat_sound` for one that splats), reported by the overlay (`hit` on its socket) - once a hit, whichever page
saw it first.

An object can have a size of its own (`scale`: so many times the throw's size - a small coin, a big anvil) and a
sound of its own for when it hits (`sound`, a Soundboard clip, instead of the two above).

Drop (`/throw/api/drop`, mode=drop): things are let go above the streamer and fall onto them, each at its own pace
(an object's `fall`: a feather drifts down, a brick drops), land, slide round the streamer's outline and fall past. A
landing nudges the head - a brick more than a feather - and plays the sound; nothing splats in a drop. The outline is
VTube Studio's own (`hull`), the spot's circle, or, on a Hexcast avatar, a head-and-shoulders shape the Avatars
engine makes of the avatar.

Each event (throw, rain, stream, drop, giant) has its own number and its own objects (`<mode>_items`): a call that
names no objects uses the event's own, and an event with none of its own uses the ticked ones.

Groups (`groups`): named sets of objects - food, soft things, heavy things. Wherever objects are named (a call's
`items`, an event's own, a Bot-Free Redeems row) a group is written `@<id>` (`items=@food,brick`, or `group=food`),
and stands for the objects in it now. `@mix` is the built-in group of the ticked ones.
"""

from __future__ import annotations

import asyncio
import json
import math
import random
import re
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from hexcast_core import paths
try:
    from hexcast_core.sockets import send as ws_send          # Hexcast 2.3+: gives up on a client that stopped reading
except ImportError:                                          # an older Hexcast: a plain send, as before
    async def ws_send(ws, data):
        await (ws.send_bytes(data) if isinstance(data, bytes) else ws.send_text(data))

from . import vts

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
STARTER_DIR = STATIC_DIR / "starter"
CONFIG_DIR = paths.CONFIG_DIR
CONFIG_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_PATH = CONFIG_DIR / "throw.json"
TOKEN_PATH = CONFIG_DIR / "throw_vts.json"           # VTube Studio's permission for this plugin
OBJECTS_DIR = CONFIG_DIR / "throw_objects"           # the streamer's own pictures
SPLATS_DIR = CONFIG_DIR / "throw_splats"             # a picture of its own for an object's mark (<object id>.png)

APP = None                                           # the app: other parts of Hexcast are called in-process

# --------------------------------------------------------------------------
# settings
# --------------------------------------------------------------------------

TARGETS = ("spot", "vts", "avatar")
FROM = ("sides", "left", "right", "top", "random")
KNOCKS = ("params", "move")
MAX_THROW = 60                                       # things in one throw
MAX_RAIN = 150                                       # things in one rain
MODES = ("throw", "rain", "stream", "giant", "drop")
EVENTS = ("throw", "rain", "stream", "giant", "drop")    # each has its own objects: `<event>_items`
MIX = "mix"                                          # the built-in group: the ticked objects (`@mix`)
MAX_GROUPS = 40

DEFAULT_CONFIG: dict[str, Any] = {
    "target": "spot",           # who gets hit: spot | vts | avatar
    "spot_x": 50.0,             # spot: where, in percent of the 1920x1080 stage
    "spot_y": 32.0,
    "avatar": "",               # avatar: which one (empty = the first)
    "vts_host": "localhost",    # vts: where VTube Studio's API listens
    "vts_port": 8001,
    "vts_u": 0.5,               # vts: the head, as a point of the model's outline (across, down)
    "vts_v": 0.2,
    "vts_knock": "params",      # vts: a hit turns the head (params) or pushes the whole model (move)
    # --- what a throw that says nothing else uses ---
    "count": 5,
    "interval": 0.09,           # seconds between two things
    "size": 0.4,                # 1 = a quarter of the stage's height
    "speed": 1.0,
    "force": 1.0,               # how hard a hit knocks the head (0 = not at all)
    "from": "sides",
    "sound": "",                # a Soundboard clip played at each hit
    "flinch": True,             # the eyes shut at a hit
    "off": [],                  # objects that are not in the mix
    "splat": ["tomato", "snowball", "pie"],          # objects that burst on a hit and leave a mark, instead of bouncing off
    "splat_sound": "",          # a Soundboard clip for a hit that splats (empty: the hit sound)
    "splat_stay": 3.0,          # seconds a mark stays before it fades: raise it and a barrage piles up
    "scales": {},               # object id -> its own size, as so many times the throw's (the ones that are not 1)
    "falls": {"feather": 0.25, "heart": 0.6, "rubber-duck": 0.8, "brick": 2.2},   # object id -> how fast it falls in a drop
    "sounds": {},               # object id -> its own Soundboard clip for when it hits (instead of the two above)
    "groups": [],               # [{id, name, items}]: named sets of objects, called "@<id>" wherever objects are named
    # --- a stream: a jet of things from one side for a few seconds ---
    "stream_count": 60,
    "stream_seconds": 4.0,
    # --- a giant: one big, slow thing with a hard knock ---
    "giant_size": 1.6,
    # --- a drop: things fall onto the streamer at their own pace, land and slide off ---
    "drop_count": 12,
    "drop_seconds": 3.0,        # they are let go over so long
    "drop_speed": 1.0,          # how fast everything falls (each object's own `falls` on top of it)
    # --- each event's own objects and groups ("@<id>"); empty: the ticked ones ---
    "throw_items": [],
    "rain_items": [],
    "stream_items": [],
    "giant_items": [],
    "drop_items": [],
    # --- bullseye: for a while every thrown thing is aimed loosely, and only the ones that land on the streamer count ---
    "bullseye_seconds": 30,
    "bullseye_spread": 260,     # how far off a thing can land, in stage px (the bigger, the more miss)
    # --- rain: things fall from above, all over the screen; the ones that land on the streamer hit ---
    "rain_count": 40,
    "rain_seconds": 5.0,        # how long the rain lasts
    "spot_radius": 110,         # spot: how big the streamer is around the spot, in stage px (what rain can hit)
}

_RANGES = {"spot_x": (0, 100), "spot_y": (0, 100), "vts_port": (1, 65535), "vts_u": (-1, 2), "vts_v": (-1, 2),
           "count": (1, MAX_THROW), "rain_count": (1, MAX_RAIN), "rain_seconds": (0.2, 60), "spot_radius": (20, 600),
           "splat_stay": (0.5, 600), "stream_count": (1, MAX_RAIN), "stream_seconds": (0.2, 60), "giant_size": (0.2, 4),
           "drop_count": (1, MAX_RAIN), "drop_seconds": (0.2, 60), "drop_speed": (0.2, 4),
           "bullseye_seconds": (5, 3600), "bullseye_spread": (0, 1200), "interval": (0, 5), "size": (0.03, 4), "speed": (0.2, 4), "force": (0, 3)}
_CHOICES = {"target": TARGETS, "from": FROM, "vts_knock": KNOCKS}
SCALE = (0.2, 4.0)                                   # an object's own size, times the throw's
FALL = (0.1, 4.0)                                    # how fast an object falls in a drop (1 = the drop's speed)
_PER_RANGE = {"scales": SCALE, "falls": FALL}        # (`sounds` are clip names)
_HOST = re.compile(r"^[A-Za-z0-9.\-]{1,80}$")


def _flag(v: Any) -> bool:
    return v if isinstance(v, bool) else str(v if v is not None else "").strip().lower() in ("1", "true", "yes", "on")


def _num(v: Any, lo: float, hi: float, default: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, f)) if math.isfinite(f) else default


def clean_config(cfg: Any) -> dict:
    """Known keys only, each of the default's type and inside its range."""
    cfg = cfg if isinstance(cfg, dict) else {}
    out: dict[str, Any] = {}
    for k, dv in DEFAULT_CONFIG.items():
        v = cfg.get(k, dv)
        if k == "groups":
            v = _clean_groups(v)
        elif isinstance(dv, bool):
            v = _flag(v)
        elif isinstance(dv, (int, float)):
            lo, hi = _RANGES[k]
            v = _num(v, lo, hi, dv)
            v = int(v) if isinstance(dv, int) else round(v, 4)
        elif isinstance(dv, list):
            v = [str(x)[:80] for x in v][:500] if isinstance(v, list) else []
        elif isinstance(dv, dict):                   # per object: `scales`, `falls` (numbers) and `sounds` (clip names)
            v = _per_object(v, _PER_RANGE.get(k))
        else:
            v = str(v if v is not None else "").strip()[:120]
        if k in _CHOICES and v not in _CHOICES[k]:
            v = dv
        out[k] = v
    if not _HOST.match(out["vts_host"]):
        out["vts_host"] = "localhost"
    return out


def gid(name: Any) -> str:
    """'Food Fight!' -> 'food-fight': what a group is called by (`@food-fight`)."""
    return re.sub(r"[^a-z0-9]+", "-", str(name if name is not None else "").strip().lower().lstrip("@")).strip("-")[:32]


def _clean_groups(raw: Any) -> list[dict]:
    """[{id, name, items}]: an id once each (never `mix`, the built-in one), a name, object ids once each."""
    out: list[dict] = []
    seen = {MIX}
    for g in raw[:MAX_GROUPS] if isinstance(raw, list) else []:
        if not isinstance(g, dict):
            continue
        name = " ".join(str(g.get("name") if g.get("name") is not None else "").split())[:40]
        key = gid(g.get("id") or name)
        if not key or key in seen:
            continue
        items = g.get("items") if isinstance(g.get("items"), list) else []
        seen.add(key)
        out.append({"id": key, "name": name or key.replace("-", " "),
                    "items": list(dict.fromkeys(s for s in (slug(str(i)) for i in items[:500]) if s))})
    return out


def _per_object(raw: Any, rng: tuple[float, float] | None) -> dict:
    """{object id: a number in `rng`} or, with no range, {object id: a clip name} - without the ones that say
    nothing (1, no sound)."""
    out: dict[str, Any] = {}
    for oid, v in list(raw.items())[:500] if isinstance(raw, dict) else []:
        v = round(_num(v, *rng, 1.0), 3) if rng else str(v if v is not None else "").strip()[:120]
        if v and v != 1:
            out[str(oid)[:80]] = v
    return out


def load_config() -> dict:
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    return clean_config(raw)


def save_config(cfg: dict) -> dict:
    clean = clean_config(cfg)
    CONFIG_PATH.write_text(json.dumps(clean, indent=2), encoding="utf-8")
    return clean


CONFIG = load_config()


class Problem(Exception):
    """Something a call got wrong, said for whoever made it."""

    def __init__(self, message: str, status: int = 400, **extra: Any):
        super().__init__(message)
        self.message, self.status, self.extra = message, status, extra


def _err(exc: Problem) -> JSONResponse:
    return JSONResponse({"ok": False, "error": exc.message, **exc.extra}, status_code=exc.status)


# --------------------------------------------------------------------------
# the objects
# --------------------------------------------------------------------------

KINDS = {".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image", ".gif": "gif"}
MAX_UPLOAD = 12 * 1024 * 1024
MAX_OBJECTS = 300
_MAGIC = ((b"\x89PNG\r\n\x1a\n", (".png",)), (b"\xff\xd8\xff", (".jpg", ".jpeg")), (b"GIF8", (".gif",)),
          (b"RIFF", (".webp",)))


def slug(name: str) -> str:
    """'My Tomato (2).PNG' -> 'my-tomato-2': what an object is known by."""
    stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", str(name or "").strip())
    return re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")[:48]


def _scan(folder: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    if folder.is_dir():
        for f in sorted(folder.iterdir()):
            if f.is_file() and f.suffix.lower() in KINDS and slug(f.name):
                found.setdefault(slug(f.name), f)
    return found


def objects() -> list[dict]:
    """Every object: the streamer's own first (newest first), then the ones that came with the plugin. One of
    the streamer's with a starter's name stands in for it."""
    own, starter = _scan(OBJECTS_DIR), _scan(STARTER_DIR)
    off, splat = set(CONFIG["off"]), set(CONFIG["splat"])
    scales, sounds, falls = CONFIG["scales"], CONFIG["sounds"], CONFIG["falls"]
    marks = {oid: f"/throw/splats/{quote(f.name)}?v={int(f.stat().st_mtime)}" for oid, f in _scan(SPLATS_DIR).items()}
    out = []
    for oid, f in sorted(own.items(), key=lambda kv: -kv[1].stat().st_mtime):
        out.append({"id": oid, "name": oid.replace("-", " "), "kind": KINDS[f.suffix.lower()], "starter": False,
                    "url": f"/throw/objects/{quote(f.name)}?v={int(f.stat().st_mtime)}", "on": oid not in off,
                    "splat": oid in splat, "splat_url": marks.get(oid, ""),
                    "scale": scales.get(oid, 1.0), "sound": sounds.get(oid, ""), "fall": falls.get(oid, 1.0)})
    for oid, f in starter.items():
        if oid not in own:
            out.append({"id": oid, "name": oid.replace("-", " "), "kind": KINDS[f.suffix.lower()], "starter": True,
                        "url": f"/plugins/throw/static/starter/{quote(f.name)}", "on": oid not in off,
                        "splat": oid in splat, "splat_url": marks.get(oid, ""),
                        "scale": scales.get(oid, 1.0), "sound": sounds.get(oid, ""), "fall": falls.get(oid, 1.0)})
    return out


def add_object(name: str, data: bytes) -> dict:
    oid = slug(name)
    if Path(str(name or "")).suffix.lower() not in KINDS or not oid:
        raise Problem("an object is a picture: a .png, .jpg, .webp or .gif file")
    ext = _picture(name, data)
    OBJECTS_DIR.mkdir(parents=True, exist_ok=True)
    had = _scan(OBJECTS_DIR)
    if oid not in had and len(had) >= MAX_OBJECTS:
        raise Problem(f"at most {MAX_OBJECTS} objects of your own")
    if oid in had:                                   # the same name again: the new picture replaces the old one
        had[oid].unlink(missing_ok=True)
    (OBJECTS_DIR / f"{oid}{ext}").write_bytes(data)
    return next(o for o in objects() if o["id"] == oid)


def _picture(name: str, data: bytes) -> str:
    """A picture upload checked -> its extension."""
    ext = Path(str(name or "")).suffix.lower()
    if ext not in KINDS:
        raise Problem("a picture is a .png, .jpg, .webp or .gif file")
    if not data:
        raise Problem("the file is empty")
    if len(data) > MAX_UPLOAD:
        raise Problem(f"the file is bigger than {MAX_UPLOAD // (1024 * 1024)} MB")
    if not any(data.startswith(magic) and ext in exts for magic, exts in _MAGIC):
        raise Problem(f"{name} is not really a {ext} picture")
    return ext


def set_mark(oid: str, name: str, data: bytes) -> None:
    """An object's own mark: the picture left where it splats, instead of the drawn blob."""
    ext = _picture(name, data)
    drop_mark(oid)
    SPLATS_DIR.mkdir(parents=True, exist_ok=True)
    (SPLATS_DIR / f"{oid}{ext}").write_bytes(data)


def drop_mark(oid: str) -> None:
    f = _scan(SPLATS_DIR).get(oid)
    if f is not None:
        f.unlink(missing_ok=True)


def remove_object(oid: str) -> None:
    f = _scan(OBJECTS_DIR).get(oid)
    if f is None:
        if oid in _scan(STARTER_DIR):
            raise Problem("this one came with the plugin and cannot be deleted - untick it to keep it out of the mix")
        raise Problem(f"no object {oid!r}", 404)
    f.unlink(missing_ok=True)
    if oid not in _scan(STARTER_DIR):
        drop_mark(oid)


# --------------------------------------------------------------------------
# sockets
# --------------------------------------------------------------------------

class Hub:
    def __init__(self) -> None:
        self.overlay: set[WebSocket] = set()
        self.preview: set[WebSocket] = set()         # the tab's own preview (not counted as an OBS source)
        self.panel: set[WebSocket] = set()

    def overlay_count(self) -> int:
        return len(self.overlay - self.preview)

    async def send(self, group: set[WebSocket], payload: dict) -> None:
        text = json.dumps(payload)
        for ws in list(group):
            try:
                await ws_send(ws, text)
            except Exception:
                group.discard(ws)


HUB = Hub()
AIM = False                                          # the target is drawn in OBS too (lining it up); never saved
_TASKS: set = set()


def _later(coro) -> None:
    """Run a coroutine from a plain function (VTube Studio's events arrive in one)."""
    try:
        task = asyncio.get_running_loop().create_task(coro)
    except RuntimeError:
        coro.close()
        return
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


def _vts_changed(what: str) -> None:
    if what == "box":
        _later(HUB.send(HUB.overlay, target_msg()))
    else:
        _later(tell_panels())


VTS = vts.Link(TOKEN_PATH, _vts_changed)


def target_point() -> tuple[float, float]:
    """Where a throw is aimed right now, in percent of the stage."""
    if CONFIG["target"] == "vts" and VTS.box is not None:
        return vts.point_in(VTS.box, CONFIG["vts_u"], CONFIG["vts_v"])
    return CONFIG["spot_x"], CONFIG["spot_y"]


def hit_radius() -> float:
    """How far around the target something still lands on the streamer, in stage px (rain: the rest falls past).
    A VTube Studio model: a fifth of its outline's width, about a head. A spot: the tab's own setting."""
    if CONFIG["target"] == "vts" and VTS.box is not None:
        return round(max(50.0, min(260.0, (VTS.box[2] - VTS.box[0]) / 100 * 1920 * 0.2)), 1)
    return float(CONFIG["spot_radius"])


def target_msg() -> dict:
    x, y = target_point()
    box = VTS.box if CONFIG["target"] == "vts" else None
    return {"type": "target", "x": round(x, 3), "y": round(y, 3), "r": hit_radius(), "mode": CONFIG["target"], "aim": AIM,
            "box": [round(v, 3) for v in box] if box else None,
            "hull": VTS.hull if box else []}            # (what a drop lands on; a spot's is its circle)


def status() -> dict:
    x, y = target_point()
    return {"connected": True, "overlays": HUB.overlay_count(), "target": CONFIG["target"],
            "objects": sum(1 for o in objects() if o["on"]), "aim": AIM, "at": {"x": round(x, 2), "y": round(y, 2)},
            "vts": VTS.info(), "bullseye": bull_msg() if BULL else None}


def state_msg() -> dict:
    lib = objects()
    return {"type": "state", "config": CONFIG, "objects": lib, "groups": groups(lib), "status": status()}


async def tell_panels() -> None:
    if HUB.panel:
        await HUB.send(HUB.panel, state_msg())


async def changed() -> None:
    await tell_panels()
    await HUB.send(HUB.overlay, target_msg())


def sync_vts() -> None:
    """VTube Studio is connected to while it is who gets hit, and only then. Needs the event loop."""
    VTS.mode = CONFIG["vts_knock"]
    if CONFIG["target"] == "vts":
        VTS.start(CONFIG["vts_host"], CONFIG["vts_port"])
    elif VTS.state != vts.OFF:
        VTS.stop()


# --------------------------------------------------------------------------
# a throw
# --------------------------------------------------------------------------

RECENT: dict[str, dict] = {}                         # throw id -> the throw, for the hits its overlay reports
DROP_NUDGE = 0.4                                     # a landing knocks this much of a hit, times how fast it fell
HIT_SOUND_GAP = 0.06
_HEARD: set[tuple[str, int]] = set()
_last_sound = 0.0


async def inside(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    """A route of this same Hexcast, called in-process -> (status code, its JSON or {})."""
    if APP is None:
        return 503, {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=APP), base_url="http://hexcast", timeout=8) as c:
        r = await c.request(method, path, json=body)
    try:
        data = r.json()
    except ValueError:
        data = {}
    return r.status_code, data if isinstance(data, dict) else {}


def groups(lib: list[dict] | None = None) -> list[dict]:
    """Every group, the mix first: {id, name, items (the objects in it that are still there), builtin, call}.
    `call` is what to write for it ("@" + call): its name as an id (`soft-things`), so a renamed group is called by
    its new name - its id, which rows and redeems keep, answers too. (Its id when the name would mean another group.)"""
    lib = objects() if lib is None else lib
    have = {o["id"] for o in lib}
    out = [{"id": MIX, "name": "the mix", "items": [o["id"] for o in lib if o["on"]], "builtin": True, "call": MIX}]
    taken = {MIX} | {g["id"] for g in CONFIG["groups"]}
    for g in CONFIG["groups"]:
        key = gid(g["name"])
        call = key if key == g["id"] or (key and key not in taken) else g["id"]
        taken.add(call)
        out.append({"id": g["id"], "name": g["name"], "items": [i for i in g["items"] if i in have], "builtin": False,
                    "call": call})
    return out


def find_group(ref: Any, every: list[dict]) -> dict | None:
    """A group by its id, or by its name as it is now (a renamed group still answers to its old id)."""
    key = gid(ref)
    return next((g for g in every if g["id"] == key), None) or next((g for g in every if gid(g["name"]) == key), None)


def _refs(v: Any) -> list[str]:
    if v in (None, "", []):
        return []
    if isinstance(v, str):
        return [s for s in re.split(r"[,\s]+", v) if s]
    if not isinstance(v, list):
        raise Problem("`items` is a list of object ids and @groups (or \"pie,tomato\", \"@food\")")
    return [str(x) for x in v]


def expand(refs: list[str], lib: list[dict], strict: bool) -> list[dict]:
    """Object ids and "@group"s -> the objects, each once. `strict` (what a call names): an unknown one is an
    error; otherwise (an event's own, saved earlier) it is skipped."""
    by_id = {o["id"]: o for o in lib}
    every = groups(lib)
    out: dict[str, dict] = {}
    for r in refs[:60]:
        r = r.strip()
        if r.startswith("@"):
            g = find_group(r, every)
            if g is None:
                if strict:
                    raise Problem(f"no group {r!r}", 404, groups=["@" + x["id"] for x in every])
                continue
            for i in g["items"]:
                out.setdefault(i, by_id[i])
        else:
            o = by_id.get(slug(r)) or by_id.get(r)
            if o is None:
                if strict:
                    raise Problem(f"no object {r!r}", 404, objects=[o["id"] for o in lib])
                continue
            out.setdefault(o["id"], o)
    return list(out.values())


def pick_things(p: dict, mode: str = "throw") -> list[dict]:
    """The objects a throw picks from: the ones it names (`items`, a list or "pie,tomato"; or `item`; a group as
    "@food", or `group=food`), else the event's own (`<mode>_items`, the ones of them that are still there), else the
    ticked ones."""
    lib = objects()
    asked = _refs(p.get("items") if p.get("items") not in (None, "", []) else p.get("item"))
    asked += ["@" + g.lstrip("@") for g in _refs(p.get("group") if p.get("group") not in (None, "", []) else p.get("groups"))]
    if asked:
        out = expand(asked, lib, strict=True)
        if not out:
            raise Problem("there is nothing in " + ", ".join(a for a in asked if a.startswith("@")) +
                          " - put objects in the group in the Throw tab (Groups)", 404)
        return out
    own = expand(CONFIG.get(f"{mode}_items") or [], lib, strict=False)
    if own:
        return own
    out = [o for o in lib if o["on"]]
    if not out:
        raise Problem("there is nothing to throw: tick an object in the Throw tab, or add a picture", 404)
    return out


def build_throw(p: dict) -> dict:
    """A call's throw, with the tab's settings for what it leaves out. Everything random about it hangs on
    `seed`, so every page that draws it draws the same throw.

    mode: `throw` (each thing flies at the target) | `rain` (they fall from above, all over) | `stream` (a jet
    from one side for `seconds`) | `giant` (one big slow thing with a hard knock)."""
    c = CONFIG
    src = str(p.get("from") or c["from"]).strip().lower()
    if src not in FROM:
        raise Problem("from is one of: " + ", ".join(FROM))
    target = str(p.get("target") or c["target"]).strip().lower()
    if target not in TARGETS:
        raise Problem("target is one of: " + ", ".join(TARGETS))
    mode = str(p.get("mode") or "throw").strip().lower()
    if mode not in MODES:
        raise Problem("mode is one of: " + ", ".join(MODES))
    things = pick_things(p, mode)
    count = int(_num(p.get("count"), 1, MAX_THROW, c["count"]))
    seconds = _num(p.get("seconds"), 0.2, 60, c["rain_seconds"])
    interval = _num(p.get("interval"), 0, 5, c["interval"])
    size = _num(p.get("size"), 0.03, 4, c["size"])
    force = _num(p.get("force"), 0, 3, c["force"])
    speed = _num(p.get("speed"), 0.2, 4, c["speed"])
    if mode == "rain":
        count = int(_num(p.get("count"), 1, MAX_RAIN, c["rain_count"]))
    elif mode == "stream":                           # one side, one after the other, for so long
        count = int(_num(p.get("count"), 1, MAX_RAIN, c["stream_count"]))
        seconds = _num(p.get("seconds"), 0.2, 60, c["stream_seconds"])
        interval = round(seconds / count, 4)
        if not p.get("from") or src in ("sides", "random"):
            src = random.choice(("left", "right"))
    elif mode == "giant":                            # one, big and slow, and it knocks hard
        count = 1
        size = _num(p.get("size"), 0.03, 4, c["giant_size"])
        speed = _num(p.get("speed"), 0.2, 4, max(0.2, c["speed"] * 0.45))
        force = _num(p.get("force"), 0, 3, min(3.0, max(1.5, c["force"] * 2.5)))
    elif mode == "drop":                             # let go above the streamer, each falls at its own pace
        count = int(_num(p.get("count"), 1, MAX_RAIN, c["drop_count"]))
        seconds = _num(p.get("seconds"), 0.2, 60, c["drop_seconds"])
        speed = _num(p.get("speed"), 0.2, 4, c["drop_speed"])
        src = "top"
    return {"id": uuid.uuid4().hex[:8], "target": target, "mode": mode,
            "things": [{"id": o["id"], "url": o["url"], "kind": o["kind"], "splat": o["splat"],
                        "splat_url": o["splat_url"], "scale": o["scale"], "sound": o["sound"], "fall": o["fall"]}
                       for o in things],
            "count": count, "seconds": seconds, "interval": interval, "size": size, "force": force, "speed": speed,
            "from": src,
            "sound": str(p["sound"] or "").strip()[:120] if "sound" in p else c["sound"],
            "splat_sound": str(p["splat_sound"] or "").strip()[:120] if "splat_sound" in p else c["splat_sound"],
            "stay": _num(p.get("stay"), 0.5, 600, c["splat_stay"]),
            "flinch": _flag(p["flinch"]) if "flinch" in p else c["flinch"],
            "user": " ".join(str(p.get("user") or "").split())[:40],
            "seed": random.randrange(1, 2 ** 31)}


# ---- bullseye: a round in which a thrown thing is aimed loosely, and only the ones that land on the streamer count

BULL: dict | None = None                             # the round that is on (or just ended): see bull_msg
_BULL_TASK: asyncio.Task | None = None
BULL_LATE = 2.5                                      # seconds after the end a thing still in the air may land


def bull_on() -> bool:
    return BULL is not None and time.time() < BULL["ends_at"]


def bull_msg() -> dict:
    b = BULL or {"id": "", "ends_at": 0, "hits": 0, "thrown": 0, "by": {}, "seconds": 0}
    best = max(b["by"].items(), key=lambda kv: kv[1], default=None)
    return {"type": "bullseye", "id": b["id"], "on": bull_on(), "ends_at": b["ends_at"], "now": time.time(),
            "seconds": b["seconds"], "hits": b["hits"], "thrown": b["thrown"],
            "best": {"user": best[0], "hits": best[1]} if best and best[1] else None,
            "scores": dict(sorted(b["by"].items(), key=lambda kv: -kv[1])[:10])}


async def tell_bull() -> None:
    await HUB.send(HUB.overlay, bull_msg())
    await tell_panels()


async def _bull_end(bid: str, after: float) -> None:
    await asyncio.sleep(after)
    if BULL is not None and BULL["id"] == bid:       # the round is over: the last word, with the score
        await tell_bull()


async def bull_start(p: dict) -> dict:
    global BULL, _BULL_TASK
    if CONFIG["target"] == "avatar":
        raise Problem("bullseye is drawn by the Throw overlay: pick a VTube Studio model or a spot as the target "
                      "(a Hexcast avatar draws its throws itself)", 409)
    seconds = _num(p.get("seconds"), 5, 3600, CONFIG["bullseye_seconds"])
    BULL = {"id": uuid.uuid4().hex[:8], "ends_at": time.time() + seconds, "seconds": seconds, "hits": 0, "thrown": 0,
            "by": {}, "spread": _num(p.get("spread"), 0, 1200, CONFIG["bullseye_spread"])}
    if _BULL_TASK and not _BULL_TASK.done():
        _BULL_TASK.cancel()
    _BULL_TASK = asyncio.get_running_loop().create_task(_bull_end(BULL["id"], seconds + BULL_LATE))
    await tell_bull()
    return {"ok": True, **{k: v for k, v in bull_msg().items() if k != "type"}}


async def bull_stop() -> dict:
    if BULL is not None and bull_on():
        BULL["ends_at"] = time.time()
        if _BULL_TASK and not _BULL_TASK.done():
            _BULL_TASK.cancel()
        await tell_bull()
    return {"ok": True, **{k: v for k, v in bull_msg().items() if k != "type"}}


def bull_aim(t: dict) -> None:
    """While a round is on, each thing of a throw gets its own miss: how far off the target it lands (stage px,
    anywhere in a disc `spread` wide). The overlay flies it there; inside the streamer's radius it hits."""
    if not bull_on() or t["mode"] in ("rain", "drop") or t["target"] == "avatar":
        return
    aims = []
    for _ in range(t["count"]):
        a, d = random.random() * 2 * math.pi, BULL["spread"] * math.sqrt(random.random())
        aims.append([round(math.cos(a) * d, 1), round(math.sin(a) * d, 1)])
    t["aim"], t["bull"] = aims, BULL["id"]
    BULL["thrown"] += t["count"]


async def avatar_name(asked: str = "") -> str:
    code, body = await inside("GET", "/avatar/api/avatars")
    if code == 404:
        raise Problem("the Avatars plugin is not installed (or is switched off): install it from the + tab, or pick "
                      "another target in the Throw tab", 409)
    names = [str(a.get("name")) for a in body.get("avatars") or [] if isinstance(a, dict)]
    if not names:
        raise Problem("there are no avatars yet: make one in the Avatars tab", 409)
    want = (asked or CONFIG["avatar"]).strip().lower()
    if want and want not in names:
        raise Problem(f"no avatar {want!r}", 404, avatars=names)
    return want or names[0]


async def avatar_clear(what: str) -> None:
    """A Hexcast avatar draws its throws itself: its marks (`marks`) or everything thrown (`all`) come off there."""
    if CONFIG["target"] != "avatar":
        return
    try:
        name = await avatar_name()
        await inside("POST", f"/avatar/api/avatars/{quote(name)}/throw", {"clear": what})
    except Exception:                                # (no Avatars plugin, no avatar: nothing to clear)
        pass


async def throw_at_avatar(t: dict, name: str = "") -> dict:
    """The Avatars plugin draws this one itself (on the avatar's overlay): its `throw` command gets our pictures."""
    name = await avatar_name(name)
    body = {k: t[k] for k in ("count", "interval", "size", "force", "speed", "from", "sound", "flinch")}
    body["things"] = [{"url": x["url"], "kind": x["kind"], "splat": x["splat"], "mark": x["splat_url"],
                       "scale": x["scale"], "sound": x["sound"], "fall": x["fall"]} for x in t["things"]]
    body["stay"], body["splat_sound"] = t["stay"], t["splat_sound"]
    if t["mode"] == "drop":                          # (Avatars 1.17+ drops; an older one throws them instead)
        body["mode"], body["seconds"] = "drop", t["seconds"]
    code, r = await inside("POST", f"/avatar/api/avatars/{quote(name)}/throw", body)
    if code >= 400:
        why = str(r.get("error") or f"the Avatars plugin answered {code}")
        if "nothing to throw" in why:                # an Avatars from before 1.13: it does not know `things`
            why = "the Avatars plugin is too old for this - update it to 1.13 or newer (its tab has the button)"
        raise Problem(why, code if code != 404 else 409)
    return {"avatar": name}


async def throw(p: dict) -> dict:
    t = build_throw(p)
    out = {"ok": True, "id": t["id"], "target": t["target"], "mode": t["mode"], "count": t["count"],
           "objects": sorted({x["id"] for x in t["things"]})}
    if t["target"] == "avatar":
        if t["mode"] == "drop" and t["count"] > MAX_THROW:      # the avatar's overlay takes 60 at most
            t = {**t, "count": MAX_THROW}
            out["count"] = MAX_THROW
        if t["mode"] in ("rain", "stream"):          # the avatar's own overlay only knows a throw of 60 at most
            n = min(t["count"], MAX_THROW)
            t = {**t, "count": n, "interval": round(t["seconds"] / n, 3),
                 **({"from": "top"} if t["mode"] == "rain" else {})}
            out["count"] = n
            if t["mode"] == "rain":
                out["note"] = "on a Hexcast avatar rain is a throw from above: every thing hits"
        out.update(await throw_at_avatar(t, str(p.get("avatar") or "")))
        return out
    bull_aim(t)
    RECENT[t["id"]] = t
    while len(RECENT) > 60:
        RECENT.pop(next(iter(RECENT)))
    await HUB.send(HUB.overlay, {"type": "throw", "throw": t})
    out["overlays"] = HUB.overlay_count()
    if t.get("bull"):
        out["bullseye"] = True                       # (which of them hit is known when they land: see /status)
        await tell_bull()
    if not HUB.overlay:
        out["note"] = "nobody saw it - the Throw overlay (/throw/overlay) is not open in OBS"
    return out


async def _play(name: str) -> None:
    try:
        await inside("GET", "/api/play/" + quote(name, safe=""))
    except Exception:
        pass


def hit(msg: dict) -> None:
    """An overlay says a thing landed: the model is knocked (VTube Studio) and a sound plays - the object's own
    (the overlay says which object it was: `thing`), else the throw's. Several pages may draw the same throw; a
    hit counts once."""
    global _last_sound
    t = RECENT.get(str(msg.get("id") or ""))
    if t is None:
        return
    key = (t["id"], int(_num(msg.get("n"), 0, MAX_RAIN, 0)))
    if key in _HEARD:
        return
    _HEARD.add(key)
    if len(_HEARD) > 4000:
        _HEARD.clear()
    thing = next((x for x in t["things"] if x["id"] == str(msg.get("thing") or "")), None)
    if t["target"] == "vts":
        x, y = _num(msg.get("dx"), -1, 1, 0), _num(msg.get("dy"), -1, 1, 0)
        if t["mode"] == "drop":                      # a landing nudges, as hard as the thing falls; no blink
            VTS.knock(x, y, min(3.0, t["force"] * DROP_NUDGE * (thing["fall"] if thing else 1.0)), False)
        else:
            VTS.knock(x, y, t["force"], t["flinch"])
    now = time.time()
    if BULL is not None and t.get("bull") == BULL["id"] and now < BULL["ends_at"] + BULL_LATE:
        BULL["hits"] += 1
        if t["user"]:
            BULL["by"][t["user"]] = BULL["by"].get(t["user"], 0) + 1
            while len(BULL["by"]) > 500:
                BULL["by"].pop(min(BULL["by"], key=BULL["by"].get))
        _later(tell_bull())
    own = thing["sound"] if thing else ""
    sound = own or (t["splat_sound"] if _flag(msg.get("splat")) and t["mode"] != "drop" else "") or t["sound"]
    if sound and now - _last_sound >= HIT_SOUND_GAP:
        _last_sound = now
        _later(_play(sound))


# --------------------------------------------------------------------------
# routes
# --------------------------------------------------------------------------

router = APIRouter(prefix="/throw", tags=["throw"])
_NOCACHE = {"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"}

API_DOC = {
    "GET|POST /throw/api/throw": "throw now. All optional: count (1-60), item or items (object ids and @groups: "
                                 "\"pie,tomato\", \"@food,brick\" or a list; default: the event's own, else the "
                                 "ticked ones), group (\"food\": the same as items=@food), size, speed, force, interval, "
                                 "from (sides|left|right|top|random), sound (a Soundboard clip), flinch, "
                                 "target (spot|vts|avatar), avatar",
    "GET|POST /throw/api/rain": "make it rain: things fall from above all over the screen, and the ones that land on "
                                "the streamer hit. Optional: count (1-150), seconds (how long it lasts), item/items, "
                                "size, speed, force, sound, flinch (the same call as /throw with mode=rain)",
    "GET|POST /throw/api/stream": "a jet of things from one side: count (1-150), seconds, from (left|right) "
                                  "(/throw with mode=stream)",
    "GET|POST /throw/api/giant": "one big, slow thing with a hard knock: item, size, speed, force (/throw with mode=giant)",
    "GET|POST /throw/api/drop": "things are let go above the streamer, fall at their own pace (each object's `fall`), "
                                "land, slide round the streamer and fall past: count (1-150), seconds (how long they "
                                "keep coming), speed, item/items (/throw with mode=drop)",
    "GET|POST /throw/api/bullseye": "start a bullseye round: for `seconds` every thrown thing is aimed loosely "
                                    "(`spread`, stage px) and only the ones that land on the streamer count; send "
                                    "`user` with a throw and the round keeps score by name. The score: /status",
    "GET|POST /throw/api/bullseye/stop": "end the round now",
    "GET|POST /throw/api/wipe": "wipe the splat marks off (things in flight keep flying)",
    "POST /throw/api/objects/<id>/splat?name=mark.png": "a picture of its own for the mark this object leaves (the "
                                                        "file is the body); DELETE goes back to the drawn mark",
    "GET|POST /throw/api/stop": "take everything that is in flight off the screen",
    "GET /throw/api/objects": "the objects: id, name, url, on (in the mix), splat, scale, sound, fall; and the groups",
    "GET /throw/api/groups": "the groups: id, name, call (write it @call: its name, \"@soft-things\"; its id answers too), "
                             "items (the objects in it); `mix` is the ticked ones",
    "POST /throw/api/groups": "{name, items: [object ids]} - a new group; its id is made from the name",
    "POST /throw/api/groups/<id>": "{name} renames it (it still answers to its id), {items: [...]} sets what is in it, "
                                   "{add: id} / {remove: id} puts one object in or takes it out",
    "DELETE /throw/api/groups/<id>": "delete a group (the objects stay; rows that used it use what else they name)",
    "POST /throw/api/objects?name=pie.png": "add a picture (the file is the request body); the same name replaces it",
    "POST /throw/api/objects/<id>": "{on: true|false} - in the mix or not; {splat: true|false} - bursts on a hit "
                                    "and leaves a mark, or bounces off; {scale: 0.2-4} - its own size, as so many "
                                    "times the throw's (1 = as the others); {sound: \"clip\"} - its own Soundboard "
                                    "clip for when it hits (\"\" = the usual hit sound); {fall: 0.1-4} - how fast "
                                    "it falls in a drop (0.25 a feather, 1 normal, 2.2 a brick)",
    "DELETE /throw/api/objects/<id>": "delete one of your own objects",
    "GET /throw/api/config": "the settings",
    "POST /throw/api/config": "change settings: target, spot_x, spot_y, avatar, count, size, speed, force, interval, "
                              "from, sound, flinch, rain_count, rain_seconds, spot_radius, splat_sound, splat_stay, "
                              "stream_count, stream_seconds, giant_size, drop_count, drop_seconds, drop_speed, "
                              "bullseye_seconds, bullseye_spread, vts_host, vts_port, vts_knock (params|move); "
                              "throw_items, rain_items, stream_items, giant_items, drop_items (each event's own objects "
                              "and @groups, [] = the ticked ones)",
    "GET|POST /throw/api/target": "x, y (percent of the stage): put the target there - the spot, or on a VTube "
                                  "Studio model the point of the model that is there now",
    "GET /throw/api/status": "overlays connected, who gets hit, VTube Studio's state",
}


async def _params(request: Request) -> dict:
    """Query string merged with a JSON body; the body wins. A bot may use plain GETs or POST JSON."""
    out: dict[str, Any] = dict(request.query_params)
    if request.method in ("POST", "PUT", "PATCH"):
        try:
            raw = (await request.body()).decode("utf-8", "replace").strip()
            body = json.loads(raw) if raw else {}
            if isinstance(body, dict):
                out.update(body)
        except ValueError:
            pass
    return out


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def panel():
    return HTMLResponse((STATIC_DIR / "throw_panel.html").read_text(encoding="utf-8"), headers=_NOCACHE)


@router.get("/overlay", response_class=HTMLResponse)
async def overlay():
    return HTMLResponse((STATIC_DIR / "throw_overlay.html").read_text(encoding="utf-8"), headers=_NOCACHE)


@router.get("/api")
async def api_index():
    return {"name": "Throw", "routes": API_DOC, "from": list(FROM), "targets": list(TARGETS), "max_count": MAX_THROW}


@router.get("/api/status")
async def api_status():
    return status()


@router.get("/api/config")
async def api_get_config():
    return CONFIG


@router.post("/api/config")
async def api_set_config(request: Request):
    global CONFIG
    try:
        incoming = await request.json()
    except Exception:
        incoming = None
    if not isinstance(incoming, dict):
        return _err(Problem("expected a JSON object"))
    CONFIG = save_config({**CONFIG, **incoming})
    sync_vts()
    await changed()
    return {"ok": True, "config": CONFIG}


@router.api_route("/api/throw", methods=["GET", "POST"])
async def api_throw(request: Request):
    try:
        return await throw(await _params(request))
    except Problem as exc:
        return _err(exc)


@router.api_route("/api/rain", methods=["GET", "POST"])
async def api_rain(request: Request):
    try:
        return await throw({**await _params(request), "mode": "rain"})
    except Problem as exc:
        return _err(exc)


@router.api_route("/api/stream", methods=["GET", "POST"])
async def api_stream(request: Request):
    try:
        return await throw({**await _params(request), "mode": "stream"})
    except Problem as exc:
        return _err(exc)


@router.api_route("/api/giant", methods=["GET", "POST"])
async def api_giant(request: Request):
    try:
        return await throw({**await _params(request), "mode": "giant"})
    except Problem as exc:
        return _err(exc)


@router.api_route("/api/drop", methods=["GET", "POST"])
async def api_drop(request: Request):
    try:
        return await throw({**await _params(request), "mode": "drop"})
    except Problem as exc:
        return _err(exc)


@router.api_route("/api/bullseye", methods=["GET", "POST"])
async def api_bullseye(request: Request):
    try:
        return await bull_start(await _params(request))
    except Problem as exc:
        return _err(exc)


@router.api_route("/api/bullseye/stop", methods=["GET", "POST"])
async def api_bullseye_stop():
    return await bull_stop()


@router.api_route("/api/wipe", methods=["GET", "POST"])
async def api_wipe():
    await HUB.send(HUB.overlay, {"type": "wipe"})
    await avatar_clear("marks")
    return {"ok": True}


@router.api_route("/api/stop", methods=["GET", "POST"])
async def api_stop():
    await HUB.send(HUB.overlay, {"type": "stop"})
    await avatar_clear("all")
    return {"ok": True}


@router.api_route("/api/target", methods=["GET", "POST"])
async def api_target(request: Request):
    """Put the target at x, y (percent of the stage). On a VTube Studio model that is remembered as a point of
    the model, so it stays on the head when the model moves."""
    global CONFIG
    p = await _params(request)
    try:
        x, y = float(p["x"]), float(p["y"])
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return _err(Problem("send x and y, in percent of the stage (50, 30)"))
    x, y = max(0.0, min(100.0, x)), max(0.0, min(100.0, y))
    if CONFIG["target"] == "vts" and VTS.box is not None:
        u, v = vts.uv_of(VTS.box, x, y)
        CONFIG = save_config({**CONFIG, "vts_u": u, "vts_v": v})
    elif CONFIG["target"] == "vts":
        return _err(Problem("VTube Studio is not showing a model yet - the target can be placed once it is", 409))
    else:
        CONFIG = save_config({**CONFIG, "spot_x": x, "spot_y": y})
    await changed()
    return {"ok": True, **target_msg()}


@router.api_route("/api/aim", methods=["GET", "POST"])
async def api_aim(request: Request):
    """{on}: draw the target on the OBS source too, to line it up with the streamer. Not kept over a restart."""
    global AIM
    AIM = _flag((await _params(request)).get("on", True))
    await changed()
    return {"ok": True, "aim": AIM}


@router.post("/api/vts/connect")
async def api_vts_connect():
    """Try VTube Studio again now (after a Deny, or after starting it)."""
    if CONFIG["target"] != "vts":
        return _err(Problem("VTube Studio is only connected to while it is who gets hit - pick it as the target", 409))
    VTS.mode = CONFIG["vts_knock"]
    VTS.retry()
    return {"ok": True, "vts": VTS.info()}


@router.get("/api/objects")
async def api_objects():
    lib = objects()
    return {"ok": True, "objects": lib, "groups": groups(lib)}


@router.get("/api/groups")
async def api_groups():
    return {"ok": True, "groups": groups()}


def _group_items(v: Any, have: set[str]) -> list[str]:
    if not isinstance(v, list):
        raise Problem("items is a list of object ids")
    ids = [slug(str(i)) for i in v]
    gone = [i for i in ids if i not in have]
    if gone:
        raise Problem("no object " + ", ".join(repr(i) for i in gone[:5]), 404)
    return list(dict.fromkeys(ids))


@router.post("/api/groups")
async def api_add_group(request: Request):
    """{name, items}: a new group. Its id comes from the name (food, food-2, ...)."""
    global CONFIG
    p = await _params(request)
    name = " ".join(str(p.get("name") or "").split())[:40] or "new group"
    if len(CONFIG["groups"]) >= MAX_GROUPS:
        return _err(Problem(f"at most {MAX_GROUPS} groups"))
    try:
        items = _group_items(p.get("items") or [], {o["id"] for o in objects()})
    except Problem as exc:
        return _err(exc)
    taken = {MIX} | {g["id"] for g in CONFIG["groups"]}
    base = gid(name) or "group"
    key, n = base, 2
    while key in taken:
        key, n = f"{base[:28]}-{n}", n + 1
    CONFIG = save_config({**CONFIG, "groups": CONFIG["groups"] + [{"id": key, "name": name, "items": items}]})
    await tell_panels()
    return {"ok": True, "group": next(g for g in groups() if g["id"] == key)}


@router.post("/api/groups/{key}")
async def api_set_group(key: str, request: Request):
    """{name}, {items: [...]}, {add: id}, {remove: id}."""
    global CONFIG
    p = await _params(request)
    if gid(key) == MIX:
        return _err(Problem("the mix is the objects ticked 'in the mix' - tick them under Objects"))
    g = find_group(key, groups())
    if g is None:
        return _err(Problem(f"no group {key!r}", 404))
    have = {o["id"] for o in objects()}
    stored = next(x for x in CONFIG["groups"] if x["id"] == g["id"])
    new = {**stored}
    try:
        if "name" in p:
            new["name"] = " ".join(str(p.get("name") or "").split())[:40] or stored["name"]
        if "items" in p:
            new["items"] = _group_items(p["items"], have)
        for k, put in (("add", True), ("remove", False)):
            if p.get(k):
                one = _group_items([p[k]], have)[0]
                new["items"] = [i for i in new["items"] if i != one] + ([one] if put else [])
    except Problem as exc:
        return _err(exc)
    CONFIG = save_config({**CONFIG, "groups": [new if x["id"] == g["id"] else x for x in CONFIG["groups"]]})
    await tell_panels()
    return {"ok": True, "group": next(x for x in groups() if x["id"] == g["id"])}


@router.delete("/api/groups/{key}")
async def api_remove_group(key: str):
    """The group goes, and with it every event's mention of it; the objects stay."""
    global CONFIG
    if gid(key) == MIX:
        return _err(Problem("the mix cannot be deleted - it is the objects ticked 'in the mix'"))
    g = find_group(key, groups())
    if g is None:
        return _err(Problem(f"no group {key!r}", 404))
    ref = "@" + g["id"]
    CONFIG = save_config({**CONFIG, "groups": [x for x in CONFIG["groups"] if x["id"] != g["id"]],
                          **{f"{e}_items": [x for x in CONFIG[f"{e}_items"] if x != ref] for e in EVENTS}})
    await tell_panels()
    return {"ok": True}


@router.post("/api/objects")
async def api_add_object(request: Request, name: str = ""):
    try:
        obj = add_object(name, await request.body())
    except Problem as exc:
        return _err(exc)
    await tell_panels()
    return {"ok": True, "object": obj}


@router.post("/api/objects/{oid}")
async def api_set_object(oid: str, request: Request):
    global CONFIG
    p = await _params(request)
    if oid not in {o["id"] for o in objects()}:
        return _err(Problem(f"no object {oid!r}", 404))
    change: dict[str, Any] = {}
    for key, listed in (("on", "off"), ("splat", "splat")):      # (`off` lists the ones that are NOT on)
        if key in p:
            ids = [x for x in CONFIG[listed] if x != oid]
            if _flag(p[key]) == (key == "splat"):
                ids.append(oid)
            change[listed] = ids
    if "scale" in p:                                 # its own size and its own sound: 1 and "" say "as the others"
        change["scales"] = {**CONFIG["scales"], oid: p["scale"]}
    if "fall" in p:
        change["falls"] = {**CONFIG["falls"], oid: p["fall"]}
    if "sound" in p:
        change["sounds"] = {**CONFIG["sounds"], oid: p["sound"]}
    CONFIG = save_config({**CONFIG, **change})
    await tell_panels()
    return {"ok": True, "object": next(o for o in objects() if o["id"] == oid)}


@router.post("/api/objects/{oid}/splat")
async def api_set_mark(oid: str, request: Request, name: str = ""):
    """The picture this object leaves where it splats (and it splats from now on)."""
    global CONFIG
    if oid not in {o["id"] for o in objects()}:
        return _err(Problem(f"no object {oid!r}", 404))
    try:
        set_mark(oid, name, await request.body())
    except Problem as exc:
        return _err(exc)
    if oid not in CONFIG["splat"]:
        CONFIG = save_config({**CONFIG, "splat": CONFIG["splat"] + [oid]})
    await tell_panels()
    return {"ok": True, "object": next(o for o in objects() if o["id"] == oid)}


@router.delete("/api/objects/{oid}/splat")
async def api_drop_mark(oid: str):
    drop_mark(oid)
    await tell_panels()
    return {"ok": True}


@router.get("/splats/{name}")
async def mark_file(name: str):
    f = _scan(SPLATS_DIR).get(slug(name))
    if f is None or f.name != name:
        return JSONResponse({"ok": False, "error": "no such picture"}, status_code=404)
    return FileResponse(f)


@router.delete("/api/objects/{oid}")
async def api_remove_object(oid: str):
    global CONFIG
    try:
        remove_object(oid)
    except Problem as exc:
        return _err(exc)
    if oid not in {o["id"] for o in objects()}:
        CONFIG = save_config({**CONFIG, "off": [x for x in CONFIG["off"] if x != oid],
                              "splat": [x for x in CONFIG["splat"] if x != oid],
                              "scales": {k: v for k, v in CONFIG["scales"].items() if k != oid},
                              "sounds": {k: v for k, v in CONFIG["sounds"].items() if k != oid},
                              "falls": {k: v for k, v in CONFIG["falls"].items() if k != oid},
                              "groups": [{**g, "items": [x for x in g["items"] if x != oid]} for g in CONFIG["groups"]],
                              **{f"{e}_items": [x for x in CONFIG[f"{e}_items"] if x != oid] for e in EVENTS}})
    await tell_panels()
    return {"ok": True}


@router.get("/objects/{name}")
async def object_file(name: str):
    f = _scan(OBJECTS_DIR).get(slug(name))
    if f is None or f.name != name:
        return JSONResponse({"ok": False, "error": "no such object"}, status_code=404)
    return FileResponse(f)


@router.websocket("/ws/overlay")
async def ws_overlay(ws: WebSocket):
    await ws.accept()
    HUB.overlay.add(ws)
    if ws.query_params.get("preview") == "1":
        HUB.preview.add(ws)
    try:
        await ws.send_text(json.dumps(target_msg()))
        if BULL is not None:
            await ws.send_text(json.dumps(bull_msg()))
        await tell_panels()
        while True:
            try:
                msg = json.loads(await ws.receive_text())
            except ValueError:
                continue
            if isinstance(msg, dict) and msg.get("type") == "hit":
                hit(msg)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        HUB.overlay.discard(ws)
        HUB.preview.discard(ws)
        try:
            await tell_panels()
        except Exception:
            pass


@router.websocket("/ws/panel")
async def ws_panel(ws: WebSocket):
    await ws.accept()
    HUB.panel.add(ws)
    try:
        await ws.send_text(json.dumps(state_msg()))
        while True:
            await ws.receive_text()
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        HUB.panel.discard(ws)


# --------------------------------------------------------------------------
# attach
# --------------------------------------------------------------------------

def attach(ctx) -> None:
    global APP
    APP = ctx.app
    ctx.app.include_router(router)
    serving = getattr(ctx, "when_serving", None)     # (Hexcast 2.2+; an older one connects on the first config save)
    if serving:
        async def start() -> None:                   # (async: the connection is a task of the running loop)
            sync_vts()
        serving(start)
    print(f"  Throw panel:         http://localhost:{ctx.port}/throw", flush=True)
    print(f"  Throw source:        http://localhost:{ctx.port}/throw/overlay", flush=True)


def detach() -> None:
    VTS.stop()
    if _BULL_TASK and not _BULL_TASK.done():
        _BULL_TASK.cancel()
    for task in list(_TASKS):
        task.cancel()
