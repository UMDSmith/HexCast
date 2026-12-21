"""
HexCast - Clips module
======================

A Hexcast plugin (see plugin.py): install it from the + tab and it adds:
    http://localhost:4747/clips          -> control panel (queue + transport)
    http://localhost:4747/clips/overlay  -> clip player (OBS browser source, the size of the whole canvas;
                                            the clip plays in a box placed on the Clips tab, per OBS scene
                                            with the OBS Link plugin)

The yt-dlp plumbing (finding yt-dlp, running it, the YouTube sign-in test) lives in the
"ytdlp" library plugin, which Clips requires and Music shares.

The streamer queues Twitch clip/VOD links (paste one URL or a whole blob of
chat spam - every twitch link in it is extracted), then fires them one at a
time at a full-window overlay. Nothing auto-advances: every clip is played
deliberately, from the panel or from a bot via GET /clips/api/play/{num}.

Playback is direct media, not the Twitch iframe: yt-dlp resolves clips to
their MP4 (optionally pre-downloaded to media/clips/ so playback is instant
and immune to URL expiry) and VODs to HLS played through hls.js. If
resolution fails (sub-only VOD, expired link), the Twitch iframe embed is
used as a best-effort fallback.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import math
import random
import re
import secrets
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi import WebSocket, WebSocketDisconnect

from hexcast_core import paths
try:
    from hexcast_core.sockets import send as ws_send          # Hexcast 2.3+: gives up on a client that stopped reading
except ImportError:                                          # an older Hexcast: a plain send, as before
    async def ws_send(ws, data):
        await (ws.send_bytes(data) if isinstance(data, bytes) else ws.send_text(data))
# The shared yt-dlp helpers live in the "ytdlp" plugin. Clips `requires` it, so the host has
# started it before this module is imported.
from hexcast_plugins.ytdlp.lib import (
    VALID_COOKIE_BROWSERS,
    has_ytdlp,
    signin_readiness,
    test_login_link,
    ytdlp_with_login,
)

# --------------------------------------------------------------------------
# paths / constants
# --------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent          # this plugin's folder
STATIC_DIR = BASE_DIR / "static"
CONFIG_DIR = paths.CONFIG_DIR
CONFIG_DIR.mkdir(parents=True, exist_ok=True)

STORE_PATH = CONFIG_DIR / "clips.json"

# Same media folder hexcast.py uses (SOUNDBOARD_MEDIA_DIR), so cached clips land under the
# mounted /media root and get served by the existing StaticFiles mount.
MEDIA_ROOT = paths.MEDIA_DIR
CLIPS_MEDIA_DIR = MEDIA_ROOT / "clips"

# Twitch link shapes we accept. The (?!embed\b) keeps a pasted embed URL from
# being read as a clip whose slug is "embed".
CLIP_PATTERNS = (
    re.compile(r"https?://clips\.twitch\.tv/(?!embed\b)([A-Za-z0-9][\w-]*)"),
    re.compile(r"https?://(?:www\.|m\.)?twitch\.tv/[A-Za-z0-9_]+/clip/([A-Za-z0-9][\w-]*)"),
)
VOD_PATTERN = re.compile(r"https?://(?:www\.|m\.)?twitch\.tv/videos/(\d+)(\?[^\s\"'<>]*)?")
# YouTube: watch links (query parsed for v= and t=), short links, shorts, live.
YT_WATCH_PATTERN = re.compile(
    r"https?://(?:www\.|m\.|music\.)?youtube\.com/watch\?([^\s\"'<>]+)")
YT_ID_PATTERNS = (
    re.compile(r"https?://youtu\.be/([A-Za-z0-9_-]{6,20})(\?[^\s\"'<>]*)?"),
    re.compile(r"https?://(?:www\.|m\.)?youtube\.com/(?:shorts|live)/([A-Za-z0-9_-]{6,20})(\?[^\s\"'<>]*)?"),
)
YT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
# Anything else: when the pasted text is a single bare URL (or a bot passes
# ?url=), it's accepted as generic media and handed to yt-dlp, which speaks
# most streaming sites. Blobs only auto-extract Twitch/YouTube links so a
# pasted chat log doesn't queue every random link in it.
GENERIC_URL = re.compile(r"https?://[^\s\"'<>]+")


def _read_static(name: str) -> str:
    path = STATIC_DIR / name
    if not path.exists():
        raise FileNotFoundError(
            f"Static file '{name}' not found at {path}. The Clips module needs "
            f"clips_panel.html and clips_overlay.html in the plugin's static/ folder."
        )
    return path.read_text(encoding="utf-8")


# --------------------------------------------------------------------------
# persistence - settings, counter and queue live together in config/clips.json
# --------------------------------------------------------------------------

DEFAULT_SETTINGS: dict[str, Any] = {
    # Off by default: everything streams straight from the source at play
    # time. Turning this on downloads clips/videos to media/clips/ on add,
    # for instant starts that survive expiring media URLs. VODs always stream.
    "predownload": False,
    # YouTube sign-in for yt-dlp: "" (not linked) | "firefox" | "chrome".
    # Only ever set by the Link button on the clips page. What's saved is the
    # browser's NAME - yt-dlp reads that browser's cookies itself at lookup
    # time; Hexcast never copies or stores them. See docs/clips.md.
    "cookies_browser": "",
    # If direct resolution fails, fall back to the site's iframe embed
    # (Twitch and YouTube only).
    "iframe_fallback": True,
    # Master volume applied by the overlay (0.0 - 1.0).
    "volume": 1.0,
    # Auto level clip loudness so clips (and !so shoutouts) come in at a
    # consistent volume. The server measures each clip's loudness with ffmpeg at
    # resolve time (streamed through ffmpeg, nothing saved to disk) and the
    # overlay attenuates louder clips down to `level_target` LUFS. Streamed
    # playback can only be turned down, so this normalises toward the target;
    # clips already quieter than the target are left as-is. Iframe fallbacks
    # can't be measured or adjusted. Needs ffmpeg.
    "level_enabled": False,
    "level_target": -16.0,          # LUFS target (EBU R128); -16 is a good stream level
    # Where the clip plays on the overlay: a box in % of the screen (top-left corner, width, height). The
    # OBS source stays the size of the whole canvas and the clip is fitted inside this box, letterboxed.
    # Full screen by default, which is how the overlay always played. With the OBS Link plugin a scene
    # can have its own box, or hide clips (see SCENES below).
    "box": {"x": 0.0, "y": 0.0, "w": 100.0, "h": 100.0},
    # Attribution label drawn over the playing clip: where it came from
    # ("twitch.tv/channelname", "youtube.com/@handle"), pulled from yt-dlp
    # metadata at resolve time. Positioned like the soundboard's edit mode:
    # center-anchored x/y in % of the clip's box (above), so it moves with the clip.
    "credit": {
        "enabled": False,
        "show_title": False,
        "font_family": "",      # blank = the overlay default (Segoe UI)
        "font_size": 30,
        "color": "#ffffff",
        "shadow": True,
        "x": 50.0,
        "y": 92.0,
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = json.loads(json.dumps(base))
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


BOX_MIN = 5.0            # % of the screen: the smallest the clip's box can be made


def clean_box(raw: Any) -> dict | None:
    """A box {x, y, w, h} in % of the screen, kept on the screen; None when it is not a box."""
    if not isinstance(raw, dict):
        return None
    try:
        x, y, w, h = (float(raw[k]) for k in ("x", "y", "w", "h"))
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (x, y, w, h)):
        return None
    w, h = (round(max(BOX_MIN, min(100.0, v)), 2) for v in (w, h))
    return {"x": round(max(0.0, min(100.0 - w, x)), 2), "y": round(max(0.0, min(100.0 - h, y)), 2), "w": w, "h": h}


def clean_settings(raw: dict) -> dict:
    out = _deep_merge(DEFAULT_SETTINGS, raw or {})
    out["box"] = clean_box(out.get("box")) or dict(DEFAULT_SETTINGS["box"])
    out.pop("hidden", None)                         # hiding is per scene only (SCENES)
    return out


def load_store() -> dict:
    raw = {}
    if STORE_PATH.exists():
        try:
            raw = json.loads(STORE_PATH.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
    return {
        "settings": clean_settings(raw.get("settings") or {}),
        "seq": int(raw.get("seq") or 0),
        "queue": [e for e in (raw.get("queue") or [])
                  if isinstance(e, dict) and e.get("id")],
        # how many times each channel has been shouted out, all-time
        "shoutout_counts": {str(k): int(v) for k, v in (raw.get("shoutout_counts") or {}).items()
                            if isinstance(v, int) and v > 0},
    }


def save_store() -> None:
    STORE_PATH.write_text(json.dumps(STORE, indent=2), encoding="utf-8")


STORE = load_store()


def settings() -> dict:
    return STORE["settings"]


# --------------------------------------------------------------------------
# a place per OBS scene (with the OBS Link plugin)
# --------------------------------------------------------------------------

# In a scene the clip can play in another box, or not be shown at all. {scene name: {"box"?: {x, y, w, h},
# "hidden"?: true}} in config/clips_scenes.json; a scene without a box of its own uses the shared one
# (settings()["box"]). An overlay plays in the place of the scene that is live in OBS; one opened with
# ?scene=Name always uses that scene's. A hidden scene shows nothing of the clip and turns its sound
# down; the clip itself plays on, so it is there again, at the right moment, when the scene changes back.
SCENES_PATH = CONFIG_DIR / "clips_scenes.json"
SCENE_KEYS = ("box", "hidden")
MAX_SCENES = 100
LIVE_SCENE = ""                                      # the scene that is live in OBS, as OBS Link last said


def clean_scenes(raw: Any) -> dict:
    out: dict[str, dict] = {}
    for name, over in (raw.items() if isinstance(raw, dict) else ()):
        name = str(name)[:200]
        if not name or not isinstance(over, dict) or len(out) >= MAX_SCENES:
            continue
        keep: dict[str, Any] = {}
        box = clean_box(over.get("box"))
        if box:
            keep["box"] = box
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


def config_for(scene: str | None) -> dict:
    """The settings as an overlay in `scene` uses them (None or "": the shared ones): its box, and
    hidden: true when the scene does not show clips."""
    own = SCENES.get(scene or "") or {}
    return {**settings(), "box": own.get("box") or settings()["box"], "hidden": bool(own.get("hidden"))}


def _obs_scene() -> str:
    """The scene that is live in OBS, when the OBS Link plugin is running and connected."""
    try:
        from hexcast_core import running_plugin
        link = running_plugin("obs_link")
        return str(link.scene() or "") if link and hasattr(link, "scene") else ""
    except Exception:
        return ""


async def scene_changed(scene: str) -> None:
    """OBS switched scene (the OBS Link plugin says so): the clip moves to that scene's place."""
    global LIVE_SCENE
    scene = str(scene or "")
    if scene == LIVE_SCENE:
        return
    before, LIVE_SCENE = config_for(LIVE_SCENE), scene
    if config_for(scene) != before:
        await HUB.broadcast_config()


