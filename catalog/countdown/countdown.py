"""
HexCast - Countdown overlay module
===================================

A Hexcast plugin (see plugin.py): install it from the + tab and it adds:
    http://localhost:4747/countdown          -> control panel (style + timer)
    http://localhost:4747/countdown/overlay  -> OBS browser source

A single customisable countdown timer you position on a scaled 1920x1080 stage
exactly like the chat window. Two ways to run it:

  * Duration   - count down a fixed span (H:M:S) from when you press Start.
  * Target     - count down to a wall-clock time (e.g. 22:00). If that time has
                 already passed today it rolls to tomorrow.

The server holds the authoritative remaining time and streams it to the overlay,
which anchors to it and ticks locally - so clock skew between machines never
matters. Resolution is to the second; no finer.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import math
import os
import time
import urllib.parse
from pathlib import Path
from typing import Any

import httpx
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
CONFIG_PATH = CONFIG_DIR / "countdown.json"


def _version() -> str:
    try:
        return str(json.loads((BASE_DIR / "plugin.json").read_text(encoding="utf-8")).get("version", ""))
    except Exception:
        return ""


# Which Countdown this is. Its pages carry it, and are told it again when they connect: after an update Hexcast
# closes their sockets, they connect to the new one, and a page from before loads itself again (an OBS browser
# source otherwise keeps running the old page until someone refreshes it).
VERSION = _version()


def _read_static(name: str) -> str:
    path = STATIC_DIR / name
    if not path.exists():
        raise FileNotFoundError(
            f"Static file '{name}' not found at {path}. The Countdown module needs "
            f"countdown_panel.html and countdown_overlay.html in the plugin's static/ folder."
        )
    return path.read_text(encoding="utf-8")


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------

DEFAULT_CONFIG: dict[str, Any] = {
    # --- timer ---
    "mode": "duration",            # "duration" | "target"
    "duration_seconds": 300,       # used in duration mode
    "target_time": "22:00:00",     # HH:MM[:SS], server-local, used in target mode
    "autostart": False,            # start ticking as soon as an overlay connects

    # --- media cues ---
    # Auto-fire soundboard clips against the master timer. Add as many as you like.
    # Each cue is anchored to a countdown threshold (seconds remaining):
    #   anchor "start" -> the clip STARTS when the countdown hits `offset`.
    #   anchor "end"   -> the clip ENDS when the countdown hits `offset`; the
    #                     server reads the clip's playable length and works
    #                     backwards so (e.g.) intro music finishes exactly at 0:00.
    # Each cue: {"enabled": bool, "kind": "audio"|"video", "name": str,
    #            "anchor": "start"|"end", "offset": int,  (offset = seconds remaining)
    #            "hide": bool}  (hide the countdown's numbers and words while the clip plays)
    "media_cues": [],

    # --- text / format ---
    "label": "",                   # optional caption shown with the digits ("" = none)
    "label_position": "above",     # "above" | "below"
    "finished_text": "",           # shown at 0 ("" = keep showing 0:00)
    "hours_mode": "auto",          # "auto" (hide when 0) | "always" | "never"

    "font_family": "Inter",
    "font_size": 120,
    "font_weight": 800,
    "letter_spacing": 0,
    "text_color": "#ffffff",
    "label_size": 34,
    "label_color": "#b9b9c6",
    "outline": False,
    "outline_color": "#000000",
    "outline_width": 2,
    "shadow": True,

    # --- background box (same styles as chat) ---
    "bg_style": "none",            # none|solid|gradient|glass|image|slice|frame|glow
    "bubble_color": "#0b0b10",
    "bubble_opacity": 0.75,
    "bg_color2": "#1a1a2e",
    "bg_gradient_angle": 135,
    "bg_image_url": "",
    "bg_blur": 8,
    "bg_border_color": "#ff3b30",
    "bg_border_width": 2,
    "bg_slice": 32,
    "bg_slice_width": 24,
    "bg_slice_repeat": "stretch",
    "bg_pad": 24,
    "radius": 18,

    # --- placement (percentages on the 1920x1080 stage) ---
    # box_* = the digits/caption box; bg_box_* = the background panel box (its own
    # position + size, like chat/alerts). bg_full paints the background full-screen.
    "box_x": 38, "box_y": 40, "box_w": 24, "box_h": 20,
    "bg_full": False,
    "bg_box_x": 35, "bg_box_y": 36, "bg_box_w": 30, "bg_box_h": 28,
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = json.loads(json.dumps(base))
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _norm_cue(c: dict) -> dict:
    """Coerce one media cue into a clean, fully-populated dict."""
    kind = str(c.get("kind", "audio")).lower()
    if kind not in ("audio", "video"):
        kind = "audio"
    anchor = str(c.get("anchor", "end")).lower()
    if anchor not in ("start", "end"):
        anchor = "end"
    # `offset` is the canonical field; fall back to the legacy `end_offset`.
    raw_off = c.get("offset", c.get("end_offset", 0))
    try:
        off = max(0, int(float(raw_off or 0)))
    except (TypeError, ValueError):
        off = 0
    return {
        "enabled": bool(c.get("enabled", True)),
        "kind": kind,
        "name": str(c.get("name", "") or "").strip(),
        "anchor": anchor,
        "offset": off,
        "hide": bool(c.get("hide", False)),
    }


def _migrate_cues(cfg: dict) -> dict:
    """Normalise `media_cues`, migrating the legacy single-cue flat keys if present."""
    cues = cfg.get("media_cues")
    if not isinstance(cues, list):
        cues = []
    if not cues and (cfg.get("media_name") or cfg.get("media_enabled")):
        cues = [{
            "enabled": bool(cfg.get("media_enabled", False)),
            "kind": cfg.get("media_kind", "audio"),
            "name": cfg.get("media_name", ""),
            "anchor": "end",
            "offset": cfg.get("media_end_offset", 0),
        }]
    cfg["media_cues"] = [_norm_cue(c) for c in cues if isinstance(c, dict)]
    for k in ("media_enabled", "media_kind", "media_name", "media_end_offset"):
        cfg.pop(k, None)
    return cfg


def _keep_unsent_cue_settings(new: list, old: list) -> list:
    """A page from before an update does not know a cue's newer settings (the hide tick box) and sends the cues
    without them: what it leaves out stays as it was saved, for the same cue (same clip and moment)."""
    new = [c for c in new if isinstance(c, dict)]
    saved = dict(zip(_cue_keys(old), old))
    out = []
    for c, key in zip(new, _cue_keys([_norm_cue(c) for c in new])):
        if "hide" not in c and key in saved:
            c = {**c, "hide": bool(saved[key].get("hide"))}
        out.append(c)
    return out


def load_config() -> dict:
    raw = {}
    if CONFIG_PATH.exists():
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
    return _migrate_cues(_deep_merge(DEFAULT_CONFIG, raw))


def save_config(cfg: dict) -> dict:
    merged = _migrate_cues(_deep_merge(DEFAULT_CONFIG, cfg))
    CONFIG_PATH.write_text(json.dumps(merged, indent=2), encoding="utf-8")
    return merged


CONFIG = load_config()

# A place per OBS scene (with the OBS Link plugin): in a scene the timer can sit somewhere else, or be hidden.
# {scene name: {key: value}} in config/countdown_scenes.json; the keys a scene does not have are the shared
# ones above. An overlay shows the place of the scene that is live; one opened with ?scene=Name always shows
# that scene's. Fonts, colours and the timer itself are the same everywhere.
SCENES_PATH = CONFIG_PATH.with_name("countdown_scenes.json")
SCENE_BOXES = ("box_x", "box_y", "box_w", "box_h", "bg_box_x", "bg_box_y", "bg_box_w", "bg_box_h")   # % of the screen
SCENE_FLAGS = ("bg_full", "hidden")
SCENE_KEYS = SCENE_FLAGS + SCENE_BOXES
MAX_SCENES = 100
LIVE_SCENE = ""                                      # the scene that is live in OBS, as OBS Link last said


def clean_scenes(raw: Any) -> dict:
    out: dict[str, dict] = {}
    for name, over in (raw.items() if isinstance(raw, dict) else ()):
        name = str(name)[:200]
        if not name or not isinstance(over, dict) or len(out) >= MAX_SCENES:
            continue
        keep: dict[str, Any] = {}
        for k, v in over.items():
            if k in SCENE_FLAGS:
                keep[k] = bool(v)
            elif k in SCENE_BOXES:
                try:
                    keep[k] = round(max(0.0, min(100.0, float(v))), 2)
                except (TypeError, ValueError):
                    pass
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


def config_for(scene: str | None) -> dict:
    """The settings as they are in `scene` (None or "": the shared ones)."""
    own = SCENES.get(scene or "")
    return {**CONFIG, **own} if own else CONFIG


def panel_config() -> dict:
    """The settings as the API and the panel get them: the shared ones, and `scenes` (each scene's own place)."""
    return {**CONFIG, "scenes": SCENES, "scene_keys": list(SCENE_KEYS)}


def _obs_scene() -> str:
    """The scene that is live in OBS, when the OBS Link plugin is running and connected."""
    try:
        from hexcast_core import running_plugin
        link = running_plugin("obs_link")
        return str(link.scene() or "") if link and hasattr(link, "scene") else ""
    except Exception:
        return ""


# --------------------------------------------------------------------------
# timer state (in-memory; resets on restart)
# --------------------------------------------------------------------------

TIMER: dict[str, Any] = {"running": False, "ends_at": None, "remaining": None}

# --------------------------------------------------------------------------
# media cue state (in-memory)
# --------------------------------------------------------------------------
# The cue talks to the soundboard's own /index and /api/play routes, so it stays
# decoupled from hexcast's internals and honours the clip's saved trim/volume/
# cooldown. It calls the FastAPI app DIRECTLY in-process (ASGITransport) rather
# than over 127.0.0.1 - a loopback socket can be hijacked by port forwards
# (e.g. VS Code Remote-SSH auto-forwarding 4747), which silently routes the
# trigger to a different hexcast instance.
_PORT: int = 4747
_APP = None                               # FastAPI app, set by attach_countdown()
MEDIA_TASKS: list[asyncio.Task] = []     # one pending "trigger at start_epoch" task per armed cue
MEDIA_FIRED: dict[tuple, bool] = {}      # cue (see _cue_keys) -> fired this run (so a cue fires once)


def _cue_keys(cues: list) -> list[tuple]:
    """Which cue is which, for "has it played this run": its clip and its moment, not its tick boxes. So the cues
    saved again while the countdown runs (a tick box changed, another cue added, the order changed) do not play
    one twice. Two cues alike are told apart by their count."""
    seen: dict[tuple, int] = {}
    out = []
    for cue in cues:
        k = (str(cue.get("kind", "audio")), str(cue.get("name", "")).strip().lower(),
             str(cue.get("anchor", "end")), float(cue.get("offset", 0) or 0))
        seen[k] = seen.get(k, 0) + 1
        out.append(k + (seen[k],))
    return out

# A cue with "hide" on hides the countdown's numbers and words (the digits, the caption, the text at zero) from
# the moment its clip is fired until the clip has played its length - the soundboard clip's trimmed length - so
# a video runs without the timer over it. The background panel stays. Several hiding cues overlap: the timer
# shows again when the last of them is over. A clip whose length cannot be read keeps the timer hidden until
# the countdown is started again or reset. Pausing the countdown does not end it: the clip plays on.
CUE_HIDE: dict[str, float] = {"until": 0.0}     # epoch when the timer shows again (inf: until start/reset)
_CUE_HIDE_TASK: asyncio.Task | None = None


def cue_hidden() -> bool:
    return CUE_HIDE["until"] > time.time()


async def _hide_timer_for(seconds: float | None) -> None:
    """Hide the numbers and words for `seconds` from now (None: until the countdown is started again or reset)."""
    global _CUE_HIDE_TASK
    until = math.inf if seconds is None else time.time() + max(0.0, float(seconds))
    if until <= CUE_HIDE["until"]:
        return                                   # already hidden for at least that long
    was = cue_hidden()
    CUE_HIDE["until"] = until
    if _CUE_HIDE_TASK is not None and not _CUE_HIDE_TASK.done():
        _CUE_HIDE_TASK.cancel()
    _CUE_HIDE_TASK = asyncio.create_task(_show_timer_at(until)) if until != math.inf else None
    print(f"[countdown cue] timer hidden {'until start/reset' if seconds is None else f'for {seconds:.1f}s'}", flush=True)
    if not was:
        await HUB.broadcast_timer()


async def _show_timer_at(until: float) -> None:
    try:
        await asyncio.sleep(max(0.0, until - time.time()))
        if CUE_HIDE["until"] == until:
            CUE_HIDE["until"] = 0.0
            await HUB.broadcast_timer()
    except asyncio.CancelledError:
        pass


def show_timer() -> None:
    """The numbers and words show again (a new run, or a reset). The caller sends the timer round."""
    global _CUE_HIDE_TASK
    CUE_HIDE["until"] = 0.0
    if _CUE_HIDE_TASK is not None and not _CUE_HIDE_TASK.done():
        _CUE_HIDE_TASK.cancel()
    _CUE_HIDE_TASK = None


def _client() -> httpx.AsyncClient:
    if _APP is not None:
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=_APP),
                                 base_url="http://hexcast.internal", timeout=5)
    # Fallback if attach_countdown() never ran (shouldn't happen in practice).
    return httpx.AsyncClient(base_url=f"http://127.0.0.1:{_PORT}", timeout=5)


