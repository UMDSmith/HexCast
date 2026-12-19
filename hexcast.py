#!/usr/bin/env python3
"""
Hexcast: dead-simple folder-watching soundboard & clip overlay for OBS.

Drop media into ./media/{audio,video}/, then:
    python hexcast.py

Control panel:       http://localhost:4747/
OBS browser source:  http://localhost:4747/overlay

This file is the core: the soundboard and the plugin host. Everything else (Twitch,
Music, Avatars, Discord, Clips, Countdown, Games, Ticker ...) is a plugin, installed from the (+)
tab of the control panel or with `python hexcast.py plugins install <id>`.
See docs/plugins.md.

Dependencies:
    pip install -r requirements.txt

Per-gif positioning: each gif can have a sidecar .json with {"x":50,"y":50,"scale":3.0}.
Use the Edit Mode toggle in the control panel to drag-position visually.
"""

import sys

# A Mac's python.org Python has no root certificates of its own: borrow certifi's, before
# anything opens a connection (see hexcast_core/certs.py).
from hexcast_core import certs as _certs
_certs.ensure()

# `python hexcast.py plugins ...` manages plugins from the terminal and never starts the server.
if __name__ == "__main__" and sys.argv[1:2] == ["plugins"]:
    from hexcast_core.cli import main as _plugins_cli
    sys.exit(_plugins_cli(sys.argv[2:]))

import asyncio
import time
import json
import os
import re
import logging
import subprocess
import threading

from logging.handlers import RotatingFileHandler

from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from hexcast_core import Installer, PluginHost, PluginService, build_router
from hexcast_core import backgrounds as overlay_backgrounds
from hexcast_core import clipsheet
from hexcast_core import memory as memory_page
from hexcast_core import migrate as plugin_migrate
from hexcast_core import quicktime
from hexcast_core import selfupdate
from hexcast_core.api import check_same_origin
from hexcast_core import sockets
from hexcast_core.staticfiles import RevalidatingStaticFiles
from fastapi import FastAPI, File, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from watchdog.events import (FileClosedEvent, FileCreatedEvent, FileDeletedEvent, FileModifiedEvent, FileMovedEvent,
                             FileSystemEventHandler)
from watchdog.observers import Observer

# ---- config ----------------------------------------------------------------
PORT = 4747
ROOT = Path(__file__).parent
# Single source of truth for the version, shipped in the repo (and the ZIP) so
# both clone and download users report the same thing. Bump the VERSION file on
# each release.
try:
    VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip() or "dev"
except OSError:
    VERSION = "dev"
# SOUNDBOARD_MEDIA_DIR lets you point the library anywhere (another drive, shared folder,
# network mount, etc.) without editing this file. Defaults to ./media next to the script.
MEDIA_DIR = Path(os.getenv("SOUNDBOARD_MEDIA_DIR", str(ROOT / "media"))).expanduser().resolve()
AUDIO_DIR = MEDIA_DIR / "audio"
VIDEO_DIR = MEDIA_DIR / "video"

# Canvas dimensions — match your OBS canvas. Affects only the editor preview.
CANVAS_W = 1920
CANVAS_H = 1080

# Defaults when an item has no sidecar
DEFAULT_X = 50.0
DEFAULT_Y = 50.0
DEFAULT_SCALE = 3.0

# Audio-only file types — these go to media/audio/.
AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".m4a", ".flac", ".opus"} | quicktime.AUDIO_EXTS
# Static images (no animation) — playable in media/video/ but not seekable.
IMAGE_EXTS = {".png", ".jpg", ".jpeg"}
# Animated images — converted to .mp4 in place on first sight (browsers can't seek <img>).
ANIMATED_IMAGE_EXTS = {".gif", ".webp", ".apng"}
# Native browser-playable video formats — kept as-is. QuickTime files (.mov/.qt, and .aiff/.aif/.caf
# sound) are listed as they are and converted in the background: see hexcast_core/quicktime.py.
VIDEO_NATIVE_EXTS = {".mp4", ".webm", ".mkv"} | quicktime.VIDEO_EXTS
# Everything accepted in media/video/. Animated images get converted before they land in the index.
VIDEO_EXTS = IMAGE_EXTS | ANIMATED_IMAGE_EXTS | VIDEO_NATIVE_EXTS

# ---- logging ---------------------------------------------------------------
# Warnings and errors land in hexcast.log next to the script (rotated, 3×1 MB)
# and on the console. Overlay-side playback failures are reported back over the
# overlay websocket and logged here too — without that, a clip that fails to
# decode dies silently inside the OBS browser source.
LOG_FILE = ROOT / "hexcast.log"
log = logging.getLogger("hexcast")
log.setLevel(logging.INFO)
_fh = RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
_fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
log.addHandler(_fh)
_ch = logging.StreamHandler()
_ch.setLevel(logging.WARNING)
_ch.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
log.addHandler(_ch)

# ---- state -----------------------------------------------------------------
index = {"audio": [], "video": []}
overlay_clients: set[WebSocket] = set()
# What each overlay socket is: role "" (the Soundboard's own /overlay), "avatar" (an Avatars overlay in OBS) or "preview"
# (the Avatars tab's preview), and for the last two the avatars that page draws - where a clip locked to an avatar plays.
overlay_meta: dict[WebSocket, dict] = {}
control_clients: set[WebSocket] = set()
main_loop: asyncio.AbstractEventLoop | None = None


# ---- helpers used during early setup --------------------------------------
def safe_filename(name: str) -> str:
    name = Path(name).name
    name = re.sub(r"[^\w.\- ]", "_", name)
    name = re.sub(r"_+", "_", name).strip("._ ")
    return name or "unnamed"


def unique_path(dir_: Path, name: str) -> Path:
    p = dir_ / name
    if not p.exists():
        return p
    stem, suffix = p.stem, p.suffix
    i = 1
    while (dir_ / f"{stem}_{i}{suffix}").exists():
        i += 1
    return dir_ / f"{stem}_{i}{suffix}"


def _migrate_layout():
    """One-shot migration from the old (sounds/gifs/videos) layout to (audio/video).
    Moves files preserving sidecars and posters. No-op on fresh installs."""
    if not MEDIA_DIR.exists():
        return
    old_sounds = MEDIA_DIR / "sounds"
    old_gifs = MEDIA_DIR / "gifs"
    old_videos = MEDIA_DIR / "videos"

    if old_sounds.is_dir():
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        for f in list(old_sounds.iterdir()):
            if f.is_file():
                target = unique_path(AUDIO_DIR, f.name)
                try:
                    f.rename(target)
                except OSError:
                    pass
        try:
            old_sounds.rmdir()
        except OSError:
            pass  # leave it if not empty for some reason

    for old in (old_gifs, old_videos):
        if old.is_dir():
            VIDEO_DIR.mkdir(parents=True, exist_ok=True)
            for f in list(old.iterdir()):
                if f.is_file():
                    target = unique_path(VIDEO_DIR, f.name)
                    try:
                        f.rename(target)
                    except OSError:
                        pass
            try:
                old.rmdir()
            except OSError:
                pass


_migrate_layout()