# --------------------------------------------------------------------------
# runtime state
# --------------------------------------------------------------------------

class State:
    def __init__(self) -> None:
        self.started = False
        self.ytdlp_version = ""
        self.log: list[str] = []

    def note(self, msg: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        self.log.append(line)
        del self.log[:-60]
        print(f"[clips] {msg}", flush=True)


STATE = State()

# The overlay is the actual player; this is the server's source of truth,
# updated by overlay heartbeats. state: idle | loading | playing | paused.
PLAYER: dict[str, Any] = {"state": "idle", "item_id": "", "mode": "",
                          "position": 0.0, "duration": 0.0}


HAS_FFMPEG = shutil.which("ffmpeg") is not None   # needed for loudness measurement
LEVEL_MAX_DUR = 600   # don't measure anything longer than this (seconds) - too slow


def cache_path(entry: dict) -> Path:
    return CLIPS_MEDIA_DIR / f"{entry['id']}.mp4"


TITLE_MAX = 200


def entry_title(entry: dict) -> str:
    """What the item is called: the title its user gave it, else the one yt-dlp
    found. entry["title"] stays yt-dlp's, so a re-resolve never overwrites a
    rename and clearing the rename brings the original back."""
    return entry.get("custom_title") or entry.get("title") or ""


def public_entry(entry: dict) -> dict:
    out = dict(entry)
    if entry.get("custom_title"):
        out["title"] = entry["custom_title"]            # what the panel and overlay show
        out["original_title"] = entry.get("title") or ""
    p = cache_path(entry)
    if p.exists():
        try:
            out["cached"] = True
            out["cached_url"] = f"/media/clips/{entry['id']}.mp4?v={int(p.stat().st_mtime)}"
        except OSError:
            out["cached"] = False
    else:
        out["cached"] = False
    return out


def player_snapshot() -> dict:
    entry = entry_by_id(PLAYER["item_id"])
    return {
        "state": PLAYER["state"],
        "mode": PLAYER["mode"],
        "position": PLAYER["position"],
        "duration": PLAYER["duration"],
        "item": public_entry(entry) if entry else None,
    }


def status_snapshot() -> dict:
    q = STORE["queue"]
    return {
        "ok": True,
        "ytdlp": has_ytdlp(),
        "ytdlp_version": STATE.ytdlp_version,
        "player": player_snapshot(),
        "queued": sum(1 for e in q if e.get("status") == "queued"),
        "played": sum(1 for e in q if e.get("status") == "played"),
        "total": len(q),
        "shoutouts_waiting": sum(1 for s in SHOUTOUTS if _shoutout_state(s) == "waiting"),
        "shoutout_clips_waiting": len(SHOUTOUT_PENDING),
        "cookies_browser": settings().get("cookies_browser", ""),
        "signin": signin_readiness(),
        "log": STATE.log[-25:],
    }


# --------------------------------------------------------------------------
# broadcast hub
# --------------------------------------------------------------------------

class Hub:
    def __init__(self) -> None:
        self.overlay: set[WebSocket] = set()
        self.panel: set[WebSocket] = set()
        self.fixed: dict[WebSocket, str] = {}     # overlays opened with ?scene=: they do not follow OBS

    def overlay_config(self, ws: WebSocket) -> dict:
        return {"type": "config", "config": config_for(self.fixed.get(ws, LIVE_SCENE))}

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

    async def to_overlay(self, payload: dict) -> None:
        await self._send(self.overlay, payload)

    async def to_overlays(self, sockets, payload: dict) -> None:
        """Only some overlays (the ones that could not play the current item directly)."""
        await self._send(self.overlay & set(sockets), payload)

    async def to_panel(self, payload: dict) -> None:
        await self._send(self.panel, payload)

    async def broadcast_config(self) -> None:
        """Every overlay gets the settings of its scene; the panels get the shared ones and the scenes'."""
        for ws in list(self.overlay):
            try:
                await ws_send(ws, json.dumps(self.overlay_config(ws)))
            except Exception:
                self.overlay.discard(ws)
        await self.to_panel({"type": "config", "config": settings(), "scenes": SCENES, "scene": LIVE_SCENE})

    async def broadcast_queue(self) -> None:
        await self.to_panel({"type": "queue",
                             "queue": [public_entry(e) for e in STORE["queue"]]})

    async def broadcast_shoutouts(self) -> None:
        await self.to_panel({"type": "shoutouts", **shoutouts_snapshot()})

    async def broadcast_player(self) -> None:
        await self.to_panel({"type": "player", "player": player_snapshot()})


HUB = Hub()


# --------------------------------------------------------------------------
# link extraction
# --------------------------------------------------------------------------

def parse_ts(raw: str) -> float:
    """Twitch timestamps: plain seconds ("5400") or "1h30m5s" in any subset."""
    raw = (raw or "").strip()
    if not raw:
        return 0.0
    if re.fullmatch(r"\d+", raw):
        return float(raw)
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s?)?", raw)
    if not m or not any(m.groups()):
        return 0.0
    h, mn, s = (int(g or 0) for g in m.groups())
    return float(h * 3600 + mn * 60 + s)