async def _clip_play_seconds(kind: str, name: str) -> float | None:
    """Playable length (seconds) of a soundboard clip, honouring its saved trim.

    Reads the soundboard's own /index so we never touch hexcast internals. The
    playable span is (end or natural duration) - start. Returns None if the clip
    can't be found or carries no duration (e.g. a static image)."""
    try:
        async with _client() as c:
            r = await c.get("/index")
            r.raise_for_status()
            idx = r.json()
    except Exception:
        return None
    nl = (name or "").strip().lower()
    if not nl:
        return None
    for item in idx.get(kind, []) or []:
        if str(item.get("name", "")).lower() == nl or str(item.get("file", "")).lower() == nl:
            start = float(item.get("start") or 0.0)
            end = item.get("end")
            span_end = float(end) if end is not None else item.get("duration")
            if span_end is None:
                return None
            return max(0.0, float(span_end) - start)
    return None


async def _fire_media_clip(kind: str, name: str) -> tuple[bool, float | None]:
    """Trigger one soundboard clip via its public /api/play endpoint. Answers whether the soundboard played it,
    and how long it plays when the soundboard says (its trimmed length)."""
    name = (name or "").strip()
    if not name:
        return False, None
    url = f"/api/play/{kind}/{urllib.parse.quote(name)}"
    try:
        async with _client() as c:
            r = await c.get(url)
            print(f"[countdown cue] /api/play {kind}/{name!r} -> {r.status_code} {r.text[:200]}", flush=True)
            if r.status_code != 200:
                return False, None
            try:
                body = r.json()
            except ValueError:
                return True, None
            if not isinstance(body, dict):
                return True, None
            # a clip still in its cooldown is answered "suppressed": nothing plays
            if body.get("ok") is False or body.get("suppressed"):
                return False, None
            length = body.get("length")
            return True, (float(length) if isinstance(length, (int, float)) and length > 0 else None)
    except Exception as exc:
        print(f"[countdown cue] /api/play failed: {exc}", flush=True)
        return False, None


