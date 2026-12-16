"""
Net Dive: an on-screen "looking it up" badge for an AI co-host or bot.

Your bot calls  POST /net-dive/api/start {"kind": "web", "query": "..."}  right
before a search / page read / transcript pull, and  POST /net-dive/api/stop {"id": ...}
right after. The overlay (/net-dive/overlay - ONE full-canvas browser source, added to
every scene) polls /net-dive/api/state and shows the badge where it was placed for
whichever OBS scene is live.

The live OBS scene comes from the OBS Link plugin, and so do the scene tabs in the panel. Without OBS Link everything still works; the
indicator just uses the default placement.

The look (font, background, the animation while it is up, how it comes and goes) is CONFIG["style"].
Uploaded fonts and background pictures sit in media/overlays, the folder the Twitch overlays use, so one
upload serves both.

Settings: config/net_dive.json        Panel: /net-dive

Made by JocTeev (https://www.twitch.tv/jocteev).
"""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse

STATIC_DIR = Path(__file__).resolve().parent / "static"
CONFIG_PATH: Path | None = None
MAX_ACTIVE_SECONDS = 90          # a start without a stop never leaves the badge up forever

# Uploaded fonts and background pictures: media/overlays (shared with the Twitch overlays), served by the
# core's /media mount.
OVERLAY_DIR: Path | None = None
FONT_FORMATS = {".ttf": "truetype", ".otf": "opentype", ".woff": "woff", ".woff2": "woff2"}
FONT_MAGIC = {b"\x00\x01\x00\x00", b"true", b"OTTO", b"wOFF", b"wOF2"}      # first four bytes of a real font file
PICTURE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".apng"}
MAX_FONT_BYTES = 10 * 1024 * 1024
MAX_PICTURE_BYTES = 25 * 1024 * 1024

# What a style setting may be. The first of each is what a badge has out of the box.
STYLE_CHOICES = {
    "bg": ("solid", "gradient", "animated", "glass", "frame", "glow", "image", "none"),
    "working": ("ring", "dots", "bars", "radar", "pulse", "orbit", "search", "none"),   # the animation while it is up
    "bar": ("scan", "fill", "pulse", "none"),                                            # the line along the bottom
    "enter": ("rise", "drop", "left", "right", "pop", "zoom", "unfold", "flip", "blur", "glitch", "fade", "none"),
    "exit": ("fade", "same", "zoom", "up", "down", "none"),                              # same = the entrance backwards
}
STYLE_NUMBERS = {"weight": (100, 900), "angle": (0, 360), "dim": (0, 1), "blur": (0, 40), "radius": (0, 50),
                 "border": (0, 12), "anim_seconds": (0.05, 3)}
STYLE_TEXT = {"font": 60, "title_color": 60, "bg2": 60, "image": 400}

DEFAULT_BOX = {"x": 3.0, "y": 78.0, "w": 30.0, "h": 11.0}     # % of the 1920x1080 stage
DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "title": "LOOKING IT UP",
    "kinds": {                                  # sub-line per tool
        "web": "searching the web",
        "page": "reading a page",
        "video": "watching a video",
    },
    "show_query": True,
    "min_seconds": 2.5,                          # never flash on and off faster than this
    "placements": {"_default": dict(DEFAULT_BOX)},   # OBS scene name -> box ("hidden": true to hide)
    "colors": {"a": "#37e6ff", "b": "#ffffff", "bg": "rgba(18,18,26,0.88)"},   # accent, the query, the panel
    "style": {
        "font": "",                 # empty = the system font; an uploaded font's name, or any Google Fonts name
        "weight": 700,
        "title_color": "#ffffff",
        "bg": "solid",              # STYLE_CHOICES; the colour is colors.bg
        "bg2": "#1a1a2e",           # the second colour of a gradient
        "angle": 135,
        "image": "",                # the picture of the "image" background (a URL, e.g. /media/overlays/x.png)
        "dim": 0.35,                # 0-1: how much the picture is darkened so the words stay readable
        "blur": 8,                  # px, the "glass" background
        "radius": 16,               # corners, in % of the badge's height
        "border": 2,                # the "frame" and "glow" line, in % of the badge's height
        "working": "ring",
        "bar": "scan",
        "dots": True,               # the dots that count after the title
        "enter": "rise",
        "exit": "fade",
        "anim_seconds": 0.3,        # how long coming and going take
    },
}

CONFIG: dict[str, Any] = json.loads(json.dumps(DEFAULTS))
ACTIVE: dict[str, dict] = {}           # id -> {kind, query, started}
STATE: dict[str, Any] = {"last": None, "shown_until": 0.0, "scene": "", 
                         "count": 0}


