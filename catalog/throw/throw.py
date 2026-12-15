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

A hit plays a Soundboard clip (`sound`), reported by the overlay (`hit` on its socket) - once a hit, whichever page
saw it first.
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

APP = None                                           # the app: other parts of Hexcast are called in-process

# --------------------------------------------------------------------------
# settings
# --------------------------------------------------------------------------

TARGETS = ("spot", "vts", "avatar")
FROM = ("sides", "left", "right", "top", "random")
KNOCKS = ("params", "move")
MAX_THROW = 60                                       # things in one throw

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
}

_RANGES = {"spot_x": (0, 100), "spot_y": (0, 100), "vts_port": (1, 65535), "vts_u": (-1, 2), "vts_v": (-1, 2),
           "count": (1, MAX_THROW), "interval": (0, 5), "size": (0.03, 4), "speed": (0.2, 4), "force": (0, 3)}
_CHOICES = {"target": TARGETS, "from": FROM, "vts_knock": KNOCKS}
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
        if isinstance(dv, bool):
            v = _flag(v)
        elif isinstance(dv, (int, float)):
            lo, hi = _RANGES[k]
            v = _num(v, lo, hi, dv)
            v = int(v) if isinstance(dv, int) else round(v, 4)
        elif isinstance(dv, list):
            v = [str(x)[:80] for x in v][:500] if isinstance(v, list) else []
        else:
            v = str(v if v is not None else "").strip()[:120]
        if k in _CHOICES and v not in _CHOICES[k]:
            v = dv
        out[k] = v
    if not _HOST.match(out["vts_host"]):
        out["vts_host"] = "localhost"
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
    off = set(CONFIG["off"])
    out = []
    for oid, f in sorted(own.items(), key=lambda kv: -kv[1].stat().st_mtime):
        out.append({"id": oid, "name": oid.replace("-", " "), "kind": KINDS[f.suffix.lower()], "starter": False,
                    "url": f"/throw/objects/{quote(f.name)}?v={int(f.stat().st_mtime)}", "on": oid not in off})
    for oid, f in starter.items():
        if oid not in own:
            out.append({"id": oid, "name": oid.replace("-", " "), "kind": KINDS[f.suffix.lower()], "starter": True,
                        "url": f"/plugins/throw/static/starter/{quote(f.name)}", "on": oid not in off})
    return out


def add_object(name: str, data: bytes) -> dict:
    ext = Path(str(name or "")).suffix.lower()
    oid = slug(name)
    if ext not in KINDS or not oid:
        raise Problem("an object is a picture: a .png, .jpg, .webp or .gif file")
    if not data:
        raise Problem("the file is empty")
    if len(data) > MAX_UPLOAD:
        raise Problem(f"the file is bigger than {MAX_UPLOAD // (1024 * 1024)} MB")
    if not any(data.startswith(magic) and ext in exts for magic, exts in _MAGIC):
        raise Problem(f"{name} is not really a {ext} picture")
    OBJECTS_DIR.mkdir(parents=True, exist_ok=True)
    had = _scan(OBJECTS_DIR)
    if oid not in had and len(had) >= MAX_OBJECTS:
        raise Problem(f"at most {MAX_OBJECTS} objects of your own")
    if oid in had:                                   # the same name again: the new picture replaces the old one
        had[oid].unlink(missing_ok=True)
    (OBJECTS_DIR / f"{oid}{ext}").write_bytes(data)
    return next(o for o in objects() if o["id"] == oid)


def remove_object(oid: str) -> None:
    f = _scan(OBJECTS_DIR).get(oid)
    if f is None:
        if oid in _scan(STARTER_DIR):
            raise Problem("this one came with the plugin and cannot be deleted - untick it to keep it out of the mix")
        raise Problem(f"no object {oid!r}", 404)
    f.unlink(missing_ok=True)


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