# Create the media tree at import time. StaticFiles (mounted below) refuses to mount a
# directory that doesn't exist, and the mount runs before the lifespan startup handler —
# so on a fresh clone these must exist now, not later.
for _d in (MEDIA_DIR, AUDIO_DIR, VIDEO_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def kind_for_ext(ext: str) -> str | None:
    """Return 'audio' or 'video' for routing uploads. None if unsupported."""
    ext = ext.lower()
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in VIDEO_EXTS:
        return "video"
    return None


def dir_for_kind(kind: str) -> Path | None:
    return {"audio": AUDIO_DIR, "video": VIDEO_DIR}.get(kind)


def url_prefix_for_kind(kind: str) -> str | None:
    return {"audio": "/media/audio/", "video": "/media/video/"}.get(kind)


def parse_chroma(raw) -> dict | None:
    """Validate a chroma-key settings dict → {"color": "#rrggbb", "tolerance": 0..1}
    or None when absent/invalid."""
    if not isinstance(raw, dict):
        return None
    color = raw.get("color")
    if not (isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", color)):
        return None
    try:
        tol = float(raw.get("tolerance", 0.3))
    except (TypeError, ValueError):
        tol = 0.3
    return {"color": color.lower(), "tolerance": max(0.0, min(1.0, tol))}


def _clamp(v, lo: float, hi: float, default: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return default if f != f else max(lo, min(hi, f))


def _flag(v, default: bool) -> bool:
    if v is None:
        return default
    if isinstance(v, str):
        return v.strip().lower() not in ("", "0", "false", "no", "off")
    return bool(v)


def parse_attach(raw) -> dict | None:
    """Validate a clip's lock to an avatar → {avatar, anchor, x, y, dx, dy, scale, rotation, layer, follow_angle, mirror}, or None
    when absent/invalid. Hexcast does not know what an avatar is: only the name travels. The Avatars plugin draws a locked clip on the
    overlay that shows that avatar, at its pin point `anchor` (else the box spot x / y, % of the model's box), nudged dx / dy
    (% of the clip's own size); `scale` is a factor of the clip's own size, on top of the avatar's."""
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("avatar") or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", name):
        return None
    return {
        "avatar": name,
        "anchor": re.sub(r"\s+", " ", str(raw.get("anchor") or "")).strip()[:40],
        "x": _clamp(raw.get("x"), -100, 200, 50.0), "y": _clamp(raw.get("y"), -100, 200, 20.0),
        "dx": _clamp(raw.get("dx"), -300, 300, 0.0), "dy": _clamp(raw.get("dy"), -300, 300, 0.0),
        "scale": _clamp(raw.get("scale"), 0.02, 20, 1.0), "rotation": _clamp(raw.get("rotation"), -360, 360, 0.0),
        "layer": "back" if raw.get("layer") == "back" else "front",
        "follow_angle": _flag(raw.get("follow_angle"), True), "mirror": _flag(raw.get("mirror"), False),
    }


# the query parameters of a play call that tune its lock, and the field each sets
ATTACH_QUERY = {"avatar": "avatar", "anchor": "anchor", "ax": "x", "ay": "y", "dx": "dx", "dy": "dy", "ascale": "scale",
                "arotation": "rotation", "layer": "layer", "follow": "follow_angle", "mirror": "mirror"}


def read_sidecar(media_path: Path) -> dict:
    """Read the sidecar JSON next to a media file. Returns all keys with defaults.
    x/y/scale + chroma + attach → video. volume → audio/video. start/end + cooldown_ms → both kinds."""
    out = {
        "x": DEFAULT_X, "y": DEFAULT_Y, "scale": DEFAULT_SCALE,
        "volume": 1.0,
        "start": 0.0,
        "end": None,           # None = play to natural end
        "cooldown_ms": 0,      # 0 = no cooldown enforcement (current spam behavior)
        "chroma": None,        # None = no keying; {"color", "tolerance"} when enabled
        "attach": None,        # None = plays where x/y say; else locked to an avatar (see parse_attach)
    }
    sidecar = media_path.with_suffix(".json")
    if sidecar.exists():
        try:
            data = json.loads(sidecar.read_text())
            for k in ("x", "y", "scale", "volume", "start"):
                if k in data and data[k] is not None:
                    out[k] = float(data[k])
            if "end" in data and data["end"] is not None:
                out["end"] = float(data["end"])
            if "cooldown_ms" in data and data["cooldown_ms"] is not None:
                try:
                    out["cooldown_ms"] = int(data["cooldown_ms"])
                except (TypeError, ValueError):
                    pass
            out["chroma"] = parse_chroma(data.get("chroma"))
            out["attach"] = parse_attach(data.get("attach"))
        except Exception as e:
            log.warning("unreadable sidecar %s (using defaults): %s", sidecar.name, e)
    return out


def write_sidecar(media_path: Path, data: dict):
    """Write a sidecar JSON with only the keys relevant to the media kind."""
    sidecar = media_path.with_suffix(".json")
    sidecar.write_text(json.dumps(data, indent=2))


# Duration cache keyed by (path, mtime) so re-scans don't re-probe unchanged files.
_duration_cache: dict[tuple[str, float], float | None] = {}


def get_duration(path: Path) -> float | None:
    """Return media duration in seconds via ffprobe. None for static images or on error."""
    if not HAS_FFMPEG:
        return None
    if path.suffix.lower() in {".png", ".jpg", ".jpeg"}:
        return None  # static images have no playback duration
    try:
        key = (str(path), path.stat().st_mtime)
    except OSError:
        return None
    if key in _duration_cache:
        return _duration_cache[key]
    val: float | None = None
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(path)],
            timeout=5, capture_output=True, text=True,
        )
        if r.returncode == 0:
            s = r.stdout.strip()
            if s and s != "N/A":
                val = round(float(s), 3)
    except (subprocess.SubprocessError, OSError, ValueError):
        pass
    _duration_cache[key] = val
    return val


STATIC_IMAGE_SECS = 4.0          # how long the overlay shows a picture with no end set (STATIC_IMAGE_MS there)


def play_length(path: Path, start: float = 0.0, end: float | None = None) -> float | None:
    """How many seconds one play of this clip lasts on the overlay, with its trim window - what a caller waits
    to play something right after it. None when it cannot be told (no ffprobe, an unreadable file)."""
    start = float(start or 0.0)
    if path.suffix.lower() in IMAGE_EXTS | ANIMATED_IMAGE_EXTS:      # shown as a picture: its window, or the fallback
        return round(max(0.1, float(end) - start), 3) if end is not None else STATIC_IMAGE_SECS
    if end is not None:
        return round(max(0.0, float(end) - start), 3)
    dur = get_duration(path)
    return round(max(0.0, dur - start), 3) if dur else None


def check_ffmpeg() -> bool:
    try:
        subprocess.run(["ffmpeg", "-version"], capture_output=True, timeout=5)
        return True
    except (FileNotFoundError, subprocess.SubprocessError):
        return False


HAS_FFMPEG = check_ffmpeg()


def has_audio_stream(path: Path) -> bool:
    """Use ffprobe to check if a video file has an audio track. False if ffmpeg missing."""
    if not HAS_FFMPEG:
        return False
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a:0",
             "-show_entries", "stream=codec_type", "-of", "csv=p=0",
             str(path)],
            timeout=5, capture_output=True, text=True,
        )
        return r.returncode == 0 and r.stdout.strip() == "audio"
    except (subprocess.SubprocessError, OSError):
        return False


# ---- a new clip's starting settings ---------------------------------------
# A clip with no settings file yet is a new one, and gets one written the first time it is listed:
# a sound starts at half volume (a raw sound file is usually far louder than the stream), and a
# video, GIF or picture that would come out bigger than the screen at the usual 3x starts at the
# size that just fills the screen instead. From there the editor (or the settings sheet) takes over.
NEW_AUDIO_VOLUME = 0.5
# Clips that were already here before Hexcast did this keep playing exactly as they did: the first
# start writes their old defaults (3x, full volume) into a settings file, and leaves this mark.
MEDIA_MARK = MEDIA_DIR / ".hexcast-media.json"


def media_size(path: Path) -> tuple[int, int] | None:
    """Width and height of a video / GIF / picture in pixels (ffprobe), or None when it cannot be
    read - no ffmpeg, or a file that is still being copied in."""
    if not HAS_FFMPEG:
        return None
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", str(path)],
            timeout=5, capture_output=True, text=True,
        )
        m = re.match(r"(\d+)x(\d+)", r.stdout.strip()) if r.returncode == 0 else None
        if m and int(m.group(1)) > 0 and int(m.group(2)) > 0:
            return int(m.group(1)), int(m.group(2))
    except (subprocess.SubprocessError, OSError):
        pass
    return None


def fit_scale(width: int, height: int) -> float:
    """The scale a new clip starts at: the usual one, or - when that is bigger than the screen - the
    one at which it fills the screen (touching two edges, nothing cut off)."""
    fill = min(CANVAS_W / width, CANVAS_H / height)
    return max(0.05, min(DEFAULT_SCALE, int(fill * 100) / 100))


