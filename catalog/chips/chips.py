"""
HexCast - Chips overlay module
===============================

A Hexcast plugin (see plugin.py): install it from the + tab and it adds:
    http://localhost:4747/chips          -> control panel (chips + placement + look)
    http://localhost:4747/chips/overlay  -> OBS browser source

A chip is a small label you put anywhere on the 1920x1080 stage. It can carry a
countdown ("RAID 4:12"), a timer that counts up ("LIVE 1:02:10"), or a number
("DEATHS 7", "TIPS $120.00 / $500.00"), or nothing ("BRB").

  * The panel adds them by hand and you drag each one to its spot on the live preview,
    or send it to a corner, a side or the middle (/chips/api/place?at=center). A chip is
    held by one point (`anchor`), so a centred one stays centred when its text changes.
  * A bot pushes the whole list (PUT /chips/api/chips) or one chip at a time
    (/chips/api/set, /remove, /clear), and counts a number up or down (/add, /sub).
  * A permanent chip stays through a new list, "remove all" and a countdown ending,
    until it is removed by name. Everything is kept in config/chips_list.json.
  * Every chip has its own spot. A spot is remembered by the chip's name, so a chip
    that comes back later lands where it was put. Chips nobody has placed stack
    under the "landing spot".
  * A countdown runs in the overlay from `ends_at`; nobody pushes every second. A
    chip that reaches 0:00 drops off by itself.
  * A chip with no colour of its own takes the next one from the default palette,
    which is a setting.

There is no background task: expired chips are dropped whenever the list is read.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse

from hexcast_core import paths
try:
    from hexcast_core.sockets import send as ws_send          # Hexcast 2.3+: gives up on a client that stopped reading
except ImportError:                                          # an older Hexcast: a plain send, as before
    async def ws_send(ws, data):
        await (ws.send_bytes(data) if isinstance(data, bytes) else ws.send_text(data))

# --------------------------------------------------------------------------
# paths
# --------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent          # this plugin's folder
STATIC_DIR = BASE_DIR / "static"
CONFIG_DIR = paths.CONFIG_DIR
CONFIG_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_PATH = CONFIG_DIR / "chips.json"              # the look
STATE_PATH = CONFIG_DIR / "chips_list.json"          # the chips on screen + remembered spots


def _read_static(name: str) -> str:
    path = STATIC_DIR / name
    if not path.exists():
        raise FileNotFoundError(
            f"Static file '{name}' not found at {path}. The Chips module needs "
            f"chips_panel.html and chips_overlay.html in the plugin's static/ folder."
        )
    return path.read_text(encoding="utf-8")


# --------------------------------------------------------------------------
# style config
# --------------------------------------------------------------------------

DEFAULT_COLORS = ["#22d3ee", "#4ade80", "#a78bfa"]   # cyan / green / violet
MAX_COLORS = 12
_HEX_RE = re.compile(r"^#(?:[0-9a-f]{3}|[0-9a-f]{6})$")

DEFAULT_CONFIG: dict[str, Any] = {
    "visible": True,               # master show/hide (also /chips/api/show|hide)
    "colors": DEFAULT_COLORS,      # default palette: a chip with no colour takes the next one

    # --- where chips nobody has placed appear (percent of the stage); they stack downward ---
    "home_x": 2.0, "home_y": 8.0,
    "stack_gap": 10,               # stage px between stacked chips
    "edge_margin": 24,             # stage px a chip keeps from the edge when it is sent to a corner or a side

    # --- text ---
    "font_family": "Inter",
    "font_size": 34,
    "font_weight": 700,
    "letter_spacing": 0,
    "uppercase": True,
    "time_color": "#ffffff",       # the time and the number (the label is in the chip's colour)
    "outline": False,
    "outline_color": "#000000",
    "outline_width": 2,
    "shadow": True,

    # --- the chip itself ---
    "bg_style": "solid",           # none | solid | glass
    "bg_color": "#0b0b10",
    "bg_opacity": 0.8,
    "bg_blur": 8,
    "border_width": 2,             # drawn in the chip's colour (0 = none)
    "radius": 12,
    "pad_x": 18, "pad_y": 8,       # stage px
    "opacity": 1.0,                # every chip, text included
    "goal_bar": True,              # a chip with a goal fills up in its colour as the number nears it
}

_CHOICES = {"bg_style": ("none", "solid", "glass")}


def _palette(v: Any) -> list[str]:
    """A list of hex colours from a list or a "#a,#b" string; never empty."""
    if isinstance(v, str):
        v = re.split(r"[,\s]+", v)
    out: list[str] = []
    for c in v if isinstance(v, (list, tuple)) else []:
        c = str(c or "").strip().lower()
        if _HEX_RE.match(c) and len(out) < MAX_COLORS:
            out.append(c)
    return out or list(DEFAULT_COLORS)


def _clean_config(cfg: dict) -> dict:
    """Keep only known keys, coerced to the default's type; drop anything else."""
    out: dict[str, Any] = {}
    for k, dv in DEFAULT_CONFIG.items():
        v = cfg.get(k, dv)
        try:
            if isinstance(dv, list):
                v = _palette(v)
            elif isinstance(dv, bool):
                v = v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on")
            elif isinstance(dv, int):
                v = int(float(v))
            elif isinstance(dv, float):
                v = float(v)
                if not math.isfinite(v):
                    v = dv
            else:
                v = "" if v is None else str(v)
        except (TypeError, ValueError, OverflowError):
            v = dv
        if k in _CHOICES and v not in _CHOICES[k]:
            v = dv
        out[k] = v
    out["opacity"] = max(0.0, min(1.0, out["opacity"]))
    out["bg_opacity"] = max(0.0, min(1.0, out["bg_opacity"]))
    out["font_size"] = max(8, min(300, out["font_size"]))
    for k in ("home_x", "home_y"):
        out[k] = round(max(0.0, min(100.0, out[k])), 2)
    out["edge_margin"] = max(0, min(400, out["edge_margin"]))
    return out