async def _cue_runner(key, kind: str, name: str, delay: float,
                      hide: bool = False, length: float | None = None) -> None:
    """Sleep until the computed start moment, then fire this cue's clip once (and hide the timer while it
    plays when the cue says so; `length` is the clip's playable length when it is already known)."""
    try:
        if delay > 0:
            await asyncio.sleep(delay)
        # The world may have changed while we slept: only fire if the timer is
        # still running and this cue hasn't already fired this run.
        if MEDIA_FIRED.get(key) or not TIMER["running"]:
            print(f"[countdown cue] not firing {kind}/{name!r}: fired={MEDIA_FIRED.get(key)} "
                  f"running={TIMER['running']}", flush=True)
            return
        MEDIA_FIRED[key] = True
        print(f"[countdown cue] FIRING {kind}/{name!r}" + (" (hides the timer)" if hide else ""), flush=True)
        played, playing_for = await _fire_media_clip(kind, name)
        if hide and played:
            if playing_for is None:
                playing_for = length if length is not None else await _clip_play_seconds(kind, name)
            await _hide_timer_for(playing_for)
    except asyncio.CancelledError:
        pass


def _cancel_media_cues() -> None:
    global MEDIA_TASKS
    for t in MEDIA_TASKS:
        if not t.done():
            t.cancel()
    MEDIA_TASKS = []