def give_starting_settings(path: Path, kind: str) -> bool:
    """Write a new clip's first settings file. False when it has to wait: a video that cannot be
    measured yet (still being copied in) is tried again on the next scan."""
    if kind == "audio":
        data = {"volume": NEW_AUDIO_VOLUME}
    else:
        size = media_size(path)
        if size is None:
            return False
        data = {"x": DEFAULT_X, "y": DEFAULT_Y, "scale": fit_scale(*size)}
    try:
        write_sidecar(path, data)
    except OSError as e:
        log.warning("could not write the starting settings of %s: %s", path.name, e)
        return False
    return True


def _clip_files(dir_: Path, exts: set[str]) -> list[Path]:
    if not dir_.exists():
        return []
    return [p for p in dir_.iterdir()
            if p.is_file() and p.suffix.lower() in exts and not p.name.endswith(".poster.jpg")]


def keep_old_clips_as_they_are():
    """Once per media folder: the clips that are already there and have no settings file get one with
    the defaults they have been playing with, so only clips added from now on get the new start."""
    if MEDIA_MARK.exists():
        return
    try:
        for p in _clip_files(AUDIO_DIR, AUDIO_EXTS):
            if not p.with_suffix(".json").exists():
                write_sidecar(p, {"volume": 1.0})
        for p in _clip_files(VIDEO_DIR, VIDEO_EXTS):
            if not p.with_suffix(".json").exists():
                write_sidecar(p, {"x": DEFAULT_X, "y": DEFAULT_Y, "scale": DEFAULT_SCALE})
        MEDIA_MARK.write_text(json.dumps({"new_clip_settings": 1}))
    except OSError as e:
        log.warning("could not prepare the media folder for new-clip settings: %s", e)


keep_old_clips_as_they_are()


def ensure_poster(media_path: Path) -> Path | None:
    """Generate (or reuse) a first-frame JPEG poster next to the media file.
    Returns the poster path, or None if ffmpeg is unavailable or extraction failed."""
    if not HAS_FFMPEG:
        return None
    poster = media_path.parent / f"{media_path.stem}.poster.jpg"
    # Reuse if fresh
    if poster.exists():
        try:
            if poster.stat().st_mtime >= media_path.stat().st_mtime:
                return poster
        except OSError:
            pass
    try:
        r = subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error",
             "-i", str(media_path), "-vframes", "1", "-q:v", "5",
             str(poster)],
            timeout=15, capture_output=True,
        )
        if r.returncode == 0 and poster.exists():
            return poster
        log.warning("poster generation failed for %s: %s", media_path.name,
                    r.stderr.decode(errors="replace").strip()[:300] or f"exit {r.returncode}")
    except (subprocess.SubprocessError, OSError) as e:
        log.warning("poster generation failed for %s: %s", media_path.name, e)
    return None


def cleanup_orphan_posters(dir_: Path, exts: set[str]):
    """Remove .poster.jpg files whose source media no longer exists."""
    if not dir_.exists():
        return
    suffix = ".poster.jpg"
    for poster in dir_.glob(f"*{suffix}"):
        stem = poster.name[:-len(suffix)]
        if not any((dir_ / f"{stem}{ext}").exists() for ext in exts):
            try:
                poster.unlink()
            except OSError:
                pass


# The /upload handler and watcher-triggered scans both convert animated images and
# can race on the same file. Two concurrent ffmpeg runs may resolve the same target
# path and interleave writes into one mp4 (Windows fopen shares handles freely),
# yielding a corrupt-but-playable-looking stream. The lock plus an existence
# re-check inside it guarantee one conversion per file.
_convert_lock = threading.Lock()


def convert_animated_to_mp4(media_path: Path) -> Path | None:
    """Convert .gif/.webp/.apng in place to .mp4. Returns the new path or None on failure.
    Sidecar JSON and orphaned poster travel with the renamed file. Original is deleted on success.
    Browsers can't seek <img> animations, so we standardize on .mp4 for everything in media/video/."""
    if not HAS_FFMPEG:
        return None
    ext = media_path.suffix.lower()
    if ext not in ANIMATED_IMAGE_EXTS:
        return None
    with _convert_lock:
        if not media_path.exists():
            return None  # another thread already converted (and removed) it
        # Skip single-frame variants (static .webp etc.) — no real animation to preserve.
        dur = get_duration(media_path)
        if dur is None or dur <= 0.05:
            return None

        target = unique_path(media_path.parent, media_path.stem + ".mp4")
        try:
            r = subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error",
                 "-i", str(media_path),
                 "-movflags", "+faststart",
                 "-pix_fmt", "yuv420p",
                 # yuv420p needs even dimensions
                 "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                 "-an",  # animated images don't have audio
                 "-c:v", "libx264", "-preset", "fast", "-crf", "23",
                 str(target)],
                timeout=120, capture_output=True,
            )
            if r.returncode != 0 or not target.exists():
                log.error("conversion to mp4 failed for %s: %s", media_path.name,
                          r.stderr.decode(errors="replace").strip()[:500] or f"exit {r.returncode}")
                return None
        except (subprocess.SubprocessError, OSError) as e:
            log.error("conversion to mp4 failed for %s: %s", media_path.name, e)
            return None

        # Move sidecar JSON to the new stem (if any, and no name clash on target side)
        old_sidecar = media_path.with_suffix(".json")
        if old_sidecar.exists():
            new_sidecar = target.with_suffix(".json")
            if not new_sidecar.exists():
                try:
                    old_sidecar.rename(new_sidecar)
                except OSError:
                    pass

        # Drop the orphan poster (a new one will be generated for the .mp4 on next scan)
        old_poster = media_path.parent / f"{media_path.stem}.poster.jpg"
        if old_poster.exists():
            try:
                old_poster.unlink()
            except OSError:
                pass

        try:
            media_path.unlink()
        except OSError:
            pass
        return target


# QuickTime files are converted one at a time on a background thread; the clip list is
# rebuilt when each one is done. (reindex is defined further down, hence the lambda.)
qt_converter = quicktime.Converter(unique_path, on_done=lambda: reindex())
qt_converter.enabled = HAS_FFMPEG


def scan() -> dict:
    """Build the in-memory index from disk. Also runs one-time conversions for
    animated images in media/video/ (.gif/.webp/.apng → .mp4), and queues QuickTime
    files (.mov, .aiff ...) for their background conversion."""

    def collect(dir_: Path, exts: set[str], url_prefix: str,
                visual: bool = False, audio: bool = False) -> list[dict]:
        if not dir_.exists():
            return []
        if visual:
            cleanup_orphan_posters(dir_, exts)

        # First pass: convert any animated images we find. The conversion changes the
        # directory contents, so we resolve to the new paths before listing.
        if visual:
            for p in list(dir_.iterdir()):
                if p.is_file() and p.suffix.lower() in ANIMATED_IMAGE_EXTS:
                    converted = convert_animated_to_mp4(p)
                    if converted:
                        print(f"  converted {p.name} → {converted.name}")

        out = []
        for p in sorted(dir_.iterdir(), key=lambda x: x.name.lower()):
            if not p.is_file() or p.suffix.lower() not in exts:
                continue
            if p.name.endswith(".poster.jpg"):
                continue
            if p.suffix.lower() in quicktime.ALL_EXTS:
                qt_converter.offer(p)             # listed as it is until its conversion is done
            entry = {"name": p.stem, "file": p.name, "url": f"{url_prefix}/{p.name}"}
            if not p.with_suffix(".json").exists():      # a new clip: see give_starting_settings
                give_starting_settings(p, "video" if visual else "audio")
            sc = read_sidecar(p)
            if visual:
                entry["pos"] = {"x": sc["x"], "y": sc["y"], "scale": sc["scale"]}
                poster = ensure_poster(p)
                entry["poster"] = f"{url_prefix}/{poster.name}" if poster else entry["url"]
                entry["has_audio"] = has_audio_stream(p)
                entry["chroma"] = sc["chroma"]
                entry["attach"] = sc["attach"]
                # Volume is meaningful only when the file actually carries audio.
                if entry["has_audio"]:
                    entry["volume"] = sc["volume"]
            if audio:
                entry["volume"] = sc["volume"]
            dur = get_duration(p)
            if dur is not None:
                entry["duration"] = dur
            entry["start"] = sc["start"]
            entry["end"] = sc["end"]
            entry["cooldown_ms"] = sc["cooldown_ms"]
            out.append(entry)
        return out

    return {
        "audio": collect(AUDIO_DIR, AUDIO_EXTS, "/media/audio", audio=True),
        "video": collect(VIDEO_DIR, VIDEO_EXTS, "/media/video", visual=True),
    }