def load_config() -> dict:
    raw: Any = {}
    if CONFIG_PATH.exists():
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
    return _clean_config({**DEFAULT_CONFIG, **(raw if isinstance(raw, dict) else {})})


def save_config(cfg: dict) -> dict:
    clean = _clean_config(cfg)
    CONFIG_PATH.write_text(json.dumps(clean, indent=2), encoding="utf-8")
    return clean


CONFIG = load_config()


# --------------------------------------------------------------------------
# chips
# --------------------------------------------------------------------------
# A chip: {"id", "label", "ends_at", "started_at", "value", "goal", "prefix", "suffix",
#          "decimals", "permanent", "hidden", "color", "x", "y", "anchor", "slot"}
#   id          what it is known by: the `id` it was sent with, else its label (lowercased).
#               Writing the same id again changes that chip; its spot is remembered under it.
#   ends_at     Unix seconds the countdown runs to, or None.
#   started_at  Unix seconds a count-up timer runs from, or None. Never set with ends_at.
#   value       the number it shows (a counter, a total), or None for no number.
#   goal        what the number is heading for ("12 / 50"), or None.
#   prefix, suffix, decimals   how the number is written: "$" + 2 decimals, " subs", ...
#   permanent   stays through a new list, /clear and its countdown ending; only /remove
#               (or /clear?all=1) takes it off.
#   hidden      kept, with its number and spot, but not drawn.
#   color       its own colour, or None to take palette[slot].
#   font, size  its own font and text size (stage px), or None for the shared ones in the settings.
#   align       "left", "center" or "right": where the text sits in a chip wider than it (None = left).
#   width       the least the chip is wide, in stage px (it still grows for a longer text), or
#               None = as wide as its text. font, size, align and width are remembered by name (LOOKS).
#   x, y        its spot in percent of the stage, or None = stacked at the landing spot.
#   anchor      which point of the chip sits on x, y: "top-left" (what it always was), "center",
#               "bottom-right", ... (ANCHORS). A chip held by its centre stays centred when its
#               text gets longer; one held by its right edge grows to the left.
#   slot        which palette colour it takes; kept while the chip lives, so the others
#               keep their colour when one drops off.

MAX_CHIPS = 24
MAX_LABEL = 60
MAX_AFFIX = 12
MAX_PLACES = 300
_TIME_KEYS = ("ends_at", "seconds", "started_at", "elapsed")
_KEPT_KEYS = ("color", "value", "goal", "prefix", "suffix", "decimals", "permanent", "hidden")

# anchor -> how far along the chip the held point is (0 = left / top, 1 = right / bottom)
ANCHORS: dict[str, tuple[float, float]] = {
    "top-left": (0.0, 0.0), "top": (0.5, 0.0), "top-right": (1.0, 0.0),
    "left": (0.0, 0.5), "center": (0.5, 0.5), "right": (1.0, 0.5),
    "bottom-left": (0.0, 1.0), "bottom": (0.5, 1.0), "bottom-right": (1.0, 1.0),
}
_ANCHOR_WORDS = {"centre": "center", "middle": "center", "mid": "center", "upper": "top", "lower": "bottom"}
STAGE_W, STAGE_H = 1920, 1080