# ---- config --------------------------------------------------------------------

def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) and k != "placements" else v
    return out


def clean_font(name: Any) -> str:
    """A font name as it is written into CSS: nothing that could end the string."""
    return " ".join(re.sub(r"[\"'\\<>{};]", "", str(name or "")).split())[:60]


def clean_style(over: Any, base: dict | None = None, strict: bool = True) -> dict:
    """`base` (or the defaults) with the settings of `over` that are sent. A value that cannot be used is a
    ValueError when `strict` (the API), and is left as it was otherwise (a settings file edited by hand)."""
    out = dict(DEFAULTS["style"], **(base or {}))
    for k, v in (over.items() if isinstance(over, dict) else ()):
        try:
            if k in STYLE_CHOICES:
                v = str(v or "").strip().lower()
                if v not in STYLE_CHOICES[k]:
                    raise ValueError(f"{k} is one of {', '.join(STYLE_CHOICES[k])}")
                out[k] = v
            elif k in STYLE_NUMBERS:
                lo, hi = STYLE_NUMBERS[k]
                try:
                    n = min(hi, max(lo, float(v)))
                except (TypeError, ValueError):
                    raise ValueError(f"{k} is a number") from None
                out[k] = int(round(n)) if k in ("weight", "angle") else round(n, 2)
            elif k == "font":
                out[k] = clean_font(v)
            elif k in STYLE_TEXT:
                out[k] = str(v or "").strip()[:STYLE_TEXT[k]]
            elif k == "dots":
                out[k] = bool(v)
        except ValueError:
            if strict:
                raise
    return out


def _safe_name(name: str, fallback: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).stem).strip("._-") or fallback
    return stem[:60] + Path(name).suffix.lower()


def font_family(file_name: str) -> str:
    """The name a font is picked by: its file name without the extension, '_' and '-' read as spaces."""
    return " ".join(re.split(r"[_\-\s]+", Path(file_name).stem)).strip() or Path(file_name).stem


def list_fonts() -> list[dict]:
    d = OVERLAY_DIR / "fonts" if OVERLAY_DIR else None
    if not d or not d.is_dir():
        return []
    return [{"name": font_family(p.name), "file": p.name, "format": FONT_FORMATS[p.suffix.lower()],
             "url": f"/media/overlays/fonts/{p.name}"}
            for p in sorted(d.glob("*")) if p.is_file() and p.suffix.lower() in FONT_FORMATS]


def list_pictures() -> list[dict]:
    if not OVERLAY_DIR or not OVERLAY_DIR.is_dir():
        return []
    return [{"name": p.name, "url": f"/media/overlays/{p.name}"}
            for p in sorted(OVERLAY_DIR.glob("*")) if p.is_file() and p.suffix.lower() in PICTURE_EXTS]