def fmt_ts(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 3600}h{(s % 3600) // 60}m{s % 60}s"


def _yt_link(pos: int, vid: str, query: str) -> tuple[int, dict]:
    start = parse_ts((parse_qs(query or "").get("t") or [""])[0])
    url = f"https://www.youtube.com/watch?v={vid}"
    if start:
        url += f"&t={int(start)}s"
    return (pos, {"kind": "youtube", "slug": vid, "start": start, "url": url})


def link_key(link: dict) -> tuple:
    """Dedupe identity. Generic media has no meaningful slug, so the URL is it."""
    ref = link["url"] if link["kind"] == "media" else link["slug"]
    return (link["kind"], ref, link.get("start") or 0.0)


def extract_links(text: str) -> list[dict]:
    """Pull every Twitch clip/VOD and YouTube link out of an arbitrary blob of
    text, in the order they appear, deduped within the blob. If the blob is
    nothing but a single URL of some other kind, that URL is accepted as
    generic media - yt-dlp speaks most streaming sites."""
    found: list[tuple[int, dict]] = []
    for pat in CLIP_PATTERNS:
        for m in pat.finditer(text):
            slug = m.group(1)
            found.append((m.start(), {
                "kind": "clip", "slug": slug, "start": 0.0,
                "url": f"https://clips.twitch.tv/{slug}",
            }))
    for m in VOD_PATTERN.finditer(text):
        vid = m.group(1)
        start = 0.0
        query = (m.group(2) or "").lstrip("?")
        if query:
            t = (parse_qs(query).get("t") or [""])[0]
            start = parse_ts(t)
        url = f"https://www.twitch.tv/videos/{vid}"
        if start:
            url += f"?t={fmt_ts(start)}"
        found.append((m.start(), {
            "kind": "vod", "slug": vid, "start": start, "url": url,
        }))
    for m in YT_WATCH_PATTERN.finditer(text):
        vid = (parse_qs(m.group(1)).get("v") or [""])[0]
        if YT_ID_RE.match(vid):
            found.append(_yt_link(m.start(), vid, m.group(1)))
    for pat in YT_ID_PATTERNS:
        for m in pat.finditer(text):
            found.append(_yt_link(m.start(), m.group(1), (m.group(2) or "").lstrip("?")))

    if not found:
        single = text.strip()
        if GENERIC_URL.fullmatch(single):
            found.append((0, {"kind": "media", "slug": urlparse(single).netloc or "media",
                              "start": 0.0, "url": single}))

    found.sort(key=lambda x: x[0])
    out, seen = [], set()
    for _, link in found:
        key = link_key(link)
        if key not in seen:
            seen.add(key)
            out.append(link)
    return out


# --------------------------------------------------------------------------
# queue helpers
# --------------------------------------------------------------------------

# Shoutout clips play through the overlay without ever touching the queue.
EPHEMERAL: dict[str, dict] = {}
# Shoutout clips waiting their turn, chained automatically as each one ends:
# the rest of the shoutout on screen, then every shoutout asked for while it
# played, in the order they were asked for. Cleared by Stop and by any manual play.
SHOUTOUT_PENDING: list[dict] = []
# Shoutouts are looked up one at a time, so two typed at once keep their order.
_SO_LOCK = asyncio.Lock()
_SO_STARTING = False        # the next waiting clip is being started right now
_SO_STARTED = 0.0           # when the shoutout clip on screen was started (monotonic)
_SO_TASK: asyncio.Task | None = None
# A shoutout clip whose end was never reported (a frozen overlay) stops holding
# the line this long after it should have finished.
SO_STUCK_GRACE = 45.0
# What the Clips page lists: the shoutouts since Hexcast started, oldest first -
# waiting, playing and done. Not saved; only the per-channel counts are.
SHOUTOUTS: list[dict] = []
SHOUTOUTS_KEEP = 60


def _shoutout_state(so: dict) -> str:
    """waiting | playing | played | skipped (cleared or unplayable before any clip of it ran)."""
    if PLAYER["state"] != "idle" and PLAYER["item_id"] in so["ids"]:
        return "playing"
    if any(e["id"] in so["ids"] for e in SHOUTOUT_PENDING):
        return "playing" if so["started"] else "waiting"    # between two of its clips it is still the one playing
    return "played" if so["started"] else "skipped"


def shoutouts_snapshot() -> dict:
    counts = STORE["shoutout_counts"]
    rows = []
    for so in SHOUTOUTS:
        rows.append({
            "id": so["id"], "channel": so["channel"], "ts": so["ts"],
            "clips": len(so["ids"]), "started": so["started"],
            "left": sum(1 for e in SHOUTOUT_PENDING if e["id"] in so["ids"]),
            "state": _shoutout_state(so),
            "count": counts.get(so["channel"], 0),
        })
    return {
        "shoutouts": rows,
        "counts": sorted(([c, n] for c, n in counts.items()), key=lambda x: (-x[1], x[0])),
    }


def _note_shoutout(channel: str, entries: list[dict]) -> dict:
    so = {"id": f"s{secrets.token_hex(3)}", "channel": channel, "ts": time.time(),
          "ids": {e["id"] for e in entries}, "started": 0}
    SHOUTOUTS.append(so)
    spare = len(SHOUTOUTS) - SHOUTOUTS_KEEP
    for old in list(SHOUTOUTS):
        if spare <= 0:
            break
        if _shoutout_state(old) in ("played", "skipped"):
            SHOUTOUTS.remove(old)
            spare -= 1
    return so


def _note_shoutout_clip_started(entry: dict) -> None:
    for so in SHOUTOUTS:
        if entry["id"] in so["ids"]:
            so["started"] += 1
            if so["started"] == 1:      # a shoutout counts once, when its first clip goes on screen
                counts = STORE["shoutout_counts"]
                counts[so["channel"]] = counts.get(so["channel"], 0) + 1
                save_store()
            return


def entry_by_id(eid: str) -> dict | None:
    for e in STORE["queue"]:
        if e["id"] == eid:
            return e
    return EPHEMERAL.get(eid)


def entry_by_ref(ref: str) -> dict | None:
    """Bots reference items by num, id, or exact clip slug; "next" is the
    first still-queued item."""
    ref = (ref or "").strip()
    if not ref:
        return None
    if ref.lower() == "next":
        for e in STORE["queue"]:
            if e.get("status") == "queued":
                return e
        return None
    e = entry_by_id(ref)
    if e:
        return e
    if ref.isdigit():
        for e in STORE["queue"]:
            if e.get("num") == int(ref):
                return e
    for e in STORE["queue"]:
        if e.get("slug") == ref:
            return e
    return None


def add_links(links: list[dict], source: str) -> tuple[list[dict], int]:
    """Append new entries for the given links; dedupe against the queue."""
    existing = {link_key(e) for e in STORE["queue"]}
    added = []
    for link in links:
        key = link_key(link)
        if key in existing:
            continue
        existing.add(key)
        STORE["seq"] += 1
        entry = {
            "id": secrets.token_hex(4),
            "num": STORE["seq"],
            "url": link["url"],
            "kind": link["kind"],
            "slug": link["slug"],
            "start": link["start"],
            "title": "",
            "channel": "",
            "credit": "",
            "duration": None,
            "thumbnail": "",
            "status": "queued",
            "error": "",
            "added_ts": time.time(),
            "source": source,
        }
        STORE["queue"].append(entry)
        added.append(entry)
    if added:
        save_store()
    return added, len(links) - len(added)


# --------------------------------------------------------------------------
# yt-dlp - one consistent mechanism: subprocess `python -m yt_dlp`, JSON via -j
# (ytdlp_run / ytdlp_with_login / the sign-in test are in the ytdlp plugin, imported above)
# --------------------------------------------------------------------------

async def _ytdlp(*args: str, timeout: float = 120, cookies: bool = True) -> bytes:
    browser = settings().get("cookies_browser", "") if cookies else ""
    return await ytdlp_with_login(*args, timeout=timeout, browser=browser)


async def resolve_info(url: str) -> dict:
    return json.loads(await _ytdlp("-j", url, timeout=60))


_UPDATE_LOCK = asyncio.Lock()


async def update_ytdlp() -> dict:
    """Upgrade yt-dlp in place: pip when it's the module in this environment,
    its own -U self-updater when it's a standalone binary on PATH. YouTube
    breaks old yt-dlp builds all the time, so this is the first fix to try
    when YouTube items start erroring."""
    if _UPDATE_LOCK.locked():
        return {"ok": False, "error": "an update is already running"}
    async with _UPDATE_LOCK:
        if not has_ytdlp():
            return {"ok": False, "error": "yt-dlp is not installed"}
        old = STATE.ytdlp_version
        if importlib.util.find_spec("yt_dlp") is not None:
            # The solver scripts have to match the yt-dlp version.
            cmd = [sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp", "yt-dlp-ejs"]
        else:
            cmd = [shutil.which("yt-dlp") or "yt-dlp", "-U"]
        STATE.note("updating yt-dlp...")
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), 300)
        except asyncio.TimeoutError:
            proc.kill()
            STATE.note("yt-dlp update timed out")
            return {"ok": False, "error": "update timed out"}
        if proc.returncode != 0:
            lines = (out or b"").decode("utf-8", errors="replace").strip().splitlines()
            detail = lines[-1] if lines else f"updater exited {proc.returncode}"
            STATE.note(f"yt-dlp update failed: {detail}")
            return {"ok": False, "error": detail}
        try:
            ver = await _ytdlp("--version", timeout=30, cookies=False)
            STATE.ytdlp_version = ver.decode("utf-8", errors="replace").strip()
        except Exception as exc:
            STATE.note(f"yt-dlp version check failed after update: {exc}")
            return {"ok": False, "error": f"updated, but the version check failed: {exc}"}
        changed = STATE.ytdlp_version != old
        STATE.note(f"yt-dlp {STATE.ytdlp_version}"
                   + (f" (was {old})" if changed and old else " - already current"))
        return {"ok": True, "version": STATE.ytdlp_version, "old": old, "changed": changed}