CHIPS: list[dict] = []
PLACES: dict[str, list] = {}            # id -> [x, y, anchor], where a chip was put
_LOOK_KEYS = ("font", "size", "align", "width")
LOOKS: dict[str, dict] = {}             # id -> the _LOOK_KEYS set for that chip; kept when it goes, like its spot
# A place per OBS scene (with the OBS Link plugin): in a scene a chip can sit somewhere else, or not be shown.
# scene name -> {chip id -> [x, y, anchor] | "hidden"}. A chip with nothing here is where it is in every scene.
SCENE_PLACES: dict[str, dict] = {}
MAX_SCENES = 100
LIVE_SCENE = ""                         # the scene that is live in OBS, as OBS Link last said


def chips_in(chips: list[dict], scene: str | None) -> list[dict]:
    """The chips as they are in `scene`."""
    own = SCENE_PLACES.get(scene or "")
    if not own:
        return chips
    out = []
    for c in chips:
        spot = own.get(c["id"])
        if spot == "hidden":
            c = {**c, "hidden": True, "scene_hidden": True}
        elif spot:
            c = {**c, "x": spot[0], "y": spot[1], "anchor": spot[2], "scene_spot": True}
        out.append(c)
    return out


def _obs_scene() -> str:
    try:
        from hexcast_core import running_plugin
        link = running_plugin("obs_link")
        return str(link.scene() or "") if link and hasattr(link, "scene") else ""
    except Exception:
        return ""


def _anchor(v: Any) -> str | None:
    """"Top Right", "centre", "bottom_center", "center-left" -> one of ANCHORS; None when it isn't one."""
    words = [_ANCHOR_WORDS.get(w, w) for w in re.split(r"[\s_\-]+", str(v if v is not None else "").strip().lower()) if w]
    if not words or len(words) > 2:
        return None
    ver = [w for w in words if w in ("top", "bottom")]
    hor = [w for w in words if w in ("left", "right")]
    mid = [w for w in words if w == "center"]
    if len(ver) > 1 or len(hor) > 1 or len(ver) + len(hor) + len(mid) != len(words):
        return None
    name = "-".join(ver + hor) or "center"
    return name if name in ANCHORS else None


def named_spot(anchor: str, margin: float) -> list:
    """The spot that puts a chip in that corner / side / the middle, `margin` stage px in from the edge."""
    fx, fy = ANCHORS[anchor]
    mx, my = margin / STAGE_W * 100, margin / STAGE_H * 100
    return [_pct((mx, 50.0, 100.0 - mx)[int(fx * 2)]), _pct((my, 50.0, 100.0 - my)[int(fy * 2)]), anchor]


def _settle(c: dict) -> dict:
    """A chip that was sent without a spot takes the one remembered under its name."""
    if c["x"] is None and c["id"] in PLACES:
        x, y, a = PLACES[c["id"]]
        c["x"], c["y"], c["anchor"] = x, y, c["anchor"] or a
    c["anchor"] = c["anchor"] or "top-left"
    return c


def _look(raw: dict) -> dict:
    """The _LOOK_KEYS out of a request; None where it is empty or makes no sense."""
    size, width = _num(raw.get("size")), _num(raw.get("width"))
    align = str(raw.get("align") or "").strip().lower()
    align = _ANCHOR_WORDS.get(align, align)
    return {
        "font": " ".join(re.sub(r"[\"\\\\;{}<>]", "", str(raw.get("font") or "")).split())[:60] or None,
        "size": None if size is None or size <= 0 else int(max(8, min(300, size))),
        "align": align if align in ("left", "center", "right") else None,
        "width": None if width is None or width <= 0 else int(max(1, min(STAGE_W, width))),
    }


def _dress(c: dict, raw: dict) -> None:
    """What `raw` says about the chip's look is remembered under its name; what it leaves out
    comes from there, so a bot that sends the chip again doesn't undo what the panel set."""
    look = dict(LOOKS.get(c["id"], {}))
    for k in _LOOK_KEYS:
        if k in raw:
            look[k] = c[k]
        c[k] = look.get(k)
    look = {k: v for k, v in look.items() if v is not None}
    if look != LOOKS.get(c["id"], {}):
        LOOKS.pop(c["id"], None)
        if look:
            LOOKS[c["id"]] = look                 # newest last
            while len(LOOKS) > MAX_PLACES:
                LOOKS.pop(next(iter(LOOKS)))


def _now() -> float:
    return time.time()


def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _key(v: Any) -> str:
    return " ".join(str(v if v is not None else "").split()).lower()[:80]


