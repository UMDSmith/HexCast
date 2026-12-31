"""
Hexcast - Avatars
=================

Live2D avatars that an AI vtuber (any bot) drives through Hexcast's API - a lighter VTube Studio
with no face tracking: the bot is the tracker. A Hexcast plugin (see plugin.py):

    http://localhost:4747/avatar           -> the Avatars tab (live preview, placement, settings)
    http://localhost:4747/avatar/overlay   -> OBS browser source (the avatars on the `main` overlay)
    http://localhost:4747/avatar/overlay/guest -> another overlay: its own source, its own avatars
    http://localhost:4747/avatar/api       -> the API (GET it for the full list)

Each avatar has a name (`main`, `guest`, `cat` ...) and shows a model from the library; any number
of them can be on screen. Each sits on one overlay - a 1920x1080 stage that is one OBS source - so
avatars that must be sized and moved in OBS on their own go on their own overlays. The renderer (avatar_engine.js, the same in OBS and in the tab's preview)
keeps a model alive by itself - blinking, breathing, idle sway, eyes that wander, head motion while
talking - and the API steers it: any parameter, expressions, motions, emotions, gaze, gestures,
placement, speech with lipsync (vowels, like VTube Studio's advanced lipsync), items, part colours
(tints), lights, an outline and backgrounds (the avatar again behind it, as halftone dots ...). Items, other avatars (a mini model on a head) and soundboard clips can be glued
to a spot on a model - a named pin point - and then move with that part of the art.

The server holds what has to survive an OBS reload (settings, plus the "sticky" live state: held
parameters, part opacities and colours, expressions, emotion, gaze, light, outline, background, items) and relays
everything else to the renderers.
"""

from __future__ import annotations

import asyncio
import base64
import itertools
import json
import os
import random
import re
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from hexcast_core import paths
try:
    from hexcast_core.sockets import send as ws_send          # Hexcast 2.3+: gives up on a client that stopped reading
except ImportError:                                          # an older Hexcast: a plain send, as before
    async def ws_send(ws, data):
        await (ws.send_bytes(data) if isinstance(data, bytes) else ws.send_text(data))
from hexcast_core.api import ApiError, check_same_origin
from hexcast_core.staticfiles import RevalidatingStaticFiles

from . import capture, library, runtime, spout

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
CONFIG_PATH = paths.CONFIG_DIR / "avatar.json"
_NOCACHE = {"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"}
STATIC_URL = "/plugins/avatar/static"          # set by attach() from the plugin host
APP = None                                      # the FastAPI app (attach), for the control socket's REST calls

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

# An overlay is one OBS browser source: a stage of its own holding some of the avatars. `main` is
# always there (the plain /avatar/overlay URL); it cannot be deleted, so an avatar always has a home.
DEFAULT_OVERLAY = "main"
MAX_OVERLAYS = 12

# The inputs of the built-in "virtual tracker" - VTube Studio's own names, so a model's VTS
# parameter setup works as it is. A key of a `params` command that is one of these - or the input of
# one of the model's own mappings, a VTube Studio custom parameter (custom_inputs) - sets that input
# (before the model's mappings); any other key is a Live2D parameter id.
INPUTS = [
    "FaceAngleX", "FaceAngleY", "FaceAngleZ", "FacePositionX", "FacePositionY", "FacePositionZ",
    "EyeOpenLeft", "EyeOpenRight", "EyeLeftX", "EyeLeftY", "EyeRightX", "EyeRightY",
    "Brows", "BrowLeftY", "BrowRightY", "MouthSmile", "MouthOpen", "MouthX", "CheekPuff", "TongueOut",
    "VoiceA", "VoiceI", "VoiceU", "VoiceE", "VoiceO", "VoiceSilence", "VoiceVolume", "VoiceFrequency",
    "VoiceVolumePlusMouthOpen", "VoiceFrequencyPlusMouthSmile",
]

# Face controls: a simpler way to steer a face than inputs, relative to the model's own neutral
# pose (so they look right on any model). Emotions are named sets of them.
FACE = {"smile": (-1, 1), "brows": (-1, 1), "eyes": (0, 1.6), "mouth_open": (0, 1), "cheek": (0, 1),
        "mouth_x": (-1, 1), "tilt": (-1, 1), "wink_left": (0, 1), "wink_right": (0, 1)}

DEFAULT_EMOTIONS: dict[str, dict] = {
    "neutral": {"face": {}},
    "happy": {"face": {"smile": 1.0, "brows": 0.3, "eyes": 0.85}},
    "sad": {"face": {"smile": -0.7, "brows": -0.6, "eyes": 0.75}},
    "angry": {"face": {"smile": -0.45, "brows": -1.0, "eyes": 0.95}},
    "surprised": {"face": {"brows": 1.0, "eyes": 1.3, "mouth_open": 0.35}},
    "smug": {"face": {"smile": 0.6, "brows": 0.25, "eyes": 0.62, "tilt": 0.35}},
    "sleepy": {"face": {"eyes": 0.3, "brows": -0.3, "smile": 0.05}},
    "thinking": {"face": {"brows": 0.45, "smile": -0.1, "mouth_x": 0.5, "tilt": -0.3}},
    "embarrassed": {"face": {"smile": 0.35, "brows": -0.2, "eyes": 0.7, "cheek": 0.8}},
}
# expression names that suggest an emotion (filled in when an avatar is created)
EMOTION_WORDS = {
    "happy": ["happy", "smile", "joy", "glad", "laugh"], "sad": ["sad", "cry", "tear", "sorrow"],
    "angry": ["angry", "anger", "mad", "rage", "annoyed"], "surprised": ["surprise", "shock", "shocked", "gasp"],
    "smug": ["smug"], "sleepy": ["sleep", "tired"], "thinking": ["think", "hmm"],
    "embarrassed": ["blush", "embarrass", "shy"],
}
GESTURES = ["nod", "shake", "tilt", "bounce", "lean_left", "lean_right", "look_away", "double_nod"]

AVATAR_DEFAULTS: dict[str, Any] = {
    "name": "", "model": "", "visible": True, "locked": False, "overlay": DEFAULT_OVERLAY,
    # kept loaded while hidden (it appears at once when shown); off: a hidden avatar's model is let go of a minute after it
    # was hidden and loaded again when it is shown (see Stage._residency in avatar_engine.js)
    "keep_loaded": False,
    # placement on the 1920x1080 stage: the model's centre at x/y (% of the stage); scale 1 = the
    # model's full height fills the stage height
    "x": 50.0, "y": 55.0, "scale": 1.0, "rotation": 0.0, "flip": False,
    "idle": {"blink": True, "breath": True, "sway": 50, "gaze": 50, "speech_motion": 50,
             "physics": True, "fps": 60, "idle_motion": True},
    "mouth": {"lipsync": True, "source": "speech", "device": "", "gain": 1.0, "cutoff": 0.08,
              "vowels": True, "smoothing": 45, "delay_ms": 60, "open": 1.0, "calibration": None},
    "emotions": {},
    # an expression switched on fades out the ones that were on (Cubism's way) - false stacks them, the way VTube Studio does;
    # what `expression` / `emotion` do when the call does not say (`only`). Avatars from before the setting stack (load_config)
    "replace_expressions": True,
    "items": [],
    # the avatar's own colours (see norm_look): {"all": spec, "parts": {id: spec}, "meshes": {id: spec}}
    "colors": {},
    # glued to another avatar on the same overlay (see norm_attach), or None
    "attach": None,
    # any number of lights (see norm_light): {"enabled", "ambient", "ambient_amount", "lights": [{name, kind, ...}]}
    "light": {"enabled": False, "ambient": "#ffffff", "ambient_amount": 0.0, "lights": None},
    # a line around the art (see norm_outline): width and blur in stage pixels (the 1920x1080 overlay)
    "outline": {"enabled": False, "color": "#ffffff", "width": 6.0, "blur": 0.0, "opacity": 1.0},
    # named backgrounds drawn behind every avatar of the overlay (see norm_backgrounds); `background` is the one that is on
    "backgrounds": [],
    "background": "",
    # things thrown at the avatar (the `throw` command; see norm_throw): what a throw that says nothing else uses
    "throw": {"items": [], "size": 0.4, "force": 1.0, "speed": 1.0, "from": "sides", "at": "", "sound": "", "flinch": True},
}

THROW_FROM = ["sides", "left", "right", "top", "random"]
MAX_THROW = 60                                  # things in one throw

STAGE_DEFAULTS = {"fps": 60, "quality": "high", "show_fps": False}

# Spout output (Shoost, VTube Studio's background ...): per overlay, and the browser that draws it (empty: the one found)
SPOUT_DEFAULTS: dict[str, Any] = {"browser": "", "overlays": {}}

DEFAULT_CONFIG: dict[str, Any] = {"avatars": [], "overlays": [DEFAULT_OVERLAY], "stage": STAGE_DEFAULTS, "spout": SPOUT_DEFAULTS}


# --------------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------------

