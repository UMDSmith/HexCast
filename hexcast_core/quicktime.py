"""QuickTime files on the soundboard: .mov/.qt video and .aiff/.aif/.caf sound.

A browser (the OBS overlay included) plays a .mov only when the video inside happens to be
H.264, and plays .aiff/.caf not at all. So these are converted once, in place, to something
every browser plays, keeping the clip's name, its settings file and its place on the board:

    .mov / .qt   H.264 inside          -> .mp4, re-wrapped (no re-encode, about a second)
                 anything else         -> .mp4, re-encoded to H.264 + AAC (HEVC, ProRes ...)
                 with transparency     -> .webm (VP9 with alpha), the picture stays see-through;
                                          at most 30 frames a second, evenly spaced, and no bigger
                                          than the 1920x1080 stage (see ALPHA_MAX_FPS)
    .aiff / .aif / .caf                -> .flac (lossless)

The work happens on ONE background thread, one file at a time: a long ProRes file can take
minutes, and neither start-up nor the clip list waits for it. Until it is done the original
stays listed as it is. The original is removed only after the new file has been checked to be
as long as the old one; if anything fails it is kept and the reason goes to hexcast.log.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

log = logging.getLogger("hexcast")

VIDEO_EXTS = {".mov", ".qt"}
AUDIO_EXTS = {".aiff", ".aif", ".caf"}
ALL_EXTS = VIDEO_EXTS | AUDIO_EXTS

# A file still being copied into the folder must not be touched: it counts as "settled" once
# its size and date stop changing for this long and nobody else has it open for writing.
SETTLE_SECONDS = 1.0
SETTLE_GIVE_UP = 600.0
# The original may be in use (a clip playing, on Windows) when its replacement is ready.
UNLINK_TRIES = 30
UNLINK_WAIT = 1.0

_ALPHA = re.compile(r"^(yuva|gbrap|ya\d|rgba|bgra|argb|abgr)")
_EVEN = "scale=trunc(iw/2)*2:trunc(ih/2)*2"       # yuv420p needs even width and height

# A see-through .webm is the one clip a browser decodes without the graphics chip, and twice over
# (the picture and its transparency). At the size and rate a Mac exports it - often 60 frames a
# second, unevenly spaced, bigger than the screen - it plays in a test and stutters on stream,
# when OBS and the encoder want the processor too. So it is made no heavier than it can show:
ALPHA_MAX_FPS = 30
ALPHA_MAX_W, ALPHA_MAX_H = 1920, 1080              # the stage: a clip is never drawn with more pixels


def probe(path: Path) -> dict | None:
    """What is inside the file: {"duration", "video": {...} | None, "audio": {...} | None}."""
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "stream=index,codec_type,codec_name,pix_fmt,width,height,avg_frame_rate"
             ":stream_disposition=attached_pic:format=duration",
             "-of", "json", str(path)],
            timeout=20, capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if r.returncode != 0:
            return None
        data = json.loads(r.stdout or "{}")
    except (subprocess.SubprocessError, OSError, ValueError):
        return None
    video = audio = None
    for s in data.get("streams") or []:
        kind = s.get("codec_type")
        if kind == "video" and video is None and not (s.get("disposition") or {}).get("attached_pic"):
            video = s
        elif kind == "audio" and audio is None:
            audio = s
    try:
        duration = float((data.get("format") or {}).get("duration"))
    except (TypeError, ValueError):
        duration = 0.0
    return {"duration": duration, "video": video, "audio": audio}


def has_alpha(pix_fmt: str | None) -> bool:
    return bool(_ALPHA.match(pix_fmt or ""))


def _fps(v: dict) -> float:
    """The video's frames a second, on average ("60/1", "30000/1001"); 0 when the file does not say."""
    try:
        num, _, den = str(v.get("avg_frame_rate") or "").partition("/")
        fps = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0
    return fps if 0 < fps < 1000 else 0.0