def _pct(v: float) -> float:
    return round(max(0.0, min(100.0, v)), 2)


def _norm_chip(raw: Any, now: float) -> dict | None:
    if isinstance(raw, str):
        raw = {"label": raw}
    if not isinstance(raw, dict):
        return None
    label = " ".join(str(raw.get("label") or raw.get("text") or "").split())[:MAX_LABEL]
    ends = _num(raw.get("ends_at"))
    if ends is not None and ends > 1e11:          # milliseconds by mistake
        ends /= 1000.0
    secs = _num(raw.get("seconds"))
    if ends is None and secs is not None:         # "seconds from now", for a caller whose clock may be off
        ends = now + max(0.0, secs)
    started = _num(raw.get("started_at"))
    if started is not None and started > 1e11:
        started /= 1000.0
    gone = _num(raw.get("elapsed"))
    if started is None and gone is not None:      # "this long ago"; 0 starts it now
        started = now - max(0.0, gone)
    if ends is not None:                          # one clock per chip: the countdown wins
        started = None
    value, goal = _num(raw.get("value")), _num(raw.get("goal"))
    key = _key(raw.get("id")) or _key(label)
    if not key:
        if ends is None and started is None and value is None:
            return None
        key = "counter" if ends is None and started is None else "timer"    # nothing to name it by
    x, y = _num(raw.get("x")), _num(raw.get("y"))
    placed = x is not None and y is not None
    places = _num(raw.get("decimals"))
    return {
        "id": key,
        "label": label,
        "ends_at": ends,
        "started_at": started,
        "value": None if value is None else round(value, 4),
        "goal": None if goal is None else round(goal, 4),
        "prefix": _affix(raw.get("prefix")),
        "suffix": _affix(raw.get("suffix")),
        "decimals": 0 if places is None else int(max(0, min(4, places))),
        "permanent": _flag(raw.get("permanent")),
        "hidden": _flag(raw.get("hidden")),
        "color": str(raw.get("color") or "").strip()[:32] or None,
        **_look(raw),
        "x": _pct(x) if placed else None,
        "y": _pct(y) if placed else None,
        # x and y alone mean the top-left corner, as they always did
        "anchor": _anchor(raw.get("anchor")) or ("top-left" if placed else None),
        "slot": None,
    }


def _flag(v: Any) -> bool:
    return v if isinstance(v, bool) else str(v if v is not None else "").strip().lower() in ("1", "true", "yes", "on")


def _affix(v: Any) -> str:
    return str(v if v is not None else "").replace("\n", " ")[:MAX_AFFIX]     # spaces are kept: " subs"


def _over(c: dict, now: float) -> bool:
    """Its countdown ran out and nothing says to keep it."""
    return c["ends_at"] is not None and c["ends_at"] <= now and not c["permanent"]


def _merged(old: dict, c: dict, p: dict) -> dict:
    """`c` (read from `p`) as a change to `old`: what `p` leaves out stays as it was.
    A null or empty ends_at / started_at stops the clock."""
    if not c["label"]:
        c["label"] = old["label"]
    for k in _KEPT_KEYS:
        if k not in p:
            c[k] = old[k]
    timed = any(p.get(k) not in (None, "") for k in _TIME_KEYS)
    if not timed and "ends_at" not in p and "started_at" not in p:
        c["ends_at"], c["started_at"] = old["ends_at"], old["started_at"]
    if c["x"] is None:
        c["x"], c["y"] = old["x"], old["y"]
        c["anchor"] = c["anchor"] or old.get("anchor")
    c["anchor"] = c["anchor"] or "top-left"
    c["slot"] = old["slot"]
    return c


def _free_slot(used: set[int]) -> int:
    n = 0
    while n in used:
        n += 1
    return n


def _find(key: str) -> dict | None:
    for c in CHIPS:
        if c["id"] == key:
            return c
    return None


def live() -> list[dict]:
    """The chips still here; ones whose countdown ran out are dropped (a permanent one
    stays, at 0:00)."""
    now = _now()
    keep = [c for c in CHIPS if not _over(c, now)]
    if len(keep) != len(CHIPS):
        CHIPS[:] = keep
    return CHIPS