def _num(v, lo: float, hi: float, d: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return d
    if f != f:                                   # NaN
        return d
    return max(lo, min(hi, f))


def _color(v, d: str) -> str:
    s = str(v or "").strip()
    return s if re.fullmatch(r"#[0-9a-fA-F]{6}", s) else d


def _tint(v) -> str | None:
    """A colour a bot sends - #rrggbb, #rgb or rrggbb, any case - as #rrggbb, or None if it is not one."""
    s = str(v or "").strip().lower().lstrip("#")
    if re.fullmatch(r"[0-9a-f]{3}", s):
        s = "".join(ch * 2 for ch in s)
    return "#" + s if re.fullmatch(r"[0-9a-f]{6}", s) else None


def _deep_merge(base: dict, override: dict) -> dict:
    out = json.loads(json.dumps(base))
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class CommandError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message, self.status = message, status


def _err(exc) -> JSONResponse:
    return JSONResponse({"ok": False, "error": exc.message}, status_code=exc.status)


# --------------------------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------------------------

def _norm_face(d: Any) -> dict:
    out = {}
    if isinstance(d, dict):
        for k, (lo, hi) in FACE.items():
            if k in d and d[k] is not None:
                out[k] = round(_num(d[k], lo, hi, 0), 3)
    return out


def _norm_emotions(d: Any) -> dict:
    out = {}
    if isinstance(d, dict):
        for name, e in list(d.items())[:60]:
            key = str(name or "").strip().lower()[:32]
            if not key or not isinstance(e, dict):
                continue
            out[key] = {"face": _norm_face(e.get("face")),
                        "expressions": [str(x)[:80] for x in (e.get("expressions") or []) if str(x).strip()][:8],
                        "motion": str(e.get("motion") or "")[:80]}
    return out


LOOK_KINDS = {"parts": 512, "meshes": 4096}          # what a look can name besides `all`, and how many of each


def _norm_spec(d: Any, nulls: bool = False, strict: bool = False, what: str = "") -> dict:
    """What one target (the whole model, a part, an art mesh) looks like: `multiply` (#rrggbb, darkens / tints),
    `overlay` (#rrggbb - VTube Studio's screen colour, lightens) and `alpha` (0 invisible .. 1) - each optional.
    A bare colour is a `multiply`; `hidden: true` is `alpha: 0`. With `nulls`, None takes a field away (a live
    change); `strict` makes a value that is no colour / number an error instead of leaving it out."""
    if isinstance(d, str):
        d = {"multiply": d}
    if d is None and nulls:
        return {"multiply": None, "overlay": None, "alpha": None}
    out: dict = {}
    if not isinstance(d, dict):
        return out
    for key, names in (("multiply", ("multiply", "color", "colour")), ("overlay", ("overlay", "screen"))):
        name = next((n for n in names if n in d), None)
        if name is None:
            continue
        v = d[name]
        if v is None or v == "":
            if nulls:
                out[key] = None
        elif _tint(v):
            out[key] = _tint(v)
        elif strict:
            raise CommandError(f"{what}: {key} {v!r} is not a colour (use #rrggbb)")
    if "alpha" in d:
        v = d["alpha"]
        if v is None or v == "":
            if nulls:
                out["alpha"] = None
        else:
            try:
                f = float(v)
            except (TypeError, ValueError):
                f = float("nan")
            if f == f:
                out["alpha"] = round(max(0.0, min(1.0, f)), 3)
            elif strict:
                raise CommandError(f"{what}: alpha {v!r} is not a number (0 invisible .. 1)")
    elif "hidden" in d and d["hidden"] is not None:
        out["alpha"] = 0.0 if d["hidden"] else 1.0
    return out


def norm_look(d: Any, nulls: bool = False, strict: bool = False) -> dict:
    """A look: {"all": spec, "parts": {part id: spec}, "meshes": {art mesh id: spec}} - what the saved colours of an
    avatar, a model's colour presets and the live `colors` command are made of. Empty specs are left out."""
    out: dict = {}
    if not isinstance(d, dict):
        return out
    spec = _norm_spec(d.get("all"), nulls, strict, "all") if "all" in d else {}
    if spec:
        out["all"] = spec
    for kind, limit in LOOK_KINDS.items():
        raw = d.get(kind)
        if isinstance(raw, list) and nulls:                  # a release: ["PartHair", ...]
            raw = {str(k): None for k in raw}
        if not isinstance(raw, dict):
            continue
        table = {}
        for k, v in list(raw.items())[:limit]:
            key = str(k or "").strip()[:120]
            spec = _norm_spec(v, nulls, strict, f"{kind[:-1]} {key}") if key else {}
            if spec:
                table[key] = spec
        if table:
            out[kind] = table
    return out


def look_targets(look: dict):
    """(kind, id, spec) for every target a look names; kind is `all`, `parts` or `meshes` (`all` has no id)."""
    if look.get("all"):
        yield "all", "", look["all"]
    for kind in LOOK_KINDS:
        for k, spec in (look.get(kind) or {}).items():
            yield kind, k, spec


def merge_look(base: dict, patch: dict) -> dict:
    """`patch` over `base`, field by field (None takes a field away); targets left empty go."""
    out = json.loads(json.dumps(base or {}))
    for kind, k, spec in look_targets(patch):
        tbl, key = (out, "all") if kind == "all" else (out.setdefault(kind, {}), k)
        cur = {f: v for f, v in {**(tbl.get(key) or {}), **spec}.items() if v is not None}
        if cur:
            tbl[key] = cur
        else:
            tbl.pop(key, None)
    return {k: v for k, v in out.items() if v}


def _norm_pin(pin: Any) -> dict | None:
    """A spot on a model's art, glued to the art mesh triangle under it (a PNGtuber: to the layer under it, as a point in
    the layer's own pixels), so it moves with that part: {mesh, tri, bary, angle0, follow_angle}. Or None."""
    if not isinstance(pin, dict) or not pin.get("mesh"):
        return None
    tri = [int(_num(v, 0, 1e6, 0)) for v in (pin.get("tri") or [])][:3]
    span = 1e5 if str(pin["mesh"]).startswith("layer:") else 2           # layer pins: a point in pixels
    bary = [float(_num(v, -span, span, 0)) for v in (pin.get("bary") or [])][:3]
    if len(tri) != 3 or len(bary) != 3:
        return None
    return {"mesh": str(pin["mesh"])[:120], "tri": tri, "bary": bary,
            "angle0": float(_num(pin.get("angle0"), -10, 10, 0)), "follow_angle": bool(pin.get("follow_angle", True))}


def _anchor_name(v: Any) -> str:
    """The name of a pin point: up to 40 characters, no surrounding space (matched without regard to case)."""
    return re.sub(r"\s+", " ", str(v or "")).strip()[:40]


def _norm_item(it: Any) -> dict | None:
    if not isinstance(it, dict) or not it.get("item"):
        return None
    gap = _anchor_name(it.get("gap")) if it.get("layer") == "between" else ""
    return {
        "id": str(it.get("id") or uuid.uuid4().hex[:8])[:16],
        "item": library.slug(str(it["item"]), "item"),
        "x": _num(it.get("x"), -50, 150, 50), "y": _num(it.get("y"), -50, 150, 30),
        "scale": _num(it.get("scale"), 0.02, 20, 1), "rotation": _num(it.get("rotation"), -360, 360, 0),
        "flip": bool(it.get("flip")), "opacity": _num(it.get("opacity"), 0, 1, 1),
        "layer": "back" if it.get("layer") == "back" else "between" if gap else "front", "gap": gap,
        "order": int(_num(it.get("order"), -30, 30, 0)),
        "fps": _num(it.get("fps"), 1, 60, 12), "visible": bool(it.get("visible", True)), "pin": _norm_pin(it.get("pin")),
        "anchor": _anchor_name(it.get("anchor")), "locked": bool(it.get("locked")),
    }


def norm_throw(d: Any) -> dict:
    """An avatar's throw settings: `items` (ids of the item library - one is picked for each thing thrown), `size` (1 = a
    quarter of the stage's height, like an item), `force` (how hard a hit knocks the head; 0 = not at all), `speed`,
    `from` (THROW_FROM), `at` (a pin point of the model; empty = the head), `sound` (a Soundboard clip played at each
    hit) and `flinch` (the eyes shut for a moment)."""
    d = d if isinstance(d, dict) else {}
    items = d.get("items")
    ids = []
    for i in (items if isinstance(items, list) else []):
        s = library.slug(str(i), "")
        if s and s not in ids and len(ids) < 40:
            ids.append(s)
    src = str(d.get("from") or "")
    return {"items": ids, "size": _num(d.get("size"), 0.03, 4, 0.4), "force": _num(d.get("force"), 0, 3, 1),
            "speed": _num(d.get("speed"), 0.2, 4, 1), "from": src if src in THROW_FROM else "sides",
            "at": _anchor_name(d.get("at")), "sound": str(d.get("sound") or "").strip()[:120],
            "flinch": bool(d.get("flinch", True))}


def norm_attach(d: Any, own: str = "") -> dict | None:
    """Where an avatar is glued to another avatar on the same overlay (a mini model on a head), or None for free-standing:
    {to, anchor, pin, x, y, dx, dy, layer, follow_angle, mirror}. It rides the parent's pin point (a named `anchor` of the
    parent's model, else the raw `pin`, else the spot x/y - % of the parent's box); its own centre sits dx/dy (% of its own
    box) from there, and its own scale / rotation / flip apply on top of the parent's."""
    if not isinstance(d, dict):
        return None
    to = str(d.get("to") or "").strip().lower()
    if not NAME_RE.match(to) or to == own:
        return None
    return {"to": to, "anchor": _anchor_name(d.get("anchor")), "pin": _norm_pin(d.get("pin")),
            "x": _num(d.get("x"), -100, 200, 50), "y": _num(d.get("y"), -100, 200, 20),
            "dx": _num(d.get("dx"), -300, 300, 0), "dy": _num(d.get("dy"), -300, 300, 0),
            "layer": "back" if d.get("layer") == "back" else "front",
            "follow_angle": bool(d.get("follow_angle", True)), "mirror": bool(d.get("mirror"))}


def norm_avatar(d: dict, existing: dict | None = None) -> dict:
    a = _deep_merge(AVATAR_DEFAULTS, existing or {})
    a = _deep_merge(a, {k: v for k, v in (d or {}).items() if k not in ("emotions", "items", "colors", "attach", "light", "backgrounds")})
    home = str(a.get("overlay") or "").strip().lower()
    out = {
        "name": str(a.get("name") or ""), "model": library.slug(str(a.get("model") or ""), "") if a.get("model") else "",
        "visible": bool(a.get("visible", True)), "locked": bool(a.get("locked")), "keep_loaded": bool(a.get("keep_loaded")),
        "overlay": home if NAME_RE.match(home) else DEFAULT_OVERLAY,
        "x": _num(a.get("x"), -100, 200, 50), "y": _num(a.get("y"), -100, 200, 55),
        "scale": _num(a.get("scale"), 0.02, 20, 1), "rotation": _num(a.get("rotation"), -360, 360, 0),
        "flip": bool(a.get("flip")),
        "replace_expressions": bool(a.get("replace_expressions", True)),
    }
    i = a.get("idle") or {}
    out["idle"] = {"blink": bool(i.get("blink", True)), "breath": bool(i.get("breath", True)),
                   "sway": _num(i.get("sway"), 0, 100, 50), "gaze": _num(i.get("gaze"), 0, 100, 50),
                   "speech_motion": _num(i.get("speech_motion"), 0, 100, 50),
                   "physics": bool(i.get("physics", True)), "fps": int(_num(i.get("fps"), 5, 120, 60)),
                   "idle_motion": bool(i.get("idle_motion", True))}
    m = a.get("mouth") or {}
    src = m.get("source")
    cal = m.get("calibration")
    out["mouth"] = {"lipsync": bool(m.get("lipsync", True)),
                    "source": src if src in ("speech", "device", "none") else "speech",
                    "device": str(m.get("device") or "")[:200],
                    "gain": _num(m.get("gain"), 0.05, 20, 1), "cutoff": _num(m.get("cutoff"), 0, 0.9, 0.08),
                    "vowels": bool(m.get("vowels", True)), "smoothing": _num(m.get("smoothing"), 0, 100, 45),
                    "delay_ms": int(_num(m.get("delay_ms"), 0, 400, 60)), "open": _num(m.get("open"), 0.1, 2, 1),
                    "calibration": cal if isinstance(cal, dict) and len(json.dumps(cal)) < 20000 else None}
    emo = d.get("emotions") if d and "emotions" in d else (existing or {}).get("emotions")
    out["emotions"] = _norm_emotions(emo if emo is not None else {})
    items = d.get("items") if d and "items" in d else (existing or {}).get("items")
    out["items"] = [x for x in (_norm_item(it) for it in (items or [])[:60]) if x]
    cols = d.get("colors") if d and "colors" in d else (existing or {}).get("colors")      # replaced as a whole, like emotions
    out["colors"] = norm_look(cols)
    att = d.get("attach") if d and "attach" in d else (existing or {}).get("attach")      # replaced as a whole, too
    out["attach"] = norm_attach(att, out["name"])
    # light: the saved one with what is sent on top, key by key (its `lights` list is replaced as a whole)
    lt_old, lt_new = (existing or {}).get("light"), (d or {}).get("light")
    out["light"] = norm_light({**(lt_old if isinstance(lt_old, dict) else {}), **(lt_new if isinstance(lt_new, dict) else {})})
    out["outline"] = norm_outline(a.get("outline"))
    bgs = d.get("backgrounds") if d and "backgrounds" in d else (existing or {}).get("backgrounds")
    out["backgrounds"] = norm_backgrounds(bgs)
    out["background"] = _background_name(out["backgrounds"], a.get("background"))
    out["throw"] = norm_throw(a.get("throw"))
    return out


LIGHT_PRESETS = ["none", "pulse", "flicker", "fire", "police", "rainbow", "strobe", "lightning", "neon"]
# key: a light from a direction over the whole model; rim: a line of light on the edges that face it; spot: a round pool of light
LIGHT_KINDS = ["key", "rim", "spot"]
MAX_LIGHTS = 8
LIGHT_DEFAULTS = {
    "key": {"name": "Key", "color": "#ffd9a8", "intensity": 0.5, "angle": -35.0, "blur": 50.0, "width": 10.0, "x": 50.0, "y": 30.0, "size": 35.0},
    "rim": {"name": "Rim", "color": "#7fb6ff", "intensity": 0.6, "angle": -35.0, "blur": 0.0, "width": 10.0, "x": 50.0, "y": 30.0, "size": 35.0},
    "spot": {"name": "Spot", "color": "#ffffff", "intensity": 0.35, "angle": -90.0, "blur": 60.0, "width": 10.0, "x": 50.0, "y": 30.0, "size": 25.0},
}
# the keys of the light before 1.11 (one key light, one rim light): still taken - from the saved config and from bots
LEGACY_LIGHT_KEYS = ("preset", "color", "intensity", "angle", "rim", "rim_amount", "speed")


def _norm_one_light(d: dict, kind: str | None = None) -> dict:
    kind = kind or (d.get("kind") if d.get("kind") in LIGHT_KINDS else "key")
    df = LIGHT_DEFAULTS[kind]
    return {"name": str(d.get("name") or df["name"]).strip()[:24] or df["name"], "kind": kind, "on": bool(d.get("on", True)),
            "color": _tint(d.get("color")) or df["color"], "intensity": _num(d.get("intensity"), 0, 3, df["intensity"]),
            "angle": _num(d.get("angle"), -180, 180, df["angle"]),
            # blur: how soft the light is (0 hard .. 100); width: how far a rim reaches in (stage pixels)
            "blur": _num(d.get("blur"), 0, 100, df["blur"]), "width": _num(d.get("width"), 1, 80, df["width"]),
            # a spot: where (% of the avatar's box, 0,0 its top left) and how big (its radius, % of the box's height)
            "x": _num(d.get("x"), -50, 150, df["x"]), "y": _num(d.get("y"), -50, 150, df["y"]),
            "size": _num(d.get("size"), 2, 200, df["size"]),
            "preset": d.get("preset") if d.get("preset") in LIGHT_PRESETS else "none", "speed": _num(d.get("speed"), 0.05, 10, 1)}


def _unique_names(rows: list[dict], key: str = "name") -> list[dict]:
    seen: set[str] = set()
    for r in rows:
        base, n, i = r[key], r[key], 2
        while n.lower() in seen:
            n = f"{base[:20]} {i}"
            i += 1
        r[key] = n
        seen.add(n.lower())
    return rows


def _old_rim_preset(preset: str, angle: Any) -> tuple[str, Any]:
    """What the single light's preset did to its rim (before 1.11): fire and flicker left the rim's colour and strength
    alone - fire only moved it below - where a rim light of its own with that preset is fire-coloured / flickers."""
    if preset == "fire":
        return "none", 90
    return ("none" if preset == "flicker" else preset), angle


def _legacy_lights(d: dict) -> list[dict]:
    """The light of an avatar saved before 1.11 - one key light, a rim light on the side it faces - as a list."""
    preset = d.get("preset") if d.get("preset") in LIGHT_PRESETS else "none"
    out = [_norm_one_light({"color": d.get("color"), "intensity": d.get("intensity"), "angle": d.get("angle"),
                            "preset": preset, "speed": d.get("speed")}, "key")]
    rim = _num(d.get("rim_amount"), 0, 2, 0)
    if rim > 0 or preset in ("police", "neon", "lightning"):        # (those presets lit the rim even when it was 0)
        rim_preset, rim_angle = _old_rim_preset(preset, d.get("angle"))
        out.append(_norm_one_light({"color": d.get("rim"), "intensity": rim, "angle": rim_angle, "width": 10, "blur": 0,
                                    "preset": rim_preset, "speed": d.get("speed")}, "rim"))
    return out


def _apply_legacy_light(lights: list[dict], d: dict) -> list[dict]:
    """A bot that speaks the old light (`color`, `intensity`, `rim`, `preset` ...) steers the first key light and the first rim
    light (each made if there is none) - `preset` and `speed` every light, `angle` the key and the rim."""
    lights = [dict(x) for x in lights]
    if not lights:
        lights = [_norm_one_light({}, "key")]
    key = next((x for x in lights if x["kind"] == "key"), None)
    if key is None and any(k in d for k in ("color", "intensity")):
        key = _norm_one_light({"angle": d.get("angle")}, "key")
        lights.insert(0, key)
    rim = next((x for x in lights if x["kind"] == "rim"), None)
    if rim is None and any(k in d for k in ("rim", "rim_amount")):
        rim = _norm_one_light({"angle": (key or {}).get("angle", d.get("angle")), "intensity": 0}, "rim")
        lights.append(rim)
    if key is not None:
        if "color" in d:
            key["color"] = _tint(d["color"]) or key["color"]
        if "intensity" in d:
            key["intensity"] = _num(d["intensity"], 0, 3, key["intensity"])
    if rim is not None:
        if "rim" in d:
            rim["color"] = _tint(d["rim"]) or rim["color"]
        if "rim_amount" in d:
            rim["intensity"] = _num(d["rim_amount"], 0, 3, rim["intensity"])
    for x in lights:
        if "angle" in d and x["kind"] in ("key", "rim"):
            x["angle"] = _num(d["angle"], -180, 180, x["angle"])
        if "preset" in d and d["preset"] in LIGHT_PRESETS:
            x["preset"] = d["preset"]
            if x is rim:                           # (the rim does what the single light's preset did to it)
                x["preset"], x["angle"] = _old_rim_preset(d["preset"], x["angle"])
        if "speed" in d:
            x["speed"] = _num(d["speed"], 0.05, 10, x["speed"])
    return lights[:MAX_LIGHTS]


def norm_light(d: Any) -> dict:
    """An avatar's light: `enabled`, an `ambient` tint (`ambient_amount` 0..1) and up to 8 `lights`, each {name, kind (key |
    rim | spot), on, color, intensity, angle (where it comes from: 0 = the right, -90 = above), blur, width, x, y, size,
    preset, speed}. The keys of the old single light are taken too (a config from before 1.11, a bot that sends them)."""
    d = d if isinstance(d, dict) else {}
    raw = d.get("lights")
    if isinstance(raw, list):
        lights = [_norm_one_light(x) for x in raw[:MAX_LIGHTS] if isinstance(x, dict)]
    else:
        lights = _legacy_lights(d)
    if isinstance(raw, list) and any(k in d for k in LEGACY_LIGHT_KEYS):
        lights = _apply_legacy_light(lights, d)
    return {"enabled": bool(d.get("enabled")), "ambient": _tint(d.get("ambient")) or "#ffffff",
            "ambient_amount": _num(d.get("ambient_amount"), 0, 1, 0), "lights": _unique_names(lights)}


def norm_outline(d: Any) -> dict:
    d = d if isinstance(d, dict) else {}
    return {"enabled": bool(d.get("enabled")), "color": _tint(d.get("color")) or "#ffffff",
            "width": _num(d.get("width"), 0, 60, 6), "blur": _num(d.get("blur"), 0, 60, 0), "opacity": _num(d.get("opacity"), 0, 1, 1)}


# a background: drawn behind every avatar of its overlay while it is on - bottom to top: a colour or gradient `fill`, a picture
# from the item library (`image`), a `pattern` of dots or lines over all of it, and an `echo`: the avatar itself again, bigger,
# as dots / lines / a flat shape / a glow, moving with it (in its own colours, or two of yours)
BACKGROUND_STYLES = ["dots", "lines", "solid", "glow"]
PATTERN_KINDS = ["none", "dots", "lines"]
MAX_BACKGROUNDS = 16


def _norm_background(d: dict) -> dict:
    f, im, e, pt = (d.get(k) if isinstance(d.get(k), dict) else {} for k in ("fill", "image", "echo", "pattern"))
    return {
        "name": str(d.get("name") or "Background").strip()[:32] or "Background",
        "fill": {"kind": f.get("kind") if f.get("kind") in ("none", "color", "gradient") else "none",
                 "color": _tint(f.get("color")) or "#1b0f2e", "color2": _tint(f.get("color2")) or "#4a1838",
                 "angle": _num(f.get("angle"), -180, 180, 90), "opacity": _num(f.get("opacity"), 0, 1, 1)},
        "image": {"item": library.slug(str(im.get("item") or ""), "") if im.get("item") else "",
                  "fit": im.get("fit") if im.get("fit") in ("cover", "contain", "stretch") else "cover",
                  "opacity": _num(im.get("opacity"), 0, 1, 1)},
        # dots / lines over the whole overlay: a grid (stage px) at an angle; `dir` is the way the colours (color -> color2) run
        # and the way the dots get smaller (`fade`); `speed` slides the grid along
        "pattern": {"kind": pt.get("kind") if pt.get("kind") in PATTERN_KINDS else "none",
                    "color": _tint(pt.get("color")) or "#ffffff", "color2": _tint(pt.get("color2")) or "#ff5fa2",
                    "size": _num(pt.get("size"), 4, 120, 24), "weight": _num(pt.get("weight"), 0.05, 1, 0.5),
                    "angle": _num(pt.get("angle"), -180, 180, 45), "dir": _num(pt.get("dir"), -180, 180, 90),
                    "fade": _num(pt.get("fade"), 0, 1, 0.7), "opacity": _num(pt.get("opacity"), 0, 1, 0.25),
                    "speed": _num(pt.get("speed"), -200, 200, 0)},
        "echo": {"enabled": bool(e.get("enabled", True)),
                 "style": e.get("style") if e.get("style") in BACKGROUND_STYLES else "dots",
                 "color": _tint(e.get("color")) or "#ff5fa2", "color2": _tint(e.get("color2")) or "#8a5cff",
                 # its size against the avatar's, and how far it sits from the avatar (% of the stage)
                 "scale": _num(e.get("scale"), 0.3, 5, 1.6), "x": _num(e.get("x"), -100, 100, 0), "y": _num(e.get("y"), -100, 100, -4),
                 # dots / lines: the grid (stage pixels) and its angle; shade: dots follow the art's dark parts; fade: smaller to the bottom
                 "size": _num(e.get("size"), 4, 80, 14), "angle": _num(e.get("angle"), -180, 180, 45),
                 "weight": _num(e.get("weight"), 0.1, 1, 0.6),
                 "shade": _num(e.get("shade"), 0, 1, 0), "fade": _num(e.get("fade"), 0, 1, 0.5),
                 "opacity": _num(e.get("opacity"), 0, 1, 0.85), "speed": _num(e.get("speed"), -200, 200, 0),
                 "mirror": bool(e.get("mirror")),
                 # 0: the two colours above; 1: each dot / line in the avatar's own colour where it is
                 "art": _num(e.get("art"), 0, 1, 0)},
    }


def norm_backgrounds(d: Any) -> list[dict]:
    rows = [_norm_background(x) for x in (d if isinstance(d, list) else [])[:MAX_BACKGROUNDS] if isinstance(x, dict)]
    return _unique_names(rows)


def _background_name(bgs: list[dict], name: Any) -> str:
    """The background of that name (any case) as it is spelled in the list, or "" (none)."""
    n = str(name or "").strip().lower()
    return next((b["name"] for b in bgs if b["name"].lower() == n), "")


def norm_stage(d: dict) -> dict:
    s = _deep_merge(STAGE_DEFAULTS, d or {})
    return {"fps": int(_num(s.get("fps"), 10, 144, 60)),
            "quality": s.get("quality") if s.get("quality") in ("low", "medium", "high") else "high",
            "show_fps": bool(s.get("show_fps"))}


def norm_overlays(raw: Any) -> list[str]:
    """The overlay ids: `main` first, then the others as listed (valid, unique, at most MAX_OVERLAYS)."""
    out = [DEFAULT_OVERLAY]
    for o in raw if isinstance(raw, list) else []:
        o = str(o or "").strip().lower()
        if NAME_RE.match(o) and o not in out and len(out) < MAX_OVERLAYS:
            out.append(o)
    return out


def load_config() -> dict:
    raw: dict = {}
    if CONFIG_PATH.exists():
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
    avatars, seen = [], set()
    for a in raw.get("avatars") or []:
        if isinstance(a, dict) and NAME_RE.match(str(a.get("name") or "")) and a["name"] not in seen:
            seen.add(a["name"])
            avatars.append(norm_avatar({}, {"replace_expressions": False, **a}))     # (saved before the setting: they stacked)
    overlays = norm_overlays(raw.get("overlays"))          # a config from before overlays: everything is on `main`
    for a in avatars:
        if a["overlay"] not in overlays:
            a["overlay"] = DEFAULT_OVERLAY
    return {"avatars": avatars, "overlays": overlays, "stage": norm_stage(raw.get("stage") or {}),
            "spout": norm_spout(raw.get("spout"), overlays)}


def norm_spout(d: Any, overlays: list[str]) -> dict:
    """{browser, overlays: {overlay: {enabled, fps, audio}}} - an overlay that is gone loses its entry."""
    d = d if isinstance(d, dict) else {}
    outs = d.get("overlays") if isinstance(d.get("overlays"), dict) else {}
    return {"browser": str(d.get("browser") or "").strip()[:400],
            "overlays": {o: _norm_spout_out(v) for o, v in outs.items() if o in overlays and isinstance(v, dict)}}


def _norm_spout_out(v: dict) -> dict:
    return {"enabled": bool(v.get("enabled")), "fps": 60 if int(_num(v.get("fps"), 1, 60, 30)) > 45 else 30,
            "audio": bool(v.get("audio", True))}


def save_config() -> None:
    paths.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(CONFIG, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, CONFIG_PATH)


CONFIG: dict = load_config()


def avatar(name: str) -> dict:
    for a in CONFIG["avatars"]:
        if a["name"] == name:
            return a
    raise CommandError(f"no avatar named {name!r} (avatars: {', '.join(x['name'] for x in CONFIG['avatars']) or 'none yet'})", 404)


def overlay_of(name: str) -> str | None:
    """The overlay an avatar is on (None: there is no such avatar)."""
    for a in CONFIG["avatars"]:
        if a["name"] == name:
            return a.get("overlay") or DEFAULT_OVERLAY
    return None


def overlay_id(raw: Any) -> str:
    """An overlay that exists (any case); an error that lists the overlays otherwise. Empty is `main`."""
    o = str(raw or "").strip().lower() or DEFAULT_OVERLAY
    if o not in CONFIG["overlays"]:
        raise CommandError(f"no overlay named {o!r} (overlays: {', '.join(CONFIG['overlays'])})", 404)
    return o


def overlay_info(oid: str) -> dict:
    """What a bot or the tab needs to know about an overlay: where its OBS source points, what is on it."""
    return {"id": oid, "path": "/avatar/overlay" if oid == DEFAULT_OVERLAY else f"/avatar/overlay/{oid}",
            "avatars": [a["name"] for a in CONFIG["avatars"] if a["overlay"] == oid],
            "sources": sum(1 for c in HUB.obs() if c.overlay == oid and c.via != "spout")}


# --------------------------------------------------------------------------------------------
# Spout output: an overlay straight into Shoost (or any app that takes Spout) - no OBS
# --------------------------------------------------------------------------------------------

SPOUT: dict[str, spout.Output] = {}          # overlay -> its output (while it is on, or was)
PORT = 4747                                  # where the hidden browser finds Hexcast (the plugin's port; a request corrects it)
HOST = "127.0.0.1"                           # ... and on which address (see _find_host)
INSTANCE = uuid.uuid4().hex                  # this running Hexcast, told apart from another one that answers on the same port


def spout_name(oid: str) -> str:
    """The sender's name, as Shoost lists it."""
    return "Hexcast Avatars" if oid == DEFAULT_OVERLAY else f"Hexcast Avatars - {oid}"


def spout_status(oid: str) -> dict:
    cfg = CONFIG.get("spout", SPOUT_DEFAULTS)["overlays"].get(oid) or _norm_spout_out({})
    out = SPOUT.get(oid)
    st = out.status() if out else {"state": "off", "error": "", "fps": 0, "frames": 0, "size": [0, 0], "browser": ""}
    return {**cfg, "name": spout_name(oid), "state": st["state"] if cfg["enabled"] else "off", "error": st["error"] if cfg["enabled"] else "",
            "engine": st.get("engine", "browser"),
            "fps_now": st["fps"], "frames": st["frames"], "received": st.get("received", 0), "size": st["size"], "browser": st["browser"]}


def _engine_dir() -> str:
    return str(paths.CONFIG_DIR / "avatar_electron")


def _spout_url(oid: str, cfg: dict, engine: bool = False) -> str:
    path = "/avatar/overlay" if oid == DEFAULT_OVERLAY else f"/avatar/overlay/{quote(oid)}"
    if engine:                                    # the fast engine shows the page as it is (and takes its frames itself)
        return f"http://{HOST}:{PORT}{path}?via=spout" + ("" if cfg["audio"] else "&audio=0")
    return f"http://{HOST}:{PORT}{path}?spout=1&fps={cfg['fps']}"


async def _is_us(host: str) -> bool:
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=1) as client:
            return (await client.get(f"http://{host}:{PORT}/avatar/api/instance")).json().get("id") == INSTANCE
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


async def _find_host() -> None:
    """The address the hidden browser opens. Another program can hold 127.0.0.1 on our port while Hexcast listens on every address:
    VS Code forwarding the Hexcast of another PC does, and the picture was that PC's. All of 127.x is this PC and such a program takes
    127.0.0.1 only, so 127.0.0.2 is asked first - and used when it is this very Hexcast that answers."""
    global HOST
    HOST = "127.0.0.2" if await _is_us("127.0.0.2") else "127.0.0.1"