def reindex():
    global index
    index = scan()
    if main_loop:
        asyncio.run_coroutine_threadsafe(broadcast_index(), main_loop)


async def broadcast_index():
    msg = json.dumps({"type": "index", "data": index})
    dead = set()
    for ws in list(control_clients):            # a copy: a slow client gives others time to come and go
        try:
            await sockets.send(ws, msg)
        except Exception:
            dead.add(ws)
    control_clients.difference_update(dead)


# What rebuilds the clip list: a file added, written (changed, or closed after writing), renamed or removed.
# Not a file merely opened, or closed after reading: on Linux inotify reports every open of a watched file (OBS
# loading a clip, ffprobe reading one), and a rebuild opens the clips itself - so reacting to those made every
# rebuild start the next ones, and the watcher's queue grew for as long as Hexcast ran.
MEDIA_CHANGES = [FileCreatedEvent, FileModifiedEvent, FileClosedEvent, FileMovedEvent, FileDeletedEvent]


class WatchHandler(FileSystemEventHandler):
    def on_any_event(self, event):
        if event.is_directory:
            return
        path = str(event.src_path)
        # Ignore our own bookkeeping files
        if path.endswith(".poster.jpg") or path.endswith(".json"):
            return
        # Only audio/ and video/ are the soundboard's; the rest of media/ (overlay backgrounds,
        # the Avatars library with its model folders ...) changes without touching the index,
        # and unpacking a model there must not start a full rescan per file.
        dest = str(getattr(event, "dest_path", "") or "")
        if not any(_under(p, d) for p in (path, dest) if p for d in (AUDIO_DIR, VIDEO_DIR)):
            return
        reindex()


def _under(path: str, folder: Path) -> bool:
    try:
        Path(path).resolve().relative_to(folder.resolve())
        return True
    except (ValueError, OSError):
        return False


def watch_media():
    """Start watching media/ for the clip list (only the MEDIA_CHANGES events). Stop it with .stop() + .join()."""
    obs = Observer()
    obs.schedule(WatchHandler(), str(MEDIA_DIR), recursive=True, event_filter=MEDIA_CHANGES)
    obs.start()
    return obs


# ---- lifespan / app --------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    global main_loop
    main_loop = asyncio.get_running_loop()
    # Dirs are created at import time; re-ensure here in case they were removed while idle.
    for d in (MEDIA_DIR, AUDIO_DIR, VIDEO_DIR):
        d.mkdir(parents=True, exist_ok=True)
    reindex()

    obs = watch_media()
    try:
        await plugin_service.repair_pending()  # plugins whose Python packages went missing
    except Exception:
        log.exception("plugins: restoring missing packages failed")
    plugin_host.serving()                      # plugins' ctx.when_serving() work (a connection opened at boot ...)
    memory_monitor.start()                     # the Memory page's history: a few numbers every 5 minutes
    # GitHub: newest Hexcast + module versions - a background thread, never blocks start-up
    plugin_host.upstream.kick([p for p, i in plugin_host.scan().items() if i.meta.get("source") in ("bundled", "upstream")])
    if plugin_host.catalog.remote_urls:        # configured plugin indexes: fetch in the background (never blocks start-up)
        asyncio.get_running_loop().create_task(asyncio.to_thread(plugin_host.catalog.refresh_remote, 6.0, True))

    print(f"\n  ==== Hexcast {VERSION} ====")
    print(f"  Control panel:       http://localhost:{PORT}/")
    print(f"  OBS browser source:  http://localhost:{PORT}/overlay")
    print(f"  Add plugins:         http://localhost:{PORT}/plugins   (the + tab)")
    print(f"  Memory use:          http://localhost:{PORT}/memory")
    print(f"  Audio root:          {AUDIO_DIR}")
    print(f"  Video root:          {VIDEO_DIR}")
    print(f"  Error log:           {LOG_FILE}")
    print(f"  Canvas:              {CANVAS_W}x{CANVAS_H}")
    print(f"  ffmpeg:              {'enabled' if HAS_FFMPEG else 'DISABLED — gif/webp/.mov conversion + posters off (install ffmpeg)'}")
    print(f"\n  ! No authentication — keep this on a trusted LAN behind a firewall.")
    print(f"    Do NOT expose this to the internet.\n")
    yield
    await memory_monitor.stop()
    try:
        await plugin_host.shutdown()           # let the plugins close their sockets
    except Exception:
        log.exception("plugins: shutdown failed")
    obs.stop()
    obs.join()


app = FastAPI(lifespan=lifespan)
app.mount("/media", StaticFiles(directory=str(MEDIA_DIR)), name="media")
app.mount("/static", RevalidatingStaticFiles(directory=str(ROOT / "static")), name="static")   # re-checked on every load, so an upgrade shows at once


# ---- version / update check ------------------------------------------------
# The latest published Hexcast version (the repository's VERSION file) is fetched from GitHub by
# plugin_host.upstream - at most once an hour, in a background thread (a page load never waits for
# it), silently when offline. The same switch as the module updates governs it: Options ->
# "Check GitHub for updates" (config/plugins.json); when it is off Hexcast never asks GitHub.


def _parse_ver(s: str) -> tuple:
    nums = re.findall(r"\d+", s or "")
    return tuple(int(n) for n in nums) if nums else (0,)


def _core_state() -> tuple[str | None, bool, str, dict]:
    """(latest published version, whether an update would bring something, the version of the files
    on disk, the updater's view). The files can already be newer than the running program - a
    `git pull` or a commit made while Hexcast ran, a ZIP unpacked over it. Then there is nothing to
    download or pull, only a restart: the view says "done" with that version, which the top bar
    shows as "Restart Hexcast to finish" (an update button there could only fail)."""
    up = plugin_host.upstream
    latest = up.core_latest if up.enabled else None
    on_disk = selfupdate.version_on_disk(ROOT)
    waiting = bool(VERSION != "dev" and on_disk and _parse_ver(on_disk) > _parse_ver(VERSION))
    have = on_disk if waiting else VERSION
    update = bool(latest and VERSION != "dev" and _parse_ver(latest) > _parse_ver(have))
    view = core_updater.view()
    if waiting and not update and not view["busy"]:
        view = {**view, "done": True, "version": view["version"] or on_disk, "error": "", "step": ""}
    return latest, update, on_disk, view


@app.get("/api/version")
async def api_version():
    up = plugin_host.upstream
    up.kick([p for p, i in plugin_host.scan().items() if i.meta.get("source") in ("bundled", "upstream")])
    latest, update, on_disk, view = _core_state()
    blocked = selfupdate.blocked(ROOT)
    return {"version": VERSION, "latest": latest, "update_available": update, "on_disk": on_disk,
            "checking": bool(up.enabled and latest is None and not up.checked_at),
            "check_enabled": up.enabled,
            "repo_url": up.repo_url(), "download_url": up.download_url() if up.enabled else up.repo_url(),
            # "Update to ..." in the top bar updates this copy in place (hexcast_core/selfupdate.py);
            # a git checkout is updated with `git pull --ff-only`; a Docker container gets the
            # download link and the reason instead.
            "can_update": bool(up.enabled and not blocked), "update_blocked": blocked,
            "update_how": "git" if selfupdate.is_checkout(ROOT) else "download",
            "update": view}