def replace_chips(raws: list) -> list[dict]:
    """The list replaces the current one, apart from the permanent chips: those stay, and
    one that the list names is changed (what the list leaves out of it is kept).
    A chip that was already there keeps its colour slot."""
    now = _now()
    prev = {c["id"]: c for c in live()}
    out: dict[str, dict] = {}
    for raw in raws:
        if isinstance(raw, str):
            raw = {"label": raw}
        c = _norm_chip(raw, now)
        if not c:
            continue
        old = prev.get(c["id"])
        if old is not None and old["permanent"]:
            c = _merged(old, c, raw)
        if _over(c, now):
            continue
        _dress(c, raw)
        out.pop(c["id"], None)                    # the same id twice: the last one wins
        out[c["id"]] = c
    stay = [c for c in prev.values() if c["permanent"] and c["id"] not in out]
    chips = stay + list(out.values())
    while len(chips) > MAX_CHIPS:                 # too many: the last ones that aren't permanent go
        spare = [c for c in chips if not c["permanent"]]
        chips.remove(spare[-1] if spare else chips[-1])
    used: set[int] = set()
    for c in chips:
        old = prev.get(c["id"])
        if old is not None and old["slot"] not in used:
            c["slot"] = old["slot"]
            used.add(c["slot"])
    for c in chips:
        if c["slot"] is None:
            c["slot"] = _free_slot(used)
            used.add(c["slot"])
        _settle(c)
    CHIPS[:] = chips
    return CHIPS


def load_state() -> None:
    raw: Any = {}
    if STATE_PATH.exists():
        try:
            raw = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[chips] could not read {STATE_PATH.name}: {exc} - starting with no chips", flush=True)
            raw = {}
    if not isinstance(raw, dict):
        raw = {}
    PLACES.clear()
    places = raw.get("places")
    for k, v in (places.items() if isinstance(places, dict) else []):
        if isinstance(v, (list, tuple)) and len(v) in (2, 3):        # [x, y] is a file from before anchors
            x, y = _num(v[0]), _num(v[1])
            if _key(k) and x is not None and y is not None:
                PLACES[_key(k)] = [_pct(x), _pct(y), (_anchor(v[2]) if len(v) == 3 else None) or "top-left"]
    LOOKS.clear()
    looks = raw.get("looks")
    for k, v in (looks.items() if isinstance(looks, dict) else []):
        look = {n: x for n, x in _look(v).items() if x is not None} if isinstance(v, dict) else {}
        if _key(k) and look:
            LOOKS[_key(k)] = look
    SCENE_PLACES.clear()
    scenes = raw.get("scenes")
    for name, own in (scenes.items() if isinstance(scenes, dict) else []):
        keep: dict = {}
        for k, v in (own.items() if isinstance(own, dict) else []):
            if v == "hidden" and _key(k):
                keep[_key(k)] = "hidden"
            elif isinstance(v, (list, tuple)) and len(v) == 3 and _key(k):
                x, y = _num(v[0]), _num(v[1])
                if x is not None and y is not None:
                    keep[_key(k)] = [_pct(x), _pct(y), _anchor(v[2]) or "top-left"]
        if keep and str(name):
            SCENE_PLACES[str(name)[:200]] = keep
    CHIPS.clear()
    saved = raw.get("chips")
    saved = saved if isinstance(saved, list) else []
    replace_chips(saved)
    slots = {_key(r.get("id")): r.get("slot") for r in saved if isinstance(r, dict)}
    used: set[int] = set()
    for c in CHIPS:                                # the colours they had before the restart
        s = slots.get(c["id"])
        if isinstance(s, int) and not isinstance(s, bool) and 0 <= s < 1000 and s not in used:
            c["slot"] = s
        else:
            c["slot"] = None
        if c["slot"] is not None:
            used.add(c["slot"])
    for c in CHIPS:
        if c["slot"] is None:
            c["slot"] = _free_slot(used)
            used.add(c["slot"])


def save_state() -> None:
    tmp = STATE_PATH.with_suffix(".json.tmp")
    state: dict = {"chips": live(), "places": PLACES}
    if LOOKS:
        state["looks"] = LOOKS
    if SCENE_PLACES:
        state["scenes"] = SCENE_PLACES
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(tmp, STATE_PATH)


load_state()


# --------------------------------------------------------------------------
# websocket hub
# --------------------------------------------------------------------------

class Hub:
    def __init__(self) -> None:
        self.overlay: set[WebSocket] = set()
        self.preview: set[WebSocket] = set()   # the panel's embedded preview (not counted)
        self.panel: set[WebSocket] = set()
        self.fixed: dict[WebSocket, str] = {}  # overlays opened with ?scene=: they do not follow OBS

    def scene_of(self, ws: WebSocket) -> str:
        return self.fixed.get(ws, LIVE_SCENE)

    def overlay_count(self) -> int:
        return len(self.overlay - self.preview)

    async def _send(self, group: set[WebSocket], payload: dict) -> None:
        dead = []
        text = json.dumps(payload)
        for ws in list(group):
            try:
                await ws_send(ws, text)
            except Exception:
                dead.append(ws)
        for ws in dead:
            group.discard(ws)

    async def broadcast(self, payload: dict) -> None:
        if payload.get("type") == "chips" and SCENE_PLACES:      # each overlay gets the chips as they are in its scene
            for ws in list(self.overlay):
                try:
                    await ws_send(ws, json.dumps({**payload, "chips": chips_in(payload["chips"], self.scene_of(ws))}))
                except Exception:
                    self.overlay.discard(ws)
        else:
            await self._send(self.overlay, payload)
        await self._send(self.panel, payload)