async def sync_spout() -> None:
    """Start the outputs that are switched on, stop the others (and one whose settings changed starts again)."""
    if not spout.AVAILABLE:
        return
    if any(o["enabled"] for o in CONFIG.get("spout", SPOUT_DEFAULTS)["overlays"].values()):
        await _find_host()
    conf = CONFIG.get("spout", SPOUT_DEFAULTS)
    for oid in list(SPOUT):
        want = conf["overlays"].get(oid)
        out = SPOUT[oid]
        if not want or not want["enabled"] or (out.enabled and (out.fps, out.audio, getattr(out, "_url", "")) != (want["fps"], want["audio"], _spout_url(oid, want))):
            await out.stop()
            if not want or not want["enabled"]:
                SPOUT.pop(oid, None)
    for oid, want in conf["overlays"].items():
        if not want["enabled"] or oid not in CONFIG["overlays"]:
            continue
        out = SPOUT.get(oid) or SPOUT.setdefault(oid, spout.Output(oid, spout_name(oid)))
        if not out.enabled:
            out.fps, out.audio = want["fps"], want["audio"]
            out._url = _spout_url(oid, want)
            out.start(out._url, str(paths.CONFIG_DIR / "avatar_spout" / oid), conf["browser"], _engine_dir(), _spout_url(oid, want, True))


async def stop_spout() -> None:
    for out in list(SPOUT.values()):
        await out.stop()
    SPOUT.clear()


def _note_port(scope_server) -> None:
    global PORT
    try:
        if scope_server and int(scope_server[1]) > 0:
            PORT = int(scope_server[1])
    except (TypeError, ValueError, IndexError):
        pass


def _targets(name: str) -> list[str]:
    """`*` (or `all`) addresses every avatar."""
    if name in ("*", "all"):
        return [a["name"] for a in CONFIG["avatars"]]
    return [avatar(name)["name"]]


def _model_type(a: dict) -> str:
    if not a.get("model"):
        return ""
    try:
        return library.model_meta(a["model"]).get("type", "live2d")
    except library.LibraryError:
        return ""


def _expression_names(a: dict, names: list[str]) -> list[str]:
    """The model's own spelling of each expression name (any case); an unknown one is an error that
    lists what the model has. Without a model to check against, the names pass as they are."""
    if not a.get("model") or not names:
        return names
    try:
        have = [e["name"] for e in library.model_meta(a["model"]).get("expressions", [])]
    except library.LibraryError:
        return names
    by_lower = {h.lower(): h for h in have}
    out, missing = [], []
    for n in names:
        real = n if n in have else by_lower.get(n.lower())
        if real is None:
            missing.append(n)
        elif real not in out:
            out.append(real)
    if missing:
        what = "state" if _model_type(a) == "png" else "expression"
        raise CommandError(f"{a['name']}'s model has no {what} {', '.join(map(repr, missing))} "
                           f"(it has: {', '.join(have) or 'none'})")
    return out


def _png_pictures(a: dict) -> set[str]:
    """A PNGtuber's expression pictures (what `expression` shows over its state, as opposed to its states)."""
    try:
        return set(library.model_meta(a["model"]).get("expression_pictures") or []) if a.get("model") else set()
    except library.LibraryError:
        return set()


def _emotion_forget(st: dict, names=None) -> None:
    """An expression switched on or off by itself is no longer the emotion's: the emotion's record (what a renderer that joins
    late is told, and what the next emotion switches off) lets go of it - `names` None lets go of all of them."""
    emo = st["emotion"]
    if emo and emo.get("expressions"):
        emo["expressions"] = [] if names is None else [n for n in emo["expressions"] if n not in names]


def _look_key(kind: str, ident: str) -> str:
    return "all" if kind == "all" else f"{kind}:{ident}"


def _check_look_ids(a: dict, look: dict) -> None:
    """A part or art mesh the model does not have is an error that names it. (Checked once the model has been
    drawn - that is when Hexcast learns its parts and meshes - and a PNGtuber's layers are `parts`.)"""
    if not a.get("model"):
        return
    if _model_type(a) == "png" and look.get("meshes"):
        raise CommandError(f"{a['name']} is a PNGtuber - it has no art meshes; its layers are `parts` (ids: GET /avatar/api/avatars/{a['name']}/info)")
    info = model_info(a["model"])
    have = {"parts": {p.get("id") for p in info.get("parts", [])}, "meshes": set(info.get("drawables", []))}
    for kind in LOOK_KINDS:
        missing = [k for k in (look.get(kind) or {}) if have[kind] and k not in have[kind]]
        if missing:
            raise CommandError(f"{a['name']}'s model has no {kind[:-1]} {', '.join(map(repr, missing))} "
                               f"(ids: GET /avatar/api/avatars/{a['name']}/info)")


_PRESET_SEQ = itertools.count(1)                  # the order colour presets were switched on in (a later one is drawn over an earlier)


def _color_presets_of(a: dict) -> dict:
    if not a.get("model"):
        return {}
    try:
        return library.color_presets(a["model"])
    except library.LibraryError:
        return {}


def _default_look(mid: str) -> dict:
    """What an avatar starts in when it loads the model: the colours of its default preset, if it has one."""
    if not mid:
        return {}
    try:
        return norm_look(library.color_presets(mid).get(library.color_default(mid)))
    except library.LibraryError:
        return {}


def _preset_names(a: dict, table: dict, names: list[str]) -> list[str]:
    """The model's own spelling of each colour preset name (any case); an unknown one is an error that lists them."""
    by_lower = {k.lower(): k for k in table}
    out, missing = [], []
    for n in names:
        real = n if n in table else by_lower.get(n.lower())
        if real is None:
            missing.append(n)
        elif real not in out:
            out.append(real)
    if missing:
        have = ", ".join(sorted(table, key=str.lower)) or "none yet - save one on the Colors tab"
        raise CommandError(f"{a['name']}'s model has no colour preset {', '.join(map(repr, missing))} (it has: {have})")
    return out


def _anchors_of(mid: str) -> dict:
    if not mid:
        return {}
    try:
        return library.anchors(mid)
    except library.LibraryError:
        return {}


def _anchor_real(table: dict, name: str) -> str | None:
    """The model's own spelling of a pin point's name (any case), or None."""
    name = _anchor_name(name)
    return name if name in table else next((k for k in table if k.lower() == name.lower()), None)


def _check_anchor(a: dict, name: str) -> str:
    """A pin point of avatar `a`'s model, by name (any case); an error that lists them otherwise."""
    if not name:
        return ""
    table = _anchors_of(a.get("model") or "")
    real = _anchor_real(table, name)
    if real is None:
        have = ", ".join(sorted(table, key=str.lower)) or "none yet - make one on the Avatars tab (Items > Pin points)"
        raise CommandError(f"{a['name']}'s model has no pin point {name!r} (it has: {have})", 404)
    return real


def _check_gap(a: dict, cmd: dict) -> dict:
    """An item call with its `layer` and `gap` made to agree: naming a gap of the model puts the item in it (`layer` is then
    "between"), "front" and "back" take it out. An unknown gap is an error that lists the ones the model has."""
    if cmd.get("layer") in ("front", "back"):
        return {**cmd, "gap": ""}
    gap = _anchor_name(cmd.get("gap"))
    if not gap and cmd.get("layer") != "between":
        return cmd
    try:
        have = library.gaps(a["model"]) if a.get("model") else []
    except library.LibraryError:
        have = []
    if not have:
        raise CommandError(f"{a['name']}'s model has no gaps between its layers to put an item in (a procedural avatar's "
                           "renderer can offer them) - use layer 'front' or 'back'", 404)
    real = _anchor_real(have, gap) if gap else None
    if real is None:
        raise CommandError((f"{a['name']}'s model has no gap {gap!r}" if gap else "say which `gap` it goes in")
                           + f" (it has: {', '.join(have)})", 404 if gap else 400)
    return {**cmd, "layer": "between", "gap": real}


def _mount_chain(name: str, to: str) -> list[str]:
    """The avatars `name` would hang from if it were glued to `to`: to, what `to` hangs from ... (stops at a loop or after 8)."""
    chain: list[str] = []
    cur = to
    while cur and cur not in chain and len(chain) < 8:
        chain.append(cur)
        nxt = next((x for x in CONFIG["avatars"] if x["name"] == cur), None)
        cur = ((nxt or {}).get("attach") or {}).get("to") or ""
        if cur == name:
            chain.append(name)
            break
    return chain


def check_attach(name: str, att: dict | None) -> dict | None:
    """The attach an avatar is about to get, checked: the parent exists, it is another avatar, the pin point exists on the
    parent's model and the glue would not make a loop (A on B on A). Returns it normalised, with the pin point's own spelling."""
    if att is None:
        return None
    if att["to"] == name:
        raise CommandError("an avatar cannot be glued to itself")
    parent = avatar(att["to"])
    if name in _mount_chain(name, parent["name"]):
        raise CommandError(f"{name} cannot hang from {parent['name']}: {parent['name']} already hangs from {name} (that is a loop)")
    if len(_mount_chain(name, parent["name"])) > 4:
        raise CommandError("avatars can hang from each other up to 4 deep")
    if att["anchor"] and parent.get("model"):
        att = {**att, "anchor": _check_anchor(parent, att["anchor"])}
    return att


def suggest_emotions(model_id: str) -> dict:
    """An emotion -> expression table guessed from the model's expression names."""
    try:
        exprs = [e["name"] for e in library.model_meta(model_id).get("expressions", [])]
    except library.LibraryError:
        exprs = []
    out = {}
    for emo, base in DEFAULT_EMOTIONS.items():
        hits = [x for x in exprs if any(w in x.lower() for w in EMOTION_WORDS.get(emo, []))]
        out[emo] = {"face": dict(base["face"]), "expressions": hits[:1], "motion": ""}
    return out


# --------------------------------------------------------------------------------------------
# live state: what a renderer that (re)connects must be told
# --------------------------------------------------------------------------------------------

# LIVE[name] = {"params": {key: cmd}, "expressions": {name: until}, "emotion": cmd | None,
#               "face": cmd | None, "look": cmd | None, "light": dict | None, "transform": dict | None,
#               "outline": dict | None, "background": {"name": str} | None}    (None: the saved setting)
LIVE: dict[str, dict] = {}


def _live(name: str) -> dict:
    return LIVE.setdefault(name, {"params": {}, "parts": {}, "colors": {}, "color_presets": {}, "expressions": {},
                                  "emotion": None, "face": None, "look": None, "light": None, "transform": None,
                                  "visible": None, "outline": None, "background": None})


def _expired(until: float | None, now: float) -> bool:
    return bool(until) and until <= now


def live_snapshot() -> dict:
    now = time.time()
    out = {}
    for name, st in LIVE.items():
        st["params"] = {k: c for k, c in st["params"].items() if not _expired(c.get("until"), now)}
        st["parts"] = {k: c for k, c in st.setdefault("parts", {}).items() if not _expired(c.get("until"), now)}
        for key in ("colors", "color_presets"):
            st[key] = {k: c for k, c in st.setdefault(key, {}).items() if not _expired(c.get("until"), now)}
        st["expressions"] = {k: u for k, u in st["expressions"].items() if not _expired(u, now)}
        for key in ("emotion", "face", "look"):
            if st[key] and _expired(st[key].get("until"), now):
                st[key] = None
        out[name] = st
    return out


# --------------------------------------------------------------------------------------------
# speech: audio a bot hands over, played (and lip-synced) by the overlay
# --------------------------------------------------------------------------------------------

SPEECH: dict[str, dict] = {}
SPEECH_MAX_BYTES = 60 * 1024 * 1024        # one clip
SPEECH_KEEP_BYTES = 300 * 1024 * 1024      # all clips held at once
SPEECH_TTL = 20 * 60
AUDIO_TYPES = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".oga": "audio/ogg",
               ".opus": "audio/ogg", ".webm": "audio/webm", ".m4a": "audio/mp4", ".aac": "audio/aac",
               ".flac": "audio/flac"}
WAITERS: dict[str, asyncio.Future] = {}


def _sniff(data: bytes) -> str:
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav"
    if data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "audio/mpeg"
    if data[:4] == b"OggS":
        return "audio/ogg"
    if data[:4] == b"fLaC":
        return "audio/flac"
    if data[:4] == b"\x1aE\xdf\xa3":
        return "audio/webm"
    if data[4:8] == b"ftyp":
        return "audio/mp4"
    return "application/octet-stream"


def _prune_speech() -> None:
    now = time.time()
    for sid in [s for s, v in SPEECH.items() if now - v["at"] > SPEECH_TTL]:
        SPEECH.pop(sid, None)
    total = sum(len(v["data"]) for v in SPEECH.values())
    for sid in sorted(SPEECH, key=lambda s: SPEECH[s]["at"]):
        if total <= SPEECH_KEEP_BYTES:
            break
        total -= len(SPEECH[sid]["data"])
        SPEECH.pop(sid, None)


async def _speech_bytes(request: Request) -> tuple[bytes, str, dict]:
    """The audio of a speak request: a multipart upload (field `audio` or `file`), raw audio as the
    body, or JSON with `url` (fetched by Hexcast, so the overlay never meets CORS) or `audio_b64`."""
    ctype = (request.headers.get("content-type") or "").lower()
    opts: dict = dict(request.query_params)
    if ctype.startswith("multipart/form-data"):
        form = await request.form()
        up = form.get("audio") or form.get("file")
        for k, v in form.items():
            if isinstance(v, str):
                opts[k] = v
        if up is None or isinstance(up, str):
            raise CommandError("send the audio as a file field named 'audio'")
        data = await up.read()
        mime = AUDIO_TYPES.get(Path(up.filename or "").suffix.lower()) or _sniff(data)
        return data, mime, opts
    if ctype.startswith("application/json"):
        try:
            body = await request.json()
        except ValueError:
            raise CommandError("the body is not valid JSON")
        if not isinstance(body, dict):
            raise CommandError("send a JSON object")
        opts.update({k: v for k, v in body.items() if k not in ("audio_b64", "base64")})
        b64 = body.get("audio_b64") or body.get("base64")
        if b64:
            try:
                data = base64.b64decode(str(b64).split(",")[-1], validate=False)
            except ValueError:
                raise CommandError("audio_b64 is not base64")
            return data, _sniff(data), opts
        url = str(body.get("url") or "")
        if not re.match(r"^https?://", url):
            raise CommandError("send `url` (http/https), `audio_b64`, a multipart file or the raw audio")
        try:
            async with httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
                async with c.stream("GET", url) as r:
                    if r.status_code != 200:
                        raise CommandError(f"{url} answered {r.status_code}", 502)
                    chunks, size = [], 0
                    async for chunk in r.aiter_bytes():
                        size += len(chunk)
                        if size > SPEECH_MAX_BYTES:
                            raise CommandError("that audio is bigger than 60 MB", 413)
                        chunks.append(chunk)
                    data = b"".join(chunks)
                    mime = (r.headers.get("content-type") or "").split(";")[0].strip()
        except httpx.HTTPError as exc:
            raise CommandError(f"couldn't fetch {url}: {exc}", 502)
        if not mime.startswith("audio/"):
            mime = _sniff(data)
        return data, mime, opts
    data = await request.body()
    return data, _sniff(data), opts


# --------------------------------------------------------------------------------------------
# websocket hub
# --------------------------------------------------------------------------------------------

class Client:
    def __init__(self, ws: WebSocket, kind: str, role: str = "", only: set[str] | None = None, audio: bool = True,
                 overlay: str | None = None):
        self.ws, self.kind, self.role, self.only, self.audio = ws, kind, role, only, audio
        self.overlay = overlay                    # an OBS source draws one overlay; None (the tab's preview) draws any
        self.via = ""                             # "spout": the hidden browser of a Spout output (an OBS source in every other way)
        self.stats: dict = {}
        self.id = uuid.uuid4().hex[:8]
        self.pcm_busy = False                     # a block of device audio is on its way to this renderer

    def wants(self, name: str) -> bool:
        """Does this renderer draw the avatar? Everything that goes to renderers (commands, speech, the
        audio devices to record) is sent by this - the `?avatar=` filter, then the avatar's overlay."""
        if self.only and name not in self.only:
            return False
        if self.overlay is None:
            return True
        home = overlay_of(name)
        return home is None or home == self.overlay


class Hub:
    def __init__(self) -> None:
        self.clients: set[Client] = set()
        self.captures = capture.Captures()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.pcm_tasks: set[asyncio.Task] = set()     # device audio on its way to renderers (at most one each)

    def of(self, kind: str) -> list[Client]:
        return [c for c in self.clients if c.kind == kind]

    def obs(self) -> list[Client]:
        return [c for c in self.clients if c.kind == "render" and c.role == "obs"]

    async def _send(self, clients, payload: dict | bytes) -> None:
        text = payload if isinstance(payload, bytes) else json.dumps(payload)
        for c in list(clients):
            try:
                await ws_send(c.ws, text)
            except Exception:
                self.clients.discard(c)

    async def renderers(self, payload: dict, avatar_name: str | None = None) -> None:
        await self._send([c for c in self.of("render") if avatar_name is None or c.wants(avatar_name)], payload)

    async def panels(self, payload: dict) -> None:
        await self._send(self.of("panel"), payload)

    async def controls(self, payload: dict) -> None:
        await self._send(self.of("control"), payload)

    async def everyone(self, payload: dict) -> None:
        await self._send(self.clients - set(self.of("control")), payload)

    async def event(self, ev: dict) -> None:
        ev = {"type": "event", "at": time.time(), **ev}
        await self.controls(ev)
        await self.panels(ev)

    def sync_captures(self) -> None:
        """Record exactly the devices an avatar that some renderer shows listens to."""
        if self.loop is None:
            return
        shown = {n for c in self.of("render") for n in [a["name"] for a in CONFIG["avatars"]] if c.wants(n)}
        wanted = {a["mouth"]["device"] for a in CONFIG["avatars"]
                  if a["name"] in shown and a["visible"] and a["mouth"]["lipsync"]
                  and a["mouth"]["source"] == "device" and a["mouth"]["device"]}
        self.captures.sync(wanted, self.loop, self._pcm)

    def _pcm(self, dev: str, pcm: bytes) -> None:
        key = dev.encode("utf-8")[:255]
        frame = bytes([len(key)]) + key + pcm
        users = {a["name"] for a in CONFIG["avatars"] if a["mouth"]["source"] == "device" and a["mouth"]["device"] == dev}
        targets = [c for c in self.of("render") if not c.pcm_busy and any(c.wants(n) for n in users)]
        if self.loop:
            for c in targets:
                c.pcm_busy = True
                task = self.loop.create_task(self._pcm_to(c, frame))
                self.pcm_tasks.add(task)
                task.add_done_callback(self.pcm_tasks.discard)

    async def _pcm_to(self, c: Client, frame: bytes) -> None:
        """One block to one renderer. A renderer still taking the last block skips this one: its mouth stays
        in step with the voice instead of falling behind, and one that stopped reading never piles up sends."""
        try:
            await self._send([c], frame)
        finally:
            c.pcm_busy = False


HUB = Hub()
MODEL_INFO: dict[str, dict] = {}          # what a renderer found inside each model (parameters ...)


def models_payload() -> dict:
    return {m["id"]: m for m in library.list_models()}


def snapshot() -> dict:
    return {"type": "snapshot", "config": CONFIG, "models": models_payload(), "items": library.list_items(),
            "live": live_snapshot(), "time": time.time(), "inputs": INPUTS, "gestures": GESTURES,
            "light_presets": LIGHT_PRESETS, "light_kinds": LIGHT_KINDS, "background_styles": BACKGROUND_STYLES,
            "pattern_kinds": PATTERN_KINDS, "face": list(FACE), "build": build()}


async def broadcast_config() -> None:
    # `live` too: an avatar that appears on an overlay (moved there, or created) starts in the state it is in now
    await HUB.everyone({"type": "config", "config": CONFIG, "live": live_snapshot()})
    HUB.sync_captures()