def _pick_mp4(info: dict) -> str:
    for f in reversed(info.get("formats") or []):
        if f.get("ext") == "mp4" and str(f.get("protocol") or "").startswith("http") \
                and "m3u8" not in str(f.get("protocol")):
            if f.get("url"):
                return f["url"]
    return info.get("url") or ""


# Twitch started listing clips as HEVC (H.265) only. A browser without an HEVC decoder plays just the
# sound (OBS without hardware decoding: no picture, no error) or refuses it ("media error 4" in Firefox),
# but the same signed link also opens the H.264 copy in a sibling folder:
# .../landscape/hevc/source/index.mp4 -> .../landscape/h264/1080/index.mp4.
_HEVC_DIR = re.compile(r"/hevc/([^/]+)/")


def _h264_twins(info: dict) -> list[str]:
    """H.264 copies to try for a clip yt-dlp listed as HEVC, best first: each landscape format's
    twin, then the H.264 link Twitch names in the access token (720p)."""
    out: list[str] = []
    fmts = [f for f in info.get("formats") or []
            if f.get("url") and not str(f.get("format_id") or "").startswith("portrait")]
    for f in sorted(fmts, key=lambda f: f.get("height") or 0, reverse=True):
        m = _HEVC_DIR.search(f["url"])
        if not m:
            continue
        for folder in (str(f.get("height") or ""), m.group(1)):
            if folder:
                out.append(f["url"][:m.start()] + f"/h264/{folder}/" + f["url"][m.end():])
    for f in fmts:
        query = parse_qs(urlparse(f["url"]).query)
        try:
            uri = json.loads((query.get("token") or ["{}"])[0]).get("clip_uri") or ""
        except (ValueError, AttributeError):
            uri = ""
        if "/h264/" in uri:
            out.append(uri + "?" + urlparse(f["url"]).query)
        break
    return list(dict.fromkeys(out))


async def _reachable(url: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=True) as client:
            async with client.stream("GET", url, headers={"Range": "bytes=0-0"}) as r:
                return r.status_code in (200, 206)
    except httpx.HTTPError:
        return False


async def _prefer_h264(entry: dict, info: dict) -> None:
    """After _apply_info: swap a clip's HEVC link for its H.264 copy, when Twitch has one."""
    cached = _SRC_CACHE.get(entry["id"])
    if entry["kind"] != "clip" or not cached or not _HEVC_DIR.search(cached[0]):
        return
    for url in _h264_twins(info):
        if await _reachable(url):
            _SRC_CACHE[entry["id"]] = (url, cached[1], cached[2])
            return


def _pick_hls(info: dict) -> str:
    for f in reversed(info.get("formats") or []):
        if "m3u8" in str(f.get("protocol") or "") and f.get("url"):
            return f["url"]
    url = info.get("url") or ""
    return url if ".m3u8" in url else ""


def _pick_direct(info: dict) -> tuple[str, str]:
    """YouTube / generic media: best progressive format (video+audio in one
    stream, since the overlay is a plain <video>), else an HLS manifest."""
    fmts = info.get("formats") or []
    for f in reversed(fmts):
        proto = str(f.get("protocol") or "")
        if (f.get("url") and proto.startswith("http") and "m3u8" not in proto
                and f.get("vcodec") not in (None, "none")
                and f.get("acodec") not in (None, "none")):
            return f["url"], "mp4"
    for f in reversed(fmts):
        if "m3u8" in str(f.get("protocol") or "") and f.get("url") \
                and f.get("vcodec") not in (None, "none"):
            return f["url"], "hls"
    url = info.get("url") or ""
    if url:
        return url, ("hls" if ".m3u8" in url else "mp4")
    return "", ""


# Resolved media URLs are short-lived; remember them briefly so play-right-
# after-add doesn't resolve twice.
_SRC_CACHE: dict[str, tuple[str, str, float]] = {}   # id -> (url, mode, when)
_SRC_TTL = 240.0
_RESOLVING: set[str] = set()


def _credit_for(entry: dict, info: dict) -> str:
    """Attribution line for the overlay: the channel the media came from.
    Field choice is per-extractor: for Twitch clips "channel" is the
    broadcaster ("uploader" is whoever made the clip); VODs only carry
    uploader/uploader_id; YouTube's uploader_id is the @handle."""
    kind = entry["kind"]
    if kind == "clip":
        name = info.get("channel") or info.get("creator") or ""
        if not name:
            m = re.search(r"twitch\.tv/([A-Za-z0-9_]+)/clip/",
                          info.get("webpage_url") or "")
            name = m.group(1) if m else ""
        return f"twitch.tv/{name}" if name else ""
    if kind == "vod":
        name = info.get("uploader_id") or info.get("uploader") or ""
        return f"twitch.tv/{name}" if name else ""
    if kind == "youtube":
        handle = str(info.get("uploader_id") or "")
        if handle.startswith("@"):
            return f"youtube.com/{handle}"
        return info.get("channel") or info.get("uploader") or ""
    # generic media: the uploader name if the site reports one, else the host
    return (info.get("uploader") or info.get("channel")
            or urlparse(entry.get("url") or "").netloc.replace("www.", ""))


def _apply_info(entry: dict, info: dict) -> None:
    entry["title"] = info.get("title") or entry["title"] or entry["slug"]
    entry["channel"] = (info.get("channel") or info.get("uploader")
                        or entry.get("channel") or "")
    entry["credit"] = _credit_for(entry, info) or entry.get("credit") or ""
    if info.get("duration"):
        entry["duration"] = round(float(info["duration"]), 2)
    entry["thumbnail"] = info.get("thumbnail") or entry["thumbnail"]
    entry["error"] = ""
    if entry["kind"] == "clip":
        url, mode = _pick_mp4(info), "mp4"
    elif entry["kind"] == "vod":
        url, mode = _pick_hls(info), "hls"
    else:
        url, mode = _pick_direct(info)
    if url:
        _SRC_CACHE[entry["id"]] = (url, mode, time.monotonic())


async def resolve_entry(eid: str) -> None:
    """Background metadata resolution after add (and pre-download for clips)."""
    entry = entry_by_id(eid)
    if entry is None or eid in _RESOLVING:
        return
    _RESOLVING.add(eid)
    try:
        try:
            info = await resolve_info(entry["url"])
        except Exception as exc:
            entry["error"] = str(exc)
            STATE.note(f"could not resolve #{entry['num']} {entry['url']}: {exc}")
            save_store()
            await HUB.broadcast_queue()
            return
        _apply_info(entry, info)
        await _prefer_h264(entry, info)
        save_store()
        await HUB.broadcast_queue()
        if settings().get("level_enabled") and entry["kind"] != "vod":
            asyncio.create_task(measure_entry(entry))   # background; ready by play time
        if entry["kind"] != "vod" and settings().get("predownload") \
                and not cache_path(entry).exists():
            await download_clip(entry)
    finally:
        _RESOLVING.discard(eid)


async def download_clip(entry: dict) -> None:
    """Pre-download a clip's MP4 to media/clips/{id}.mp4. Downloads go through
    the system temp dir and are moved into place in one rename - media/ is
    watched recursively by the soundboard, and a chunked download in there
    would trigger a re-index per write."""
    target = cache_path(entry)
    if target.exists():
        return
    tmp = Path(tempfile.gettempdir()) / f"hexcast_clip_{entry['id']}.mp4"
    source = entry["url"]
    cached = _SRC_CACHE.get(entry["id"])
    if entry["kind"] == "clip" and cached and "/h264/" in cached[0]:
        fmt, source = [], cached[0]       # the H.264 copy _prefer_h264 found (yt-dlp lists HEVC)
    elif entry["kind"] == "clip":
        fmt = ["-f", "b[ext=mp4]/b"]
    else:
        # YouTube (and most sites) serve the good streams video-only + audio-
        # only; yt-dlp merges them with ffmpeg.
        fmt = ["-f", "bv*[height<=1080]+ba/b[height<=1080]/b",
               "--merge-output-format", "mp4"]
    try:
        await _ytdlp(*fmt, "-o", str(tmp), source, timeout=300)
    except Exception as exc:
        STATE.note(f"pre-download failed for #{entry['num']} ({exc}) - will stream instead")
        tmp.unlink(missing_ok=True)
        return
    if tmp.exists():
        CLIPS_MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        shutil.move(str(tmp), str(target))
        STATE.note(f"cached #{entry['num']} {entry_title(entry) or entry['slug']} "
                   f"({target.stat().st_size // 1024} KB)")
        await HUB.broadcast_queue()