core_updater = selfupdate.CoreUpdater(ROOT)


@app.post("/api/core/update")
async def api_core_update(request: Request):
    """Download the new Hexcast from GitHub and put it over this copy (media/, config/ and
    plugins/ are left alone); a git checkout runs `git pull --ff-only` instead. The new version
    runs after the next start."""
    try:
        check_same_origin(request)
    except Exception as exc:
        raise HTTPException(403, str(exc))
    up = plugin_host.upstream
    if not up.enabled:
        raise HTTPException(400, "Checking GitHub for updates is switched off (Settings, the gear in the top bar)")
    blocked = selfupdate.blocked(ROOT)
    if blocked:
        raise HTTPException(400, blocked)
    _latest, update, _on_disk, view = _core_state()
    if view["done"] and not update:                # already on disk (or just installed): only a restart is left
        return {"ok": True, **view}
    core_updater.start(up.archive_url())
    log.info("updating Hexcast itself from %s", up.repo)
    return {"ok": True, **core_updater.view()}

# ---- HTML (inlined) --------------------------------------------------------

ICON_DATA_URI = "data:image/png;base64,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"
STATIC_DIR = ROOT / "static"


def _read_static(name: str) -> str:
    path = STATIC_DIR / name
    if not path.exists():
        raise FileNotFoundError(
            f"Static file '{name}' not found at {path}. "
            f"Hexcast needs a 'static/' folder next to soundboard.py containing "
            f"control.html and overlay.html. If you just upgraded, copy those two "
            f"files from the new release into ./static/."
        )
    return path.read_text(encoding="utf-8")


def control_html() -> str:
    """Render the control panel HTML by reading static/control.html and substituting tokens.
    Read on every request so edits during dev show up without a server restart."""
    return (_read_static("control.html")
            .replace("__CANVAS_W__", str(CANVAS_W))
            .replace("__CANVAS_H__", str(CANVAS_H))
            .replace("__ICON__", ICON_DATA_URI))


def overlay_html() -> str:
    return _read_static("overlay.html")


# ---- routes ----------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
async def control_page():
    return control_html()


@app.get("/overlay", response_class=HTMLResponse)
async def overlay_page():
    return overlay_html()


@app.get("/index")
async def get_index():
    return JSONResponse(index)


# Per-clip cooldown: maps (kind, file) → monotonic time at which the cooldown expires.
# The expiry is set to "now + clip play length + cooldown_ms", so spamming during the
# clip's playback is also suppressed. Per-clip only — other clips can overlap freely.
_cooldown_until: dict[tuple[str, str], float] = {}


def _overlay_targets(payload: dict) -> tuple[list[tuple[WebSocket, dict]], bool | None]:
    """Who gets what, and - for a clip that asks to be locked to an avatar - whether an Avatars overlay draws that avatar.
    `stop` goes to every overlay. A clip locked to an avatar goes to the Avatars overlays that draw that avatar, and to the
    Avatars tab's previews that do; when no overlay does, the clip also plays where the Soundboard puts it (the lock is
    dropped from that copy). Everything else goes to the Soundboard's own overlay; so does a stop for one clip (`url`: an
    Avatars overlay takes any stop for "stop all", and it never loops a clip)."""
    t = payload.get("type")
    plain = [ws for ws in overlay_clients if not overlay_meta.get(ws, {}).get("role")]
    if t == "stop":
        return [(ws, payload) for ws in (plain if payload.get("url") else overlay_clients)], None
    if not payload.get("attach") or t != "video":
        payload = {k: v for k, v in payload.items() if k != "attach"}
        return [(ws, payload) for ws in plain], None
    name = payload["attach"]["avatar"]

    def draws(ws: WebSocket, role: str) -> bool:
        m = overlay_meta.get(ws)
        return bool(m) and m["role"] == role and name in m["avatars"]
    hosts = [ws for ws in overlay_clients if draws(ws, "avatar")]
    previews = [ws for ws in overlay_clients if draws(ws, "preview")]
    sends = [(ws, payload) for ws in hosts + previews]
    if hosts:
        return sends, True
    free = {k: v for k, v in payload.items() if k != "attach"}
    return sends + [(ws, free) for ws in plain], False


async def _broadcast_trigger(payload: dict) -> dict:
    """Broadcast a trigger to all overlays. Merges saved sidecar values when not explicitly
    provided (position/volume/trim/lock to an avatar), tags videos with has_audio so the overlay can
    correctly mute silent clips, and enforces per-clip cooldown if cooldown_ms > 0."""
    t = payload.get("type")
    url = payload.get("url", "")
    length = None
    query = payload.pop("attach_query", None)        # a play call's own say about the lock (see ATTACH_QUERY)
    if "attach" in payload:
        payload["attach"] = parse_attach(payload["attach"])
    dir_map = {
        "audio": ("/media/audio/", AUDIO_DIR),
        "video": ("/media/video/", VIDEO_DIR),
    }
    if t in dir_map:
        prefix, d = dir_map[t]
        if url.startswith(prefix):
            path = d / url[len(prefix):]
            if path.exists():
                sc = read_sidecar(path)

                # Cooldown check — drop the trigger if the clip is still in its blocked window
                cooldown_ms = sc["cooldown_ms"]
                if cooldown_ms > 0:
                    key = (t, path.name)
                    now = time.monotonic()
                    expires_at = _cooldown_until.get(key, 0.0)
                    if now < expires_at:
                        return {"ok": True, "delivered": 0,
                                "suppressed": True,
                                "next_in_ms": int((expires_at - now) * 1000)}
                    # Compute how long this trigger will block subsequent ones
                    start = float(payload.get("start", sc["start"]) or 0.0)
                    end = payload.get("end", sc["end"])
                    if end is not None:
                        play_secs = max(0.0, float(end) - start)
                    else:
                        dur = get_duration(path) or 0.0
                        play_secs = max(0.0, dur - start)
                    _cooldown_until[key] = now + play_secs + cooldown_ms / 1000.0

                if t == "video":
                    if "x" not in payload:
                        payload.setdefault("x", sc["x"])
                        payload.setdefault("y", sc["y"])
                        payload.setdefault("scale", sc["scale"])
                    payload.setdefault("has_audio", has_audio_stream(path))
                    if sc["chroma"] is not None:
                        payload.setdefault("chroma", sc["chroma"])
                    if query is not None:
                        # ?avatar=name locks this play to that avatar (the clip's saved lock for the same avatar, tuned by the
                        # other parameters); ?avatar= with no name plays it on the Soundboard overlay whatever the clip says
                        saved = sc["attach"] if sc["attach"] and sc["attach"]["avatar"] == str(query.get("avatar") or "").strip().lower() else {}
                        payload["attach"] = parse_attach({**saved, **query})
                    elif "attach" not in payload:
                        payload["attach"] = sc["attach"]
                    if payload.get("has_audio"):
                        payload.setdefault("volume", sc["volume"])
                elif t == "audio":
                    payload.setdefault("volume", sc["volume"])
                # Trim window applies to both kinds
                payload.setdefault("start", sc["start"])
                if sc["end"] is not None:
                    payload.setdefault("end", sc["end"])
                if not payload.get("loop"):
                    try:
                        length = play_length(path, payload.get("start") or 0.0, payload.get("end"))
                    except (TypeError, ValueError):
                        length = None

    targets, attached = _overlay_targets(payload)
    dead = set()
    for ws, body in targets:
        try:
            await sockets.send(ws, json.dumps(body))
        except Exception:
            dead.add(ws)
    overlay_clients.difference_update(dead)
    for ws in dead:
        overlay_meta.pop(ws, None)
    out = {"ok": True, "delivered": len(targets) - len(dead)}
    if attached is not None:
        out["attached"] = attached              # a clip locked to an avatar: was that avatar on an open overlay?
    if length is not None:
        out["length"] = length                  # seconds this play lasts (not a looping one): for "then play the next"
    return out