async def _schedule_media_cues(reset_fired: bool = True, late: bool = True) -> None:
    """Arm (or re-arm) every enabled media cue against the current running timer.

    A cue is anchored to a countdown threshold (`offset` = seconds remaining):
      * anchor "start" -> fire when the countdown reaches `offset`:
                          start_epoch = ends_at - offset.
      * anchor "end"   -> the clip should END at `offset`, so start it its own
                          length earlier: start_epoch = ends_at - offset - clip_len.
    If a start moment is already past, the runner fires immediately as a best
    effort - unless `late` is False (the cues were saved while the countdown runs:
    a cue whose moment went by is not played the moment Save is pressed).
    Cancels any previously pending cues first."""
    global MEDIA_TASKS, MEDIA_FIRED
    _cancel_media_cues()
    if reset_fired:
        MEDIA_FIRED = {}
        show_timer()                    # a new run: the numbers show until one of its cues hides them
    if not TIMER["running"] or TIMER["ends_at"] is None:
        print("[countdown cue] skip: timer not running", flush=True)
        return
    ends_at = float(TIMER["ends_at"])
    now = time.time()
    cues = CONFIG.get("media_cues") or []
    for idx, (cue, key) in enumerate(zip(cues, _cue_keys(cues))):
        name = str(cue.get("name", "")).strip()
        if not cue.get("enabled") or not name:
            continue
        if MEDIA_FIRED.get(key):   # already fired this run (e.g. on resume, or the cues saved again)
            continue
        kind = str(cue.get("kind", "audio"))
        offset = float(cue.get("offset", 0) or 0)
        anchor = str(cue.get("anchor", "end"))
        clip_len = None
        if anchor == "start":
            start_epoch = ends_at - offset
            detail = "start-at"
        else:
            clip_len = await _clip_play_seconds(kind, name)
            if clip_len is None:
                print(f"[countdown cue] skip #{idx}: no playable length for {kind}/{name!r} "
                      f"(clip missing from /index or no duration)", flush=True)
                continue
            start_epoch = ends_at - offset - clip_len
            detail = f"end-at (len={clip_len:.2f}s)"
        delay = start_epoch - now
        if not late and delay < -1.0:
            print(f"[countdown cue] skip #{idx}: {kind}/{name!r} was due {-delay:.1f}s ago (saved mid-run)", flush=True)
            continue
        hide = bool(cue.get("hide"))
        print(f"[countdown cue] armed #{idx}: {kind}/{name!r} {detail} "
              f"offset={offset:.0f}s -> fires in {delay:.2f}s" + (" (hides the timer)" if hide else ""), flush=True)
        MEDIA_TASKS.append(asyncio.create_task(_cue_runner(key, kind, name, delay, hide, clip_len)))