HUB = Hub()


def _chips_msg() -> dict:
    # `now` is this server's clock: the overlay counts down against it, not its own,
    # so a streaming PC whose clock is off still shows the right time left.
    return {"type": "chips", "chips": live(), "now": _now(), "scenes": SCENE_PLACES, "scene": LIVE_SCENE}


async def scene_changed(scene: str) -> None:
    """OBS switched scene (the OBS Link plugin says so)."""
    global LIVE_SCENE
    scene = str(scene or "")
    if scene == LIVE_SCENE:
        return
    differs = bool(SCENE_PLACES.get(LIVE_SCENE) or SCENE_PLACES.get(scene))
    LIVE_SCENE = scene
    if differs:
        await HUB.broadcast(_chips_msg())


def _config_msg() -> dict:
    return {"type": "config", "config": CONFIG}


async def _changed() -> None:
    save_state()
    await HUB.broadcast(_chips_msg())


# --------------------------------------------------------------------------
# request helpers
# --------------------------------------------------------------------------

async def _params(request: Request) -> dict:
    """Query string merged with a JSON (or form) body; the body wins. Lets a bot
    use plain GETs (`/chips/api/set?label=BRB`) or POST JSON interchangeably."""
    out: dict[str, Any] = dict(request.query_params)
    if request.method in ("POST", "PUT", "PATCH"):
        try:
            if "form" in request.headers.get("content-type", ""):
                form = await request.form()
                out.update({k: v for k, v in form.items()})
            else:
                raw = (await request.body()).decode("utf-8", "replace").strip()
                if raw:
                    body = json.loads(raw)
                    if isinstance(body, dict):
                        out.update(body)
                    elif isinstance(body, list):
                        out["chips"] = body
        except Exception:
            pass
    return out


def _err(msg: str, code: int = 400, **extra) -> JSONResponse:
    return JSONResponse({"ok": False, "error": msg, **extra}, status_code=code)


def _listing() -> dict:
    return {"ok": True, "chips": live(), "now": _now()}


# --------------------------------------------------------------------------
# routes
# --------------------------------------------------------------------------

router = APIRouter(prefix="/chips", tags=["chips"])
_NOCACHE = {"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"}


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def panel():
    return HTMLResponse(_read_static("chips_panel.html"), headers=_NOCACHE)


@router.get("/overlay", response_class=HTMLResponse)
async def overlay():
    return HTMLResponse(_read_static("chips_overlay.html"), headers=_NOCACHE)


@router.get("/api/status")
async def api_status():
    return {
        "connected": True,
        "overlays": HUB.overlay_count(),
        "visible": CONFIG["visible"],
        "chips": sum(1 for x in live() if not x["hidden"]),
        "scene": LIVE_SCENE,
    }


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
        return _err("expected a JSON object")
    CONFIG = save_config({**CONFIG, **incoming})
    await HUB.broadcast(_config_msg())
    return {"ok": True, "config": CONFIG}


async def _set_visible(on: bool) -> dict:
    global CONFIG
    CONFIG = save_config({**CONFIG, "visible": on})
    await HUB.broadcast(_config_msg())
    return {"ok": True, "visible": on}


@router.api_route("/api/show", methods=["GET", "POST"])
async def api_show():
    return await _set_visible(True)


@router.api_route("/api/hide", methods=["GET", "POST"])
async def api_hide():
    return await _set_visible(False)


@router.get("/api/chips")
async def api_get_chips(scene: str | None = None):
    """The chips on screen right now, and this server's clock (`now`) to count down against. With ?scene=Name:
    as they are in that OBS scene, and `own` (the chips that scene places or hides itself)."""
    if scene is not None:
        out = _listing()
        return {**out, "scene": scene, "chips": chips_in(out["chips"], scene), "own": SCENE_PLACES.get(scene, {})}
    return _listing()