# --------------------------------------------------------------------------
# loudness leveling - measured server-side (no download), applied as attenuation
# --------------------------------------------------------------------------

def _level_for(entry: dict) -> float:
    """Per-clip playback gain (<=1.0). 1.0 when leveling is off or unmeasured."""
    if not settings().get("level_enabled"):
        return 1.0
    g = entry.get("gain")
    return float(g) if g else 1.0


async def measure_lufs(url: str) -> float | None:
    """Integrated loudness (LUFS) of a media URL, via ffmpeg's loudnorm analysis.
    Streams the audio through ffmpeg (audio only) and discards it - nothing is
    written to disk. Returns None on failure / no ffmpeg."""
    if not HAS_FFMPEG or not url:
        return None
    target = float(settings().get("level_target", -16.0))
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-i", url,
           "-map", "0:a:0", "-af", f"loudnorm=I={target}:print_format=json",
           "-f", "null", "-"]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        try:
            _, err = await asyncio.wait_for(proc.communicate(), timeout=90)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except Exception:
                pass
            return None
    except Exception:
        return None
    m = re.search(rb'"input_i"\s*:\s*"(-?[0-9.]+)"', err or b"")
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


async def measure_entry(entry: dict) -> None:
    """Measure a clip's loudness and store a per-clip attenuation gain toward the
    target. Skips VODs and over-long media. If the clip is playing right now, the
    new level is pushed to the overlay so it corrects mid-play."""
    if not (HAS_FFMPEG and settings().get("level_enabled")):
        return
    if entry.get("gain") is not None or entry.get("kind") == "vod":
        return
    dur = entry.get("duration") or 0
    if dur and dur > LEVEL_MAX_DUR:
        return
    cached = _SRC_CACHE.get(entry["id"])
    if not cached or cached[1] in ("iframe", "hls"):
        return
    lufs = await measure_lufs(cached[0])
    if lufs is None:
        return
    target = float(settings().get("level_target", -16.0))
    gain = max(0.05, min(1.0, 10 ** ((target - lufs) / 20.0)))
    entry["lufs"] = round(lufs, 1)
    entry["gain"] = round(gain, 3)
    STATE.note(f"leveled #{entry.get('num','?')}: {lufs:.1f} LUFS -> gain {gain:.2f}")
    if entry.get("id") == PLAYER["item_id"]:
        await HUB.to_overlay({"type": "level", "level": _level_for(entry)})
    save_store()
    await HUB.broadcast_queue()


# --------------------------------------------------------------------------
# player control - the server is the source of truth, the overlay executes
# --------------------------------------------------------------------------

_IFRAME_TIMER: asyncio.Task | None = None
# Overlays that reported a playback error for the current item: each shows the embed (or nothing) on
# its own, so a browser tab that can't decode a clip doesn't knock OBS off the direct video.
GAVE_UP: set[WebSocket] = set()


def _cancel_iframe_timer() -> None:
    global _IFRAME_TIMER
    if _IFRAME_TIMER and not _IFRAME_TIMER.done():
        _IFRAME_TIMER.cancel()
    _IFRAME_TIMER = None


def iframe_source(entry: dict) -> dict | None:
    """Embed fallback. Twitch needs parent=<hostname>, which only the browser
    knows, so the overlay builds the final URL. Generic media has no embed."""
    if entry["kind"] == "media":
        return None
    return {"mode": "iframe", "kind": entry["kind"], "slug": entry["slug"],
            "start": entry.get("start") or 0.0}


async def build_source(entry: dict) -> dict:
    """Work out how the overlay should play this entry. Raises on failure."""
    start = entry.get("start") or 0.0
    target = cache_path(entry)
    if target.exists():
        return {"mode": "file",
                "url": f"/media/clips/{entry['id']}.mp4?v={int(target.stat().st_mtime)}",
                "start": start}

    cached = _SRC_CACHE.get(entry["id"])
    if cached and time.monotonic() - cached[2] < _SRC_TTL:
        url, mode = cached[0], cached[1]
    else:
        info = await resolve_info(entry["url"])
        _apply_info(entry, info)
        await _prefer_h264(entry, info)
        save_store()
        await HUB.broadcast_queue()
        c = _SRC_CACHE.get(entry["id"])
        url, mode = (c[0], c[1]) if c else ("", "")
    if not url:
        raise RuntimeError("no playable format found")
    return {"mode": mode, "url": url, "start": start}


async def play_entry(entry: dict) -> dict:
    _cancel_iframe_timer()
    GAVE_UP.clear()
    if PLAYER["item_id"] != entry["id"]:
        EPHEMERAL.pop(PLAYER["item_id"], None)   # replaced mid-play
    start = entry.get("start") or 0.0
    PLAYER.update(state="loading", item_id=entry["id"], mode="",
                  position=start, duration=entry.get("duration") or 0.0)
    await HUB.broadcast_player()

    try:
        src = await build_source(entry)
    except Exception as exc:
        entry["error"] = str(exc)
        src = iframe_source(entry) if settings().get("iframe_fallback") else None
        if src is None:
            PLAYER.update(state="idle", item_id="", mode="", position=0.0, duration=0.0)
            save_store()
            await HUB.broadcast_queue()
            await HUB.broadcast_player()
            STATE.note(f"cannot play #{entry['num']}: {exc}")
            return {"ok": False, "error": str(exc)}
        STATE.note(f"direct playback failed for #{entry['num']} ({exc}) - trying the embed")
        save_store()
        await HUB.broadcast_queue()

    # Measure loudness for a not-yet-measured clip (e.g. shoutouts that play
    # immediately) in the background; it pushes a level correction when ready.
    if settings().get("level_enabled") and entry.get("gain") is None \
            and entry["kind"] != "vod" and src.get("mode") in ("mp4", "file"):
        asyncio.create_task(measure_entry(entry))

    PLAYER.update(state="playing", mode=src["mode"])
    await HUB.to_overlay({"type": "play", "item": public_entry(entry),
                          "src": src, "volume": settings().get("volume", 1.0),
                          "level": _level_for(entry)})
    await HUB.broadcast_player()
    STATE.note(f"playing #{entry['num']} {entry_title(entry) or entry['slug']} ({src['mode']})")

    if src["mode"] == "iframe" and entry.get("duration"):
        # The iframe can't report ended; clear it ourselves when it should be done.
        _schedule_iframe_finish(entry, float(entry["duration"]) - start + 4.0)
    return {"ok": True, "player": player_snapshot()}


def _schedule_iframe_finish(entry: dict, delay: float) -> None:
    global _IFRAME_TIMER

    async def _wait() -> None:
        await asyncio.sleep(max(2.0, delay))
        if PLAYER["item_id"] == entry["id"] and PLAYER["mode"] == "iframe":
            await finish_current(mark_played=True)
            await HUB.to_overlay({"type": "stop"})

    _IFRAME_TIMER = asyncio.create_task(_wait())


async def finish_current(mark_played: bool) -> None:
    _cancel_iframe_timer()
    # it ended on an overlay playing it directly; the embed can't tell, so clear it elsewhere
    await HUB.to_overlays(GAVE_UP, {"type": "stop"})
    GAVE_UP.clear()
    entry = entry_by_id(PLAYER["item_id"])
    if entry and mark_played and entry.get("status") != "played" \
            and PLAYER["item_id"] not in EPHEMERAL:
        entry["status"] = "played"
        save_store()
    EPHEMERAL.pop(PLAYER["item_id"], None)
    PLAYER.update(state="idle", item_id="", mode="", position=0.0, duration=0.0)
    await HUB.broadcast_queue()
    await HUB.broadcast_player()
    await HUB.broadcast_shoutouts()
    _kick_shoutouts()