def light(v: dict) -> str:
    """The filters that keep a see-through clip light to play: evenly spaced frames, at most ALPHA_MAX_FPS
    a second (a slower clip keeps its own rate), and a picture that fits the stage (a smaller one is left
    as it is; nothing is ever made bigger)."""
    fps = _fps(v)
    rate = str(v["avg_frame_rate"]) if 0 < fps <= ALPHA_MAX_FPS + 0.5 else str(ALPHA_MAX_FPS)
    return (f"fps={rate},scale=w='min(iw,{ALPHA_MAX_W})':h='min(ih,{ALPHA_MAX_H})'"
            f":force_original_aspect_ratio=decrease,{_EVEN}")


def plan(info: dict, ext: str) -> tuple[str, list[str], str] | None:
    """(new suffix, ffmpeg output arguments, a word for the log) - or None when there is
    nothing in the file that can be converted."""
    v, a = info.get("video"), info.get("audio")
    if ext in AUDIO_EXTS:
        if not a:
            return None
        return ".flac", ["-map", f"0:{a['index']}", "-c:a", "flac"], "to FLAC"
    if not v:
        return None                               # a .mov with only sound: left alone
    maps = ["-map", f"0:{v['index']}"] + (["-map", f"0:{a['index']}"] if a else [])
    if has_alpha(v.get("pix_fmt")):
        args = maps + ["-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", "0", "-crf", "28",
                       "-deadline", "good", "-cpu-used", "4", "-row-mt", "1", "-auto-alt-ref", "0",
                       "-vf", light(v)]
        if a:
            args += ["-c:a", "libopus", "-b:a", "160k"]
        return ".webm", args, "to WebM, keeping transparency"
    acodec = (a or {}).get("codec_name")
    audio_args = [] if not a else (["-c:a", "copy"] if acodec in ("aac", "mp3")
                                   else ["-c:a", "aac", "-b:a", "192k"])
    if v.get("codec_name") == "h264" and v.get("pix_fmt") in ("yuv420p", "yuvj420p"):
        return ".mp4", maps + ["-c:v", "copy"] + audio_args + ["-movflags", "+faststart"], "re-wrapped as MP4"
    args = maps + ["-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p",
                   "-vf", _EVEN] + audio_args + ["-movflags", "+faststart"]
    return ".mp4", args, "re-encoded to MP4"


def _signature(path: Path) -> tuple[float, int] | None:
    try:
        st = path.stat()
        return (st.st_mtime, st.st_size)
    except OSError:
        return None


def settled(path: Path, wait: float | None = None) -> bool:
    """True when the file has stopped changing and nothing else is writing it."""
    before = _signature(path)
    if before is None or before[1] == 0:
        return False
    time.sleep(SETTLE_SECONDS if wait is None else wait)
    if _signature(path) != before:
        return False
    try:
        # Windows refuses this while a copy still has the file open; harmless everywhere.
        with open(path, "r+b" if os.access(path, os.W_OK) else "rb"):
            pass
    except OSError:
        return False
    return True


def _remove(path: Path) -> bool:
    for i in range(UNLINK_TRIES):
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return True
        except OSError:
            if i + 1 < UNLINK_TRIES:
                time.sleep(UNLINK_WAIT)
    return False