@router.api_route("/api/chips", methods=["PUT", "POST"])
async def api_put_chips(request: Request):
    """Replace the whole list: {"chips": [{"label", "ends_at" | "seconds", "color", "x", "y", "id"}, ...]}.
    An empty list clears the screen, apart from the permanent chips."""
    p = await _params(request)
    raws = p.get("chips")
    if not isinstance(raws, list):
        return _err("expected {\"chips\": [...]}")
    replace_chips(raws)
    await _changed()
    return _listing()


@router.api_route("/api/set", methods=["GET", "POST"])
async def api_set(request: Request):
    """Add one chip, or change the one with the same id / label; the others stay.
    Params: label, id, color, x, y, anchor;
            seconds (from now) or ends_at (Unix seconds) for a countdown;
            elapsed (seconds already gone, 0 = from now) or started_at for a timer counting up;
            value, goal, prefix, suffix, decimals for a number;
            permanent, hidden;
            font, size, align (left, center, right), width for this chip's own look (empty = the shared one).
    What you leave out of a change is kept."""
    return await _set(await _params(request))


async def _count(request: Request, sign: int):
    p = await _params(request)
    key = _which(p)
    if not key:
        return _err("nothing_to_match", detail="pass label or id")
    by = _num(p.get("by", 1))
    if by is None:
        return _err("bad_amount", detail="by must be a number")
    old = _find(key) if live() is not None else None
    p["value"] = ((old["value"] or 0.0) if old is not None else 0.0) + sign * by
    return await _set(p)


@router.api_route("/api/add", methods=["GET", "POST"])
async def api_add(request: Request):
    """Count a chip's number up: ?label=DEATHS (by 1) or ?id=tips&by=5.50. A chip that
    isn't there yet is made, starting from 0; the other /set params work here too."""
    return await _count(request, 1)


@router.api_route("/api/sub", methods=["GET", "POST"])
async def api_sub(request: Request):
    """Count a chip's number down: ?label=LIVES (by 1) or ?id=tips&by=5.50."""
    return await _count(request, -1)


async def _set(p: dict):
    now = _now()
    c = _norm_chip(p, now)
    if not c:
        return _err("empty_chip", detail="send a label, and/or a time (seconds, elapsed) or a value")
    old = _find(c["id"]) if live() is not None else None
    if old is not None:
        c = _merged(old, c, p)
    if _over(c, now):                                         # already over: it just goes
        if old is not None:
            CHIPS.remove(old)
            await _changed()
        return {**_listing(), "chip": None}
    if old is None and len(CHIPS) >= MAX_CHIPS:
        return _err("too_many_chips", detail=f"at most {MAX_CHIPS} chips at once")
    _dress(c, p)
    if old is not None:
        CHIPS[CHIPS.index(old)] = c
    else:
        c["slot"] = _free_slot({x["slot"] for x in CHIPS})
        CHIPS.append(_settle(c))
    await _changed()
    return {**_listing(), "chip": c}


def _which(p: dict) -> str:
    return _key(p.get("id")) or _key(p.get("label") or p.get("text"))


@router.api_route("/api/remove", methods=["GET", "POST", "DELETE"])
async def api_remove(request: Request):
    """Take one chip off: ?label=... or ?id=..."""
    p = await _params(request)
    key = _which(p)
    if not key:
        return _err("nothing_to_match", detail="pass label or id")
    old = _find(key) if live() is not None else None
    if old is not None:
        CHIPS.remove(old)
        await _changed()
    return {**_listing(), "removed": 1 if old is not None else 0}


@router.api_route("/api/clear", methods=["GET", "POST", "DELETE"])
async def api_clear(request: Request):
    """Take every chip off, apart from the permanent ones; ?all=1 takes those too."""
    p = await _params(request)
    stay = [] if _flag(p.get("all")) else [c for c in live() if c["permanent"]]
    removed = len(live()) - len(stay)
    CHIPS[:] = stay
    await _changed()
    return {**_listing(), "removed": removed, "kept": len(stay)}