def _drop_pending_shoutouts() -> None:
    for e in SHOUTOUT_PENDING:
        EPHEMERAL.pop(e["id"], None)
    SHOUTOUT_PENDING.clear()


def _shoutout_on_screen() -> dict | None:
    """The shoutout clip playing now, when a new shoutout should wait for it."""
    entry = EPHEMERAL.get(PLAYER["item_id"])
    if entry is None or PLAYER["state"] == "idle":
        return None
    if not HUB.overlay:
        return None             # no overlay is connected: nothing will ever report its end
    if PLAYER["state"] != "paused":
        length = float(PLAYER["duration"] or entry.get("duration") or 60.0)
        if time.monotonic() - _SO_STARTED > length + SO_STUCK_GRACE:
            return None         # its end was never reported
    return entry


async def _next_shoutout() -> dict | None:
    """Start the first waiting shoutout clip that will play; returns it."""
    global _SO_STARTING, _SO_STARTED
    _SO_STARTING = True
    try:
        while SHOUTOUT_PENDING:
            nxt = SHOUTOUT_PENDING.pop(0)
            _SO_STARTED = time.monotonic()
            if (await play_entry(nxt)).get("ok"):
                _note_shoutout_clip_started(nxt)
                return nxt
            EPHEMERAL.pop(nxt["id"], None)
        return None
    finally:
        _SO_STARTING = False
        await HUB.broadcast_shoutouts()


def _kick_shoutouts() -> None:
    global _SO_TASK, _SO_STARTING
    if SHOUTOUT_PENDING and not _SO_STARTING:
        _SO_STARTING = True     # before the task first runs, so nothing else starts one too
        _SO_TASK = asyncio.create_task(_next_shoutout())


async def stop_playback() -> dict:
    """Stop = clear the overlay, item stays queued and is NOT marked played."""
    playing = PLAYER["state"] in ("playing", "paused", "loading")
    _cancel_iframe_timer()
    GAVE_UP.clear()
    _drop_pending_shoutouts()
    EPHEMERAL.pop(PLAYER["item_id"], None)
    PLAYER.update(state="idle", item_id="", mode="", position=0.0, duration=0.0)
    await HUB.to_overlay({"type": "stop"})
    await HUB.broadcast_player()
    await HUB.broadcast_shoutouts()
    return {"ok": True, "was_playing": playing}


async def set_paused(paused: bool) -> dict:
    if PLAYER["state"] not in ("playing", "paused"):
        return {"ok": False, "error": "nothing is playing"}
    if PLAYER["mode"] == "iframe":
        return {"ok": False, "error": "the Twitch embed fallback cannot be paused"}
    PLAYER["state"] = "paused" if paused else "playing"
    await HUB.to_overlay({"type": "pause" if paused else "resume"})
    await HUB.broadcast_player()
    return {"ok": True, "player": player_snapshot()}


async def _handle_overlay_msg(msg: dict, ws: WebSocket) -> None:
    t = msg.get("type")
    eid = str(msg.get("id") or "")
    if t == "progress":
        if eid and eid != PLAYER["item_id"]:
            return
        try:
            PLAYER["position"] = float(msg.get("position") or 0.0)
            if msg.get("duration"):
                PLAYER["duration"] = float(msg["duration"])
        except (TypeError, ValueError):
            return
        await HUB.broadcast_player()
        return
    if t == "ended":
        if eid == PLAYER["item_id"] and PLAYER["state"] != "idle":
            await finish_current(mark_played=True)
        return
    if t == "error":
        if eid != PLAYER["item_id"] or PLAYER["state"] == "idle" or ws in GAVE_UP:
            return
        entry = entry_by_id(eid)
        detail = str(msg.get("message") or "playback error")
        if entry:
            entry["error"] = detail
            save_store()
        src = iframe_source(entry) if entry else None
        if not (src and PLAYER["mode"] != "iframe" and settings().get("iframe_fallback")):
            src = None
        # Only the overlay that failed falls back; the others keep the direct video.
        GAVE_UP.add(ws)
        await HUB.to_overlays([ws], {"type": "play", "item": public_entry(entry), "src": src,
                                     "volume": settings().get("volume", 1.0),
                                     "level": _level_for(entry)} if src else {"type": "stop"})
        direct = len(HUB.overlay - GAVE_UP)
        if direct:
            STATE.note(f"overlay playback error: {detail} - {'the embed' if src else 'nothing'} on that "
                       f"overlay, {direct} other overlay{'s' if direct > 1 else ''} still playing it")
            await HUB.broadcast_queue()
            return
        # none left playing it directly: the item as a whole is on the embed now (or stops)
        STATE.note(f"overlay playback error: {detail}")
        if src:
            PLAYER.update(state="playing", mode="iframe")
            if entry.get("duration"):
                _schedule_iframe_finish(
                    entry, float(entry["duration"]) - (entry.get("start") or 0.0) + 4.0)
            await HUB.broadcast_queue()
            await HUB.broadcast_player()
        else:
            await stop_playback()
            await HUB.broadcast_queue()


# --------------------------------------------------------------------------
# lazy startup
# --------------------------------------------------------------------------

async def ensure_started() -> None:
    """hexcast.py uses FastAPI(lifespan=...), which makes Starlette ignore
    add_event_handler("startup") - so the module starts lazily on the first
    request, like the other integrations."""
    if STATE.started:
        return
    STATE.started = True
    asyncio.create_task(_startup())


async def _startup() -> None:
    if not has_ytdlp():
        STATE.note("yt-dlp is not installed - queueing works, playback won't "
                   "(python hexcast.py plugins repair ytdlp)")
        return
    try:
        out = await _ytdlp("--version", timeout=30, cookies=False)
        STATE.ytdlp_version = out.decode("utf-8", errors="replace").strip()
        STATE.note(f"yt-dlp {STATE.ytdlp_version} ready")
    except Exception as exc:
        STATE.note(f"yt-dlp check failed: {exc}")
        return
    # Pick up anything added while we were down or that never resolved. An
    # entry with a title but no credit predates the channel grab - re-resolve
    # once to backfill it (matters for pre-downloaded clips, which otherwise
    # never resolve again).
    for e in STORE["queue"]:
        needs_meta = (not e.get("title") or not e.get("credit")) and not e.get("error")
        needs_dl = (e["kind"] != "vod" and settings().get("predownload")
                    and e.get("status") == "queued" and not e.get("error")
                    and not cache_path(e).exists())
        if needs_meta or needs_dl:
            asyncio.create_task(resolve_entry(e["id"]))


# --------------------------------------------------------------------------
# routes
# --------------------------------------------------------------------------

router = APIRouter(prefix="/clips", tags=["clips"])


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def panel():
    await ensure_started()
    return HTMLResponse(_read_static("clips_panel.html"))


@router.get("/overlay", response_class=HTMLResponse)
async def overlay():
    await ensure_started()
    return HTMLResponse(_read_static("clips_overlay.html"))


@router.get("/api/status")
async def api_status():
    return status_snapshot()


@router.get("/api/queue")
async def api_queue():
    return {"ok": True, "queue": [public_entry(e) for e in STORE["queue"]],
            "player": player_snapshot()}


@router.api_route("/api/add", methods=["GET", "POST"])
async def api_add(request: Request, url: str = "", text: str = ""):
    await ensure_started()
    blob = f"{url}\n{text}"
    source = "api"
    if request.method == "POST":
        try:
            body = await request.json()
        except Exception:
            body = {}
        blob += "\n" + str(body.get("url") or "") + "\n" + str(body.get("text") or "")
        if body.get("source") == "manual":
            source = "manual"

    links = extract_links(blob)
    if not links:
        return JSONResponse({"ok": False, "error": "no twitch clip or VOD links found"},
                            status_code=400)
    added, skipped = add_links(links, source)
    for e in added:
        asyncio.create_task(resolve_entry(e["id"]))
    await HUB.broadcast_queue()
    STATE.note(f"added {len(added)} item(s)" + (f", {skipped} duplicate(s) skipped" if skipped else ""))
    return {"ok": True, "added": [public_entry(e) for e in added], "skipped": skipped,
            "entry": public_entry(added[0]) if added else None}


@router.api_route("/api/play/{ref}", methods=["GET", "POST"])
async def api_play(ref: str):
    await ensure_started()
    entry = entry_by_ref(ref)
    if entry is None:
        return JSONResponse({"ok": False, "error": f"no queue item matches '{ref}'"},
                            status_code=404)
    _drop_pending_shoutouts()   # a manual play outranks a shoutout chain
    result = await play_entry(entry)
    await HUB.broadcast_shoutouts()
    return result