def _target_epoch(hhmmss: str) -> float:
    """Epoch seconds for the next occurrence of a wall-clock time (server-local).
    If the time has already passed today, roll to tomorrow."""
    parts = str(hhmmss or "0:0:0").split(":")
    try:
        h = int(parts[0]); m = int(parts[1]) if len(parts) > 1 else 0
        s = int(parts[2]) if len(parts) > 2 else 0
    except ValueError:
        h = m = s = 0
    now = datetime.datetime.now()
    target = now.replace(hour=h % 24, minute=m % 60, second=s % 60, microsecond=0)
    if target <= now:
        target += datetime.timedelta(days=1)
    return target.timestamp()


def _initial_remaining() -> float:
    """The remaining time to show when the timer is idle (not started)."""
    if CONFIG.get("mode") == "target":
        return max(0.0, _target_epoch(CONFIG.get("target_time", "0:0:0")) - time.time())
    return float(CONFIG.get("duration_seconds", 0) or 0)


def timer_snapshot() -> dict:
    """Current remaining time + running flag for the overlay/panel, and whether a cue's clip hides the numbers."""
    if TIMER["running"] and TIMER["ends_at"] is not None:
        return {"running": True, "remaining": max(0.0, TIMER["ends_at"] - time.time()), "cue_hidden": cue_hidden()}
    rem = TIMER["remaining"]
    if rem is None:
        rem = _initial_remaining()
    return {"running": False, "remaining": float(rem), "cue_hidden": cue_hidden()}


