"""
HexCast - Captions
==================

Three things an AI vtuber's viewers ask for, on one OBS source. A Hexcast plugin (see plugin.py): install it
from the + tab and it adds

    http://localhost:4747/captions           -> the tab (where each part sits, how it looks, try-it buttons)
    http://localhost:4747/captions/overlay   -> OBS browser source (1920x1080)

  captions   what the AI is saying, as text. The bot sends it (`/captions/api/say?text=...`), with the length of
             the audio if it knows it (`duration`): a long text is shown a few lines at a time, in step with the
             speech. With the Avatars plugin, the `text` sent with an avatar's `speak` is captioned by itself.
  now        the prompt that is being answered right now (`/captions/api/now?text=...&user=...`). It stays up
             until the bot says it is over (`/captions/api/done`) - or for `for` seconds, so it cannot get stuck.
  queue      how many messages are waiting (`/captions/api/queue?count=4`, or `add=1` / `sub=1`).

Nothing here knows a bot, a chat or Twitch: whatever runs the AI tells Hexcast what to show. Each part can be
switched off, placed anywhere on the stage and styled on its own. Nothing but the settings is kept
(config/captions.json): a restart starts with an empty screen and a queue of 0.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse

from hexcast_core import paths
try:
    from hexcast_core.sockets import send as ws_send          # Hexcast 2.3+: gives up on a client that stopped reading
except ImportError:                                          # an older Hexcast: a plain send, as before
    async def ws_send(ws, text):
        await ws.send_text(text)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
CONFIG_DIR = paths.CONFIG_DIR
CONFIG_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_PATH = CONFIG_DIR / "captions.json"


def _version() -> str:
    try:
        return str(json.loads((BASE_DIR / "plugin.json").read_text(encoding="utf-8")).get("version", ""))
    except Exception:
        return ""


# Which Captions this is. The overlay page carries it and is told it again when it connects: after an update Hexcast
# closes its socket, it connects to the new Captions, and a page from before loads itself again (an OBS browser
# source otherwise keeps running the old page, which does not know the new settings, until someone refreshes it).
VERSION = _version()
SCENES_PATH = CONFIG_DIR / "captions_scenes.json"

# Fonts the streamer uploads (a font that is not on Google Fonts, or that must work with no internet). The folder
# is the one the Twitch overlays use, so a font uploaded in either tab can be picked in both.
FONT_DIR = paths.MEDIA_DIR / "overlays" / "fonts"
FONT_FORMATS = {".ttf": "truetype", ".otf": "opentype", ".woff": "woff", ".woff2": "woff2"}
FONT_MAGIC = {b"\x00\x01\x00\x00", b"true", b"OTTO", b"wOFF", b"wOF2"}      # first four bytes of a real font file
MAX_FONT_BYTES = 10 * 1024 * 1024
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")

PORT = 4747
MAX_TEXT = 4000                                      # characters of one caption / one prompt
MAX_QUEUE = 99999
ALIGN = ("center", "left", "right")
REVEAL = ("page", "word")                            # how a page of a caption comes up: all at once, or word by word
UPDOWN = ("bottom", "top", "middle")                 # the point of the captions box on its spot, up and down
VALIGN = ("top", "middle", "bottom")                 # where the words sit in a box taller than they are
TRANSFORM = ("none", "uppercase", "lowercase", "capitalize")
BG_STYLE = ("solid", "gradient", "animated", "glass", "frame", "glow", "image", "slice")
BG_FIT = ("cover", "contain", "stretch", "tile", "center")
BG_POSITION = ("center", "top", "bottom", "left", "right")
BG_REPEAT = ("stretch", "round", "repeat")
ANIM_IN = ("fade", "pop", "zoom", "rise", "drop", "right", "slide", "bounce", "blur", "flip", "none")
ANIM_OUT = ("fade", "zoom", "up", "down", "none")
PARTS = ("cap", "now", "q")

# One flat settings file. cap_* = the captions, now_* = the prompt that is playing, q_* = the queue counter.
# x, y: percent of the 1920x1080 stage. The captions hang from the point of their box the settings say (out of the
# box its bottom middle: they grow upwards), the prompt from its top middle (it grows downwards), the counter from its
# middle, unless their *_anchor_x / *_anchor_y say otherwise. Sizes are stage pixels.
DEFAULT_CONFIG: dict[str, Any] = {
    "cap_on": True, "cap_x": 50.0, "cap_y": 93.0, "cap_width": 1300, "cap_size": 44, "cap_lines": 2,
    "cap_color": "#ffffff", "cap_bg": "#000000", "cap_bg_opacity": 0.72, "cap_font": "", "cap_align": "center",
    "cap_outline": False,       # a dark edge around the letters (for captions with no box behind them)
    "cap_speed": 17.0,          # characters a second, when the call does not say how long the speech is
    "cap_linger": 1.2,          # seconds the last lines stay after the speech
    "cap_speaker": True,        # show the `speaker` of a caption in front of it
    "cap_reveal": "page",       # page: a page's lines come up together; word: its words come up one by one, as said
    "cap_sample_speaker": "AI", # the name the tab's try-it caption and the preview's sample are said by ("": none)
    "now_on": True, "now_x": 50.0, "now_y": 4.0, "now_width": 1100, "now_size": 34, "now_lines": 3,
    "now_color": "#ffffff", "now_bg": "#12121a", "now_bg_opacity": 0.88, "now_font": "",
    "now_label": "NOW ANSWERING", "now_accent": "#a78bfa", "now_user": True,
    "now_timeout": 180.0,       # seconds a prompt stays when nobody says it is over (0: until told)
    "q_on": True, "q_x": 90.0, "q_y": 5.0, "q_size": 30,
    "q_color": "#ffffff", "q_bg": "#12121a", "q_bg_opacity": 0.88, "q_font": "",
    "q_text": "{count} in queue", "q_one": "1 in queue", "q_empty": "",     # (empty: nothing is shown at 0)
    "follow_avatars": True,     # caption what an avatar of the Avatars plugin says (the `text` of its `speak`)
    "css": "",                  # extra CSS for the overlay

    # 1.2: the type of each part. weight 100-900, spacing in em, line = line height, radius = the box's corners (px),
    # outline = an edge around the letters (width px), shadow = a soft drop shadow under them.
    "cap_weight": 600, "cap_italic": False, "cap_transform": "none", "cap_spacing": 0.0, "cap_line": 1.28,
    "cap_outline_width": 2.0, "cap_outline_color": "#000000", "cap_shadow": False, "cap_radius": 13,
    "now_weight": 600, "now_italic": False, "now_transform": "none", "now_spacing": 0.0, "now_line": 1.25, "now_align": "left",
    "now_outline": False, "now_outline_width": 2.0, "now_outline_color": "#000000", "now_shadow": False, "now_radius": 14,
    "q_weight": 700, "q_italic": False, "q_transform": "none", "q_spacing": 0.0,
    "q_outline": False, "q_outline_width": 2.0, "q_outline_color": "#000000", "q_shadow": False, "q_radius": 99,
    # The headings, each with a look of its own. A font of "" is the part's font, a color of "" the color it had
    # (the caption's for the speaker, the heading's for who asked). *_size: percent of the part's text size.
    "cap_spk_above": False,     # the speaker on a line of its own, above the caption
    "cap_spk_font": "", "cap_spk_size": 100, "cap_spk_weight": 800, "cap_spk_color": "", "cap_spk_transform": "none",
    "cap_spk_spacing": 0.0,
    "now_label_font": "", "now_label_size": 52, "now_label_weight": 800, "now_label_transform": "uppercase", "now_label_spacing": 0.14,
    "now_edge": True,           # the colored edge down the left of the prompt
    "now_user_font": "", "now_user_size": 52, "now_user_weight": 700, "now_user_color": "", "now_user_transform": "none",
    "now_user_spacing": 0.02,

    # 1.4: the captions box. Its spot (cap_x, cap_y) is the point of the box cap_anchor_x (left | center | right) and
    # cap_anchor_y (bottom | top | middle) say: with the left edge on the spot the words always start at the same
    # place. cap_fixed_w: always cap_width wide (else as wide as the words, up to cap_width); cap_fixed_h: always as
    # tall as a page of cap_lines lines (else as tall as the words). cap_valign: where the words sit in a box taller
    # than they are. cap_pad_x / cap_pad_y: the space inside the box at its sides / top and bottom (px).
    "cap_anchor_x": "center", "cap_anchor_y": "bottom", "cap_fixed_w": False, "cap_fixed_h": False,
    "cap_valign": "top", "cap_pad_x": 26, "cap_pad_y": 12,

    # 1.6: the prompt and the counter hang from a point of their choice too, so they grow away from it (left: to the
    # right). now_fixed_w: the prompt's box is always now_width wide.
    "now_anchor_x": "center", "now_anchor_y": "top", "now_fixed_w": False,
    "q_anchor_x": "center", "q_anchor_y": "middle",
}

# 1.5: the options of the Twitch chat editor, for each part, so the three can look like the chat (and the names are
# the chat's with the part in front). *_transform: none | uppercase | lowercase | capitalize (was *_upper).
# The drop shadow (with *_shadow on): its color, strength (0-1), blur and offset in px. The box: *_bg_style in *_bg at
# *_bg_opacity: solid | gradient | animated (a second color and an angle) | glass (blur) | frame | glow (a border) |
# image (a picture filling the box, with its fit, anchor, opacity and darkening) | slice (a picture frame: corners
# kept, edges stretched). *_bg_image: a link to a picture (the shared library at /api/backgrounds); *_bg_pad: more
# space inside a picture; *_bg_shadow: a soft shadow under the box (px). Motion: *_anim (how the part comes up) in
# *_anim_time s, *_out (how it goes) in *_out_time s. Out of the box each part looks and moves as before 1.5.
_OLD_SHADOW = {"cap": (3.1, 6.2), "now": (2.4, 4.8), "q": (2.1, 4.2)}     # (down, blur): .07em / .14em at the old sizes
for _p in PARTS:
    DEFAULT_CONFIG.update({
        f"{_p}_shadow_color": "#000000", f"{_p}_shadow_opacity": 0.7, f"{_p}_shadow_blur": _OLD_SHADOW[_p][1],
        f"{_p}_shadow_x": 0.0, f"{_p}_shadow_y": _OLD_SHADOW[_p][0],
        f"{_p}_bg_style": "solid", f"{_p}_bg_color2": "#5b2a86", f"{_p}_bg_angle": 135, f"{_p}_bg_blur": 12,
        f"{_p}_bg_border_color": "#a78bfa", f"{_p}_bg_border_width": 2.0,
        f"{_p}_bg_image": "", f"{_p}_bg_fit": "cover", f"{_p}_bg_position": "center", f"{_p}_bg_image_opacity": 1.0,
        f"{_p}_bg_image_dim": 0.0, f"{_p}_bg_slice": 32, f"{_p}_bg_slice_width": 24, f"{_p}_bg_slice_repeat": "stretch",
        f"{_p}_bg_pad": 16, f"{_p}_bg_shadow": 0,
        f"{_p}_anim": "fade", f"{_p}_anim_time": 0.25, f"{_p}_out": "fade", f"{_p}_out_time": 0.25,
    })
_RANGES = {"cap_x": (0, 100), "cap_y": (0, 100), "cap_width": (200, 1920), "cap_size": (12, 160), "cap_lines": (1, 6),
           "cap_bg_opacity": (0, 1), "cap_speed": (4, 60), "cap_linger": (0, 20),
           "now_x": (0, 100), "now_y": (0, 100), "now_width": (200, 1920), "now_size": (12, 160), "now_lines": (1, 12),
           "now_bg_opacity": (0, 1), "now_timeout": (0, 7200),
           "q_x": (0, 100), "q_y": (0, 100), "q_size": (12, 160), "q_bg_opacity": (0, 1),
           "cap_line": (0.8, 2.5), "now_line": (0.8, 2.5),
           "cap_spk_size": (30, 300), "now_label_size": (20, 300), "now_user_size": (20, 300), "now_label_spacing": (-0.1, 1),
           "cap_pad_x": (0, 200), "cap_pad_y": (0, 150)}
for _p in ("cap", "now", "q"):
    _RANGES.update({f"{_p}_weight": (100, 900), f"{_p}_spacing": (-0.1, 1), f"{_p}_outline_width": (0.5, 12),
                    f"{_p}_radius": (0, 99)})
_RANGES.update({k: (100, 900) for k in ("cap_spk_weight", "now_label_weight", "now_user_weight")})
_RANGES.update({"cap_spk_spacing": (-0.1, 1), "now_user_spacing": (-0.1, 1)})
_CHOICES = {"cap_align": ALIGN, "now_align": ALIGN, "cap_reveal": REVEAL,
            "cap_anchor_x": ALIGN, "cap_anchor_y": UPDOWN, "cap_valign": VALIGN,
            "now_anchor_x": ALIGN, "now_anchor_y": UPDOWN, "q_anchor_x": ALIGN, "q_anchor_y": UPDOWN,
            "cap_spk_transform": TRANSFORM, "now_label_transform": TRANSFORM, "now_user_transform": TRANSFORM}
for _p in PARTS:
    _RANGES.update({f"{_p}_shadow_opacity": (0, 1), f"{_p}_shadow_blur": (0, 40), f"{_p}_shadow_x": (-30, 30),
                    f"{_p}_shadow_y": (-30, 30), f"{_p}_bg_angle": (0, 360), f"{_p}_bg_blur": (0, 40),
                    f"{_p}_bg_border_width": (0, 14), f"{_p}_bg_image_opacity": (0, 1), f"{_p}_bg_image_dim": (0, 1),
                    f"{_p}_bg_slice": (0, 300), f"{_p}_bg_slice_width": (0, 200), f"{_p}_bg_pad": (0, 120),
                    f"{_p}_bg_shadow": (0, 60), f"{_p}_anim_time": (0.05, 2), f"{_p}_out_time": (0, 3)})
    _CHOICES.update({f"{_p}_transform": TRANSFORM, f"{_p}_bg_style": BG_STYLE, f"{_p}_bg_fit": BG_FIT,
                     f"{_p}_bg_position": BG_POSITION, f"{_p}_bg_slice_repeat": BG_REPEAT,
                     f"{_p}_anim": ANIM_IN, f"{_p}_out": ANIM_OUT})
_LENGTHS = {"css": 20000}
_COLOUR = re.compile(r"^#[0-9a-fA-F]{6}$")
_PICTURE = re.compile(r"^(?:https?://|/)[^\s\"'\\<>()]{0,500}$")      # a link to a picture: no quotes, spaces or brackets
_FONT = re.compile(r"^[\w \-.']{0,80}$")


def _flag(v: Any) -> bool:
    return v if isinstance(v, bool) else str(v if v is not None else "").strip().lower() in ("1", "true", "yes", "on")


def _num(v: Any, lo: float, hi: float, default: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, f)) if math.isfinite(f) else default


def _line(v: Any, limit: int) -> str:
    return " ".join(str(v if v is not None else "").split())[:limit]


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
            v = int(round(v)) if isinstance(dv, int) else round(v, 3)
            if k.endswith("_weight"):
                v = int(round(v / 100.0)) * 100
        elif k == "css":
            v = str(v if v is not None else "")[:_LENGTHS[k]]
        elif k.endswith("_bg_image"):
            v = str(v if v is not None else "").strip()
            if not _PICTURE.match(v):
                v = ""
        else:
            v = str(v if v is not None else "").strip()[:120]
            if k.endswith(("_color", "_bg", "_accent", "_color2")) and not _COLOUR.match(v):
                v = dv
            if k.endswith("_font") and not _FONT.match(v):
                v = dv
        if k in _CHOICES and v not in _CHOICES[k]:
            v = dv
        out[k] = v
    return out


def load_config() -> dict:
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    return clean_config(_upgrade(raw))


# Up to 1.4 a part or a heading was ALL CAPITALS or not (*_upper); 1.5 has the four ways of the chat (*_transform).
# A bot or a page that still sends *_upper is understood.
_UPPER = ("cap", "now", "q", "cap_spk", "now_label", "now_user")


def _legacy_keys(raw: dict) -> dict:
    raw = dict(raw)
    for k in _UPPER:
        if f"{k}_upper" in raw:
            up = raw.pop(f"{k}_upper")
            if f"{k}_transform" not in raw:
                raw[f"{k}_transform"] = "uppercase" if _flag(up) else "none"
    return raw


def _upgrade(raw: Any) -> Any:
    """Settings saved by 1.0 / 1.1 look the same in 1.2: the corners of the boxes went with the text size, and the
    dark edge around the captions came with a shadow. Up to 1.3 the space inside the captions box went with the
    text size too (.6em at the sides, .28em above and below). Up to 1.4 the shadow under the letters went with the
    text size (.07em down, .14em blur), and the name in front of a caption had the letter spacing of the caption."""
    if not isinstance(raw, dict) or not raw:
        return raw
    raw = _legacy_keys(raw)
    if "cap_shadow_y" not in raw:                    # (written by 1.5 and later)
        for p in PARTS:
            size = _num(raw.get(f"{p}_size"), 12, 160, DEFAULT_CONFIG[f"{p}_size"])
            raw.setdefault(f"{p}_shadow_y", round(size * 0.07, 1))
            raw.setdefault(f"{p}_shadow_blur", round(size * 0.14, 1))
        if "cap_spacing" in raw:
            spk = _num(raw.get("cap_spk_size"), 30, 300, DEFAULT_CONFIG["cap_spk_size"])
            raw.setdefault("cap_spk_spacing", round(_num(raw["cap_spacing"], -0.1, 1, 0) * 100 / spk, 3))
    for p, part in (("cap", 0.3), ("now", 0.4)):
        if f"{p}_radius" not in raw and f"{p}_size" in raw:
            raw[f"{p}_radius"] = round(_num(raw[f"{p}_size"], 12, 160, DEFAULT_CONFIG[f"{p}_size"]) * part)
    if "cap_shadow" not in raw and _flag(raw.get("cap_outline")):
        raw["cap_shadow"] = True
    if "cap_pad_x" not in raw and "cap_size" in raw:
        size = _num(raw["cap_size"], 12, 160, DEFAULT_CONFIG["cap_size"])
        raw["cap_pad_x"], raw["cap_pad_y"] = round(size * 0.6), round(size * 0.28)
    return raw


def save_config(cfg: dict) -> dict:
    clean = clean_config(cfg)
    CONFIG_PATH.write_text(json.dumps(clean, indent=2), encoding="utf-8")
    return clean


CONFIG = load_config()


def font_family(file_name: str) -> str:
    """The name a font is picked by: its file name without the extension, '_' and '-' read as spaces."""
    return " ".join(re.split(r"[_\-\s]+", Path(file_name).stem)).strip() or Path(file_name).stem


def list_fonts() -> list[dict]:
    out = []
    if FONT_DIR.is_dir():
        for p in sorted(FONT_DIR.glob("*")):
            fmt = FONT_FORMATS.get(p.suffix.lower())
            if p.is_file() and fmt:
                out.append({"name": font_family(p.name), "file": p.name, "format": fmt,
                            "url": f"/media/overlays/fonts/{p.name}"})
    return out

# A place per OBS scene (with the OBS Link plugin): for a scene, any of these settings can differ from the
# ones above. {scene name: {key: value}} in config/captions_scenes.json. An overlay shows the settings of the
# scene that is live; one opened with ?scene=Name always shows that scene's.
SCENE_KEYS = ("cap_on", "cap_x", "cap_y", "cap_width", "cap_size", "cap_lines",
              "cap_anchor_x", "cap_anchor_y", "cap_fixed_w", "cap_fixed_h",
              "now_on", "now_x", "now_y", "now_width", "now_size", "now_lines", "now_anchor_x", "now_anchor_y", "now_fixed_w",
              "q_on", "q_x", "q_y", "q_size", "q_anchor_x", "q_anchor_y")
LIVE_SCENE = ""                                      # the scene that is live in OBS, as OBS Link last said


def clean_scenes(raw: Any) -> dict:
    out: dict[str, dict] = {}
    for name, over in (raw.items() if isinstance(raw, dict) else []):
        name = str(name)[:200]
        if not name or not isinstance(over, dict):
            continue
        clean = clean_config({**DEFAULT_CONFIG, **over})
        keep = {k: clean[k] for k in SCENE_KEYS if k in over}
        if keep:
            out[name] = keep
    return out


def load_scenes() -> dict:
    try:
        return clean_scenes(json.loads(SCENES_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def save_scenes(scenes: dict) -> dict:
    clean = clean_scenes(scenes)
    if clean or SCENES_PATH.exists():
        SCENES_PATH.write_text(json.dumps(clean, indent=2), encoding="utf-8")
    return clean


SCENES = load_scenes()


def _grow_from_the_aligned_side() -> None:
    """Up to 1.5 left-aligned captions still grew around the middle of their box unless its spot was moved to an edge,
    so every page started somewhere else. Settings saved by those versions now hang from the side their lines are
    aligned to: the box at its widest stays exactly where it was, in every scene. Done once (1.6 saves now_anchor_x)."""
    global CONFIG, SCENES
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    side = CONFIG["cap_align"]
    if not isinstance(raw, dict) or "now_anchor_x" in raw or side == "center":
        return
    sign = -1 if side == "left" else 1

    def moved(c: dict) -> dict:
        return {"cap_anchor_x": side, "cap_x": round(max(0.0, min(100.0, c["cap_x"] + sign * c["cap_width"] / 19.2 / 2)), 3)}

    scenes = {}
    for name, own in SCENES.items():
        eff = {**CONFIG, **own}
        if eff["cap_anchor_x"] == "center" and {"cap_x", "cap_width", "cap_anchor_x"} & set(own):
            own = {**own, **moved(eff)}
        scenes[name] = own
    if CONFIG["cap_anchor_x"] == "center":
        CONFIG = {**CONFIG, **moved(CONFIG)}
    CONFIG = save_config(CONFIG)
    SCENES = save_scenes(scenes)


_grow_from_the_aligned_side()


def config_for(scene: str | None) -> dict:
    """The settings as they are in `scene` (None or "": the ones for every scene)."""
    return {**CONFIG, **SCENES.get(scene or "", {})}


def _obs_scene() -> str:
    try:
        from hexcast_core import running_plugin
        link = running_plugin("obs_link")
        return str(link.scene() or "") if link and hasattr(link, "scene") else ""
    except Exception:
        return ""


class Problem(Exception):
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


def _err(exc: Problem) -> JSONResponse:
    return JSONResponse({"ok": False, "error": str(exc)}, status_code=exc.status)


# --------------------------------------------------------------------------
# sockets
# --------------------------------------------------------------------------

class Hub:
    def __init__(self) -> None:
        self.overlay: set[WebSocket] = set()
        self.preview: set[WebSocket] = set()         # the tab's own preview (not counted as an OBS source)
        self.panel: set[WebSocket] = set()
        self.fixed: dict[WebSocket, str] = {}        # overlays opened with ?scene=: they do not follow OBS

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

# --------------------------------------------------------------------------
# what is on screen
# --------------------------------------------------------------------------

NOW: dict | None = None                              # the prompt that is playing: {id, text, user, label, at, until}
QUEUE = 0                                            # messages waiting
CAPTION: dict | None = None                          # the last caption sent (the overlay times it): {id, text, ...}
_NOW_TASK: asyncio.Task | None = None
AVATARS = {"state": "off", "note": ""}               # the link to the Avatars plugin: off | waiting | connected
_FOLLOW: asyncio.Task | None = None


def now_msg() -> dict:
    live = NOW if NOW and (not NOW["until"] or NOW["until"] > time.time()) else None
    return {"type": "now", "now": live, "time": time.time()}


def status() -> dict:
    live = now_msg()["now"]
    return {"ok": True, "overlays": HUB.overlay_count(), "queue": QUEUE,
            "now": {k: live[k] for k in ("id", "text", "user", "label", "at", "until")} if live else None,
            "caption": CAPTION["text"] if CAPTION and CAPTION["ends"] > time.time() else "",
            "avatars": dict(AVATARS), "scene": LIVE_SCENE}


def state_msg() -> dict:
    return {"type": "state", "config": CONFIG, "scenes": SCENES, "scene_keys": list(SCENE_KEYS), "status": status()}


async def send_config() -> None:
    """Every overlay gets the settings of its scene."""
    for ws in list(HUB.overlay):
        try:
            await ws_send(ws, json.dumps({"type": "config", "config": config_for(HUB.fixed.get(ws, LIVE_SCENE))}))
        except Exception:
            HUB.overlay.discard(ws)


async def scene_changed(scene: str) -> None:
    """OBS switched scene (the OBS Link plugin says so)."""
    global LIVE_SCENE
    scene = str(scene or "")
    if scene == LIVE_SCENE:
        return
    before, LIVE_SCENE = config_for(LIVE_SCENE), scene
    if config_for(scene) != before:
        await send_config()
    await tell_panels()


async def tell_panels() -> None:
    await HUB.send(HUB.panel, state_msg())


async def say(p: dict) -> dict:
    """A caption: `text`, and if the bot knows it the `duration` of the speech in seconds (the lines then keep step
    with it; without, they go by at the tab's reading speed). `speaker` is shown in front. `color` (#rrggbb) colors
    this caption's words, not the speaker's name: one color per voice of a bot that has several. `add`: after the one
    that is up, instead of in its place."""
    global CAPTION
    text = _line(p.get("text") if p.get("text") is not None else p.get("caption"), MAX_TEXT)
    if not text:
        raise Problem("send the words: text=...")
    dur = _num(p.get("duration"), 0.2, 3600, 0) if p.get("duration") not in (None, "") else 0
    guess = dur or max(1.2, len(text) / CONFIG["cap_speed"])
    add = _flag(p.get("add"))
    start = max(time.time(), CAPTION["ends"] - CONFIG["cap_linger"]) if add and CAPTION else time.time()
    color = str(p.get("color") or "").strip()
    CAPTION = {"id": str(p.get("id") or uuid.uuid4().hex[:8])[:40], "text": text, "speaker": _line(p.get("speaker"), 60),
               "color": color if _COLOUR.match(color) else "",
               "duration": round(dur, 3), "add": add, "ends": start + guess + CONFIG["cap_linger"]}
    await HUB.send(HUB.overlay, {"type": "caption", **{k: CAPTION[k] for k in ("id", "text", "speaker", "color", "duration", "add")}})
    await tell_panels()
    return {"ok": True, "id": CAPTION["id"], "seconds": round(guess, 2), "overlays": HUB.overlay_count(),
            **({} if CONFIG["cap_on"] else {"note": "captions are switched off in the Captions tab"})}


async def caption_end(cid: str = "", cut: bool = False) -> None:
    """The speech is over (`cut`: it was stopped early): the overlay lets go of the caption `cid` (or whatever is up)."""
    global CAPTION
    if CAPTION and (not cid or CAPTION["id"] == cid):
        CAPTION = None
    await HUB.send(HUB.overlay, {"type": "caption_end", "id": cid, "cut": cut})
    await tell_panels()


def _set_queue(p: dict) -> None:
    """`count` (or `queue`) sets it; `add` / `sub` move it."""
    global QUEUE
    for k in ("count", "queue"):
        if p.get(k) not in (None, ""):
            QUEUE = int(_num(p[k], 0, MAX_QUEUE, QUEUE))
    if p.get("add") not in (None, ""):
        QUEUE = int(max(0, min(MAX_QUEUE, QUEUE + _num(p["add"], -MAX_QUEUE, MAX_QUEUE, 0))))
    if p.get("sub") not in (None, ""):
        QUEUE = int(max(0, min(MAX_QUEUE, QUEUE - _num(p["sub"], -MAX_QUEUE, MAX_QUEUE, 0))))


async def tell_queue() -> None:
    await HUB.send(HUB.overlay, {"type": "queue", "count": QUEUE})
    await tell_panels()


async def _now_over(nid: str, after: float) -> None:
    await asyncio.sleep(after)
    if NOW is not None and NOW["id"] == nid:
        await now_done()


async def now_show(p: dict) -> dict:
    """The prompt that is playing goes up, and stays until /done - or for `for` seconds (the tab's own when the call
    says nothing; 0 = until told)."""
    global NOW, _NOW_TASK
    text = _line(p.get("text") if p.get("text") is not None else p.get("prompt"), MAX_TEXT)
    if not text:
        raise Problem("send the prompt: text=...")
    stay = _num(p.get("for"), 0, 7200, CONFIG["now_timeout"]) if p.get("for") not in (None, "") else CONFIG["now_timeout"]
    at = time.time()
    NOW = {"id": uuid.uuid4().hex[:8], "text": text, "user": _line(p.get("user"), 60),
           "label": _line(p["label"], 60) if p.get("label") is not None else CONFIG["now_label"],
           "at": at, "until": at + stay if stay else 0}
    if _NOW_TASK and not _NOW_TASK.done():
        _NOW_TASK.cancel()
    _NOW_TASK = asyncio.get_running_loop().create_task(_now_over(NOW["id"], stay)) if stay else None
    if p.get("queue") not in (None, ""):             # (one call for both: "this one is up, 4 are waiting")
        _set_queue({"count": p["queue"]})
        await HUB.send(HUB.overlay, {"type": "queue", "count": QUEUE})
    await HUB.send(HUB.overlay, now_msg())
    await tell_panels()
    return {"ok": True, "id": NOW["id"], "for": stay, "queue": QUEUE, "overlays": HUB.overlay_count(),
            **({} if CONFIG["now_on"] else {"note": "the prompt is switched off in the Captions tab"})}


async def now_done(p: dict | None = None) -> dict:
    global NOW, _NOW_TASK
    was = NOW is not None
    NOW = None
    task, _NOW_TASK = _NOW_TASK, None
    if task and not task.done() and task is not asyncio.current_task():
        task.cancel()
    if p and any(p.get(k) not in (None, "") for k in ("queue", "count", "add", "sub")):
        _set_queue(p)
        await HUB.send(HUB.overlay, {"type": "queue", "count": QUEUE})
    await HUB.send(HUB.overlay, now_msg())
    await tell_panels()
    return {"ok": True, "was_up": was, "queue": QUEUE}


# --------------------------------------------------------------------------
# the Avatars plugin: what an avatar says is captioned by itself
# --------------------------------------------------------------------------

async def _avatar_event(ev: dict) -> None:
    kind = ev.get("event")
    if kind == "speech_start" and str(ev.get("text") or "").strip():
        await say({"text": ev["text"], "duration": ev.get("duration"), "id": f"av-{ev.get('id')}"})
    elif kind in ("speech_end", "speech_error"):
        await caption_end(f"av-{ev.get('id')}", cut=kind == "speech_error")


async def _follow_avatars() -> None:
    """Listen on the Avatars plugin's bot socket for its speech events (no Avatars plugin: look again now and then)."""
    import websockets                               # (comes with Hexcast: uvicorn's websocket library)
    while True:
        url = f"ws://127.0.0.1:{PORT}/avatar/ws/control"
        try:
            async with websockets.connect(url, open_timeout=4, max_size=2 ** 22) as ws:
                AVATARS.update(state="connected", note="")
                await tell_panels()
                async for raw in ws:
                    try:
                        msg = json.loads(raw)
                    except (ValueError, TypeError):
                        continue
                    if isinstance(msg, dict) and msg.get("type") == "event":
                        await _avatar_event(msg)
        except asyncio.CancelledError:
            raise
        except Exception as exc:                     # no Avatars plugin (the socket is refused), or Hexcast is stopping
            AVATARS.update(state="waiting", note=str(exc)[:120])
        if AVATARS["state"] == "connected":
            AVATARS.update(state="waiting", note="")
        try:
            await tell_panels()
        except Exception:
            pass
        await asyncio.sleep(15)


def _note_port(server: Any) -> None:
    """The port Hexcast really answers on, read off a page's own connection (it can differ from the configured one:
    a port in the start command). The link to the Avatars plugin moves there."""
    global PORT, _FOLLOW
    try:
        port = int(server[1])
    except (TypeError, ValueError, IndexError):
        return
    if port <= 0 or port == PORT:
        return
    PORT = port
    if _FOLLOW is not None and not _FOLLOW.done():
        _FOLLOW.cancel()
        _FOLLOW = None
        sync_follow()


def sync_follow() -> None:
    """The link runs while `follow_avatars` is on. Needs the running loop."""
    global _FOLLOW
    want = CONFIG["follow_avatars"]
    running = _FOLLOW is not None and not _FOLLOW.done()
    if want and not running:
        AVATARS.update(state="waiting", note="")
        _FOLLOW = asyncio.get_running_loop().create_task(_follow_avatars())
    elif not want and running:
        _FOLLOW.cancel()
        _FOLLOW = None
        AVATARS.update(state="off", note="")


# --------------------------------------------------------------------------
# routes
# --------------------------------------------------------------------------

router = APIRouter(prefix="/captions")
_NOCACHE = {"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"}

API_DOC = {
    "GET|POST /captions/api/say": "a caption: text, duration (seconds of the speech, if known: the lines keep step "
                                  "with it), speaker (shown in front), color=#rrggbb (this caption's words only, not "
                                  "the speaker's name: a color per voice), add=1 (after the one that is up, not in its "
                                  "place). Alias: /captions/api/caption",
    "GET|POST /captions/api/clear": "take the caption off (cut=1: at once, without letting the last lines linger)",
    "GET|POST /captions/api/now": "the prompt that is playing goes up and stays: text (or prompt), user, label, "
                                  "for (seconds; 0 = until /done; default: the tab's), queue (set the counter too)",
    "GET|POST /captions/api/done": "the prompt comes off. queue / add / sub move the counter in the same call. "
                                   "Alias: /captions/api/now/done",
    "GET|POST /captions/api/queue": "how many messages are waiting: count=4 sets it, add=1 / sub=1 move it; with "
                                    "nothing, answers the number",
    "GET|POST /captions/api/reset": "everything off: no caption, no prompt, a queue of 0",
    "GET /captions/api/status": "overlays connected, the prompt that is up, the queue, the caption, the Avatars link",
    "GET|POST /captions/api/config": "the settings (POST any of them): " + ", ".join(DEFAULT_CONFIG),
    "GET /captions/api/fonts": "the font files uploaded to this Hexcast: [{name, file, format, url}] (name: what a "
                               "*_font setting says). POST a file (ttf, otf, woff, woff2) to add one; "
                               "POST /captions/api/fonts/delete {file} removes it",
    "POST /captions/api/config {scene}": "a place per OBS scene (OBS Link plugin): with scene=Gaming the on / x / y / width / "
                                         "size / lines keys sent are that scene's own; reset=true gives it the shared ones back",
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
    return HTMLResponse((STATIC_DIR / "captions_panel.html").read_text(encoding="utf-8"), headers=_NOCACHE)


@router.get("/overlay", response_class=HTMLResponse)
async def overlay():
    return HTMLResponse((STATIC_DIR / "captions_overlay.html").read_text(encoding="utf-8").replace("__CAPTIONS_VERSION__", VERSION),
                        headers=_NOCACHE)


@router.get("/api")
async def api_index():
    return {"ok": True, "api": API_DOC}


@router.get("/api/status")
async def api_status():
    return status()


@router.get("/api/config")
async def api_get_config(scene: str | None = None):
    if scene is not None:                            # the settings as they are in that scene
        return {"ok": True, "scene": scene, "config": config_for(scene), "own": SCENES.get(scene, {})}
    return {"ok": True, "config": CONFIG, "defaults": DEFAULT_CONFIG, "scenes": SCENES, "scene_keys": list(SCENE_KEYS)}


@router.post("/api/config")
async def api_set_config(request: Request):
    global CONFIG
    try:
        body = json.loads((await request.body()).decode("utf-8", "replace") or "{}")
    except ValueError:
        return _err(Problem("send the settings as JSON"))
    if not isinstance(body, dict):
        return _err(Problem("send the settings as a JSON object"))
    global SCENES
    scene = str(body.get("scene") or "")[:200]
    if scene:                                        # one scene's own place: {"scene": "Gaming", "cap_y": 20} (reset: none)
        own = {} if _flag(body.get("reset")) else {**SCENES.get(scene, {}), **{k: v for k, v in body.items() if k in SCENE_KEYS}}
        SCENES = save_scenes({**{k: v for k, v in SCENES.items() if k != scene}, **({scene: own} if own else {})})
        await send_config()
        await tell_panels()
        return {"ok": True, "scene": scene, "config": config_for(scene), "own": SCENES.get(scene, {})}
    if _flag(body.get("reset")):
        body = dict(DEFAULT_CONFIG)
        SCENES = save_scenes({})
    body = _legacy_keys(body)
    CONFIG = save_config({**CONFIG, **{k: v for k, v in body.items() if k in DEFAULT_CONFIG}})
    sync_follow()
    await send_config()
    await tell_panels()
    return {"ok": True, "config": CONFIG}


@router.get("/api/fonts")
async def api_fonts():
    return {"ok": True, "fonts": list_fonts()}


@router.post("/api/fonts")
async def api_font_upload(file: UploadFile = File(...)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in FONT_FORMATS:
        return _err(Problem(f"use a ttf, otf, woff or woff2 file (got {ext or 'no extension'})"))
    content = await file.read()
    if len(content) > MAX_FONT_BYTES:
        return _err(Problem("that file is too big (10 MB at most)"))
    if content[:4] not in FONT_MAGIC:
        return _err(Problem("that does not look like a font file"))
    stem = _SAFE_NAME.sub("_", Path(file.filename or "font").stem).strip("._-") or "font"
    name = stem[:60] + ext
    FONT_DIR.mkdir(parents=True, exist_ok=True)
    (FONT_DIR / name).write_bytes(content)
    return {"ok": True, "name": font_family(name), "file": name, "fonts": list_fonts()}


@router.post("/api/fonts/delete")
async def api_font_delete(request: Request):
    p = await _params(request)
    name = Path(str(p.get("file") or p.get("name") or "")).name          # (.name: no path gets through)
    if not name or Path(name).suffix.lower() not in FONT_FORMATS:
        return _err(Problem("say which: file=..."))
    (FONT_DIR / name).unlink(missing_ok=True)
    return {"ok": True, "fonts": list_fonts()}


@router.api_route("/api/say", methods=["GET", "POST"])
@router.api_route("/api/caption", methods=["GET", "POST"])
async def api_say(request: Request):
    try:
        return await say(await _params(request))
    except Problem as exc:
        return _err(exc)


@router.api_route("/api/clear", methods=["GET", "POST"])
async def api_clear(request: Request):
    await caption_end("", cut=_flag((await _params(request)).get("cut")))
    return {"ok": True}


@router.api_route("/api/now", methods=["GET", "POST"])
async def api_now(request: Request):
    try:
        return await now_show(await _params(request))
    except Problem as exc:
        return _err(exc)


@router.api_route("/api/done", methods=["GET", "POST"])
@router.api_route("/api/now/done", methods=["GET", "POST"])
async def api_done(request: Request):
    return await now_done(await _params(request))


@router.api_route("/api/queue", methods=["GET", "POST"])
async def api_queue(request: Request):
    p = await _params(request)
    if any(p.get(k) not in (None, "") for k in ("count", "queue", "add", "sub")):
        _set_queue(p)
        await tell_queue()
    return {"ok": True, "count": QUEUE, **({} if CONFIG["q_on"] else {"note": "the queue is switched off in the Captions tab"})}


@router.api_route("/api/reset", methods=["GET", "POST"])
async def api_reset():
    global QUEUE
    QUEUE = 0
    await caption_end("", cut=True)
    await now_done()
    await tell_queue()
    return {"ok": True}


@router.websocket("/ws/overlay")
async def ws_overlay(ws: WebSocket):
    await ws.accept()
    _note_port(ws.scope.get("server"))
    HUB.overlay.add(ws)
    if ws.query_params.get("preview") == "1":
        HUB.preview.add(ws)
    if "scene" in ws.query_params:
        HUB.fixed[ws] = ws.query_params["scene"]
    try:
        await ws.send_text(json.dumps({"type": "config", "config": config_for(HUB.fixed.get(ws, LIVE_SCENE)), "version": VERSION}))
        await ws.send_text(json.dumps({"type": "queue", "count": QUEUE}))
        await ws.send_text(json.dumps(now_msg()))
        await tell_panels()
        while True:
            await ws.receive_text()
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        HUB.overlay.discard(ws)
        HUB.preview.discard(ws)
        HUB.fixed.pop(ws, None)
        try:
            await tell_panels()
        except Exception:
            pass


@router.websocket("/ws/panel")
async def ws_panel(ws: WebSocket):
    await ws.accept()
    _note_port(ws.scope.get("server"))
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
    global PORT, LIVE_SCENE
    PORT = ctx.port
    LIVE_SCENE = _obs_scene()
    ctx.app.include_router(router)
    serving = getattr(ctx, "when_serving", None)     # (Hexcast 2.2+; an older one links up on the first settings save)
    if serving:
        async def start() -> None:                   # (async: the link is a task of the running loop)
            sync_follow()
        serving(start)
    print(f"  Captions panel:      http://localhost:{ctx.port}/captions", flush=True)
    print(f"  Captions source:     http://localhost:{ctx.port}/captions/overlay", flush=True)


def detach() -> None:
    global _FOLLOW, _NOW_TASK
    for task in (_FOLLOW, _NOW_TASK):
        if task and not task.done():
            task.cancel()
    _FOLLOW = _NOW_TASK = None
    AVATARS.update(state="off", note="")