async def broadcast_library() -> None:
    await HUB.everyone({"type": "library", "models": models_payload(), "items": library.list_items()})


# --------------------------------------------------------------------------------------------
# commands: the one place every API call (REST or the control websocket) goes through
# --------------------------------------------------------------------------------------------

def _until(cmd: dict) -> float | None:
    f = cmd.get("for")
    if f is None or f == "":
        return None
    return time.time() + _num(f, 0, 86400 * 7, 0)


def _clean_params(cmd: dict) -> dict:
    vals = cmd.get("values")
    if not isinstance(vals, dict):
        # also {"id": "ParamMouthOpenY", "value": 1}
        if cmd.get("id") is not None:
            vals = {str(cmd["id"]): cmd.get("value")}
        else:
            raise CommandError("send `values`: {\"ParamMouthOpenY\": 1, \"MouthSmile\": 0.8, ...}")
    clean = {}
    for k, v in list(vals.items())[:512]:
        k = str(k)[:120]
        try:
            f = float(v)
        except (TypeError, ValueError):
            raise CommandError(f"{k}: {v!r} is not a number")
        if f != f or abs(f) > 1e6:
            raise CommandError(f"{k}: {v!r} is not a usable number")
        clean[k] = f
    mode = cmd.get("mode", "set")
    if mode not in ("set", "add"):
        raise CommandError("mode is 'set' or 'add'")
    layer = cmd.get("layer", "input")
    if layer not in ("input", "final"):
        raise CommandError("layer is 'input' (before expressions and physics) or 'final' (over everything)")
    return {"values": clean, "mode": mode, "layer": layer,
            "weight": _num(cmd.get("weight", 1), 0, 1, 1), "duration": _num(cmd.get("duration", 0), 0, 600, 0),
            "ease": str(cmd.get("ease") or "smooth")[:12], "fade": _num(cmd.get("fade", 0.3), 0, 600, 0.3),
            "until": _until(cmd)}


async def command(name: str, cmd: dict, source: str = "api") -> dict:
    """Run one command on an avatar (or every avatar for name `*`)."""
    if not isinstance(cmd, dict):
        raise CommandError("a command is a JSON object")
    kind = str(cmd.get("cmd") or "")
    results = []
    for target in _targets(name):
        results.append(await _command_one(target, kind, cmd, source))
    if not results:
        raise CommandError("there are no avatars yet", 404)
    return results[0] if len(results) == 1 else {"ok": True, "avatars": [r.get("avatar") for r in results]}


async def _command_one(name: str, kind: str, cmd: dict, source: str) -> dict:
    a = avatar(name)
    st = _live(name)
    out: dict = {"cmd": kind}
    now = time.time()

    if kind == "params":
        p = _clean_params(cmd)
        out.update(p)
        hold = cmd.get("hold", True)
        if hold is not False:
            for k in p["values"]:
                st["params"][k] = {**p, "values": {k: p["values"][k]}, "at": now}
    elif kind == "release":
        ids = cmd.get("ids")
        if ids is None and cmd.get("id"):
            ids = [cmd["id"]]
        ids = [str(i) for i in ids] if isinstance(ids, list) else None
        out.update({"ids": ids, "fade": _num(cmd.get("fade", 0.3), 0, 600, 0.3)})
        if ids is None:
            st["params"].clear()
        else:
            for i in ids:
                st["params"].pop(i, None)
    elif kind == "parts":
        # show / hide whole parts of the model (a second arm set, a prop, a hat ...): 0..1 opacity
        vals = cmd.get("values")
        if not isinstance(vals, dict) or not vals:
            raise CommandError("send `values`: {\"PartArmA\": 0, \"PartArmB\": 1} (part ids: GET /avatar/api/avatars/<name>/info)")
        clean = {str(k)[:120]: round(_num(v, 0, 1, 1), 4) for k, v in list(vals.items())[:256]}
        known = {p.get("id") for p in model_info(a["model"]).get("parts", [])} if a.get("model") else set()
        missing = [k for k in clean if known and k not in known]
        if missing:
            raise CommandError(f"{a['name']}'s model has no part {', '.join(map(repr, missing))}")
        until, fade = _until(cmd), _num(cmd.get("fade", 0.3), 0, 30, 0.3)
        out.update({"values": clean, "until": until, "fade": fade})
        for k, v in clean.items():
            st["parts"][k] = {"values": {k: v}, "until": until, "fade": fade}
    elif kind == "release_parts":
        ids = cmd.get("ids")
        ids = [str(i) for i in ids] if isinstance(ids, list) else None
        out.update({"ids": ids, "fade": _num(cmd.get("fade", 0.3), 0, 30, 0.3)})
        if ids is None:
            st["parts"].clear()
        else:
            for i in ids:
                st["parts"].pop(i, None)
    elif kind == "colors":
        # recolour: {"all": spec, "parts": {id: spec}, "meshes": {id: spec}} - spec = {multiply, overlay, alpha}; None takes a field away
        patch = norm_look(cmd, nulls=True, strict=True)
        if not patch:
            raise CommandError("send what to recolour: {\"parts\": {\"PartHair\": \"#ff8800\"}, \"meshes\": {\"ArtMesh12\": {\"alpha\": 0}}, "
                               "\"all\": {\"overlay\": \"#224466\"}} - a spec has multiply, overlay (both #rrggbb) and alpha (0 invisible .. 1); "
                               "ids: GET /avatar/api/avatars/<name>/info")
        _check_look_ids(a, patch)
        until, fade, save = _until(cmd), _num(cmd.get("fade", 0.3), 0, 30, 0.3), bool(cmd.get("save"))
        out.update({"colors": patch, "until": until, "fade": fade, "save": save})
        if save:                                  # kept for good: the config is what the renderers draw
            a["colors"] = norm_look(merge_look(a["colors"], patch))
            for k, i, _ in look_targets(patch):
                st["colors"].pop(_look_key(k, i), None)
            save_config()
            await broadcast_config()
        else:                                     # for now (a field set to null goes back to the saved one)
            for k, i, spec in look_targets(patch):
                held = st["colors"].get(_look_key(k, i))
                spec = {f: v for f, v in {**((held or {}).get("spec") or {}), **spec}.items() if v is not None}
                if spec:
                    st["colors"][_look_key(k, i)] = {"kind": k, "id": i, "spec": spec, "until": until, "fade": fade}
                else:
                    st["colors"].pop(_look_key(k, i), None)
    elif kind == "release_colors":
        everything = not any(k in cmd for k in ("all", "parts", "meshes"))
        parts = [str(i) for i in cmd.get("parts") or []] if isinstance(cmd.get("parts"), list) else []
        meshes = [str(i) for i in cmd.get("meshes") or []] if isinstance(cmd.get("meshes"), list) else []
        out.update({"everything": everything, "all": bool(cmd.get("all")), "parts": parts, "meshes": meshes,
                    "fade": _num(cmd.get("fade", 0.3), 0, 30, 0.3)})
        if everything:
            st["colors"].clear()
        else:
            if cmd.get("all"):
                st["colors"].pop("all", None)
            for i in parts:
                st["colors"].pop(_look_key("parts", i), None)
            for i in meshes:
                st["colors"].pop(_look_key("meshes", i), None)
    elif kind == "color_preset":
        # a colour preset saved on the model (VTube Studio's "ArtMesh Color Preset" hotkey): on / off / toggle, several can be on
        raw = cmd.get("names", cmd.get("name"))
        names = [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else []
        names = [str(n).strip() for n in names if str(n).strip()][:32]
        only = bool(cmd.get("only"))
        if not names and not only:
            raise CommandError("send the preset `name` or `names` (the model's are in GET /avatar/api/avatars/<name>/info as color_presets)")
        table = _color_presets_of(a)
        names = _preset_names(a, table, names)
        state = cmd.get("state", "on")
        if state not in ("on", "off", "toggle"):
            raise CommandError("state is 'on', 'off' or 'toggle'")
        until, fade = _until(cmd), _num(cmd.get("fade", 0.4), 0, 30, 0.4)
        states, rules, orders = {}, {}, {}
        for n in names:
            s = ("off" if n in st["color_presets"] else "on") if state == "toggle" else state
            states[n] = s
            if s == "on":
                order = (st["color_presets"].get(n) or {}).get("order") or next(_PRESET_SEQ)
                st["color_presets"][n] = {"rules": table[n], "until": until, "fade": fade, "order": order}
                rules[n], orders[n] = table[n], order
            else:
                st["color_presets"].pop(n, None)
        if only:
            for n in [n for n in st["color_presets"] if states.get(n) != "on"]:
                st["color_presets"].pop(n)
                states[n] = "off"
        out.update({"names": list(states), "states": states, "rules": rules, "orders": orders, "until": until, "only": only,
                    "fade": fade, "active": sorted(st["color_presets"])})
    elif kind == "clear_color_presets":
        st["color_presets"].clear()
        out["fade"] = _num(cmd.get("fade", 0.4), 0, 30, 0.4)
    elif kind == "expression":
        # one expression ("name": "Smile") or several at once ("names": ["Smile", "Blush"]);
        # "only": true switches every other expression off in the same step
        raw = cmd.get("names", cmd.get("name"))
        names = [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else []
        names = [str(n).strip() for n in names if str(n).strip()][:32]
        only = bool(cmd["only"]) if "only" in cmd else None       # None: the avatar's `replace_expressions` (below)
        if not names and not only:
            raise CommandError("send the expression `name` or `names` (see GET /avatar/api/avatars/<name>/info)")
        names = _expression_names(a, names)
        state = cmd.get("state", "on")
        if state not in ("on", "off", "toggle"):
            raise CommandError("state is 'on', 'off' or 'toggle'")
        until = _until(cmd)
        states = {}
        png = _model_type(a) == "png"
        if png and names:
            # one state at a time, and one expression picture at a time (shown over the state): the last of each kind
            # switched on wins and switches the one before it off. A state leaves the picture alone and the other way round.
            pics = _png_pictures(a)
            want = {n: ("off" if n in st["expressions"] else "on") if state == "toggle" else state for n in names}
            for is_pic in (False, True):
                mine = [n for n in names if (n in pics) == is_pic]
                on = [n for n in mine if want[n] == "on"][-1:]
                for n in on or mine:
                    states[n] = want[n]
                for n in st["expressions"] if on else []:
                    if (n in pics) == is_pic and n != on[0]:
                        states[n] = "off"
            names = [n for n in names if n in states]
        else:
            for n in names:
                states[n] = ("off" if n in st["expressions"] else "on") if state == "toggle" else state
        for n, s in states.items():
            if s == "on":
                st["expressions"][n] = until or 0
            else:
                st["expressions"].pop(n, None)
        if only is None:                          # one switched on takes over from the others (a switch off is just that one)
            only = not png and a["replace_expressions"] and "on" in states.values()
        off = []
        if only:
            off = [n for n in st["expressions"] if n not in states or states[n] == "off"]
            for n in off:
                st["expressions"].pop(n, None)
                states.setdefault(n, "off")
        _emotion_forget(st, states)
        out.update({"names": list(states), "states": states, "until": until, "only": only,
                    "fade": _num(cmd.get("fade", 0.4), 0, 30, 0.4), "active": sorted(st["expressions"])})
        if len(names) == 1:                       # the single-expression answer stays as it was
            out.update({"name": names[0], "state": states[names[0]]})
    elif kind == "clear_expressions":
        st["expressions"].clear()
        _emotion_forget(st)
        out["fade"] = _num(cmd.get("fade", 0.4), 0, 30, 0.4)
    elif kind == "motion":
        if _model_type(a) == "png":
            raise CommandError(f"{name} is a PNGtuber - it has no motions; switch its state with `expression` "
                               f"or `emotion`, or use a `gesture`")
        mname, group = str(cmd.get("name") or ""), cmd.get("group")
        if not mname and group is None:
            raise CommandError("send the motion `name` (or `group` and `index`)")
        out.update({"name": mname, "group": None if group is None else str(group),
                    "index": None if cmd.get("index") is None else int(_num(cmd.get("index"), 0, 9999, 0)),
                    # it takes over from the motion playing; "normal" waits its turn: skipped while another one plays
                    "loop": bool(cmd.get("loop")), "priority": "normal" if cmd.get("priority") == "normal" else "force",
                    "id": uuid.uuid4().hex[:10]})
    elif kind == "stop_motion":
        pass
    elif kind == "emotion":
        ename = str(cmd.get("name") or "neutral").strip().lower()
        table = a["emotions"] or {}
        if ename not in table and ename not in DEFAULT_EMOTIONS:
            raise CommandError(f"no emotion {ename!r} (this avatar has: {', '.join(sorted(set(table) | set(DEFAULT_EMOTIONS)))})")
        e = table.get(ename) or {"face": DEFAULT_EMOTIONS[ename]["face"], "expressions": [], "motion": ""}
        prev = st["emotion"]
        out.update({"name": ename, "face": e.get("face") or {}, "expressions": e.get("expressions") or [],
                    "motion": e.get("motion") or "", "intensity": _num(cmd.get("intensity", 1), 0, 1.5, 1),
                    "fade": _num(cmd.get("fade", 0.5), 0, 30, 0.5), "until": _until(cmd),
                    "previous": (prev or {}).get("expressions") or []})
        replace = bool(cmd["only"]) if "only" in cmd else a["replace_expressions"]
        if replace and out["expressions"] and _model_type(a) != "png":    # its expressions take over from every other one
            out["previous"] = list(dict.fromkeys(out["previous"] + list(st["expressions"])))
        if _model_type(a) != "png":               # the emotion's expressions are on like any other: they show in `active`, a toggle turns them off
            for n in out["previous"]:
                if n not in out["expressions"]:
                    st["expressions"].pop(n, None)
            for n in out["expressions"]:
                st["expressions"][n] = out["until"] or 0
        st["emotion"] = None if ename == "neutral" else {k: out[k] for k in ("name", "face", "expressions", "intensity", "until")}
    elif kind == "face":
        face = _norm_face(cmd.get("face") if isinstance(cmd.get("face"), dict) else cmd)
        out.update({"face": face, "fade": _num(cmd.get("fade", 0.3), 0, 30, 0.3), "until": _until(cmd),
                    "release": bool(cmd.get("release"))})
        st["face"] = None if cmd.get("release") else {"face": face, "until": out["until"]}
    elif kind == "look":
        if cmd.get("release"):
            out["release"] = True
            st["look"] = None
        else:
            at = str(cmd.get("at") or "")
            spots = {"camera": (0, 0), "center": (0, 0), "left": (-1, 0), "right": (1, 0), "up": (0, 1),
                     "down": (0, -1), "up_left": (-0.8, 0.7), "up_right": (0.8, 0.7), "down_left": (-0.8, -0.7),
                     "down_right": (0.8, -0.7)}
            if at and at not in spots:
                raise CommandError(f"at is one of: {', '.join(spots)}")
            look = {"x": spots[at][0], "y": spots[at][1]} if at else {}
            if "stage_x" in cmd or "stage_y" in cmd:
                look = {"stage_x": _num(cmd.get("stage_x"), -100, 200, 50), "stage_y": _num(cmd.get("stage_y"), -100, 200, 50)}
            elif not at:
                look = {"x": _num(cmd.get("x", 0), -1.5, 1.5, 0), "y": _num(cmd.get("y", 0), -1.5, 1.5, 0)}
            out.update({**look, "head": _num(cmd.get("head", 1), 0, 2, 1), "until": _until(cmd),
                        "speed": _num(cmd.get("speed", 1), 0.05, 10, 1)})
            st["look"] = {**look, "head": out["head"], "until": out["until"], "speed": out["speed"]}
    elif kind == "gesture":
        g = str(cmd.get("name") or "")
        if g not in GESTURES:
            raise CommandError(f"gesture is one of: {', '.join(GESTURES)}")
        out.update({"name": g, "amount": _num(cmd.get("amount", 1), 0, 3, 1),
                    "duration": _num(cmd.get("duration", 0), 0, 30, 0)})
    elif kind == "throw":
        out.update(_throw_command(a, cmd))
    elif kind == "transform":
        t = {}
        for k, lo, hi in (("x", -100, 200), ("y", -100, 200), ("scale", 0.02, 20), ("rotation", -360, 360)):
            if cmd.get(k) is not None:
                t[k] = _num(cmd[k], lo, hi, a[k])
            if cmd.get("by_" + k) is not None:
                base = (st["transform"] or {}).get(k, a[k])
                t[k] = _num(base + _num(cmd["by_" + k], -1e4, 1e4, 0), lo, hi, a[k])
        if cmd.get("flip") is not None:
            t["flip"] = bool(cmd["flip"])
        if cmd.get("reset"):
            t = {k: a[k] for k in ("x", "y", "scale", "rotation", "flip")}
        out.update({"transform": t, "duration": _num(cmd.get("duration", 0), 0, 600, 0),
                    "ease": str(cmd.get("ease") or "smooth")[:12], "save": bool(cmd.get("save"))})
        if cmd.get("save"):
            a.update(t)
            st["transform"] = None
            save_config()
            await broadcast_config()
        elif cmd.get("reset"):
            st["transform"] = None
        else:
            st["transform"] = {**(st["transform"] or {}), **t}
    elif kind == "visible":
        # {"visible": false}, or {"state": "on" | "off" | "toggle"} like an expression
        state = cmd.get("state")
        if state is not None and state not in ("on", "off", "toggle"):
            raise CommandError("state is 'on', 'off' or 'toggle'")
        shown = a["visible"] if st["visible"] is None else st["visible"]
        vis = (not shown) if state == "toggle" else (state == "on") if state else bool(cmd.get("visible", True))
        out.update({"visible": vis, "fade": _num(cmd.get("fade", 0.4), 0, 30, 0.4)})
        if cmd.get("save"):
            a["visible"] = vis
            st["visible"] = None
            save_config()
            await broadcast_config()
        else:
            st["visible"] = vis
    elif kind == "speak":
        out.update({k: cmd[k] for k in ("id", "url", "mime", "volume", "text", "interrupt") if k in cmd})
    elif kind == "stop_speaking":
        pass
    elif kind in ("light", "outline", "background"):
        out.update(await _look_command(a, st, kind, cmd))
    elif kind in ("item_add", "item_remove", "item_update", "items_clear"):
        out.update(await _items_command(a, kind, cmd))
    elif kind in ("attach", "detach"):
        out.update(await _attach_command(a, kind, cmd))
    elif kind == "lipsync":
        # the Mouth tab's Lipsync tick box (a saved setting): whether the voice moves the mouth
        state = cmd.get("state", "on")
        if state not in ("on", "off", "toggle"):
            raise CommandError("state is 'on', 'off' or 'toggle'")
        on = not a["mouth"]["lipsync"] if state == "toggle" else state == "on"
        out.update({"state": "on" if on else "off", "lipsync": on})
        if on != a["mouth"]["lipsync"]:           # the renderers (mid-line too), the tick box and a recorded device follow the config
            a["mouth"]["lipsync"] = on
            save_config()
            await broadcast_config()
    elif kind == "reload":
        await broadcast_library()                 # files added to the model's folder show up
    else:
        raise CommandError(f"unknown command {kind!r}")

    msg = {"type": "cmd", "avatar": name, "source": source, "at": now, **out}
    await HUB.renderers(msg, name)
    if source != "panel":
        await _activity(name, kind, out, now)
    return {"ok": True, "avatar": name, **out}


def _throwable(iid: Any) -> str:
    """An item of the library that can be thrown (a picture, a GIF, a frame animation), by id."""
    meta = library.item_meta(library.slug(str(iid or ""), "item"))
    if not meta.get("ok") or meta.get("kind") == "live2d":
        raise CommandError(f"item {meta['id']!r} can't be thrown: a throw takes a picture, a GIF or a frame animation")
    return meta["id"]


def _throw_things(raw: Any) -> dict:
    """`things` of a throw: pictures that are not in the item library, by URL - [{"url": "/throw/objects/pie.png"}, ...]
    (the Throw plugin sends its own objects this way). Only pictures and GIFs this Hexcast serves (a path, not a site).
    -> {"~0": item meta, ...}, the ids the throw's `items` then names."""
    if raw is None:
        return {}
    if not isinstance(raw, list):
        raise CommandError("`things` is a list of {\"url\": \"/...\"}")
    out: dict = {}
    for t in raw[:40]:
        url = str((t.get("url") if isinstance(t, dict) else t) or "").strip()
        if not url.startswith("/") or url.startswith("//") or len(url) > 400:
            raise CommandError("a thing's `url` is a path on this Hexcast, like /throw/objects/pie.png")
        kind = str(t.get("kind") or "") if isinstance(t, dict) else ""
        if kind not in ("image", "gif"):
            kind = "gif" if url.split("?")[0].lower().endswith(".gif") else "image"
        key = f"~{len(out)}"
        out[key] = {"id": key, "kind": kind, "url": url, "ok": True}
        if isinstance(t, dict) and t.get("splat"):       # it bursts and leaves a mark: drawn, or its own `mark` picture
            out[key]["splat"] = True
            mark = str(t.get("mark") or "").strip()
            if mark:
                if not mark.startswith("/") or mark.startswith("//") or len(mark) > 400:
                    raise CommandError("a thing's `mark` is a path on this Hexcast, like /throw/splats/pie.png")
                out[key]["mark"] = mark
        if isinstance(t, dict) and t.get("scale") is not None:   # its own size, times the throw's
            scale = _num(t.get("scale"), 0.2, 4, 1)
            if scale != 1:
                out[key]["scale"] = scale
        if isinstance(t, dict) and t.get("sound"):               # its own Soundboard clip for when it hits
            out[key]["sound"] = str(t["sound"]).strip()[:120]
        if isinstance(t, dict) and t.get("fall") is not None:    # how fast it falls in a drop (1 = the drop's speed)
            out[key]["fall"] = _num(t.get("fall"), 0.1, 4, 1)
    return out


def _throw_command(a: dict, cmd: dict) -> dict:
    """`throw`: things of the item library fly in from off screen, hit the avatar (its head, or a pin point) and drop away;
    each hit knocks the head. What the call leaves out comes from the avatar's own throw settings (its Throw tab). Nothing is
    saved: the renderers get the whole throw - with a seed, so OBS and the tab's preview draw the same one.
    `mode: "drop"`: the things are let go above the avatar over `seconds` instead, fall at their own pace (`things[].fall`),
    land on its head and shoulders, slide off and fall past; a landing nudges the head."""
    d = a.get("throw") or norm_throw(None)
    if cmd.get("clear"):                         # take things off: `marks` (what the splats left), or everything in flight too
        return {"clear": "marks" if str(cmd["clear"]).strip().lower() == "marks" else "all"}
    if cmd.get("items") is not None and not isinstance(cmd.get("items"), list):
        raise CommandError("`items` is a list of item ids (or send one as `item`)")
    asked = cmd.get("items") or ([cmd["item"]] if cmd.get("item") else None)
    things = _throw_things(cmd.get("things"))
    if things:
        items = list(things)
    elif asked:
        items = [_throwable(i) for i in asked[:40]]
    else:                                        # the avatar's own: the ones that are still in the library
        items = []
        for i in d["items"]:
            try:
                items.append(_throwable(i))
            except (CommandError, library.LibraryError):
                pass
    if not items:
        raise CommandError(f"nothing to throw at {a['name']}: send `item` (ids: GET /avatar/api/items), or pick what gets "
                           f"thrown in the avatar's Throw tab", 404)
    src = str(cmd.get("from") or d["from"])
    if src not in THROW_FROM:
        raise CommandError(f"from is one of: {', '.join(THROW_FROM)}")
    at = _anchor_name(cmd["at"]) if "at" in cmd else d["at"]
    if at.lower() in ("head", "body"):
        at = at.lower()
    elif at:
        try:
            at = _check_anchor(a, at)            # (an error that lists the model's pin points)
        except CommandError:
            if "at" in cmd:
                raise
            at = ""                              # the saved one is of another model: the head
    return {"id": uuid.uuid4().hex[:8], "items": items, **({"things": things} if things else {}),
            "count": int(_num(cmd.get("count"), 1, MAX_THROW, 1)),
            "interval": _num(cmd.get("interval"), 0, 5, 0.09), "size": _num(cmd.get("size"), 0.03, 4, d["size"]),
            "force": _num(cmd.get("force"), 0, 3, d["force"]), "speed": _num(cmd.get("speed"), 0.2, 4, d["speed"]),
            "from": src, "at": at, "sound": str(cmd["sound"] or "").strip()[:120] if "sound" in cmd else d["sound"],
            "flinch": bool(cmd["flinch"]) if "flinch" in cmd else d["flinch"], "seed": random.randrange(1, 2 ** 31),
            **({"stay": _num(cmd.get("stay"), 0.5, 600, 3), "splat_sound": str(cmd.get("splat_sound") or "").strip()[:120]}
               if any(t.get("splat") for t in things.values()) else {}),
            **({"mode": "drop", "seconds": _num(cmd.get("seconds"), 0.2, 60, 3)}
               if str(cmd.get("mode") or "").strip().lower() == "drop" else {})}


# A hit plays the throw's Soundboard clip: the OBS source says when (`throw_hit`), the core plays it like any other
# /api/play call. Each hit once (two OBS sources may draw the same overlay), and not more often than HIT_SOUND_GAP.
HIT_SOUND_GAP = 0.06
_HITS_HEARD: dict[tuple[str, int], float] = {}
_HIT_TASKS: set = set()
_last_hit_sound = 0.0


async def _play_clip(name: str) -> None:
    if APP is None:
        return
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=APP), base_url="http://hexcast") as cl:
            await cl.get("/api/play/" + quote(name, safe=""))
    except Exception:
        pass