def find_media(name: str, kind: str | None = None) -> tuple[str, dict] | None:
    """Find media by name (case-insensitive, matches stem or full filename).
    Returns (kind, entry) or None. Search order: audio, video."""
    nl = name.lower()
    kinds = ["audio", "video"]
    search = [kind] if kind in kinds else kinds
    for k in search:
        for item in index.get(k, []):
            if item["name"].lower() == nl or item["file"].lower() == nl:
                return (k, item)
    return None


@app.post("/trigger")
async def trigger(payload: dict):
    """Fire a media event to all connected overlays (raw payload, used internally)."""
    return await _broadcast_trigger(payload)


# ---- bot-friendly API ------------------------------------------------------

@app.get("/api")
async def api_root():
    return {
        "list":          "GET /api/list",
        "play_by_name":  "GET|POST /api/play/{name}",
        "play_by_kind":  "GET|POST /api/play/{kind}/{name}    (kind = audio|video)",
        "play_answer":   "{ok, delivered: overlays that got it, length: seconds this play lasts (when known; not for a loop), "
                         "suppressed + next_in_ms: still in its cooldown}",
        "stop_all":      "GET|POST /api/stop",
        "stop_one":      "GET|POST /api/stop/{name}    (every playing copy of that clip, on the Soundboard overlay)",
        "settings_sheet": "GET /api/clips/sheet (every clip's settings as a CSV sheet) | POST /api/clips/sheet (the CSV as the "
                          "body or the form field 'file': saves the settings of the clips it lists)",
        "memory":        "GET /api/memory    (read-only: memory in use, its history, and each module's share, tasks and "
                         "websockets - what the /memory page shows)",
        "position_override (video)":   "?x=50&y=50&scale=2",
        "volume_override (audio/video)": "?volume=0.5  (0.0-1.0)",
        "trim_override (all kinds)":     "?start=2&end=5  (seconds; static images ignore start)",
        "loop (audio/video)":            "?loop=1  repeat it (its trim window) until /api/stop/{name} or /api/stop; on the Soundboard overlay "
                                         "(a clip locked to an avatar plays once)",
        "lock_to_avatar (video)":        "?avatar=hex[&anchor=head_top][&dx=0&dy=-40][&ascale=1] - plays glued to that avatar (Avatars plugin); "
                                         "?avatar= (empty) plays it on the Soundboard overlay even if the clip is locked. "
                                         "A clip can also be locked for good: POST /attach {file, kind:'video', attach:{avatar, anchor, ...}}",
        "examples": [
            "curl http://host:4747/api/play/airhorn",
            "curl http://host:4747/api/play/video/wow",
            "curl 'http://host:4747/api/play/video/cheer?x=80&y=20&scale=2&volume=0.6&end=3'",
            "curl 'http://host:4747/api/play/racemusic?loop=1'",
            "curl http://host:4747/api/stop/racemusic",
            "curl http://host:4747/api/stop",
        ],
    }


@app.get("/api/list")
async def api_list():
    """List all triggerable media. Useful for bots to discover what's available."""
    return {
        "audio": [s["name"] for s in index.get("audio", [])],
        "video": [v["name"] for v in index.get("video", [])],
    }


def _attach_query(request: Request) -> dict | None:
    """The lock a play call asks for in its query string (`?avatar=hex&anchor=head_top&dx=10`, see ATTACH_QUERY), or None when
    it says nothing about one. `?avatar=` alone means "not locked, play it on the Soundboard overlay"."""
    q = request.query_params
    if "avatar" not in q:
        return None
    return {field: q[param] for param, field in ATTACH_QUERY.items() if param in q}


@app.api_route("/api/play/{kind}/{name}", methods=["GET", "POST"])
async def api_play_kind(kind: str, name: str, request: Request,
                        x: float | None = None, y: float | None = None,
                        scale: float | None = None, volume: float | None = None,
                        start: float | None = None, end: float | None = None, loop: bool = False):
    if kind not in ("audio", "video"):
        raise HTTPException(400, "kind must be 'audio' or 'video'")
    found = find_media(name, kind=kind)
    if not found:
        raise HTTPException(404, f"no {kind} named '{name}'")
    _, item = found
    payload = {"type": kind, "url": item["url"], "name": item["name"], "file": item["file"]}
    if x is not None:      payload["x"] = x
    if y is not None:      payload["y"] = y
    if scale is not None:  payload["scale"] = scale
    if volume is not None: payload["volume"] = volume
    if start is not None:  payload["start"] = start
    if end is not None:    payload["end"] = end
    if loop:               payload["loop"] = True
    aq = _attach_query(request)
    if aq is not None and kind == "video":
        payload["attach_query"] = aq
    return await _broadcast_trigger(payload)


@app.api_route("/api/play/{name}", methods=["GET", "POST"])
async def api_play_fuzzy(name: str, request: Request,
                         x: float | None = None, y: float | None = None,
                         scale: float | None = None, volume: float | None = None,
                         start: float | None = None, end: float | None = None, loop: bool = False):
    """Trigger by name across all kinds. Search order: audio, video. First match wins."""
    found = find_media(name)
    if not found:
        raise HTTPException(404, f"no media named '{name}'")
    kind, item = found
    payload = {"type": kind, "url": item["url"], "name": item["name"], "file": item["file"]}
    if x is not None:      payload["x"] = x
    if y is not None:      payload["y"] = y
    if scale is not None:  payload["scale"] = scale
    if volume is not None: payload["volume"] = volume
    if start is not None:  payload["start"] = start
    if end is not None:    payload["end"] = end
    if loop:               payload["loop"] = True
    aq = _attach_query(request)
    if aq is not None and kind == "video":
        payload["attach_query"] = aq
    return await _broadcast_trigger(payload)


@app.post("/delete")
async def delete_media(payload: dict):
    """Delete a media file along with its sidecar JSON and poster JPG (if any)."""
    file = payload.get("file")
    kind = payload.get("kind")
    if kind not in ("audio", "video") or not file:
        raise HTTPException(400, "file and kind ('audio' or 'video') required")

    target_dir = dir_for_kind(kind)
    path = target_dir / safe_filename(file)
    if not path.exists():
        raise HTTPException(404, f"file not found: {file}")

    # Remove sidecar + poster first so the only remaining filesystem event
    # is the media-file removal (which triggers reindex).
    sidecar = path.with_suffix(".json")
    if sidecar.exists():
        sidecar.unlink(missing_ok=True)
    poster = target_dir / f"{path.stem}.poster.jpg"
    if poster.exists():
        poster.unlink(missing_ok=True)
    path.unlink()
    return {"ok": True, "deleted": path.name, "kind": kind}