def target_msg() -> dict:
    x, y = target_point()
    box = VTS.box if CONFIG["target"] == "vts" else None
    return {"type": "target", "x": round(x, 3), "y": round(y, 3), "mode": CONFIG["target"], "aim": AIM,
            "box": [round(v, 3) for v in box] if box else None}


def status() -> dict:
    x, y = target_point()
    return {"connected": True, "overlays": HUB.overlay_count(), "target": CONFIG["target"],
            "objects": sum(1 for o in objects() if o["on"]), "aim": AIM, "at": {"x": round(x, 2), "y": round(y, 2)},
            "vts": VTS.info()}


def state_msg() -> dict:
    return {"type": "state", "config": CONFIG, "objects": objects(), "status": status()}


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


def pick_things(p: dict) -> list[dict]:
    """The objects a throw picks from: the ones it names (`items`, a list or "pie,tomato"; or `item`), else the
    ticked ones."""
    lib = objects()
    asked = p.get("items") if p.get("items") not in (None, "", []) else p.get("item")
    if asked not in (None, "", []):
        if isinstance(asked, str):
            asked = [s for s in re.split(r"[,\s]+", asked) if s]
        if not isinstance(asked, list):
            raise Problem("`items` is a list of object ids (or \"pie,tomato\")")
        by_id = {o["id"]: o for o in lib}
        out = []
        for a in asked[:40]:
            o = by_id.get(slug(str(a))) or by_id.get(str(a))
            if o is None:
                raise Problem(f"no object {str(a)!r}", 404, objects=[o["id"] for o in lib])
            out.append(o)
        return out
    out = [o for o in lib if o["on"]]
    if not out:
        raise Problem("there is nothing to throw: tick an object in the Throw tab, or add a picture", 404)
    return out


def build_throw(p: dict) -> dict:
    """A call's throw, with the tab's settings for what it leaves out. Everything random about it hangs on
    `seed`, so every page that draws it draws the same throw."""
    c = CONFIG
    src = str(p.get("from") or c["from"]).strip().lower()
    if src not in FROM:
        raise Problem("from is one of: " + ", ".join(FROM))
    target = str(p.get("target") or c["target"]).strip().lower()
    if target not in TARGETS:
        raise Problem("target is one of: " + ", ".join(TARGETS))
    things = pick_things(p)
    return {"id": uuid.uuid4().hex[:8], "target": target,
            "things": [{"id": o["id"], "url": o["url"], "kind": o["kind"]} for o in things],
            "count": int(_num(p.get("count"), 1, MAX_THROW, c["count"])),
            "interval": _num(p.get("interval"), 0, 5, c["interval"]),
            "size": _num(p.get("size"), 0.03, 4, c["size"]),
            "force": _num(p.get("force"), 0, 3, c["force"]),
            "speed": _num(p.get("speed"), 0.2, 4, c["speed"]),
            "from": src,
            "sound": str(p["sound"] or "").strip()[:120] if "sound" in p else c["sound"],
            "flinch": _flag(p["flinch"]) if "flinch" in p else c["flinch"],
            "seed": random.randrange(1, 2 ** 31)}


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


async def throw_at_avatar(t: dict, name: str = "") -> dict:
    """The Avatars plugin draws this one itself (on the avatar's overlay): its `throw` command gets our pictures."""
    name = await avatar_name(name)
    body = {k: t[k] for k in ("count", "interval", "size", "force", "speed", "from", "sound", "flinch")}
    body["things"] = [{"url": x["url"], "kind": x["kind"]} for x in t["things"]]
    code, r = await inside("POST", f"/avatar/api/avatars/{quote(name)}/throw", body)
    if code >= 400:
        why = str(r.get("error") or f"the Avatars plugin answered {code}")
        if "nothing to throw" in why:                # an Avatars from before 1.13: it does not know `things`
            why = "the Avatars plugin is too old for this - update it to 1.13 or newer (its tab has the button)"
        raise Problem(why, code if code != 404 else 409)
    return {"avatar": name}