def _hit_sound(ev: dict) -> None:
    global _last_hit_sound
    sound, now = str(ev.get("sound") or "").strip(), time.time()
    key = (str(ev.get("id")), int(_num(ev.get("n"), 0, 1e6, 0)))
    if not sound or key in _HITS_HEARD or now - _last_hit_sound < HIT_SOUND_GAP:
        return
    _HITS_HEARD[key] = _last_hit_sound = now
    for k in [k for k, t in _HITS_HEARD.items() if now - t > 60]:
        del _HITS_HEARD[k]
    task = asyncio.create_task(_play_clip(sound))
    _HIT_TASKS.add(task)
    task.add_done_callback(_HIT_TASKS.discard)


async def _items_command(a: dict, kind: str, cmd: dict) -> dict:
    items = a["items"]
    if kind != "items_clear" and cmd.get("anchor"):
        cmd = {**cmd, "anchor": _check_anchor(a, _anchor_name(cmd["anchor"]))}          # (an error that lists the model's pin points)
    if kind in ("item_add", "item_update"):
        cmd = _check_gap(a, cmd)
    if kind == "items_clear":
        a["items"] = []
    elif kind == "item_add":
        meta = library.item_meta(library.slug(str(cmd.get("item") or ""), "item"))
        it = _norm_item({**cmd, "item": meta["id"], "id": cmd.get("id") or uuid.uuid4().hex[:8]})
        if any(x["id"] == it["id"] for x in items):
            raise CommandError(f"this avatar already has an item with id {it['id']!r}")
        items.append(it)
    else:
        iid = str(cmd.get("id") or "")
        idx = next((i for i, x in enumerate(items) if x["id"] == iid), None)
        if idx is None:
            raise CommandError(f"no item with id {iid!r} on {a['name']} (ids: {', '.join(x['id'] for x in items) or 'none'})", 404)
        if kind == "item_remove":
            items.pop(idx)
        else:
            items[idx] = _norm_item({**items[idx], **{k: v for k, v in cmd.items() if k not in ("cmd", "id", "item")},
                                     "id": iid, "item": items[idx]["item"]})
    a["items"] = [x for x in a["items"] if x]
    save_config()
    await HUB.everyone({"type": "config", "config": CONFIG})
    return {"items": a["items"], "fade": _num(cmd.get("fade", 0.3), 0, 30, 0.3)}


LIGHT_FIELDS = ("kind", "on", "color", "intensity", "angle", "blur", "width", "x", "y", "size", "preset", "speed")


def _switch(cmd: dict, cur: bool) -> bool | None:
    """`state`: on / off / toggle against `cur` - or `enabled` - else None (left as it is)."""
    s = cmd.get("state")
    if s is None:
        return bool(cmd["enabled"]) if "enabled" in cmd else None
    if s not in ("on", "off", "toggle"):
        raise CommandError("state is 'on', 'off' or 'toggle'")
    return (not cur) if s == "toggle" else s == "on"


def _light_change(cur: dict, cmd: dict) -> dict:
    """The light after a `light` call. With `name` the call is about that one light (its fields; `state` / `on` switch it;
    `remove`; a name it doesn't have plus a `kind` adds one); without, `state` / `enabled` switch the whole light, `lights`
    replaces the list and the old single-light keys steer the first key and rim light."""
    lt = json.loads(json.dumps(cur))
    for k in ("ambient", "ambient_amount"):
        if k in cmd:
            lt[k] = cmd[k]
    if "lights" in cmd:
        if not isinstance(cmd["lights"], list):
            raise CommandError("`lights` is a list of lights: [{\"kind\": \"rim\", \"color\": \"#7fb6ff\", ...}]")
        lt["lights"] = cmd["lights"]
    name = str(cmd.get("name") or "").strip()
    if name and "enabled" in cmd:
        lt["enabled"] = bool(cmd["enabled"])
    if not name:
        on = _switch(cmd, bool(lt.get("enabled")))
        if on is not None:
            lt["enabled"] = on
        lt.update({k: cmd[k] for k in LEGACY_LIGHT_KEYS if k in cmd})
        return norm_light(lt)
    rows = norm_light(lt)["lights"]
    idx = next((i for i, x in enumerate(rows) if x["name"].lower() == name.lower()), None)
    fields = {k: cmd[k] for k in LIGHT_FIELDS if k in cmd}
    if cmd.get("remove"):
        if idx is None:
            raise CommandError(f"no light {name!r} (lights: {', '.join(x['name'] for x in rows) or 'none'})", 404)
        rows.pop(idx)
    elif idx is None:
        if "kind" not in cmd:
            raise CommandError(f"no light {name!r} (lights: {', '.join(x['name'] for x in rows) or 'none'}) - send a `kind` "
                               f"({', '.join(LIGHT_KINDS)}) to add it", 404)
        if cmd["kind"] not in LIGHT_KINDS:
            raise CommandError(f"kind is one of: {', '.join(LIGHT_KINDS)}")
        if len(rows) >= MAX_LIGHTS:
            raise CommandError(f"an avatar has up to {MAX_LIGHTS} lights")
        row = _norm_one_light({**fields, "name": name})
        sw = _switch(cmd, True)
        row["on"] = True if sw is None else sw
        rows.append(row)
        if row["on"]:
            lt["enabled"] = True
    else:
        if "kind" in fields and fields["kind"] not in LIGHT_KINDS:
            raise CommandError(f"kind is one of: {', '.join(LIGHT_KINDS)}")
        row = _norm_one_light({**rows[idx], **fields})
        sw = _switch({k: cmd[k] for k in ("state",) if k in cmd}, row["on"])
        if sw is not None:
            row["on"] = sw
        rows[idx] = row
        if sw:                                     # a light switched on shows: the whole light goes on with it
            lt["enabled"] = True
    lt["lights"] = rows
    return norm_light(lt)


async def _look_command(a: dict, st: dict, kind: str, cmd: dict) -> dict:
    """`light`, `outline` and `background`: for now (until `reset`, a restart, or a change in the tab), or for good with
    "save": true. The answer has what it is now."""
    fade = _num(cmd.get("fade", 0.6 if kind == "light" else 0.4), 0, 30, 0.6 if kind == "light" else 0.4)
    held = st.get(kind)
    if cmd.get("reset"):
        st[kind] = None
        return {kind: a[kind], "fade": fade, "reset": True}
    if kind == "light":
        new = _light_change(held or a["light"], cmd)
        res: dict = {}
    elif kind == "outline":
        cur = held or a["outline"]
        new = norm_outline({**cur, **{k: cmd[k] for k in ("color", "width", "blur", "opacity") if k in cmd}})
        on = _switch(cmd, cur["enabled"])
        new["enabled"] = cur["enabled"] if on is None else on
        res = {"state": "on" if new["enabled"] else "off"}
    else:
        bgs = a["backgrounds"]
        cur = held["name"] if held is not None else a["background"]
        raw = str(cmd.get("name") or "").strip()
        state = cmd.get("state", "on")
        if state not in ("on", "off", "toggle"):
            raise CommandError("state is 'on', 'off' or 'toggle'")
        if raw.lower() in ("", "none"):
            if state != "off" and raw.lower() != "none":
                raise CommandError(f"send the background `name` (this avatar has: {', '.join(b['name'] for b in bgs) or 'none - make them in the Background tab'})")
            bg = ""
        else:
            bg = _background_name(bgs, raw)
            if not bg:
                raise CommandError(f"no background {raw!r} (this avatar has: {', '.join(b['name'] for b in bgs) or 'none - make them in the Background tab'})", 404)
        if not bg:
            new = ""
        elif state == "toggle":
            new = "" if cur == bg else bg
        else:
            new = bg if state == "on" else ("" if cur == bg else cur)
        res = {"name": bg or "none", "state": "on" if new and new == bg else "off"}
    if cmd.get("save"):
        a[kind] = new
        st[kind] = None
        save_config()
        await broadcast_config()
    else:
        st[kind] = {"name": new} if kind == "background" else new
    return {kind: new, "fade": fade, "save": bool(cmd.get("save")), **res}


ATTACH_FIELDS = ("to", "anchor", "pin", "x", "y", "dx", "dy", "layer", "follow_angle", "mirror")


async def _attach_command(a: dict, kind: str, cmd: dict) -> dict:
    """Glue an avatar to another one (a mini model on a head), or let it go. Kept in the config, like items: it stays there
    until it is detached. `detach` returns it to its own spot (x, y, scale, rotation, flip - send some to put it elsewhere)."""
    name = a["name"]
    if kind == "detach":
        a["attach"] = None
        place = {k: cmd[k] for k in ("x", "y", "scale", "rotation", "flip") if k in cmd}
        if place:
            n = norm_avatar(place, a)
            a.update({k: n[k] for k in place})
            _live(name)["transform"] = None
        note = ""
    else:
        cur = a.get("attach") or {}
        patch = {k: cmd[k] for k in ATTACH_FIELDS if k in cmd}
        to = str(patch.get("to") or cur.get("to") or "").strip().lower()
        if not to:
            raise CommandError("send `to`: the avatar to hang from (and `anchor`: one of its model's pin points)")
        base = cur if to == cur.get("to") else {}                  # another parent: a fresh start (the old pin points were of another model)
        att = norm_attach({**base, **patch, "to": to}, name)
        if att is None:
            raise CommandError(f"`to` is the name of another avatar ({', '.join(x['name'] for x in CONFIG['avatars'] if x['name'] != name) or 'there is none yet'})")
        a["attach"] = check_attach(name, att)
        parent = avatar(att["to"])
        note = "" if parent["overlay"] == a["overlay"] else (
            f"{name} is on overlay {a['overlay']!r} and {parent['name']} on {parent['overlay']!r}: it only hangs from it while they share an overlay")
    save_config()
    await HUB.everyone({"type": "config", "config": CONFIG})
    return {"attach": a["attach"], "note": note, "fade": 0}


def _attach_gone(old: str, new: str | None) -> None:
    """An avatar was renamed (`new`) or deleted (None): what hung from it follows the new name, or lets go."""
    for x in CONFIG["avatars"]:
        att = x.get("attach")
        if att and att["to"] == old:
            x["attach"] = {**att, "to": new} if new else None


def _summary(kind: str, out: dict) -> str:
    if kind == "params":
        vals = out.get("values") or {}
        s = ", ".join(f"{k}={v:g}" for k, v in list(vals.items())[:4])
        return s + (f" (+{len(vals) - 4})" if len(vals) > 4 else "")
    if kind == "colors":
        rows = [f"{i or 'all'} " + " ".join(f"{f}={'released' if v is None else v}" for f, v in spec.items())
                for _k, i, spec in look_targets(out.get("colors") or {})]
        return ", ".join(rows[:3]) + (f" (+{len(rows) - 3})" if len(rows) > 3 else "") + (" (saved)" if out.get("save") else "")
    if kind == "color_preset":
        return ", ".join(f"{n} {s}" for n, s in (out.get("states") or {}).items())
    if kind == "attach":
        at = out.get("attach") or {}
        return f"to {at.get('to')}" + (f" at {at['anchor']}" if at.get("anchor") else "")
    if kind == "detach":
        return "let go"
    if kind == "lipsync":
        return out["state"]
    if kind == "light" and isinstance(out.get("light"), dict):
        lt = out["light"]
        lit = [x["name"] + ("" if x["preset"] == "none" else f" ({x['preset']})") for x in lt["lights"] if x["on"]]
        return ("on: " + ", ".join(lit[:4]) if lt["enabled"] and lit else "off") + (" (saved)" if out.get("save") else "") + (" (reset)" if out.get("reset") else "")
    if kind == "outline" and isinstance(out.get("outline"), dict):
        o = out["outline"]
        return (f"on, {o['width']:g} px" + (f", blur {o['blur']:g}" if o["blur"] else "") if o["enabled"] else "off") + (" (saved)" if out.get("save") else "")
    if kind == "background":
        return (out.get("background") or "none") + (" (saved)" if out.get("save") else "")
    if kind == "expression" and len(out.get("states") or {}) > 1:
        return ", ".join(f"{n} {s}" for n, s in out["states"].items())
    for k in ("name", "visible"):
        if k in out:
            return f"{out[k]}" + (f" {out['state']}" if out.get("state") else "")
    if kind == "speak":
        return (out.get("text") or "")[:80] or "audio"
    if kind == "transform":
        return ", ".join(f"{k}={v:g}" if isinstance(v, (int, float)) else f"{k}={v}" for k, v in out["transform"].items())
    return ""


# A bot that drives a model streams `params` (and `release`) 20-50 times a second. Every one still goes
# to the renderers at once, but the panels get one Activity line per avatar and kind per window: the
# first command at once (a lone command shows up as it always did), the rest as a single line when the
# window ends - "x104 (26/s): MyHeadX, MyMouthOpen".
ACTIVITY_WINDOW = 4.0
STREAMING = ("params", "release")
BURSTS: dict[tuple[str, str], dict] = {}


async def _activity(name: str, kind: str, out: dict, now: float) -> None:
    """The Activity line for a command that did not come from a panel."""
    if kind not in STREAMING:
        await HUB.panels({"type": "activity", "avatar": name, "cmd": kind, "at": now,
                          "summary": _summary(kind, out)})
        return
    b = BURSTS.setdefault((name, kind), {"last": 0.0, "n": 0, "first": now, "to": now, "keys": {},
                                         "out": None, "timer": None, "task": None})
    if not b["n"]:
        b["first"] = now
    b["n"] += 1
    b["to"], b["out"] = now, out
    for k in (list(out.get("values") or {}) if kind == "params" else list(out.get("ids") or ["*"]))[:64]:
        b["keys"].setdefault(k, None)
    wait = b["last"] + ACTIVITY_WINDOW - now
    if wait <= 0:
        await _flush_burst(name, kind)
    elif b["timer"] is None:                       # the stream's tail is reported when the window ends
        loop = asyncio.get_running_loop()

        def fire() -> None:
            b["timer"] = None
            b["task"] = loop.create_task(_flush_burst(name, kind))
        b["timer"] = loop.call_later(wait, fire)


async def _flush_burst(name: str, kind: str) -> None:
    b = BURSTS.get((name, kind))
    if b is None or not b["n"]:
        return
    if b["timer"] is not None:
        b["timer"].cancel()
        b["timer"] = None
    n, keys, out, span, now = b["n"], list(b["keys"]), b["out"], b["to"] - b["first"], time.time()
    b.update(n=0, keys={}, out=None, last=now)
    if n == 1:
        summary = _summary(kind, out)
    else:
        shown = ", ".join(keys[:6]) + (f" +{len(keys) - 6}" if len(keys) > 6 else "")
        summary = f"x{n}" + (f" ({n / span:.0f}/s)" if span >= 1 else "") + (f": {shown}" if shown else "")
    await HUB.panels({"type": "activity", "avatar": name, "cmd": kind, "at": now, "summary": summary})