def load_config() -> None:
    global CONFIG
    cfg = json.loads(json.dumps(DEFAULTS))
    if CONFIG_PATH and CONFIG_PATH.exists():
        try:
            cfg = _merge(cfg, json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    cfg.setdefault("placements", {}).setdefault("_default", dict(DEFAULT_BOX))
    cfg["style"] = clean_style(cfg.get("style"), strict=False)
    CONFIG = cfg


def save_config() -> None:
    if CONFIG_PATH:
        CONFIG_PATH.write_text(json.dumps(CONFIG, indent=2, ensure_ascii=False), encoding="utf-8")


# ---- OBS ---------------------------------------------------------------------------
# The connection belongs to the OBS Link plugin. Without it (or with OBS closed) everything
# still works, with the default placement.

def _link():
    try:
        from hexcast_core import running_plugin
        return running_plugin("obs_link")
    except Exception:
        return None


def _obs():
    link = _link()
    return getattr(link, "OBSC", None) if link else None


def current_scene() -> str:
    """The scene that is live in OBS. OBS Link watches OBS and knows; nothing is asked of OBS here."""
    link = _link()
    try:
        STATE["scene"] = str(link.scene() or "") if link and hasattr(link, "scene") else STATE["scene"]
    except Exception:
        pass
    return STATE["scene"]


def placement_for(scene: str) -> dict:
    p = CONFIG["placements"]
    return dict(p.get(scene) or p.get("_default") or DEFAULT_BOX)


# ---- state ---------------------------------------------------------------------

def _prune() -> None:
    now = time.time()
    for k in [k for k, v in ACTIVE.items() if now - v["started"] > MAX_ACTIVE_SECONDS]:
        ACTIVE.pop(k, None)


def _clean_query(kind: str, q: str) -> str:
    q = " ".join(str(q or "").split())
    if kind in ("page", "video") and "://" in q:            # show the site, never a long URL
        q = q.split("://", 1)[1].split("/", 1)[0].removeprefix("www.")
    elif kind == "video":                                    # a bare video id means nothing on screen
        q = ""
    return q[:70]


def start(kind: str = "web", query: str = "") -> str:
    kind = kind if kind in CONFIG["kinds"] else "web"
    sid = uuid.uuid4().hex[:10]
    ACTIVE[sid] = {"kind": kind, "query": _clean_query(kind, query), "started": time.time()}
    STATE["last"] = dict(ACTIVE[sid])
    STATE["count"] += 1
    return sid


def stop(sid: str = "") -> None:
    if sid:
        rec = ACTIVE.pop(sid, None)
        started = rec["started"] if rec else time.time()
    else:
        started = min((v["started"] for v in ACTIVE.values()), default=time.time())
        ACTIVE.clear()
    STATE["shown_until"] = max(STATE["shown_until"], started + float(CONFIG.get("min_seconds", 2.5)))


async def snapshot() -> dict:
    _prune()
    now = time.time()
    visible = bool(CONFIG.get("enabled", True)) and (bool(ACTIVE) or now < STATE["shown_until"])
    cur = list(ACTIVE.values())[-1] if ACTIVE else STATE["last"]
    scene = current_scene()
    box = placement_for(scene)
    return {
        "visible": visible and not box.get("hidden"),
        "kind": (cur or {}).get("kind", "web"),
        "sub": CONFIG["kinds"].get((cur or {}).get("kind", "web"), ""),
        "query": (cur or {}).get("query", "") if CONFIG.get("show_query", True) else "",
        "title": CONFIG.get("title", DEFAULTS["title"]),
        "scene": scene, "box": box, "colors": CONFIG.get("colors", {}), "style": CONFIG.get("style", {}),
    }


# ---- routes --------------------------------------------------------------------

router = APIRouter(prefix="/net-dive", tags=["net-dive"])
_NOCACHE = {"Cache-Control": "no-store"}


async def _params(request: Request) -> dict:
    p = dict(request.query_params)
    if request.method in ("POST", "PUT"):
        try:
            body = await request.json()
            if isinstance(body, dict):
                p.update(body)
        except Exception:
            pass
    return p


def _page(name: str) -> HTMLResponse:
    return HTMLResponse((STATIC_DIR / name).read_text(encoding="utf-8"), headers=_NOCACHE)


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def panel():
    return _page("net_dive_panel.html")


@router.get("/overlay", response_class=HTMLResponse)
async def overlay():
    return _page("net_dive_overlay.html")


@router.api_route("/api/start", methods=["GET", "POST"])
async def api_start(request: Request):
    p = await _params(request)
    return {"ok": True, "id": start(str(p.get("kind") or "web"), str(p.get("query") or ""))}


@router.api_route("/api/stop", methods=["GET", "POST"])
async def api_stop(request: Request):
    p = await _params(request)
    stop(str(p.get("id") or ""))
    return {"ok": True}


@router.api_route("/api/test", methods=["GET", "POST"])
async def api_test(request: Request):
    """Show the badge for a few seconds - for the panel's Test button."""
    p = await _params(request)
    sid = start(str(p.get("kind") or "web"), str(p.get("query") or "weather report for tonight"))
    ACTIVE[sid]["started"] = time.time()
    STATE["shown_until"] = time.time() + float(p.get("seconds") or 4)
    ACTIVE.pop(sid, None)
    return {"ok": True}


@router.get("/api/state")
async def api_state(request: Request):
    snap = await snapshot()
    scene = request.query_params.get("scene")             # the panel previews one scene's box
    if scene:
        snap["box"] = placement_for(scene)
        snap["scene"] = scene
    if request.query_params.get("preview"):
        snap["visible"] = True
        if not snap["query"] and CONFIG.get("show_query", True):
            snap["query"] = "weather report for tonight"
    return JSONResponse(snap, headers=_NOCACHE)


@router.get("/api/status")
async def api_status():
    _prune()
    obs = _obs()
    return JSONResponse({"enabled": CONFIG.get("enabled", True), "active": len(ACTIVE),
                         "count": STATE["count"], "obs": obs is not None,
                         "obs_error": getattr(obs, "last_error", "") if obs else "OBS Link is not installed",
                         "scene": current_scene()}, headers=_NOCACHE)


@router.get("/api/config")
async def api_get_config():
    return JSONResponse(CONFIG, headers=_NOCACHE)


@router.post("/api/config")
async def api_set_config(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "send a JSON object"}, status_code=400)
    for k in ("enabled", "show_query"):
        if k in body:
            CONFIG[k] = bool(body[k])
    if "title" in body:
        CONFIG["title"] = str(body["title"] or "")[:60]
    if "min_seconds" in body:
        try:
            CONFIG["min_seconds"] = min(60.0, max(0.0, float(body["min_seconds"] or 0)))
        except (TypeError, ValueError):
            return JSONResponse({"ok": False, "error": "min_seconds is a number of seconds"}, status_code=400)
    for k in ("kinds", "colors"):                          # the names sent are changed, the others are kept
        if isinstance(body.get(k), dict):
            CONFIG[k] = {**CONFIG.get(k, {}), **{str(n)[:30]: str(v)[:60] for n, v in body[k].items()}}
    if isinstance(body.get("style"), dict):                # the ones sent are changed
        try:
            CONFIG["style"] = clean_style(body["style"], CONFIG.get("style"))
        except ValueError as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    if isinstance(body.get("placement"), dict):            # {"scene": "...", "box": {...}} or box null = reset
        sc = str(body["placement"].get("scene") or "_default")
        box = body["placement"].get("box")
        if box is None and sc != "_default":
            CONFIG["placements"].pop(sc, None)
        elif isinstance(box, dict):
            try:
                CONFIG["placements"][sc] = {k: (round(min(100.0, max(0.0, float(box[k]))), 2) if k != "hidden" else bool(box[k]))
                                            for k in ("x", "y", "w", "h", "hidden") if k in box}
            except (TypeError, ValueError):
                return JSONResponse({"ok": False, "error": "a box is x, y, w and h as numbers (% of the screen)"}, status_code=400)
    save_config()
    return {"ok": True, "config": CONFIG}