def convert(path: Path, unique_path: Callable[[Path, str], Path]) -> Path | None:
    """Convert one file in place. Returns the new path, or None (original kept) on failure."""
    ext = path.suffix.lower()
    info = probe(path)
    if not info or info["duration"] <= 0:
        log.error("quicktime: cannot read %s - left as it is", path.name)
        return None
    todo = plan(info, ext)
    if not todo:
        log.warning("quicktime: nothing to convert in %s - left as it is", path.name)
        return None
    suffix, args, what = todo
    target = unique_path(path.parent, path.stem + suffix)
    copying = "-c:v" in args and args[args.index("-c:v") + 1] == "copy"
    limit = 300 + info["duration"] * (5 if copying else 90 if suffix == ".webm" else 30)
    try:
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(path)] + args + [str(target)],
                           timeout=limit, capture_output=True)
        err = r.stderr.decode(errors="replace").strip()[:500]
        ok = r.returncode == 0 and target.exists()
    except (subprocess.SubprocessError, OSError) as e:
        ok, err = False, str(e)
    if ok:
        # Only a file as long as the original may replace it (a half-copied source, a codec
        # this ffmpeg build lacks ... all end up shorter or empty).
        out = probe(target)
        slack = max(0.5, info["duration"] * 0.03)
        if not out or abs(out["duration"] - info["duration"]) > slack:
            ok, err = False, "the converted file is not as long as the original"
    if not ok:
        log.error("quicktime: converting %s failed: %s", path.name, err or "unknown error")
        try:
            target.unlink()
        except OSError:
            pass
        return None

    if not _remove(path):
        # Still in use after a long wait: two clips with one name would be worse than waiting.
        log.warning("quicktime: %s is in use, it will be converted the next time Hexcast starts", path.name)
        try:
            target.unlink()
        except OSError:
            pass
        return None

    sidecar = path.with_suffix(".json")           # the clip's settings follow it
    if sidecar.exists() and target.stem != path.stem and not target.with_suffix(".json").exists():
        try:
            sidecar.rename(target.with_suffix(".json"))
        except OSError:
            pass
    if target.stem != path.stem:                  # the thumbnail is made again for the new name
        try:
            (path.parent / f"{path.stem}.poster.jpg").unlink()
        except OSError:
            pass
    log.info("quicktime: %s %s -> %s", path.name, what, target.name)
    return target


class Converter:
    """Queues QuickTime files and converts them one at a time on a background thread."""

    def __init__(self, unique_path: Callable[[Path, str], Path],
                 on_done: Callable[[], None] | None = None) -> None:
        self.unique_path = unique_path
        self.on_done = on_done
        self.enabled = True
        self._q: queue.Queue[Path] = queue.Queue()
        self._lock = threading.Lock()
        self._pending: set[str] = set()
        self._failed: dict[str, tuple[float, int] | None] = {}
        self._thread: threading.Thread | None = None

    def pending(self) -> list[str]:
        with self._lock:
            return sorted(Path(p).name for p in self._pending)

    def offer(self, path: Path) -> bool:
        """Queue the file unless it is already queued or failed before unchanged."""
        if not self.enabled or path.suffix.lower() not in ALL_EXTS:
            return False
        key = str(path)
        with self._lock:
            if key in self._pending:
                return False
            if key in self._failed and self._failed[key] == _signature(path):
                return False
            self._failed.pop(key, None)
            self._pending.add(key)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="quicktime-convert", daemon=True)
                self._thread.start()
        self._q.put(path)
        return True

    def wait(self, timeout: float = 60.0) -> bool:
        """Block until the queue is empty (tests)."""
        end = time.time() + timeout
        while time.time() < end:
            with self._lock:
                if not self._pending:
                    return True
            time.sleep(0.05)
        return False

    def _run(self) -> None:
        while True:
            try:
                path = self._q.get(timeout=30)
            except queue.Empty:
                with self._lock:
                    if self._q.empty():
                        self._thread = None
                        return
                continue
            done = None
            try:
                done = self._one(path)
            except Exception:
                log.exception("quicktime: converting %s failed", path.name)
            with self._lock:
                self._pending.discard(str(path))
                if done is None and path.exists():
                    self._failed[str(path)] = _signature(path)
            if done is not None and self.on_done:
                try:
                    self.on_done()
                except Exception:
                    log.exception("quicktime: refreshing the clip list failed")

    def _one(self, path: Path) -> Path | None:
        start = time.time()
        while not settled(path):
            if not path.exists() or time.time() - start > SETTLE_GIVE_UP:
                return None
        return convert(path, self.unique_path)