async def speak(name: str, data: bytes, mime: str, opts: dict) -> dict:
    a = avatar(name)
    if not data:
        raise CommandError("no audio")
    if len(data) > SPEECH_MAX_BYTES:
        raise CommandError("that audio is bigger than 60 MB", 413)
    _prune_speech()
    sid = uuid.uuid4().hex[:12]
    SPEECH[sid] = {"data": data, "mime": mime, "avatar": name, "at": time.time()}
    listeners = [c for c in HUB.obs() if c.wants(name) and c.audio]
    SPEECH[sid]["listeners"] = {c.id for c in listeners}
    wait = str(opts.get("wait", "")).lower() in ("1", "true", "yes")
    fut = None
    if wait and listeners:
        fut = asyncio.get_running_loop().create_future()
        WAITERS[sid] = fut
    cmd = {"cmd": "speak", "id": sid, "url": f"/avatar/speech/{sid}", "mime": mime,
           "volume": _num(opts.get("volume", 1), 0, 2, 1), "text": str(opts.get("text") or "")[:2000],
           "interrupt": str(opts.get("interrupt", "")).lower() in ("1", "true", "yes")}
    await _command_one(a["name"], "speak", cmd, "api")
    res = {"ok": True, "avatar": name, "id": sid, "bytes": len(data), "mime": mime, "overlays": len(listeners)}
    if not listeners:
        res["warning"] = "no OBS overlay is showing this avatar, so nobody heard it (the tab's preview only moves the mouth)"
    if fut is not None:
        try:
            ev = await asyncio.wait_for(fut, timeout=_num(opts.get("timeout", 600), 1, 3600, 600))
            res.update({"finished": ev.get("event") == "speech_end", "duration": ev.get("duration"),
                        "result": ev.get("event"), **({"error": ev["error"]} if ev.get("error") else {})})
        except asyncio.TimeoutError:
            res.update({"finished": False, "warning": "timed out waiting for the speech to end"})
        finally:
            WAITERS.pop(sid, None)
    return res


async def on_render_message(c: Client, msg: dict) -> None:
    t = msg.get("type")
    if t == "event":
        ev = {k: v for k, v in msg.items() if k != "type"}
        ev["role"] = c.role
        if c.role != "obs" and ev.get("event") in ("speech_start", "speech_end", "speech_error", "motion_end", "throw_hit"):
            return                               # the preview mirrors; OBS is what happened on stream
        if ev.get("event") == "throw_hit":
            _hit_sound(ev)
        if ev.get("event") in ("speech_end", "speech_error"):
            fut = WAITERS.get(str(ev.get("id")))
            if fut and not fut.done():
                fut.set_result(ev)
        await HUB.event(ev)
    elif t == "model_info":
        mid = str(msg.get("model") or "")
        info = msg.get("info")
        if mid and isinstance(info, dict) and len(json.dumps(info)) < 4_000_000:
            MODEL_INFO[mid] = info
            try:
                (library.model_dir(mid) / "hexcast.info.json").write_text(json.dumps(info), encoding="utf-8")
            except (OSError, library.LibraryError):
                pass
    elif t == "stats":
        c.stats = {k: msg.get(k) for k in ("fps", "frame_ms", "avatars", "gpu", "mb", "browser", "w", "h")}
        c.stats["at"] = time.time()
        await HUB.panels({"type": "stats", "client": c.id, "role": c.role, "overlay": c.overlay, "via": c.via, **c.stats})
    elif t == "live_params":
        rid = str(msg.get("rid") or "")
        fut = WAITERS.get("live:" + rid)
        if fut and not fut.done():
            fut.set_result(msg.get("values") or {})


def model_info(mid: str) -> dict:
    if mid in MODEL_INFO:
        return MODEL_INFO[mid]
    try:
        p = library.model_dir(mid) / "hexcast.info.json"
        if p.is_file():
            MODEL_INFO[mid] = json.loads(p.read_text(encoding="utf-8"))
            return MODEL_INFO[mid]
    except (OSError, ValueError, library.LibraryError):
        pass
    return {}


def custom_inputs(mappings: list[dict]) -> list[str]:
    """The inputs a model's mappings take that are not the tracker's own (VTube Studio's custom
    parameters: a bot streams values for them with `params`), in the order the mappings list them."""
    out: list[str] = []
    for row in mappings:
        name = str(row.get("input") or "")
        if name and name not in INPUTS and name not in out:
            out.append(name)
    return out


def avatar_info(name: str) -> dict:
    a = avatar(name)
    meta: dict = {}
    if a["model"]:
        try:
            meta = library.model_meta(a["model"])
        except library.LibraryError:
            meta = {}
    info = model_info(a["model"]) if a["model"] else {}
    emotions = sorted(set(a["emotions"]) | set(DEFAULT_EMOTIONS))
    mappings = library.model_settings(a["model"]).get("mappings", []) if meta else []
    custom = custom_inputs(mappings)
    if meta.get("type") == "procedural":
        custom = [key for key in meta["inputs"] if key not in INPUTS]
    return {
        "avatar": name, "model": a["model"], "model_name": meta.get("name", ""),
        "loaded": bool(info), "parameters": info.get("parameters", []), "parts": info.get("parts", []),
        "art_meshes": info.get("drawables", []), "art_mesh_parts": info.get("drawable_parts", []),
        "hit_areas": info.get("hit_areas", []), "color_presets": sorted(_color_presets_of(a), key=str.lower),
        "anchors": sorted(_anchors_of(a["model"]), key=str.lower), "gaps": meta.get("gaps", []), "attach": a.get("attach"),
        "color_default": library.color_default(a["model"]) if a.get("model") else "",
        "expressions": [e["name"] for e in meta.get("expressions", [])],
        "motions": [{"name": m["name"], "group": m["group"], "index": m["index"]} for m in meta.get("motions", [])],
        "emotions": emotions, "gestures": GESTURES, "inputs": INPUTS + custom, "custom_inputs": custom,
        "face": {k: list(v) for k, v in FACE.items()},
        "mappings": mappings,
        "note": "" if info else "parameters, parts and art meshes appear once an overlay or the Avatars tab has drawn this model",
    }


# --------------------------------------------------------------------------------------------
# routes
# --------------------------------------------------------------------------------------------

router = APIRouter(prefix="/avatar", tags=["avatar"])


def build() -> str:
    """Which renderer files a page is running: an open overlay that sees a different build after
    an update reloads itself (OBS would otherwise keep the old renderer until refreshed by hand)."""
    try:
        return "-".join(str(int((STATIC_DIR / f).stat().st_mtime))
                        for f in ("avatar_lipsync.js", "avatar_procedural.js", "avatar_engine.js", "avatar_overlay.html", "avatar_panel.html"))
    except OSError:
        return ""


def _page(name: str) -> str:
    html = (STATIC_DIR / name).read_text(encoding="utf-8")
    scripts = "\n".join(f'<script src="{u}"></script>' for u in runtime.script_urls("/avatar/runtime"))
    if not runtime.status()["installed"]:
        scripts = "<!-- the Live2D runtime is not installed yet: see the Avatars tab -->"
        if runtime.file_path("pixi.min.js"):
            scripts += "\n".join(f'<script src="{u}"></script>' for u in runtime.script_urls("/avatar/runtime")
                                 if "/pixi.min.js?" in u or ("/pixi-gif.js?" in u and runtime.file_path("pixi-gif.js")))
    own = "\n".join(f'<script src="{STATIC_URL}/{f}?v={int((STATIC_DIR / f).stat().st_mtime)}"></script>'
                    for f in ("avatar_lipsync.js", "avatar_procedural.js", "avatar_engine.js"))
    own += f'\n<script>window.HEXCAST_AVATAR_BUILD = {json.dumps(build())};</script>'
    return html.replace("<!--HEXCAST-RUNTIME-->", scripts + "\n" + own).replace("{{STATIC}}", STATIC_URL)


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def panel_page():
    return HTMLResponse(_page("avatar_panel.html"), headers=_NOCACHE)


@router.get("/overlay", response_class=HTMLResponse)
@router.get("/overlay/{oid}", response_class=HTMLResponse)
async def overlay_page(oid: str = DEFAULT_OVERLAY):
    # one page for every overlay; it reads its own name from the URL. An unknown name is not an error page
    # (OBS would put its text on stream): the page draws nothing, and says why with ?note=1
    return HTMLResponse(_page("avatar_overlay.html"), headers=_NOCACHE)


@router.get("/runtime/{name}")
async def runtime_file(name: str):
    p = runtime.file_path(name)
    if not p:
        return JSONResponse({"error": "not installed"}, status_code=404)
    return FileResponse(p, media_type="text/javascript", headers={"Cache-Control": "public, max-age=31536000, immutable"})


@router.get("/speech/{sid}")
async def speech_file(sid: str):
    s = SPEECH.get(sid)
    if not s:
        return JSONResponse({"error": "gone"}, status_code=404)
    return Response(s["data"], media_type=s["mime"], headers=_NOCACHE)


def guarded(fn):
    """CommandError / LibraryError -> the JSON error every Hexcast API answers with."""
    import functools

    @functools.wraps(fn)
    async def call(*a, **kw):
        try:
            return await fn(*a, **kw)
        except (CommandError, library.LibraryError) as exc:
            return _err(exc)
        except ApiError as exc:
            return JSONResponse({"ok": False, "error": exc.message}, status_code=exc.status)
    return call