@app.post("/position")
async def set_position(payload: dict):
    """Save sidecar settings.
    audio → {volume, start?, end?}
    video → {x, y, scale, volume?, start?, end?, chroma?}  (volume only when the file
    has audio; chroma = {enabled, color, tolerance} and is stored only when enabled)"""
    file = payload.get("file")
    kind = payload.get("kind")
    if kind not in ("audio", "video") or not file:
        raise HTTPException(400, "file and kind ('audio' or 'video') required")

    target_dir = dir_for_kind(kind)
    path = target_dir / safe_filename(file)
    if not path.exists():
        raise HTTPException(404, f"media file not found: {file}")

    sidecar = path.with_suffix(".json")
    if payload.get("reset"):
        if sidecar.exists():
            sidecar.unlink()
    else:
        if kind == "audio":
            data = {"volume": float(payload.get("volume", 1.0))}
        else:  # video
            data = {
                "x": float(payload.get("x", DEFAULT_X)),
                "y": float(payload.get("y", DEFAULT_Y)),
                "scale": float(payload.get("scale", DEFAULT_SCALE)),
            }
            # Volume is meaningful only for videos with an audio track.
            if has_audio_stream(path):
                data["volume"] = float(payload.get("volume", 1.0))
            # Per-clip chroma key — only written when enabled so default JSON stays clean.
            raw_chroma = payload.get("chroma")
            if isinstance(raw_chroma, dict) and raw_chroma.get("enabled"):
                chroma = parse_chroma(raw_chroma)
                if chroma is not None:
                    data["chroma"] = chroma
            # A lock to an avatar is not part of what this editor sets: keep the clip's, unless one is sent.
            lock = parse_attach(payload["attach"]) if "attach" in payload else read_sidecar(path)["attach"]
            if lock is not None:
                data["attach"] = lock
        # Trim window — applies to all kinds. Only write if non-default to keep JSON clean.
        start = float(payload.get("start", 0.0) or 0.0)
        if start > 0:
            data["start"] = start
        end = payload.get("end")
        if end is not None:
            try:
                end_f = float(end)
                if end_f > start:
                    data["end"] = end_f
            except (TypeError, ValueError):
                pass
        # Per-clip cooldown (ms). Only write if > 0 so default JSON stays clean.
        cooldown_ms = payload.get("cooldown_ms")
        if cooldown_ms is not None:
            try:
                cd = int(cooldown_ms)
                if cd > 0:
                    data["cooldown_ms"] = cd
            except (TypeError, ValueError):
                pass
        write_sidecar(path, data)
    # Watcher ignores .json writes (to avoid feedback loops), so we trigger a reindex
    # manually here. Without this, re-opening the editor can show stale values when
    # something else causes a watcher event between save and re-open.
    reindex()
    if payload.get("reset"):
        # (the reindex gave it a new clip's starting settings: the editor shows those)
        sc = read_sidecar(path)
        return {"ok": True, "settings": {k: sc[k] for k in ("x", "y", "scale", "volume", "start", "end", "cooldown_ms")}}
    return {"ok": True}


@app.post("/attach")
async def set_attach(payload: dict):
    """Lock a video / GIF to an avatar (or - `attach: null` - let it go), leaving the rest of its settings alone.
    {file, kind: "video", attach: {avatar, anchor, x, y, dx, dy, scale, rotation, layer, follow_angle, mirror} | null}.
    The Avatars plugin draws a locked clip on the overlay that shows the avatar; see parse_attach."""
    file = payload.get("file")
    if payload.get("kind", "video") != "video" or not file:
        raise HTTPException(400, "file and kind 'video' required (only a video or GIF can be locked to an avatar)")
    path = VIDEO_DIR / safe_filename(file)
    if not path.exists():
        raise HTTPException(404, f"media file not found: {file}")
    raw = payload.get("attach")
    lock = parse_attach(raw)
    if raw and lock is None:
        raise HTTPException(400, "attach.avatar must be the name of an avatar (lowercase letters, digits, _ and -)")
    sidecar = path.with_suffix(".json")
    data: dict = {}
    if sidecar.exists():
        try:
            data = json.loads(sidecar.read_text())
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
    if lock is not None:
        data["attach"] = lock
    else:
        data.pop("attach", None)
    if data or sidecar.exists():
        write_sidecar(path, data)                  # (an empty one stays: a clip with no file at all is a new clip)
    reindex()
    return {"ok": True, "attach": lock}


# ---- the settings sheet ----------------------------------------------------
# Every clip's settings as one CSV file, and reading one back: see hexcast_core/clipsheet.py.
SHEET_DEFAULTS = {"x": DEFAULT_X, "y": DEFAULT_Y, "scale": DEFAULT_SCALE, "volume": 1.0, "start": 0.0, "end": None,
                  "cooldown_ms": 0, "chroma": None, "attach": None}
SHEET_MAX_BYTES = 8 * 1024 * 1024


def sidecar_data(kind: str, has_audio: bool, v: dict) -> dict:
    """A clip's settings (all of read_sidecar's keys) -> what goes into its settings file: only the
    keys that mean something for this kind of clip, and no key that is at its default."""
    if kind == "audio":
        data: dict = {"volume": float(v["volume"])}
    else:
        data = {"x": float(v["x"]), "y": float(v["y"]), "scale": float(v["scale"])}
        if has_audio:
            data["volume"] = float(v["volume"])
        if v.get("chroma"):
            data["chroma"] = v["chroma"]
        if v.get("attach"):
            data["attach"] = v["attach"]
    start = float(v.get("start") or 0.0)
    if start > 0:
        data["start"] = start
    end = v.get("end")
    if end is not None and float(end) > start:
        data["end"] = float(end)
    cooldown = int(v.get("cooldown_ms") or 0)
    if cooldown > 0:
        data["cooldown_ms"] = cooldown
    return data


def apply_sheet(rows: list[dict]) -> dict:
    """Write the rows of a settings sheet (clipsheet.parse) into the clips' settings files. A row for a
    clip that is not here is skipped and reported; a clip with no row is left alone."""
    by_file: dict[tuple[str, str], dict] = {}
    by_name: dict[tuple[str, str], dict] = {}
    for kind in ("audio", "video"):
        for e in index.get(kind, []):
            by_file[(kind, e["file"].lower())] = e
            by_name.setdefault((kind, e["name"].lower()), e)
    updated = unchanged = 0
    skipped: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        name = row["file"].lower()
        kinds = [row["kind"]] if row["kind"] else ["audio", "video"]
        found = [(k, by_file[(k, name)]) for k in kinds if (k, name) in by_file] \
            or [(k, by_name[(k, Path(name).stem)]) for k in kinds if (k, Path(name).stem) in by_name] \
            or [(k, by_name[(k, name)]) for k in kinds if (k, name) in by_name]
        if not found:
            skipped.append({"line": row["line"], "file": row["file"], "why": "no clip with this name on the Soundboard"})
            continue
        if len(found) > 1:
            skipped.append({"line": row["line"], "file": row["file"], "why": "a sound and a video both have this name: fill in the kind column"})
            continue
        kind, entry = found[0]
        path = dir_for_kind(kind) / entry["file"]
        vals = read_sidecar(path)
        why = ""
        for key, value in row["set"].items():
            if kind == "audio" and key in ("x", "y", "scale", "chroma", "attach"):
                continue
            if key == "attach" and value is not None:
                value = parse_attach(value)
                if value is None:
                    why = "lock_avatar is not the name of an avatar (lowercase letters, digits, _ and -)"
                    break
            vals[key] = SHEET_DEFAULTS[key] if value is None else value
        if why:
            skipped.append({"line": row["line"], "file": row["file"], "why": why})
            continue
        data = sidecar_data(kind, kind == "audio" or bool(entry.get("has_audio")), vals)
        sidecar = path.with_suffix(".json")
        try:
            old = json.loads(sidecar.read_text()) if sidecar.exists() else None
        except (OSError, ValueError):
            old = None
        seen.add((kind, entry["file"]))
        if old == data:
            unchanged += 1
            continue
        try:
            write_sidecar(path, data)
        except OSError as e:
            skipped.append({"line": row["line"], "file": row["file"], "why": f"could not save: {e}"})
            continue
        updated += 1
    total = len(index.get("audio", [])) + len(index.get("video", []))
    if updated:
        reindex()
    return {"ok": True, "updated": updated, "unchanged": unchanged, "skipped": skipped,
            "not_in_sheet": max(0, total - len(seen))}


@app.get("/api/clips/sheet")
async def clips_sheet_export():
    """Every clip's settings as a CSV sheet (one row per clip) - for a spreadsheet program, or as a backup."""
    clips = []
    for kind in ("audio", "video"):
        for e in index.get(kind, []):
            sc = read_sidecar(dir_for_kind(kind) / e["file"])
            clips.append({**sc, "kind": kind, "file": e["file"], "duration": e.get("duration"),
                          "has_audio": kind == "audio" or bool(e.get("has_audio"))})
    body = "\ufeff" + clipsheet.to_csv(clips)        # (the mark makes Excel read the names as UTF-8)
    return Response(content=body.encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="hexcast-clip-settings.csv"',
                             "Cache-Control": "no-store"})