@router.api_route("/api/pause", methods=["GET", "POST"])
async def api_pause():
    return await set_paused(True)


@router.api_route("/api/resume", methods=["GET", "POST"])
async def api_resume():
    return await set_paused(False)


@router.api_route("/api/toggle", methods=["GET", "POST"])
async def api_toggle():
    return await set_paused(PLAYER["state"] == "playing")


@router.api_route("/api/stop", methods=["GET", "POST"])
async def api_stop():
    return await stop_playback()


async def _remove_ref(ref: str) -> dict | JSONResponse:
    entry = entry_by_ref(ref)
    if entry is None:
        return JSONResponse({"ok": False, "error": f"no queue item matches '{ref}'"},
                            status_code=404)
    if entry["id"] == PLAYER["item_id"]:
        await stop_playback()
    STORE["queue"] = [e for e in STORE["queue"] if e["id"] != entry["id"]]
    save_store()
    cache_path(entry).unlink(missing_ok=True)
    _SRC_CACHE.pop(entry["id"], None)
    await HUB.broadcast_queue()
    return {"ok": True, "removed": public_entry(entry)}


@router.delete("/api/queue/{ref}")
async def api_delete(ref: str):
    return await _remove_ref(ref)


@router.api_route("/api/remove/{ref}", methods=["GET", "POST"])
async def api_remove(ref: str):
    # GET alias for bots that can't send DELETE.
    return await _remove_ref(ref)


@router.post("/api/reorder")
async def api_reorder(request: Request):
    body = await request.json()
    order = [str(x) for x in (body.get("order") or [])]
    if not order:
        return JSONResponse({"ok": False, "error": "order (list of ids) required"},
                            status_code=400)
    pos = {eid: i for i, eid in enumerate(order)}
    STORE["queue"].sort(key=lambda e: pos.get(e["id"], len(pos) + e["num"]))
    save_store()
    await HUB.broadcast_queue()
    return {"ok": True}


@router.post("/api/mark")
async def api_mark(request: Request):
    body = await request.json()
    entry = entry_by_ref(str(body.get("ref") or ""))
    if entry is None:
        return JSONResponse({"ok": False, "error": "no such item"}, status_code=404)
    entry["status"] = "played" if body.get("played") else "queued"
    save_store()
    await HUB.broadcast_queue()
    return {"ok": True, "entry": public_entry(entry)}


@router.post("/api/title")
async def api_title(request: Request):
    """Rename a queued item (panel list, Now Playing and the overlay's credit
    line). An empty title - or the original one - removes the rename."""
    body = await request.json()
    entry = entry_by_ref(str(body.get("ref") or ""))
    if entry is None:
        return JSONResponse({"ok": False, "error": "no such item"}, status_code=404)
    title = " ".join(str(body.get("title") or "").split())[:TITLE_MAX]
    if title and title != (entry.get("title") or ""):
        entry["custom_title"] = title
    else:
        entry.pop("custom_title", None)
    save_store()
    await HUB.broadcast_queue()
    if entry["id"] == PLAYER["item_id"] and PLAYER["state"] != "idle":
        await HUB.to_overlay({"type": "item", "item": public_entry(entry)})
        await HUB.broadcast_player()
    return {"ok": True, "entry": public_entry(entry)}


@router.post("/api/reset_numbers")
async def api_reset_numbers():
    """Renumber the queue 1..N in current order and restart the counter.
    Numbers are deliberately never reused otherwise (bots reference them), so
    this is a manual action for when the count has crept up."""
    for i, e in enumerate(STORE["queue"], start=1):
        e["num"] = i
    STORE["seq"] = len(STORE["queue"])
    save_store()
    await HUB.broadcast_queue()
    await HUB.broadcast_player()   # the current item's number may have changed
    return {"ok": True, "seq": STORE["seq"]}


@router.post("/api/clear_played")
async def api_clear_played():
    gone = [e for e in STORE["queue"] if e.get("status") == "played"
            and e["id"] != PLAYER["item_id"]]
    STORE["queue"] = [e for e in STORE["queue"] if e not in gone]
    save_store()
    for e in gone:
        cache_path(e).unlink(missing_ok=True)
        _SRC_CACHE.pop(e["id"], None)
    await HUB.broadcast_queue()
    return {"ok": True, "removed": len(gone)}


TWITCH_LOGIN = re.compile(r"^[A-Za-z0-9_]{2,25}$")


async def _random_channel_clips(channel: str, count: int = 1) -> list[str]:
    """Random distinct clip URLs from a channel's clips page: top clips of the
    last 30 days first, all-time as the fallback for quieter channels."""
    for rng in ("30d", "all"):
        try:
            out = await _ytdlp(
                "--flat-playlist", "-I", "1:30", "-j",
                f"https://www.twitch.tv/{channel}/clips?filter=clips&range={rng}",
                timeout=60)
        except Exception:
            continue
        urls, seen = [], set()
        for line in out.decode("utf-8", errors="replace").splitlines():
            try:
                d = json.loads(line)
            except Exception:
                continue
            u = d.get("url") or d.get("webpage_url") or ""
            if u and u not in seen:
                seen.add(u)
                urls.append(u)
        if urls:
            return random.sample(urls, min(count, len(urls)))
    return []


async def play_shoutout(channel: str, count: int = 2) -> dict:
    """Play random clips from someone's channel through the overlay without
    putting them in the clip queue - they chain back to back as each ends. A
    shoutout asked for while another is on screen waits its turn instead of
    cutting it off. The Twitch module's !so command calls this directly;
    /clips/api/shoutout exposes it to bots."""
    global _SO_STARTING
    await ensure_started()
    channel = channel.strip().lstrip("@").lower()
    if not TWITCH_LOGIN.match(channel):
        return {"ok": False, "error": "bad channel name"}
    count = max(1, min(int(count or 1), 5))

    async with _SO_LOCK:
        on_screen = _shoutout_on_screen()
        playing_them = bool(on_screen and on_screen.get("channel") == channel)
        if playing_them or any(e.get("channel") == channel for e in SHOUTOUT_PENDING):
            # two mods shouting the same channel out: once is enough
            STATE.note(f"shoutout: {channel} is already {'playing' if playing_them else 'waiting'}")
            return {"ok": True, "queued": True, "already": True, "channel": channel, "clips": []}

        urls = await _random_channel_clips(channel, count)
        if not urls:
            return {"ok": False, "error": f"no clips found for {channel}"}

        entries = []
        for url in urls:
            links = extract_links(url)
            link = links[0] if links else {"kind": "media", "slug": channel, "start": 0.0, "url": url}
            entry = {
                "id": f"so{secrets.token_hex(3)}",
                "num": "SO",
                "url": link["url"],
                "kind": link["kind"],
                "slug": link["slug"],
                "start": link["start"],
                "title": "",
                "channel": channel,
                "credit": f"twitch.tv/{channel}",
                "duration": None,
                "thumbnail": "",
                "status": "queued",
                "error": "",
                "added_ts": time.time(),
                "source": "shoutout",
            }
            EPHEMERAL[entry["id"]] = entry
            entries.append(entry)

        if not HUB.overlay:
            _drop_pending_shoutouts()   # nothing is showing them, so nothing to wait behind
        ahead = len(SHOUTOUT_PENDING)
        SHOUTOUT_PENDING.extend(entries)
        _note_shoutout(channel, entries)
        wait = _shoutout_on_screen() is not None or _SO_STARTING
        if not wait:
            _SO_STARTING = True         # this shoutout starts the line; set before the lock is let go

    clips = [e["url"] for e in entries]
    if wait:
        STATE.note(f"shoutout: {len(entries)} clip(s) for {channel} waiting behind {ahead + 1} shoutout clip(s)")
        await HUB.broadcast_shoutouts()
        return {"ok": True, "queued": True, "ahead": ahead + 1, "channel": channel, "clips": clips}

    STATE.note(f"shoutout: {len(entries)} clip(s) for {channel}")
    started = await _next_shoutout()
    if started is None or not any(e["id"] in EPHEMERAL for e in entries):
        return {"ok": False, "error": "no playable clips", "channel": channel, "clips": clips}
    return {"ok": True, "queued": False, "channel": channel, "clips": clips}


@router.api_route("/api/shoutout/{channel}", methods=["GET", "POST"])
async def api_shoutout(channel: str, count: int = 2):
    result = await play_shoutout(channel, count)
    if not result.get("ok"):
        code = 400 if result.get("error") == "bad channel name" else 404
        return JSONResponse(result, status_code=code)
    return result