async def _json(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        raise CommandError("the body is not valid JSON")
    if not isinstance(body, dict):
        raise CommandError("send a JSON object")
    return body


@router.get("/api")
async def api_index():
    return {"name": "Hexcast Avatars API", "docs": "/help/avatar", "inputs": INPUTS, "gestures": GESTURES,
            "face": {k: list(v) for k, v in FACE.items()}, "emotions": list(DEFAULT_EMOTIONS),
            "light_presets": LIGHT_PRESETS, "light_kinds": LIGHT_KINDS, "background_styles": BACKGROUND_STYLES,
            "routes": API_ROUTES}


@router.get("/api/status")
async def api_status():
    st = runtime.status()
    obs = HUB.obs()
    return {"connected": bool(obs), "overlays": len(obs), "previews": len([c for c in HUB.of("render") if c.role != "obs"]),
            "by_overlay": {o: sum(1 for c in obs if c.overlay == o and c.via != "spout") for o in CONFIG["overlays"]},   # OBS sources drawing each
            "spout": {o: spout_status(o)["state"] for o in CONFIG["overlays"]},
            "controls": len(HUB.of("control")), "avatars": [a["name"] for a in CONFIG["avatars"]],
            "runtime": st["installed"], "stats": [c.stats for c in obs if c.stats],
            "capture": {"available": capture.AVAILABLE, "running": HUB.captures.status()}}


# ---- runtime ----

@router.get("/api/runtime")
async def api_runtime():
    return runtime.status()


@router.post("/api/runtime/install")
@guarded
async def api_runtime_install(request: Request):
    check_same_origin(request)
    body = await _json(request)
    if body.get("accept_license") is not True:
        raise CommandError("read Live2D's license and send {\"accept_license\": true}")
    runtime.accept()
    runtime.start_download(force=bool(body.get("force")))
    for _ in range(400):                          # up to ~60 s, telling open pages as files land
        await asyncio.sleep(0.15)
        if not runtime.JOB["running"]:
            break
    st = runtime.status()
    if st["installed"]:
        await HUB.everyone({"type": "runtime", "installed": True})
    return {"ok": st["installed"] and not st["job"]["error"], **st}


@router.post("/api/runtime/core")
@guarded
async def api_runtime_core(request: Request):
    check_same_origin(request)
    form = await request.form()
    up = form.get("file")
    if up is None or isinstance(up, str):
        raise CommandError("send live2dcubismcore.min.js as the file field 'file'")
    try:
        runtime.save_core(await up.read())
    except ValueError as exc:
        raise CommandError(str(exc))
    runtime.accept()
    return {"ok": True, **runtime.status()}


# ---- library: models ----

@router.get("/api/models")
async def api_models():
    return {"models": library.list_models()}


@router.get("/api/models/{mid}")
@guarded
async def api_model(mid: str):
    return {**library.model_meta(mid), "settings": library.model_settings(mid), "info": model_info(mid)}


@router.get("/api/models/{mid}/renderer")
@guarded
async def procedural_renderer(mid: str):
    """The active renderer is isolated even though it was installed by the operator."""
    f = library.renderer_path(mid)
    if not f:
        raise library.LibraryError("no installed procedural renderer", 404)
    return FileResponse(f, media_type="text/html", headers={
        **_NOCACHE,
        "Content-Security-Policy": "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; "
                                   "worker-src blob:; style-src 'unsafe-inline'; img-src data: blob:; base-uri 'none'; "
                                   "form-action 'none'; frame-ancestors 'self'",
        "X-Content-Type-Options": "nosniff",
    })


@router.get("/api/models/{mid}/engine")
@guarded
async def api_model_engine(mid: str):
    return JSONResponse(library.engine_settings(mid), headers=_NOCACHE)


@router.post("/api/models/{mid}/settings")
@guarded
async def api_model_save(mid: str, request: Request):
    s = library.save_model_settings(mid, await _json(request))
    await broadcast_library()
    await HUB.renderers({"type": "reload_model", "model": mid})
    return {"ok": True, "settings": s}


async def _presets_changed(mid: str, name: str, look: dict | None) -> None:
    """The model's presets changed: tell the tab and the overlays, and bring an avatar that has this one switched on
    up to date (look None = the preset is gone: it goes off)."""
    await broadcast_library()
    for a in CONFIG["avatars"]:
        on = _live(a["name"])["color_presets"]
        old = next((k for k in on if k.lower() == name.lower()), None)       # (a preset is one name whatever its case)
        if a["model"] != mid or old is None:
            continue
        held = on.pop(old)
        states, rules, orders = {old: "off"}, {}, {}
        if look is not None:
            held["rules"] = look
            on[name] = held
            states[name], rules[name], orders[name] = "on", look, held.get("order") or 0
        await HUB.renderers({"type": "cmd", "avatar": a["name"], "source": "panel", "cmd": "color_preset", "fade": 0.1,
                             "states": states, "rules": rules, "orders": orders, "until": held.get("until")}, a["name"])


@router.get("/api/models/{mid}/color_presets")
@guarded
async def api_color_presets(mid: str):
    return {"presets": library.color_presets(mid)}


@router.post("/api/models/{mid}/color_presets")
@guarded
async def api_color_preset_save(mid: str, request: Request):
    """Record a preset on the model: what `avatar` looks like now (its colours), or an explicit `look`."""
    body = await _json(request)
    name = str(body.get("name") or "").strip()[:40]
    if not name:
        raise CommandError("send the preset's `name`")
    if body.get("avatar") not in (None, ""):
        a = avatar(str(body["avatar"]))
        if a["model"] != mid:
            raise CommandError(f"{a['name']} does not show {mid!r}")
        look = norm_look(a["colors"])
    else:
        look = norm_look(body.get("look"), strict=True)
    if not look:
        raise CommandError("nothing to save: this look has no colours set (recolour something first)")
    table = library.color_presets(mid)
    default = library.color_default(mid)
    for old in [k for k in table if k.lower() == name.lower()]:       # a name is one preset, whatever its case
        if old == default:
            default = name                                            # (the default stays the default under its new spelling)
        del table[old]
    table[name] = look
    if len(table) > 100:
        raise CommandError("a model keeps up to 100 colour presets")
    if body.get("default") is True:
        default = name
    library.save_color_presets(mid, table, default)
    await _presets_changed(mid, name, look)
    return {"ok": True, "name": name, "look": look, "presets": sorted(table, key=str.lower), "default": default}


@router.post("/api/models/{mid}/color_presets/{name}/default")
@guarded
async def api_color_preset_default(mid: str, name: str, request: Request):
    """Make a preset the model's default (what an avatar starts in when it loads the model), or - `{"default": false}` - none."""
    body = {}
    if (request.headers.get("content-length") or "0") != "0" or request.headers.get("transfer-encoding"):
        body = await _json(request)
    table = library.color_presets(mid)
    real = next((k for k in table if k.lower() == name.strip().lower()), None)
    if real is None:
        raise CommandError(f"no colour preset {name!r} on this model", 404)
    default = real if body.get("default", True) is not False else ""
    library.save_color_presets(mid, table, default)
    await broadcast_library()
    return {"ok": True, "default": default}


@router.post("/api/models/{mid}/color_presets/{name}/as_model")
@guarded
async def api_color_preset_as_model(mid: str, name: str, request: Request):
    """Save a preset together with its model as a new model of the library ({name}): a full copy whose default colours are
    that preset. The original is left as it was - except that it no longer starts in that preset."""
    body = await _json(request)
    table = library.color_presets(mid)
    real = next((k for k in table if k.lower() == name.strip().lower()), None)
    if real is None:
        raise CommandError(f"no colour preset {name!r} on this model", 404)
    meta = await asyncio.to_thread(library.copy_model, mid, str(body.get("name") or ""), real)
    await broadcast_library()
    return {"ok": True, "model": meta}


@router.post("/api/models/{mid}/color_presets/{name}/delete")
@guarded
async def api_color_preset_delete(mid: str, name: str):
    table = library.color_presets(mid)
    real = next((k for k in table if k.lower() == name.strip().lower()), None)
    if real is None:
        raise CommandError(f"no colour preset {name!r} on this model", 404)
    default = library.color_default(mid)
    del table[real]
    library.save_color_presets(mid, table, "" if default == real else default)
    await _presets_changed(mid, real, None)
    return {"ok": True, "presets": sorted(table, key=str.lower), "default": "" if default == real else default}


@router.post("/api/models/{mid}/color_presets/import")
@guarded
async def api_color_import(mid: str, request: Request):
    """Take the art mesh colours VTube Studio saved into the model's presets: its own tints become the preset "VTube Studio"
    (the model's default when it has none), each colour-preset hotkey a preset of its name; a preset of the same name is
    replaced. Reads the .vtube.json in the model's folder, or `vts` - another one, as text or as parsed JSON. `default`:
    true / false decides whether "VTube Studio" becomes the model's default (left out: only when it has none)."""
    body = {}
    if (request.headers.get("content-length") or "0") != "0" or request.headers.get("transfer-encoding"):
        body = await _json(request)
    src = body.get("vts")
    if isinstance(src, str) and src.strip():
        try:
            src = json.loads(src.lstrip("﻿"))
        except ValueError:
            raise CommandError("that file is not a VTube Studio .vtube.json (it is not JSON)")
    elif src in ("", None):
        src = None
    if src is not None and not isinstance(src, dict):
        raise CommandError("send `vts` as the .vtube.json's text or as its JSON object")
    found = library.model_vts_colors(mid, src)
    if not found["current"] and not found["presets"]:
        if found["unread"]:
            raise CommandError(f"Hexcast could not read the {found['unread']} colour entries in this file (fields: "
                               f"{', '.join(found['sample'])}) - it is a layout it has not seen; send that file to get it supported")
        raise CommandError("no colours in this VTube Studio file: it has no tinted art meshes and no colour-preset hotkeys")
    default = body.get("default") if isinstance(body.get("default"), bool) else None
    res = library.import_vts_colors(mid, found, default)
    table = library.color_presets(mid)
    for name in res["added"] + res["replaced"]:
        await _presets_changed(mid, name, table.get(name))
    if not res["added"] and not res["replaced"]:
        await broadcast_library()
    return {"ok": True, **res, "unread": found["unread"], "current": found["current"],
            "meshes": len((found["current"] or {}).get("meshes") or {}), "presets": sorted(table, key=str.lower)}


@router.get("/api/models/{mid}/anchors")
@guarded
async def api_anchors(mid: str):
    return {"anchors": library.anchors(mid)}


@router.post("/api/models/{mid}/anchors")
@guarded
async def api_anchor_save(mid: str, request: Request):
    """Save a pin point on the model: a `name` and the `pin` (a spot on the art: the Avatars tab makes one with Pick on the model)."""
    library.model_dir(mid)
    body = await _json(request)
    name = _anchor_name(body.get("name"))
    if not name:
        raise CommandError("send the pin point's `name`")
    pin = _norm_pin(body.get("pin"))
    if pin is None:
        raise CommandError("send its `pin`: {mesh, tri, bary, angle0} - a spot on the art (the Avatars tab makes one with 'Pick on the model')")
    table = library.anchors(mid)
    for old in [k for k in table if k.lower() == name.lower()]:       # a name is one pin point, whatever its case
        if table[old].get("builtin"):
            raise CommandError("that pin point is built into the model, use a different name")
        del table[old]
    table[name] = pin
    if sum(not p.get("builtin") for p in table.values()) > 60:
        raise CommandError("a model keeps up to 60 pin points")
    library.save_anchors(mid, table)
    await broadcast_library()
    return {"ok": True, "name": name, "anchors": sorted(table, key=str.lower)}


@router.post("/api/models/{mid}/anchors/{name}/delete")
@guarded
async def api_anchor_delete(mid: str, name: str):
    table = library.anchors(mid)
    real = _anchor_real(table, name)
    if real is None:
        raise CommandError(f"no pin point {name!r} on this model", 404)
    if table[real].get("builtin"):
        raise CommandError("that pin point is built into the model")
    del table[real]
    library.save_anchors(mid, table)
    await broadcast_library()
    return {"ok": True, "anchors": sorted(table, key=str.lower)}


@router.post("/api/models/{mid}/delete")
@guarded
async def api_model_delete(mid: str, request: Request):
    check_same_origin(request)
    users = [a["name"] for a in CONFIG["avatars"] if a["model"] == mid]
    library.delete_model(mid)
    MODEL_INFO.pop(mid, None)
    for a in CONFIG["avatars"]:
        if a["model"] == mid:
            a["model"] = ""
    if users:
        save_config()
        await broadcast_config()
    await broadcast_library()
    return {"ok": True, "unassigned": users}


async def _upload_to_disk(up) -> Path:
    fd, tmp = tempfile.mkstemp(prefix="hx-upload-", suffix=".zip")
    size = 0
    with os.fdopen(fd, "wb") as f:
        while True:
            chunk = await up.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > library.MAX_ZIP_BYTES:
                f.close()
                os.unlink(tmp)
                raise CommandError("that file is bigger than 2 GB", 413)
            f.write(chunk)
    return Path(tmp)


async def _import(request: Request, kind: str) -> str:
    """A zip (field `file`), a folder (fields `files` + `paths`), or a single picture for an item."""
    form = await request.form(max_files=library.MAX_FILES + 10, max_fields=library.MAX_FILES + 10)
    ups = [v for k, v in form.multi_items() if k == "files" and not isinstance(v, str)]
    rels = [v for k, v in form.multi_items() if k == "paths" and isinstance(v, str)]
    single = form.get("file")
    if ups:
        if len(rels) != len(ups):
            rels = [u.filename or f"file{i}" for i, u in enumerate(ups)]
        files, total = [], 0
        for rel, up in zip(rels, ups):
            data = await up.read()
            total += len(data)
            if total > library.MAX_ZIP_BYTES:
                raise CommandError("that folder is bigger than 2 GB", 413)
            files.append((rel, data))
        return await asyncio.to_thread(library.import_files, files, kind)
    if single is None or isinstance(single, str):
        raise CommandError("send a zip as the field 'file' (or a folder as 'files' + 'paths')")
    fname = single.filename or "upload"
    if kind == "models" and fname.lower().endswith(".save"):          # a PNGTuber Plus avatar on its own
        data = await single.read()
        return await asyncio.to_thread(library.import_files, [(f"{Path(fname).stem}/{Path(fname).name}", data)], kind)
    if kind == "items" and Path(fname).suffix.lower() in library.IMAGE_EXTS:
        data = await single.read()
        return library.save_item_upload(fname, data)
    tmp = await _upload_to_disk(single)
    try:
        return await asyncio.to_thread(library.import_zip, tmp, fname, kind)
    finally:
        tmp.unlink(missing_ok=True)


@router.post("/api/models/upload")
@guarded
async def api_models_upload(request: Request):
    check_same_origin(request)
    mid = await _import(request, "models")
    await broadcast_library()
    return {"ok": True, "model": library.model_meta(mid)}


@router.post("/api/models/import")
@guarded
async def api_models_import(request: Request):
    check_same_origin(request)
    body = await _json(request)
    mid = await asyncio.to_thread(library.import_path, str(body.get("path") or ""), "models")
    await broadcast_library()
    return {"ok": True, "model": library.model_meta(mid)}


@router.post("/api/models/{mid}/pictures")
@guarded
async def api_model_pictures(mid: str, request: Request):
    """Pictures for a PNGtuber's rig editor (multipart, field `files`)."""
    check_same_origin(request)
    form = await request.form(max_files=210, max_fields=420)
    files = []
    for k, v in form.multi_items():
        if k in ("files", "file") and not isinstance(v, str):
            files.append((v.filename or "picture.png", await v.read()))
    if not files:
        raise CommandError("send the pictures as `files`")
    names = await asyncio.to_thread(library.add_model_pictures, mid, files)
    await broadcast_library()
    return {"ok": True, "added": names, "model": library.model_meta(mid)}


@router.get("/api/vts")
async def api_vts():
    return await asyncio.to_thread(library.vts_listing)


# ---- library: items ----

@router.get("/api/items")
async def api_items():
    return {"items": library.list_items()}


@router.post("/api/items/upload")
@guarded
async def api_items_upload(request: Request):
    check_same_origin(request)
    iid = await _import(request, "items")
    await broadcast_library()
    return {"ok": True, "item": library.item_meta(iid)}


@router.post("/api/items/import")
@guarded
async def api_items_import(request: Request):
    check_same_origin(request)
    body = await _json(request)
    paths_ = body.get("paths") or ([body["path"]] if body.get("path") else [])
    done, errors = [], []
    for p in paths_[:200]:
        try:
            done.append(await asyncio.to_thread(library.import_path, str(p), "items"))
        except library.LibraryError as exc:
            errors.append({"path": p, "error": exc.message})
    await broadcast_library()
    return {"ok": not errors, "items": [library.item_meta(i) for i in done], "errors": errors}


@router.post("/api/items/{iid}/delete")
@guarded
async def api_item_delete(iid: str, request: Request):
    check_same_origin(request)
    library.delete_item(iid)
    changed = False
    for a in CONFIG["avatars"]:
        keep = [x for x in a["items"] if x["item"] != iid]
        if len(keep) != len(a["items"]):
            a["items"], changed = keep, True
        if iid in (a.get("throw") or {}).get("items", []):
            a["throw"]["items"].remove(iid)
            changed = True
    if changed:
        save_config()
        await broadcast_config()
    await broadcast_library()
    return {"ok": True}


@router.get("/api/devices")
async def api_devices():
    return {"available": capture.AVAILABLE, "error": capture.IMPORT_ERROR,
            "devices": await asyncio.to_thread(capture.devices)}


# ---- avatars ----

@router.get("/api/avatars")
async def api_avatars():
    return {"avatars": CONFIG["avatars"], "live": live_snapshot()}


@router.post("/api/avatars")
@guarded
async def api_avatar_create(request: Request):
    body = await _json(request)
    name = str(body.get("name") or "").strip().lower()
    if not NAME_RE.match(name):
        raise CommandError("a name is 1-32 lowercase letters, digits, _ or - (starting with a letter or digit)")
    if name in ("all",) or any(a["name"] == name for a in CONFIG["avatars"]):
        raise CommandError(f"there is already an avatar called {name!r}" if name != "all" else "'all' is reserved", 409)
    mid = str(body.get("model") or "")
    if mid:
        library.model_dir(mid)
    a = norm_avatar({**body, "name": name, "model": mid, "overlay": overlay_id(body.get("overlay"))})
    if mid and not body.get("emotions"):
        a["emotions"] = suggest_emotions(mid)
    if mid and "colors" not in body:                  # the model's own default colours, if it has any
        a["colors"] = _default_look(mid)
    a["attach"] = check_attach(name, a["attach"])
    neighbours = sum(1 for x in CONFIG["avatars"] if x["overlay"] == a["overlay"])
    if "x" not in body and neighbours:             # spread new avatars out (on their own overlay)
        a["x"] = [50, 25, 75, 15, 85][neighbours % 5]
    CONFIG["avatars"].append(a)
    save_config()
    await broadcast_config()
    return {"ok": True, "avatar": a}


@router.get("/api/avatars/{name}")
@guarded
async def api_avatar_get(name: str):
    return {"avatar": avatar(name), "live": live_snapshot().get(name)}


@router.post("/api/avatars/{name}")
@guarded
async def api_avatar_update(name: str, request: Request):
    body = await _json(request)
    a = avatar(name)
    if "model" in body and body["model"]:
        library.model_dir(str(body["model"]))
    if "overlay" in body:
        body = {**body, "overlay": overlay_id(body["overlay"])}
    if "attach" in body:                          # hung from another avatar (null lets go)
        att = norm_attach(body["attach"], name)
        if body["attach"] and att is None:
            raise CommandError("`attach.to` is the name of another avatar")
        body = {**body, "attach": check_attach(name, att)}
    new = norm_avatar({k: v for k, v in body.items() if k != "name"}, a)
    new["name"] = name
    if body.get("model") and body["model"] != a["model"] and "emotions" not in body:
        new["emotions"] = suggest_emotions(new["model"])
    model_changed = "model" in body and (body["model"] or "") != a["model"]
    if model_changed and "colors" not in body:        # colours are of one model's parts: the new model's own default (or none) takes their place
        new["colors"] = _default_look(new["model"])
    old_colors = a.get("colors") or {}
    a.clear()
    a.update(new)
    if model_changed:                             # what a bot held or switched on was of the old model's parts
        st = _live(name)
        if st["colors"] or st["color_presets"]:
            st["colors"].clear()
            st["color_presets"].clear()
            for c in ({"cmd": "release_colors", "everything": True}, {"cmd": "clear_color_presets"}):
                await HUB.renderers({"type": "cmd", "avatar": name, "source": "panel", "fade": 0, **c}, name)
    if "colors" in body:                          # a colour changed here wins over one a bot holds for the same target
        was = {(k, i): spec for k, i, spec in look_targets(old_colors)}
        now = {(k, i): spec for k, i, spec in look_targets(new["colors"])}
        held = [t for t in was.keys() | now.keys() if was.get(t) != now.get(t) and _look_key(*t) in _live(name)["colors"]]
        if held:
            for t in held:
                del _live(name)["colors"][_look_key(*t)]
            await HUB.renderers({"type": "cmd", "avatar": name, "source": "panel", "cmd": "release_colors", "everything": False,
                                 "all": any(k == "all" for k, _ in held), "fade": 0.1,
                                 "parts": sorted(i for k, i in held if k == "parts"),
                                 "meshes": sorted(i for k, i in held if k == "meshes")}, name)
    if any(k in body for k in ("x", "y", "scale", "rotation", "flip")):
        _live(name)["transform"] = None
    if "visible" in body:
        _live(name)["visible"] = None
    # the light, outline or background set here takes over from one a bot holds for now (a background deleted here can't stay on)
    held_bg = _live(name).get("background")
    for key, changed in (("light", "light" in body), ("outline", "outline" in body),
                         ("background", "background" in body or bool(held_bg and held_bg["name"]
                                                                     and not _background_name(new["backgrounds"], held_bg["name"])))):
        if changed and _live(name).get(key) is not None:
            _live(name)[key] = None
            await HUB.renderers({"type": "cmd", "avatar": name, "source": "panel", "cmd": key, "reset": True, key: new[key],
                                 "fade": 0.2}, name)
    save_config()
    await broadcast_config()
    return {"ok": True, "avatar": a}


@router.post("/api/avatars/{name}/rename")
@guarded
async def api_avatar_rename(name: str, request: Request):
    body = await _json(request)
    new = str(body.get("to") or "").strip().lower()
    if not NAME_RE.match(new):
        raise CommandError("a name is 1-32 lowercase letters, digits, _ or -")
    if any(a["name"] == new for a in CONFIG["avatars"]) or new == "all":
        raise CommandError(f"{new!r} is taken", 409)
    a = avatar(name)
    a["name"] = new
    _attach_gone(name, new)                       # what hangs from it keeps hanging
    if name in LIVE:
        LIVE[new] = LIVE.pop(name)
    save_config()
    await broadcast_config()
    return {"ok": True, "avatar": a}


@router.post("/api/avatars/{name}/delete")
@guarded
async def api_avatar_delete(name: str):
    a = avatar(name)
    CONFIG["avatars"].remove(a)
    LIVE.pop(name, None)
    _attach_gone(name, None)
    save_config()
    await broadcast_config()
    return {"ok": True}


@router.post("/api/order")
@guarded
async def api_order(request: Request):
    body = await _json(request)
    names = [str(n) for n in body.get("names") or []]
    by = {a["name"]: a for a in CONFIG["avatars"]}
    order = [by[n] for n in names if n in by] + [a for a in CONFIG["avatars"] if a["name"] not in names]
    CONFIG["avatars"] = order
    save_config()
    await broadcast_config()
    return {"ok": True, "order": [a["name"] for a in order]}


@router.post("/api/stage")
@guarded
async def api_stage(request: Request):
    CONFIG["stage"] = norm_stage({**CONFIG["stage"], **await _json(request)})
    save_config()
    await broadcast_config()
    return {"ok": True, "stage": CONFIG["stage"]}


# ---- overlays: one OBS source each, so each can be scaled and moved in OBS on its own ----

@router.get("/api/overlays")
async def api_overlays():
    return {"overlays": [overlay_info(o) for o in CONFIG["overlays"]]}


@router.post("/api/overlays")
@guarded
async def api_overlay_create(request: Request):
    body = await _json(request)
    oid = str(body.get("name") or body.get("id") or "").strip().lower()
    if not NAME_RE.match(oid):
        raise CommandError("a name is 1-32 lowercase letters, digits, _ or - (starting with a letter or digit)")
    if oid in CONFIG["overlays"]:
        raise CommandError(f"there is already an overlay called {oid!r}", 409)
    if len(CONFIG["overlays"]) >= MAX_OVERLAYS:
        raise CommandError(f"that is enough overlays (at most {MAX_OVERLAYS})")
    CONFIG["overlays"].append(oid)
    save_config()
    await broadcast_config()
    return {"ok": True, "overlay": overlay_info(oid)}


@router.post("/api/overlays/{oid}/delete")
@guarded
async def api_overlay_delete(oid: str):
    """The avatars on it are not deleted: they go to `main` (where OBS shows them again)."""
    oid = overlay_id(oid)
    if oid == DEFAULT_OVERLAY:
        raise CommandError("the main overlay cannot be deleted")
    moved = [a["name"] for a in CONFIG["avatars"] if a["overlay"] == oid]
    for a in CONFIG["avatars"]:
        if a["overlay"] == oid:
            a["overlay"] = DEFAULT_OVERLAY
    CONFIG["overlays"].remove(oid)
    CONFIG["spout"]["overlays"].pop(oid, None)        # (its Spout output goes with it)
    await sync_spout()
    save_config()
    await broadcast_config()
    return {"ok": True, "moved": moved}


@router.get("/api/avatars/{name}/info")
@guarded
async def api_avatar_info(name: str):
    return avatar_info(name)


@router.get("/api/avatars/{name}/params/live")
@guarded
async def api_avatar_live_params(name: str):
    """The model's parameter values right now, asked from the OBS overlay (else the preview)."""
    avatar(name)
    renderers = [c for c in HUB.obs() if c.wants(name)] or [c for c in HUB.of("render") if c.wants(name)]
    if not renderers:
        raise CommandError("no overlay or preview is drawing this avatar", 409)
    rid = uuid.uuid4().hex[:10]
    fut = asyncio.get_running_loop().create_future()
    WAITERS["live:" + rid] = fut
    try:
        await HUB._send(renderers[:1], {"type": "get_params", "avatar": name, "rid": rid})
        values = await asyncio.wait_for(fut, timeout=2)
    except asyncio.TimeoutError:
        raise CommandError("the overlay didn't answer", 504)
    finally:
        WAITERS.pop("live:" + rid, None)
    return {"avatar": name, "values": values}


# every command, also as its own route: POST /avatar/api/avatars/<name>/<command>
COMMANDS = ["params", "release", "parts", "release_parts", "colors", "release_colors", "color_preset", "clear_color_presets", "expression", "clear_expressions", "motion", "stop_motion", "emotion", "face",
            "look", "gesture", "throw", "transform", "visible", "stop_speaking", "lipsync", "light", "outline", "background", "item_add", "item_remove",
            "item_update", "items_clear", "attach", "detach", "reload"]


def _source(request: Request) -> str:
    """The Avatars tab marks its own calls, so they don't fill its activity log."""
    return "panel" if request.headers.get("x-hexcast-from") == "panel" else "api"


@router.post("/api/avatars/{name}/command")
@guarded
async def api_command(name: str, request: Request):
    return await command(name, await _json(request), _source(request))


@router.post("/api/avatars/{name}/speak")
@guarded
async def api_speak(name: str, request: Request):
    data, mime, opts = await _speech_bytes(request)
    if name in ("*", "all"):
        raise CommandError("speak to one avatar at a time")
    return await speak(name, data, mime, opts)


def _make_command_route(cmd_name: str):
    async def handler(name: str, request: Request):
        body = {}
        if (request.headers.get("content-length") or "0") != "0" or request.headers.get("transfer-encoding"):
            body = await _json(request)
        return await command(name, {**body, "cmd": cmd_name}, _source(request))
    handler.__name__ = f"api_{cmd_name}"
    return guarded(handler)


def _make_visibility_route(show: bool):
    async def handler(name: str, request: Request):
        body = {}
        if (request.headers.get("content-length") or "0") != "0" or request.headers.get("transfer-encoding"):
            body = await _json(request)
        body.pop("state", None)                   # /show and /hide say it themselves
        return await command(name, {**body, "cmd": "visible", "visible": show}, _source(request))
    handler.__name__ = "api_show" if show else "api_hide"
    return guarded(handler)


for _c in COMMANDS:
    router.add_api_route(f"/api/avatars/{{name}}/{_c}", _make_command_route(_c), methods=["POST"])
router.add_api_route("/api/avatars/{name}/show", _make_visibility_route(True), methods=["POST"])
router.add_api_route("/api/avatars/{name}/hide", _make_visibility_route(False), methods=["POST"])


API_ROUTES = [
    "GET  /avatar/api/status",
    "GET  /avatar/api/avatars                      every avatar's settings + live state",
    "POST /avatar/api/avatars                      {name, model, overlay} - create; POST /avatar/api/avatars/<name> {overlay} moves it",
    "GET  /avatar/api/overlays                     each overlay: its OBS path, its avatars, how many OBS sources draw it",
    "POST /avatar/api/overlays                     {name} - a new overlay (its own OBS source at /avatar/overlay/<name>)",
    "POST /avatar/api/overlays/<name>/delete       its avatars move to main",
    "GET  /avatar/api/avatars/<name>/info          the model's parameters, expressions, motions, art meshes",
    "GET  /avatar/api/avatars/<name>/params/live   parameter values right now",
    "POST /avatar/api/avatars/<name>/params        {values:{ParamMouthOpenY:1, MouthSmile:0.8}, weight, duration, for, layer}",
    "POST /avatar/api/avatars/<name>/release       {ids:[...]} or {} for all",
    "POST /avatar/api/avatars/<name>/parts         {values:{PartArmA:0, PartArmB:1}, fade, for} - show / hide parts",
    "POST /avatar/api/avatars/<name>/release_parts {ids:[...]} or {} for all",
    "POST /avatar/api/avatars/<name>/colors        {parts:{PartHair:\"#ff8800\"}, meshes:{ArtMesh12:{alpha:0}}, all:{overlay:\"#224466\"}, fade, for, save} - multiply / overlay colour and alpha of parts, art meshes, the whole model (null lets a field go)",
    "POST /avatar/api/avatars/<name>/release_colors {parts:[...], meshes:[...], all:true} or {} for everything",
    "POST /avatar/api/avatars/<name>/color_preset  {name} or {names:[...]}, state:on|off|toggle, only, for, fade - a colour preset saved on the model (a VTube Studio colour hotkey)",
    "POST /avatar/api/avatars/<name>/clear_color_presets  {fade}",
    "GET  /avatar/api/models/<id>/color_presets    the model's colour presets  |  POST {name, avatar, default} saves what that avatar looks like now (or {name, look}), POST .../<name>/delete",
    "POST /avatar/api/models/<id>/color_presets/<name>/default  {default: false for none} - the model's default colours: what an avatar starts in when it loads the model",
    "POST /avatar/api/models/<id>/color_presets/import  {vts, default} - take the art mesh colours VTube Studio saved (the model's own .vtube.json, or `vts`: another one as text) into presets: its tints as \"VTube Studio\", each colour hotkey by name",
    "POST /avatar/api/models/<id>/color_presets/<name>/as_model {name} - a preset + its model saved as a new model of the library (a full copy that starts in it)",
    "POST /avatar/api/avatars/<name>/expression    {name} or {names:[...]}, state:on|off|toggle, only, for - a PNGtuber: its states and expression pictures",
    "POST /avatar/api/avatars/<name>/motion        {name} or {group, index}, loop",
    "POST /avatar/api/avatars/<name>/emotion       {name:happy, intensity, for}",
    "POST /avatar/api/avatars/<name>/face          {smile, brows, eyes, mouth_open, cheek, mouth_x, tilt, wink_left, wink_right}",
    "POST /avatar/api/avatars/<name>/look          {x,y} -1..1, {at:camera|left|...}, {stage_x,stage_y} or {release:true}",
    "POST /avatar/api/avatars/<name>/gesture       {name:nod|shake|tilt|bounce|lean_left|lean_right|look_away|double_nod}",
    "POST /avatar/api/avatars/<name>/throw         {things:[{url, splat, mark, scale, sound, fall}] + stay, splat_sound: pictures by URL, the ones with splat leave a mark, scale = its own size (times the throw's), sound = its own clip at a hit, fall = how fast it falls in a drop; mode:drop + seconds: let go above the avatar, they land and slide off; clear: marks|all; item or items:[...], count, interval, size, force, speed, from:sides|left|right|top|random, at:head|body|<pin point>, sound, flinch} - "
    "throw things of the item library at the avatar: each one flies in, knocks the head and drops away ({} uses the avatar's Throw tab); things:[{url:\"/...\"}] throws pictures by URL instead (the Throw plugin's objects)",
    "POST /avatar/api/avatars/<name>/transform     {x,y,scale,rotation,flip, duration, save}",
    "POST /avatar/api/avatars/<name>/show | hide   {fade, save}  |  .../visible {state:on|off|toggle, fade, save} - the answer has visible",
    "POST /avatar/api/avatars/<name>/speak         audio (multipart / raw / {url} / {audio_b64}), ?wait=1",
    "POST /avatar/api/avatars/<name>/stop_speaking",
    "POST /avatar/api/avatars/<name>/lipsync       {state:on|off|toggle} - the Mouth tab's Lipsync tick box (saved); the answer has the new state",
    "POST /avatar/api/avatars/<name>/item_add      {item, x, y, scale, layer, gap, pin, anchor, locked} - anchor: one of the model's pin points, gap: a spot between its layers (GET .../info lists both); item_update takes the same",
    "POST /avatar/api/avatars/<name>/attach        {to, anchor, x, y, dx, dy, layer, follow_angle, mirror} - hang this avatar from another on the same overlay (a mini model on a head); it rides the pin point",
    "POST /avatar/api/avatars/<name>/detach        {x, y, scale, rotation, flip} - let go; back to its own spot unless you send another",
    "GET  /avatar/api/models/<id>/anchors          the model's pin points  |  POST {name, pin} saves one (the tab makes pins), POST .../<name>/delete",
    "POST /avatar/api/avatars/<name>/light         {state:on|off|toggle, ambient, ambient_amount, lights:[...], fade, save, reset} - the whole light; "
    "{name, state, kind, color, intensity, angle, blur, width, x, y, size, preset, speed, remove} - one light (a new name + kind adds it); "
    "the old {preset, color, intensity, angle, rim, rim_amount} steer the first key / rim light",
    "POST /avatar/api/avatars/<name>/outline       {state:on|off|toggle, color, width, blur, opacity, fade, save, reset} - a line around the art (stage pixels)",
    "POST /avatar/api/avatars/<name>/background    {name, state:on|off|toggle, fade, save, reset} - one of the avatar's backgrounds (the Background tab makes them); {name: \"none\"} for none",
    "GET  /avatar/api/spout                        Spout output (Shoost, VTube Studio ...): the browser that draws it, the senders, each overlay's output",
    "POST /avatar/api/spout/engine                 {install:true} downloads the fast engine (Electron, ~158 MB: frames stay on the graphics card), {remove:true}",
    "POST /avatar/api/spout/<overlay>              {state:on|off|toggle, fps:30|60, audio} - send that overlay out as a Spout sender (\"Hexcast Avatars\"), no OBS needed; POST /avatar/api/spout {browser} picks the browser",
    "POST /avatar/api/avatars/<name>/command       {cmd: <any of the above>, ...}",
    "WS   /avatar/ws/control                       every command as JSON ({cmd, avatar, ..., rid}), plus speak, list, info and the REST calls by name: "
    "status, avatars, get, params_live, overlays, models, model, items, devices, color_presets, anchors, settings, create_avatar, "
    "rename_avatar, delete_avatar, order, stage, create_overlay, delete_overlay, model_settings, save_color_preset, "
    "default_color_preset, delete_color_preset, color_preset_as_model, import_vts_colors, save_anchor, delete_anchor; events back",
]


# ---- websockets ----

# The control socket does what the REST API does, so a bot needs nothing else: every command (COMMANDS), `speak`, `list`,
# `info`, and these - each one IS its REST call (run in-process: the same checks, answers and errors). `{avatar}` /
# `{model}` / ... come from the message's fields (`model` falls back to the avatar's model); the rest of the message is
# the body. Not here: uploads and imports (files), deleting models or items, installing the runtime (the streamer accepts
# Live2D's licence) - the calls that refuse other web pages stay with REST and the Avatars tab.
SOCKET_CALLS: dict[str, tuple[str, str]] = {
    "status": ("GET", "/api/status"),
    "avatars": ("GET", "/api/avatars"),
    "get": ("GET", "/api/avatars/{avatar}"),
    "params_live": ("GET", "/api/avatars/{avatar}/params/live"),
    "overlays": ("GET", "/api/overlays"),
    "spout": ("GET", "/api/spout"),
    "spout_output": ("POST", "/api/spout/{overlay}"),
    "models": ("GET", "/api/models"),
    "model": ("GET", "/api/models/{model}"),
    "items": ("GET", "/api/items"),
    "devices": ("GET", "/api/devices"),
    "color_presets": ("GET", "/api/models/{model}/color_presets"),
    "anchors": ("GET", "/api/models/{model}/anchors"),
    "settings": ("POST", "/api/avatars/{avatar}"),
    "create_avatar": ("POST", "/api/avatars"),
    "rename_avatar": ("POST", "/api/avatars/{avatar}/rename"),
    "delete_avatar": ("POST", "/api/avatars/{avatar}/delete"),
    "order": ("POST", "/api/order"),
    "stage": ("POST", "/api/stage"),
    "create_overlay": ("POST", "/api/overlays"),
    "delete_overlay": ("POST", "/api/overlays/{overlay}/delete"),
    "model_settings": ("POST", "/api/models/{model}/settings"),
    "save_color_preset": ("POST", "/api/models/{model}/color_presets"),
    "default_color_preset": ("POST", "/api/models/{model}/color_presets/{preset}/default"),
    "delete_color_preset": ("POST", "/api/models/{model}/color_presets/{preset}/delete"),
    "color_preset_as_model": ("POST", "/api/models/{model}/color_presets/{preset}/as_model"),
    "import_vts_colors": ("POST", "/api/models/{model}/color_presets/import"),
    "save_anchor": ("POST", "/api/models/{model}/anchors"),
    "delete_anchor": ("POST", "/api/models/{model}/anchors/{anchor}/delete"),
}


async def _socket_call(kind: str, msg: dict) -> dict:
    """One of SOCKET_CALLS, as its REST call."""
    if APP is None:
        raise CommandError("the plugin is not running", 503)
    method, route = SOCKET_CALLS[kind]
    fields = {k: v for k, v in msg.items() if k not in ("cmd", "rid")}
    if kind == "create_avatar" and not fields.get("name") and fields.get("avatar"):
        fields["name"] = fields["avatar"]           # (`avatar` names it, as in every other call)
    if "{model}" in route and not fields.get("model") and fields.get("avatar"):
        fields["model"] = avatar(str(fields["avatar"]))["model"]
    params = re.findall(r"\{(\w+)\}", route)
    path = route
    for p in params:
        v = str(fields.get(p) or "").strip()
        if not v:
            raise CommandError(f"`{kind}` needs `{p}`")
        path = path.replace("{" + p + "}", quote(v, safe=""))
    body = {k: v for k, v in fields.items() if k not in params}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=APP), base_url="http://hexcast") as cl:
        r = await cl.request(method, router.prefix + path, json=body if method == "POST" else None)
    try:
        j = r.json()
    except ValueError:
        j = None
    if r.status_code >= 400:
        err = (j.get("error") or j.get("detail")) if isinstance(j, dict) else None
        return {"ok": False, "error": str(err or f"{kind} failed ({r.status_code})")}
    return {"ok": True, **j} if isinstance(j, dict) else {"ok": True, "result": j}