@router.api_route("/api/place", methods=["GET", "POST"])
async def api_place(request: Request):
    """Move a chip and remember the spot under its id, so it lands there next time too.
    The chip does not have to be on screen.

      at=center | top | top-right | left | bottom-left | ...   send it to that corner, side or the
                 middle of the screen, `margin` stage px in from the edge (default: the panel's
                 "Gap from the edge"); it is then held by that same point, so it stays put there
                 when its text changes length
      x, y       percent of the stage; `anchor` says which point of the chip sits there
                 (top-left when left out). One of them alone moves a chip that already has a
                 spot along that line only, e.g. x=50&anchor=top centres it left to right.
      nothing    forget the spot and send the chip back to the stack
      scene      (with the OBS Link plugin) the name of an OBS scene: the spot is for that scene only.
                 With `hide=1` the chip is not shown in that scene; with nothing else, the scene's own
                 spot is forgotten and the chip is where it is in every scene."""
    p = await _params(request)
    key = _which(p)
    if not key:
        return _err("nothing_to_match", detail="pass label or id")
    chip = _find(key) if live() is not None else None
    scene = str(p.get("scene") or "")[:200]
    own = SCENE_PLACES.get(scene, {}).get(key) if scene else None
    x, y = _num(p.get("x")), _num(p.get("y"))
    said = p.get("anchor") not in (None, "")
    anchor = _anchor(p.get("anchor")) if said else None
    if said and anchor is None:
        return _err("bad_anchor", detail="anchor is one of: " + ", ".join(ANCHORS))
    spot: list | None
    if p.get("at") not in (None, ""):
        at = _anchor(p.get("at"))
        if at is None:
            return _err("bad_spot", detail="at is one of: " + ", ".join(ANCHORS))
        margin = _num(p.get("margin"))
        spot = named_spot(at, CONFIG["edge_margin"] if margin is None else max(0.0, min(400.0, margin)))
    elif x is not None and y is not None:
        spot = [_pct(x), _pct(y), anchor or "top-left"]
    elif x is None and y is None and anchor is None:
        spot = None
    else:                                                     # part of a spot: the rest stays as it is
        if isinstance(own, list):
            had = own
        elif chip is not None and chip["x"] is not None:
            had = [chip["x"], chip["y"], chip["anchor"]]
        else:
            had = PLACES.get(key)
        if had is None:
            return _err("no_spot_yet", detail="this chip has no spot yet: send both x and y, or at=...")
        spot = [had[0] if x is None else _pct(x), had[1] if y is None else _pct(y), anchor or had[2]]
    if scene:                                                 # this scene only; the chip's own spot is not touched
        places = SCENE_PLACES.setdefault(scene, {})
        places.pop(key, None)
        if _flag(p.get("hide")):
            places[key] = "hidden"
        elif spot is not None:
            places[key] = spot
        while len(places) > MAX_PLACES:
            places.pop(next(iter(places)))
        if not places:
            SCENE_PLACES.pop(scene, None)
        while len(SCENE_PLACES) > MAX_SCENES:
            SCENE_PLACES.pop(next(iter(SCENE_PLACES)))
        await _changed()
        return {**_listing(), "id": key, "scene": scene, "placed": isinstance(places.get(key), list),
                "hidden": places.get(key) == "hidden", "spot": places.get(key) if isinstance(places.get(key), list) else None}
    PLACES.pop(key, None)
    if spot is not None:
        PLACES[key] = spot                                    # newest last
        while len(PLACES) > MAX_PLACES:
            PLACES.pop(next(iter(PLACES)))
    if chip is not None:
        chip["x"], chip["y"], chip["anchor"] = spot if spot else (None, None, "top-left")
    await _changed()
    return {**_listing(), "id": key, "placed": spot is not None, "spot": spot}


async def _ws(ws: WebSocket, group: set[WebSocket]) -> None:
    await ws.accept()
    group.add(ws)
    preview = group is HUB.overlay and ws.query_params.get("preview") == "1"
    if preview:
        HUB.preview.add(ws)
    if group is HUB.overlay and "scene" in ws.query_params:
        HUB.fixed[ws] = ws.query_params["scene"]
    try:
        await ws.send_text(json.dumps(_config_msg()))
        msg = _chips_msg()
        if group is HUB.overlay:
            msg["chips"] = chips_in(msg["chips"], HUB.scene_of(ws))
        await ws.send_text(json.dumps(msg))
        while True:
            await ws.receive_text()
    except (WebSocketDisconnect, Exception):
        pass
    finally:
        group.discard(ws)
        HUB.preview.discard(ws)
        HUB.fixed.pop(ws, None)


@router.websocket("/ws/overlay")
async def ws_overlay(ws: WebSocket):
    await _ws(ws, HUB.overlay)


@router.websocket("/ws/panel")
async def ws_panel(ws: WebSocket):
    await _ws(ws, HUB.panel)


# --------------------------------------------------------------------------
# attach
# --------------------------------------------------------------------------

def attach_chips(app, port: int = 4747) -> None:
    """Mount the Chips routes onto an existing FastAPI app."""
    global LIVE_SCENE
    LIVE_SCENE = _obs_scene()
    app.include_router(router)
    print(f"  Chips panel:         http://localhost:{port}/chips", flush=True)
    print(f"  Chips source:        http://localhost:{port}/chips/overlay", flush=True)