def _apply_action(action: str, body: dict) -> None:
    now = time.time()
    if action == "start":
        secs = body.get("seconds")
        if secs is not None:                       # ad-hoc duration override
            TIMER["ends_at"] = now + max(0.0, float(secs))
        elif CONFIG.get("mode") == "target":
            TIMER["ends_at"] = _target_epoch(CONFIG.get("target_time", "0:0:0"))
        else:
            TIMER["ends_at"] = now + float(CONFIG.get("duration_seconds", 0) or 0)
        TIMER["running"] = True
        TIMER["remaining"] = None
    elif action == "pause":
        if TIMER["running"] and TIMER["ends_at"] is not None:
            TIMER["remaining"] = max(0.0, TIMER["ends_at"] - now)
        TIMER["running"] = False
        TIMER["ends_at"] = None
    elif action == "resume":
        if not TIMER["running"] and TIMER["remaining"] is not None:
            TIMER["ends_at"] = now + float(TIMER["remaining"])
            TIMER["running"] = True
            TIMER["remaining"] = None
    elif action == "reset":
        TIMER["running"] = False
        TIMER["ends_at"] = None
        TIMER["remaining"] = _initial_remaining()


# --------------------------------------------------------------------------
# websocket hub
# --------------------------------------------------------------------------

class Hub:
    def __init__(self) -> None:
        self.overlay: set[WebSocket] = set()
        self.panel: set[WebSocket] = set()
        self.fixed: dict[WebSocket, str] = {}        # overlays opened with ?scene=: they do not follow OBS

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

    async def broadcast_overlays(self) -> None:
        """Every overlay gets the settings of its scene."""
        for ws in list(self.overlay):
            try:
                await ws_send(ws, json.dumps({"type": "config", "config": config_for(self.fixed.get(ws, LIVE_SCENE))}))
            except Exception:
                self.overlay.discard(ws)

    async def broadcast_config(self) -> None:
        await self.broadcast_overlays()
        await self._send(self.panel, {"type": "config", "config": panel_config()})

    async def broadcast_timer(self) -> None:
        snap = {"type": "timer", **timer_snapshot()}
        await self._send(self.overlay, snap)
        await self._send(self.panel, snap)


HUB = Hub()


# --------------------------------------------------------------------------
# routes
# --------------------------------------------------------------------------

router = APIRouter(prefix="/countdown", tags=["countdown"])
_NOCACHE = {"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"}


def _page(name: str) -> str:
    """A page, with the version of this Countdown in it (see VERSION)."""
    return _read_static(name).replace("__COUNTDOWN_VERSION__", VERSION)


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def panel():
    return HTMLResponse(_page("countdown_panel.html"), headers=_NOCACHE)


@router.get("/overlay", response_class=HTMLResponse)
async def overlay():
    return HTMLResponse(_page("countdown_overlay.html"), headers=_NOCACHE)


@router.get("/api/status")
async def api_status():
    return {"connected": True, "overlays": len(HUB.overlay), "timer": timer_snapshot()}


async def scene_changed(scene: str) -> None:
    """OBS switched scene (the OBS Link plugin says so): the overlay moves to that scene's place."""
    global LIVE_SCENE
    scene = str(scene or "")
    if scene == LIVE_SCENE:
        return
    before, LIVE_SCENE = config_for(LIVE_SCENE), scene
    if config_for(scene) != before:
        await HUB.broadcast_overlays()


@router.get("/api/config")
async def api_get_config(scene: str | None = None):
    if scene is not None:                            # the settings as they are in that scene
        return {"ok": True, "scene": scene, "config": config_for(scene), "own": SCENES.get(scene, {})}
    return panel_config()