@router.websocket("/ws/render")
async def ws_render(ws: WebSocket):
    await ws.accept()
    q = ws.query_params
    only = {n.strip() for n in (q.get("avatar") or "").split(",") if n.strip()} or None
    role = "obs" if q.get("role", "obs") == "obs" else "preview"
    overlay = ((q.get("overlay") or "").strip().lower() or DEFAULT_OVERLAY) if role == "obs" else None
    c = Client(ws, "render", role, only, q.get("audio", "1") != "0", overlay)
    c.via = "spout" if q.get("via") == "spout" else ""
    _note_port(ws.scope.get("server"))
    HUB.loop = asyncio.get_running_loop()
    HUB.clients.add(c)
    HUB.sync_captures()
    try:
        await ws.send_text(json.dumps(snapshot()))
        while True:
            m = await ws.receive()
            if m.get("type") == "websocket.disconnect":
                break
            if m.get("text"):
                try:
                    msg = json.loads(m["text"])
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    await on_render_message(c, msg)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        HUB.clients.discard(c)
        HUB.sync_captures()
        _overlay_gone(c)


def _overlay_gone(c: Client) -> None:
    """A speak call waiting on speech that only this overlay was playing must not hang."""
    for sid, fut in list(WAITERS.items()):
        s = SPEECH.get(sid)
        if not s or fut.done():
            continue
        s.get("listeners", set()).discard(c.id)
        if not s.get("listeners"):
            fut.set_result({"event": "speech_error", "id": sid, "error": "the OBS overlay disconnected"})


@router.websocket("/ws/spout")
async def ws_spout(ws: WebSocket):
    """The hidden browser of a Spout output: {"type": "hello", "w", "h"}, then each frame as bytes (B, G, R, A, top row first)."""
    await ws.accept()
    oid = (ws.query_params.get("overlay") or DEFAULT_OVERLAY).strip().lower()
    out = SPOUT.get(oid)
    if out is None or not out.enabled:
        await ws.close(1008)                      # (an output that was switched off: its page goes too)
        return
    size = (spout_w, spout_h) = (1920, 1080)
    try:
        while True:
            m = await ws.receive()
            if m.get("type") == "websocket.disconnect":
                break
            data = m.get("bytes")
            if data is not None:
                if not out.enabled:
                    break
                out.push(data, size[0], size[1])
                if out.ask_full():                        # the sender lost track (or the page got too far ahead): a whole frame
                    await ws.send_text('{"type": "full"}')
            elif m.get("text"):
                try:
                    msg = json.loads(m["text"])
                except ValueError:
                    continue
                if msg.get("type") == "hello":
                    size = (int(_num(msg.get("w"), 16, 4096, spout_w)), int(_num(msg.get("h"), 16, 4096, spout_h)))
                elif msg.get("type") == "error":
                    out.error = f"the page: {str(msg.get('message') or '')[:200]}"
    except (WebSocketDisconnect, RuntimeError):
        pass


@router.get("/api/instance")
async def api_instance():
    """Which running Hexcast this is (asked by itself, before it opens its own page for Spout)."""
    return {"id": INSTANCE}


@router.get("/api/spout")
async def api_spout():
    """Spout output: is it possible here, the browser that draws it, and each overlay's output."""
    conf = CONFIG["spout"]
    return {"available": spout.AVAILABLE, "browser": conf["browser"], "found": spout.find_browser(conf["browser"]) if spout.AVAILABLE else None,
            "engine": spout.engine_status(_engine_dir()),
            "senders": spout.sender_names(), "overlays": {o: spout_status(o) for o in CONFIG["overlays"]}}


@router.post("/api/spout")
@guarded
async def api_spout_settings(request: Request):
    """{browser}: the path of the browser that draws Spout outputs ("" = the Chrome / Edge / Brave found on this PC)."""
    body = await _json(request)
    _note_port(request.scope.get("server"))
    if "browser" in body:
        path = str(body.get("browser") or "").strip().strip('"')
        if path and not os.path.isfile(path):
            raise CommandError(f"there is no file {path!r}")
        CONFIG["spout"]["browser"] = path
        save_config()
        await stop_spout()                        # (they start again with that browser)
        await sync_spout()
    return await api_spout()


@router.post("/api/spout/engine")
@guarded
async def api_spout_engine(request: Request):
    """{install: true}: download the fast engine (Electron, ~158 MB) - frames then stay on the graphics card: 60 fps whatever
    is drawn. {remove: true} takes it off again (the hidden browser draws Spout outputs then). GET /avatar/api/spout: progress."""
    body = await _json(request)
    check_same_origin(request)                    # (a download onto this PC: not for other web pages to start)
    if not spout.AVAILABLE:
        raise CommandError("Spout is Windows only")
    folder = _engine_dir()
    if body.get("remove"):
        await stop_spout()
        await asyncio.to_thread(spout.remove_engine, folder)
        await sync_spout()
    elif body.get("install") and not spout.INSTALL["busy"]:
        async def run() -> None:
            await asyncio.to_thread(spout.install_engine, folder)
            if spout.find_engine(folder):         # the outputs start again, on the engine
                await stop_spout()
                await sync_spout()
            await HUB.panels({"type": "spout"})
        task = asyncio.get_running_loop().create_task(run())
        _SPOUT_TASKS.add(task)
        task.add_done_callback(_SPOUT_TASKS.discard)
    return {"ok": True, "engine": spout.engine_status(folder)}


_SPOUT_TASKS: set = set()


@router.post("/api/spout/{oid}")
@guarded
async def api_spout_output(oid: str, request: Request):
    """{state: on|off|toggle (or enabled), fps: 30|60, audio}: send this overlay out as a Spout sender (Shoost ...), saved."""
    body = await _json(request)
    oid = overlay_id(oid)
    _note_port(request.scope.get("server"))
    if not spout.AVAILABLE:
        raise CommandError("Spout is Windows only")
    cur = CONFIG["spout"]["overlays"].get(oid) or _norm_spout_out({})
    on = _switch(body, cur["enabled"])
    new = _norm_spout_out({**cur, **{k: body[k] for k in ("fps", "audio") if k in body}, "enabled": cur["enabled"] if on is None else on})
    CONFIG["spout"]["overlays"][oid] = new
    save_config()
    await sync_spout()
    await HUB.panels({"type": "spout"})
    return {"ok": True, **spout_status(oid)}


@router.websocket("/ws/panel")
async def ws_panel(ws: WebSocket):
    await ws.accept()
    _note_port(ws.scope.get("server"))
    c = Client(ws, "panel")
    HUB.clients.add(c)
    try:
        await ws.send_text(json.dumps({**snapshot(), "runtime": runtime.status()}))
        while True:
            await ws.receive_text()
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        HUB.clients.discard(c)


@router.websocket("/ws/control")
async def ws_control(ws: WebSocket):
    """For bots: send {"cmd": "params", "avatar": "main", "values": {...}} - any command, "speak" with `url` or
    `audio_b64`, "list", "info", and the REST API's other calls by name (SOCKET_CALLS: settings, create_avatar ...);
    every reply carries the `rid` you sent, and events (speech_start / speech_end / motion_end ...) arrive as
    {"type": "event", ...}."""
    await ws.accept()
    c = Client(ws, "control")
    HUB.clients.add(c)
    try:
        await ws.send_text(json.dumps({"type": "hello", "avatars": [a["name"] for a in CONFIG["avatars"]],
                                       "inputs": INPUTS, "gestures": GESTURES,
                                       "commands": COMMANDS + ["speak", "list", "info"] + list(SOCKET_CALLS)}))
        while True:
            text = await ws.receive_text()
            try:
                msg = json.loads(text)
            except ValueError:
                await ws.send_text(json.dumps({"ok": False, "error": "not JSON"}))
                continue
            if not isinstance(msg, dict):
                continue
            rid = msg.get("rid")
            try:
                name = str(msg.get("avatar") or "")
                if msg.get("cmd") == "speak":
                    data, mime = b"", "application/octet-stream"
                    if msg.get("audio_b64"):
                        data = base64.b64decode(str(msg["audio_b64"]).split(",")[-1])
                        mime = _sniff(data)
                    elif msg.get("url"):
                        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as cl:
                            r = await cl.get(str(msg["url"]))
                            data, mime = r.content, (r.headers.get("content-type") or "").split(";")[0] or _sniff(r.content)
                    res = await speak(name, data, mime, {k: v for k, v in msg.items() if k not in ("audio_b64", "wait")})
                elif msg.get("cmd") == "list":
                    res = {"ok": True, "avatars": CONFIG["avatars"]}
                elif msg.get("cmd") == "info":
                    res = {"ok": True, **avatar_info(name)}
                elif msg.get("cmd") in SOCKET_CALLS:
                    res = await _socket_call(str(msg["cmd"]), msg)
                else:
                    res = await command(name, msg)
            except (CommandError, library.LibraryError) as exc:
                res = {"ok": False, "error": exc.message}
            except Exception as exc:
                res = {"ok": False, "error": f"{exc.__class__.__name__}: {exc}"}
            if rid is not None:
                res["rid"] = rid
            if rid is not None or not res.get("ok", True):
                await ws.send_text(json.dumps(res))
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        HUB.clients.discard(c)


# --------------------------------------------------------------------------------------------
# attach / detach
# --------------------------------------------------------------------------------------------

def attach(ctx) -> None:
    global STATIC_URL, APP
    library.ensure_dirs()
    STATIC_URL = str(ctx.static_url).rstrip("/")
    APP = ctx.app
    global PORT
    PORT = int(getattr(ctx, "port", PORT) or PORT)
    ctx.include_router(router)
    ctx.app.mount(library.URL, RevalidatingStaticFiles(directory=str(library.ROOT)), name="avatar-lib")
    if hasattr(ctx, "when_serving"):
        ctx.when_serving(sync_spout)               # the Spout outputs switched on: their hidden browsers
    print(f"  Avatars panel:       http://localhost:{ctx.port}/avatar", flush=True)
    print(f"  Avatars source:      http://localhost:{ctx.port}/avatar/overlay", flush=True)


async def detach() -> None:
    HUB.captures.stop_all(wait=1.0)
    await stop_spout()
    for fut in list(WAITERS.values()):
        if not fut.done():
            fut.cancel()
    WAITERS.clear()
    for b in BURSTS.values():                 # Activity lines still waiting for their window to end
        for h in (b.get("timer"), b.get("task")):
            if h is not None and not getattr(h, "done", lambda: False)():
                h.cancel()
    BURSTS.clear()
    for task in list(HUB.pcm_tasks):
        task.cancel()
    for c in list(HUB.clients):
        try:
            await asyncio.wait_for(c.ws.close(), 2)   # a renderer that stopped reading would never take the close
        except Exception:
            pass
    HUB.clients.clear()