async def throw(p: dict) -> dict:
    t = build_throw(p)
    out = {"ok": True, "id": t["id"], "target": t["target"], "count": t["count"],
           "objects": sorted({x["id"] for x in t["things"]})}
    if t["target"] == "avatar":
        out.update(await throw_at_avatar(t, str(p.get("avatar") or "")))
        return out
    RECENT[t["id"]] = t
    while len(RECENT) > 60:
        RECENT.pop(next(iter(RECENT)))
    await HUB.send(HUB.overlay, {"type": "throw", "throw": t})
    out["overlays"] = HUB.overlay_count()
    if not HUB.overlay:
        out["note"] = "nobody saw it - the Throw overlay (/throw/overlay) is not open in OBS"
    return out


async def _play(name: str) -> None:
    try:
        await inside("GET", "/api/play/" + quote(name, safe=""))
    except Exception:
        pass


def hit(msg: dict) -> None:
    """An overlay says a thing landed: the model is knocked (VTube Studio) and the throw's sound plays. Several
    pages may draw the same throw; a hit counts once."""
    global _last_sound
    t = RECENT.get(str(msg.get("id") or ""))
    if t is None:
        return
    key = (t["id"], int(_num(msg.get("n"), 0, MAX_THROW, 0)))
    if key in _HEARD:
        return
    _HEARD.add(key)
    if len(_HEARD) > 4000:
        _HEARD.clear()
    if t["target"] == "vts":
        x, y = _num(msg.get("dx"), -1, 1, 0), _num(msg.get("dy"), -1, 1, 0)
        VTS.knock(x, y, t["force"], t["flinch"])
    now = time.time()
    if t["sound"] and now - _last_sound >= HIT_SOUND_GAP:
        _last_sound = now
        _later(_play(t["sound"]))


# --------------------------------------------------------------------------
# routes
# --------------------------------------------------------------------------

router = APIRouter(prefix="/throw", tags=["throw"])
_NOCACHE = {"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"}

API_DOC = {
    "GET|POST /throw/api/throw": "throw now. All optional: count (1-60), item or items (object ids: \"pie,tomato\" "
                                 "or a list; default: the ticked ones), size, speed, force, interval, "
                                 "from (sides|left|right|top|random), sound (a Soundboard clip), flinch, "
                                 "target (spot|vts|avatar), avatar",
    "GET|POST /throw/api/stop": "take everything that is in flight off the screen",
    "GET /throw/api/objects": "the objects: id, name, url, on (in the mix)",
    "POST /throw/api/objects?name=pie.png": "add a picture (the file is the request body); the same name replaces it",
    "POST /throw/api/objects/<id>": "{on: true|false} - in the mix or not",
    "DELETE /throw/api/objects/<id>": "delete one of your own objects",
    "GET /throw/api/config": "the settings",
    "POST /throw/api/config": "change settings: target, spot_x, spot_y, avatar, count, size, speed, force, interval, "
                              "from, sound, flinch, vts_host, vts_port, vts_knock (params|move)",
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


@router.api_route("/api/stop", methods=["GET", "POST"])
async def api_stop():
    await HUB.send(HUB.overlay, {"type": "stop"})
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
    return {"ok": True, "objects": objects()}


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
    off = [x for x in CONFIG["off"] if x != oid]
    if not _flag(p.get("on", True)):
        off.append(oid)
    CONFIG = save_config({**CONFIG, "off": off})
    await tell_panels()
    return {"ok": True, "object": next(o for o in objects() if o["id"] == oid)}


@router.delete("/api/objects/{oid}")
async def api_remove_object(oid: str):
    global CONFIG
    try:
        remove_object(oid)
    except Problem as exc:
        return _err(exc)
    if oid in CONFIG["off"] and oid not in {o["id"] for o in objects()}:
        CONFIG = save_config({**CONFIG, "off": [x for x in CONFIG["off"] if x != oid]})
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
    for task in list(_TASKS):
        task.cancel()