@router.get("/api/fonts")
async def api_fonts():
    """The uploaded fonts: [{name, file, format, url}]. `name` is what a font is picked by."""
    return JSONResponse({"fonts": list_fonts()}, headers=_NOCACHE)


@router.post("/api/fonts")
async def api_fonts_upload(file: UploadFile = File(...)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in FONT_FORMATS:
        return JSONResponse({"ok": False, "error": f"use ttf, otf, woff or woff2 (got {ext or 'no extension'})"}, status_code=400)
    content = await file.read()
    if len(content) > MAX_FONT_BYTES:
        return JSONResponse({"ok": False, "error": "file too big (max 10 MB)"}, status_code=400)
    if content[:4] not in FONT_MAGIC:
        return JSONResponse({"ok": False, "error": "that does not look like a font file"}, status_code=400)
    if not OVERLAY_DIR:
        return JSONResponse({"ok": False, "error": "no media folder"}, status_code=500)
    name = _safe_name(file.filename or "font", "font")
    (OVERLAY_DIR / "fonts").mkdir(parents=True, exist_ok=True)
    (OVERLAY_DIR / "fonts" / name).write_bytes(content)
    return {"ok": True, "name": font_family(name), "file": name, "fonts": list_fonts()}


@router.get("/api/pictures")
async def api_pictures():
    """The uploaded background pictures: [{name, url}]."""
    return JSONResponse({"pictures": list_pictures()}, headers=_NOCACHE)


@router.post("/api/pictures")
async def api_pictures_upload(file: UploadFile = File(...)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in PICTURE_EXTS:
        return JSONResponse({"ok": False, "error": f"use png, jpg, gif, webp or apng (got {ext or 'no extension'})"}, status_code=400)
    content = await file.read()
    if len(content) > MAX_PICTURE_BYTES:
        return JSONResponse({"ok": False, "error": "file too big (max 25 MB)"}, status_code=400)
    if not OVERLAY_DIR:
        return JSONResponse({"ok": False, "error": "no media folder"}, status_code=500)
    name = _safe_name(file.filename or "background", "background")
    OVERLAY_DIR.mkdir(parents=True, exist_ok=True)
    (OVERLAY_DIR / name).write_bytes(content)
    return {"ok": True, "name": name, "url": f"/media/overlays/{name}", "pictures": list_pictures()}


# ---- attach ----------------------------------------------------------------------

def attach(app, config_dir: Path, port: int = 4747, media_dir: Path | None = None) -> None:
    global CONFIG_PATH, OVERLAY_DIR
    CONFIG_PATH = Path(config_dir) / "net_dive.json"
    OVERLAY_DIR = Path(media_dir) / "overlays" if media_dir else None
    load_config()
    if not CONFIG_PATH.exists():
        save_config()
    app.include_router(router)
    print(f"  Net Dive panel:      http://localhost:{port}/net-dive", flush=True)
    print(f"  Net Dive source:     http://localhost:{port}/net-dive/overlay", flush=True)


def detach() -> None:
    ACTIVE.clear()