@router.post("/api/config")
async def api_set_config(request: Request):
    global CONFIG, SCENES
    incoming = await request.json()
    if not isinstance(incoming, dict):
        return JSONResponse({"error": "send a JSON object"}, status_code=400)
    incoming.pop("scene_keys", None)
    scene = incoming.pop("scene", None)
    if scene:
        # one scene's own place: {"scene": "Gaming", "box_x": 60, "hidden": false}; "reset": true gives it the shared one back
        scene = str(scene)[:200]
        own = {} if incoming.get("reset") else {**SCENES.get(scene, {}), **{k: v for k, v in incoming.items() if k in SCENE_KEYS}}
        SCENES = save_scenes({**{k: v for k, v in SCENES.items() if k != scene}, scene: own})
        await HUB.broadcast_config()
        return {"ok": True, "scene": scene, "config": config_for(scene), "own": SCENES.get(scene, {})}
    scenes = incoming.pop("scenes", None)            # every scene's place at once (the panel's Save)
    incoming.pop("hidden", None)                     # hiding is a scene's, never the shared setting
    cues_before = CONFIG.get("media_cues")
    if isinstance(incoming.get("media_cues"), list):
        incoming["media_cues"] = _keep_unsent_cue_settings(incoming["media_cues"], cues_before or [])
    CONFIG = save_config(_deep_merge(CONFIG, incoming))
    if isinstance(scenes, dict):
        SCENES = save_scenes(scenes)
    if TIMER["running"] and CONFIG.get("media_cues") != cues_before:
        # the cues changed while the countdown runs: they count for this run (one already played stays played)
        await _schedule_media_cues(reset_fired=False, late=False)
    await HUB.broadcast_config()
    # An idle timer's displayed remaining follows the config (duration/target),
    # so refresh it too - but never disturb a running countdown.
    if not TIMER["running"]:
        TIMER["remaining"] = None
        await HUB.broadcast_timer()
    return {"ok": True, "config": CONFIG, "scenes": SCENES}


@router.post("/api/timer")
async def api_timer(request: Request):
    body = await request.json()
    action = str(body.get("action", "")).lower()
    if action not in ("start", "pause", "resume", "reset"):
        return JSONResponse({"error": "unknown action"}, status_code=400)
    _apply_action(action, body)
    # Arm the media cue on a fresh start, re-arm (without re-firing) on resume,
    # and tear it down on pause/reset. A reset shows the numbers again; a pause leaves
    # them hidden while a cue's clip plays on.
    if action == "start":
        await _schedule_media_cues(reset_fired=True)
    elif action == "resume":
        await _schedule_media_cues(reset_fired=False)
    else:  # pause | reset
        _cancel_media_cues()
        if action == "reset":
            show_timer()
    await HUB.broadcast_timer()
    return {"ok": True, "timer": timer_snapshot()}


@router.websocket("/ws/overlay")
async def ws_overlay(ws: WebSocket):
    await ws.accept()
    HUB.overlay.add(ws)
    if "scene" in ws.query_params:                   # ?scene=Name: that scene's place, whatever is live in OBS
        HUB.fixed[ws] = ws.query_params["scene"]
    try:
        await ws.send_text(json.dumps({"type": "config", "config": config_for(HUB.fixed.get(ws, LIVE_SCENE)), "version": VERSION}))
        # Optionally kick off the countdown the moment the overlay appears.
        if CONFIG.get("autostart") and not TIMER["running"]:
            _apply_action("start", {})
            await _schedule_media_cues(reset_fired=True)
        await ws.send_text(json.dumps({"type": "timer", **timer_snapshot()}))
        while True:
            await ws.receive_text()
    except (WebSocketDisconnect, Exception):
        pass
    finally:
        HUB.overlay.discard(ws)
        HUB.fixed.pop(ws, None)


@router.websocket("/ws/panel")
async def ws_panel(ws: WebSocket):
    await ws.accept()
    HUB.panel.add(ws)
    try:
        await ws.send_text(json.dumps({"type": "config", "config": panel_config(), "version": VERSION}))
        await ws.send_text(json.dumps({"type": "timer", **timer_snapshot()}))
        while True:
            await ws.receive_text()
    except (WebSocketDisconnect, Exception):
        pass
    finally:
        HUB.panel.discard(ws)


# --------------------------------------------------------------------------
# attach
# --------------------------------------------------------------------------

def attach_countdown(app, port: int = 4747) -> None:
    """Mount the Countdown routes onto an existing FastAPI app."""
    global _PORT, _APP, LIVE_SCENE
    LIVE_SCENE = _obs_scene()
    _PORT = port
    _APP = app
    app.include_router(router)
    print(f"  Countdown panel:     http://localhost:{port}/countdown", flush=True)
    print(f"  Countdown source:    http://localhost:{port}/countdown/overlay", flush=True)