@app.post("/api/clips/sheet")
async def clips_sheet_import(request: Request):
    """Read a settings sheet back: the file as a form upload (field `file`) or as the request body.
    Every settings column the sheet has is saved for every clip it lists (an empty cell = that
    setting's default); a column it does not have, and a clip it does not list, stay as they are.
    Answers {updated, unchanged, skipped: [{line, file, why}], not_in_sheet}."""
    if "multipart/form-data" in request.headers.get("content-type", ""):
        upload_ = (await request.form()).get("file")
        raw = await upload_.read() if hasattr(upload_, "read") else b""
    else:
        raw = await request.body()
    if not raw:
        raise HTTPException(400, "no sheet sent (a CSV file, as the form field 'file' or as the body)")
    if len(raw) > SHEET_MAX_BYTES:
        raise HTTPException(413, "the sheet is too big")
    try:
        rows, problems = clipsheet.parse(clipsheet.decode(raw))
    except clipsheet.SheetError as e:
        raise HTTPException(400, str(e))
    out = await asyncio.to_thread(apply_sheet, rows)
    out["skipped"] = sorted(problems + out["skipped"], key=lambda x: x["line"])
    log.info("settings sheet: %d updated, %d unchanged, %d skipped", out["updated"], out["unchanged"], len(out["skipped"]))
    return out


@app.post("/rename")
async def rename_media(payload: dict):
    """Rename a media file (and its sidecar + poster). new_stem is the desired filename
    without extension. Extension is preserved. Returns the new filename."""
    file = payload.get("file")
    kind = payload.get("kind")
    new_stem_raw = payload.get("new_stem") or ""
    if kind not in ("audio", "video") or not file or not new_stem_raw.strip():
        raise HTTPException(400, "file, kind ('audio'/'video'), and new_stem required")

    target_dir = dir_for_kind(kind)
    path = target_dir / safe_filename(file)
    if not path.exists():
        raise HTTPException(404, f"file not found: {file}")

    # Build new stem safely. safe_filename strips path separators and odd chars.
    new_stem = Path(safe_filename(new_stem_raw)).stem
    if not new_stem:
        raise HTTPException(400, "invalid new name")
    new_path = target_dir / (new_stem + path.suffix)

    if new_path == path:
        return {"ok": True, "old": path.name, "new": path.name}

    if new_path.exists():
        new_path = unique_path(target_dir, new_stem + path.suffix)

    # Track old aux paths BEFORE renaming the source.
    old_sidecar = path.with_suffix(".json")
    old_poster = target_dir / f"{path.stem}.poster.jpg"

    try:
        path.rename(new_path)
    except OSError as e:
        raise HTTPException(500, f"rename failed: {e}")

    if old_sidecar.exists():
        new_sidecar = new_path.with_suffix(".json")
        if not new_sidecar.exists():
            try: old_sidecar.rename(new_sidecar)
            except OSError: pass

    if old_poster.exists():
        new_poster = target_dir / f"{new_path.stem}.poster.jpg"
        if not new_poster.exists():
            try: old_poster.rename(new_poster)
            except OSError: pass

    # Force an immediate reindex so the new name shows up without waiting for the
    # async watcher → reindex → broadcast cycle.
    reindex()
    return {"ok": True, "old": file, "new": new_path.name}


@app.api_route("/api/stop", methods=["GET", "POST"])
async def api_stop():
    """Clear all overlay visuals and stop all playing audio."""
    return await _broadcast_trigger({"type": "stop"})


@app.api_route("/api/stop/{name}", methods=["GET", "POST"])
async def api_stop_one(name: str):
    """Stop one clip (found like /api/play/{name}): every copy of it playing on the Soundboard overlay - a looping one
    (?loop=1) included. Nothing else stops."""
    found = find_media(name)
    if not found:
        raise HTTPException(404, f"no media named '{name}'")
    return await _broadcast_trigger({"type": "stop", "url": found[1]["url"]})


@app.post("/upload")
async def upload(file: UploadFile = File(...)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in AUDIO_EXTS and ext not in VIDEO_EXTS:
        raise HTTPException(400, f"unsupported extension: {ext or '(none)'}")

    content = await file.read()
    name = safe_filename(file.filename or f"upload{ext}")

    if ext in AUDIO_EXTS:
        target_dir, kind = AUDIO_DIR, "audio"
    else:
        target_dir, kind = VIDEO_DIR, "video"

    path = unique_path(target_dir, name)
    path.write_bytes(content)

    # Animated images get converted to mp4 in place (scan would do this too on the next
    # tick, but doing it now means the broadcast already shows the final filename).
    if ext in ANIMATED_IMAGE_EXTS:
        converted = convert_animated_to_mp4(path)
        if converted:
            path = converted

    log.info("uploaded %s (%d bytes, %s)", path.name, len(content), kind)
    return {"ok": True, "name": path.name, "kind": kind}


@app.websocket("/ws/overlay")
async def ws_overlay(ws: WebSocket):
    await ws.accept()
    role = ws.query_params.get("role", "")
    overlay_meta[ws] = {"role": role if role in ("avatar", "preview") else "", "avatars": set()}
    overlay_clients.add(ws)
    try:
        while True:
            raw = await ws.receive_text()
            # Overlays report client-side playback failures here — the only place
            # a clip that won't decode inside the OBS browser source surfaces.
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("type") == "error":
                log.error("overlay playback error: %s (%s)",
                          msg.get("message", "?"), msg.get("url", "?"))
            elif msg.get("type") == "avatars" and isinstance(msg.get("names"), list):
                # An Avatars overlay says which avatars it draws: a clip locked to one plays there
                overlay_meta[ws]["avatars"] = {str(n).strip().lower() for n in msg["names"][:64]}
    except WebSocketDisconnect:
        pass
    finally:
        overlay_clients.discard(ws)
        overlay_meta.pop(ws, None)


@app.websocket("/ws/control")
async def ws_control(ws: WebSocket):
    await ws.accept()
    control_clients.add(ws)
    try:
        await ws.send_text(json.dumps({"type": "index", "data": index}))
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        control_clients.discard(ws)


# ---- plugins ----------------------------------------------------------------
# Everything that is not the soundboard is a plugin. This block goes last on purpose:
# the core's own routes are registered first, so a plugin can never shadow them.
plugin_host = PluginHost(app, PORT, root=ROOT, media_dir=MEDIA_DIR)
plugin_installer = Installer(plugin_host)
plugin_service = PluginService(plugin_host, plugin_installer, STATIC_DIR)
app.include_router(build_router(plugin_service))          # /plugins, /api/plugins/*, /help
app.include_router(overlay_backgrounds.build_router(MEDIA_DIR))   # /api/backgrounds: pictures for overlays
memory_monitor = memory_page.Monitor(plugin_host)
app.include_router(memory_page.build_router(memory_monitor, STATIC_DIR))   # /memory: what each module is using (read-only)

# Nothing about plugins may stop the soundboard from starting: each step reports and moves on.
def _plugin_step(what: str, fn) -> None:
    try:
        fn()
    except Exception as exc:                                # a read-only folder, a corrupt file ...
        log.exception("plugins: %s failed", what)
        print(f"  [!] plugins: {what} failed ({type(exc).__name__}: {exc}) - see hexcast.log", flush=True)


_plugin_step("cleanup", plugin_installer.clean_trash)
_plugin_step("upgrade check", lambda: plugin_migrate.run(plugin_host, plugin_installer))   # keep an old install's tabs
if os.getenv("HEXCAST_DEV", "").strip().lower() in ("1", "true", "yes", "on"):   # developers: catalog edits show up on restart
    _plugin_step("dev sync", lambda: plugin_installer.sync_from_catalog(lambda m: print(f"  [dev] {m}", flush=True)))
_plugin_step("start", plugin_host.load_all)
if plugin_host.settings.problem:
    print(f"  [!] {plugin_host.settings.problem}", flush=True)
for _pid in plugin_host.loaded:
    print(f"  plugin: {_pid}", flush=True)
for _pid, _why in plugin_host.errors.items():
    print(f"  [!] plugin '{_pid}' is not running: {_why}", flush=True)


if __name__ == "__main__":
    # host="0.0.0.0" listens on all interfaces (LAN access). Change to "127.0.0.1"
    # if you want local-only access on this machine.
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="warning")