@router.get("/api/shoutouts")
async def api_shoutouts():
    return {"ok": True, **shoutouts_snapshot()}


@router.api_route("/api/shoutouts/remove/{so_id}", methods=["GET", "POST"])
async def api_shoutout_remove(so_id: str):
    """Take a shoutout out of the line. The clip on screen is left alone: one that is already
    playing only loses the clips of it that have not started."""
    so = next((s for s in SHOUTOUTS if s["id"] == so_id), None)
    if so is None:
        return JSONResponse({"ok": False, "error": f"no shoutout '{so_id}'"}, status_code=404)
    for e in [e for e in SHOUTOUT_PENDING if e["id"] in so["ids"]]:
        SHOUTOUT_PENDING.remove(e)
        EPHEMERAL.pop(e["id"], None)
    if _shoutout_state(so) == "skipped":
        SHOUTOUTS.remove(so)
    await HUB.broadcast_shoutouts()
    return {"ok": True}


@router.post("/api/shoutouts/clear")
async def api_shoutouts_clear(request: Request):
    """Empty the list of finished shoutouts; {"counts": true} also zeroes the per-channel counts."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    SHOUTOUTS[:] = [s for s in SHOUTOUTS if _shoutout_state(s) in ("waiting", "playing")]
    if isinstance(body, dict) and body.get("counts"):
        STORE["shoutout_counts"].clear()
        save_store()
    await HUB.broadcast_shoutouts()
    return {"ok": True}


@router.post("/api/update_ytdlp")
async def api_update_ytdlp():
    await ensure_started()
    result = await update_ytdlp()
    if not result.get("ok"):
        return JSONResponse(result, status_code=409 if "already running" in result.get("error", "") else 500)
    return result


@router.post("/api/login/link")
async def api_login_link(request: Request):
    """Link button. Tests the browser session first and only saves the
    browser's name if its cookies were readable and include a YouTube sign-in.
    The link stays until Unlink is clicked (it survives restarts)."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    browser = str(body.get("browser") or "").strip().lower()
    if browser not in VALID_COOKIE_BROWSERS:
        return JSONResponse({"ok": False, "message": "browser must be firefox or chrome"},
                            status_code=400)
    result = await test_login_link(browser)
    if result["ok"]:
        settings()["cookies_browser"] = browser
        save_store()
    STATE.note(result["message"])
    return {**result, "cookies_browser": settings().get("cookies_browser", "")}


@router.post("/api/login/unlink")
async def api_login_unlink():
    settings()["cookies_browser"] = ""
    save_store()
    STATE.note("YouTube sign-in unlinked - clips lookups are anonymous")
    return {"ok": True, "cookies_browser": ""}


@router.get("/api/config")
async def api_get_config():
    return settings()


@router.get("/api/scenes")
async def api_scenes():
    """The place per OBS scene: {scene: {box?, hidden?}}, and the scene that is live."""
    return {"ok": True, "scenes": SCENES, "scene_keys": list(SCENE_KEYS), "scene": LIVE_SCENE}


@router.post("/api/config")
async def api_set_config(request: Request):
    global SCENES
    incoming = await request.json()
    if not isinstance(incoming, dict):
        return JSONResponse({"ok": False, "error": "send the settings as a JSON object"}, status_code=400)
    if incoming.get("scene"):
        # one scene's own place: {"scene": "Gaming", "box": {"x": 60, "y": 5, "w": 35, "h": 35}, "hidden": true}.
        # A key sent as null goes back to the shared place; "reset": true gives the scene the shared place back.
        # A box may give only some of x, y, w, h: the rest are the scene's as they are now.
        scene = str(incoming["scene"])[:200]
        if isinstance(incoming.get("box"), dict):
            incoming["box"] = clean_box({**config_for(scene)["box"], **incoming["box"]})
            if not incoming["box"]:
                return JSONResponse({"ok": False, "error": "box is {x, y, w, h} in % of the screen"}, status_code=400)
        elif incoming.get("box") is not None:
            return JSONResponse({"ok": False, "error": "box is {x, y, w, h} in % of the screen"}, status_code=400)
        own = {} if incoming.get("reset") else {**SCENES.get(scene, {}), **{k: incoming[k] for k in SCENE_KEYS if k in incoming}}
        SCENES = save_scenes({**{k: v for k, v in SCENES.items() if k != scene},
                              scene: {k: v for k, v in own.items() if v is not None}})
        await HUB.broadcast_config()
        return {"ok": True, "scene": scene, "own": SCENES.get(scene, {}), "place": config_for(scene)["box"],
                "hidden": config_for(scene)["hidden"], "scenes": SCENES}
    incoming.pop("hidden", None)                 # only a scene can hide clips
    merged = _deep_merge(settings(), incoming)   # a box may give only some of x, y, w, h
    if "box" in incoming and not clean_box(merged.get("box")):
        return JSONResponse({"ok": False, "error": "box is {x, y, w, h} in % of the screen"}, status_code=400)
    STORE["settings"] = clean_settings(merged)
    save_store()
    await HUB.broadcast_config()
    return {"ok": True, "config": settings()}


@router.websocket("/ws/overlay")
async def ws_overlay(ws: WebSocket):
    await ws.accept()
    HUB.overlay.add(ws)
    if "scene" in ws.query_params:                # ?scene=Name: that scene's place, whatever is live in OBS
        HUB.fixed[ws] = ws.query_params["scene"]
    await ensure_started()
    try:
        await ws.send_text(json.dumps(HUB.overlay_config(ws)))
        # A reloaded OBS source rejoins mid-clip instead of sitting blank.
        if PLAYER["state"] in ("playing", "paused") and PLAYER["item_id"]:
            asyncio.create_task(_resume_overlay(ws))
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            await _handle_overlay_msg(msg, ws)
    except (WebSocketDisconnect, Exception):
        pass
    finally:
        HUB.overlay.discard(ws)
        HUB.fixed.pop(ws, None)
        GAVE_UP.discard(ws)


async def _resume_overlay(ws: WebSocket) -> None:
    entry = entry_by_id(PLAYER["item_id"])
    if not entry:
        return
    try:
        src = iframe_source(entry) if PLAYER["mode"] == "iframe" else await build_source(entry)
        if src is None:
            return
        src = dict(src)
        src["start"] = PLAYER["position"] or src.get("start") or 0.0
        await ws.send_text(json.dumps({
            "type": "play", "item": public_entry(entry), "src": src,
            "volume": settings().get("volume", 1.0),
            "level": _level_for(entry),
            "paused": PLAYER["state"] == "paused",
        }))
    except Exception as exc:
        STATE.note(f"could not resume playback on a reconnected overlay: {exc}")


@router.websocket("/ws/panel")
async def ws_panel(ws: WebSocket):
    await ws.accept()
    HUB.panel.add(ws)
    await ensure_started()
    try:
        await ws.send_text(json.dumps({"type": "config", "config": settings(), "scenes": SCENES, "scene": LIVE_SCENE}))
        await ws.send_text(json.dumps({"type": "queue",
                                       "queue": [public_entry(e) for e in STORE["queue"]]}))
        await ws.send_text(json.dumps({"type": "player", "player": player_snapshot()}))
        await ws.send_text(json.dumps({"type": "shoutouts", **shoutouts_snapshot()}))
        while True:
            await ws.receive_text()
    except (WebSocketDisconnect, Exception):
        pass
    finally:
        HUB.panel.discard(ws)


# --------------------------------------------------------------------------
# attach
# --------------------------------------------------------------------------

async def start_clips() -> None:
    """Call from inside hexcast's lifespan startup."""
    await ensure_started()


async def stop_clips() -> None:
    """Call from inside hexcast's lifespan shutdown."""
    _cancel_iframe_timer()


def attach_clips(app, port: int = 4747) -> None:
    """Mount the Clips routes onto an existing FastAPI app.

    hexcast.py builds its app with FastAPI(lifespan=...), so Starlette ignores
    add_event_handler("startup"). The module therefore starts lazily on the
    first panel or overlay request. Call start_clips()/stop_clips() from that
    lifespan to start at boot instead.
    """
    global LIVE_SCENE
    LIVE_SCENE = _obs_scene()
    app.include_router(router)
    print(f"  Clips panel:         http://localhost:{port}/clips", flush=True)
    print(f"  Clips overlay:       http://localhost:{port}/clips/overlay", flush=True)
