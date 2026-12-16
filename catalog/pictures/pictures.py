"""
Pictures: drag-and-drop images onto the stream, without showing a whole monitor.

Panel   /pictures            drop image files (or images dragged from a browser, or Ctrl+V a
                             copied image) into the gallery; click one to put it on stream.
Overlay /pictures/overlay    ONE full-canvas (1920x1080) browser source, added to every scene
                             with Add Existing. It shows the current picture inside the box
                             placed for whichever OBS scene is live (e.g. the set's TV screen).

Bot API (GET or POST, JSON body or query string):
  /pictures/api/show?name=cat.png       show a picture from the gallery (seconds=N to auto-hide)
  /pictures/api/show?url=https://...    import an image from the web and show it
  /pictures/api/hide                    take it down
  /pictures/api/list                    the gallery

Files live in media/pictures/, settings in config/pictures.json. The live OBS scene comes from
the OBS Link plugin, and so do the scene tabs in the panel; without it everything works with the default placement.

Made by JocTeev (https://www.twitch.tv/jocteev).
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlparse

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

STATIC_DIR = Path(__file__).resolve().parent / "static"
CONFIG_PATH: Path | None = None
PICS_DIR: Path | None = None

EXTS = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
        ".webp": "image/webp", ".avif": "image/avif", ".bmp": "image/bmp"}
CT_TO_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/gif": ".gif",
             "image/webp": ".webp", "image/avif": ".avif", "image/bmp": ".bmp"}
MAX_BYTES = 40 * 1024 * 1024

DEFAULT_BOX = {"x": 25.0, "y": 15.0, "w": 50.0, "h": 60.0}          # % of the 1920x1080 stage
DEFAULTS: dict[str, Any] = {
    "fit": "contain",            # contain = whole picture, letterboxed; cover = fill the box, crop edges
    "transition": "fade",        # fade | pop | slide | none
    "auto_hide": 0,              # seconds; 0 = stays up until hidden or replaced
    "frame": False,              # thin glowing border + drop shadow around the picture
    "show_on_drop": False,       # a picture dropped into the panel goes straight on stream
    "placements": {"_default": dict(DEFAULT_BOX)},   # OBS scene name -> box ("hidden": true to hide)
}

CONFIG: dict[str, Any] = json.loads(json.dumps(DEFAULTS))
STATE: dict[str, Any] = {"name": "", "token": 0, "until": 0.0, "scene": "", 
                         "shown": 0}


# ---- config --------------------------------------------------------------------

def load_config() -> None:
    global CONFIG
    cfg = json.loads(json.dumps(DEFAULTS))
    if CONFIG_PATH and CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")) or {})
        except Exception:
            pass
    if not isinstance(cfg.get("placements"), dict):
        cfg["placements"] = {}
    cfg["placements"].setdefault("_default", dict(DEFAULT_BOX))
    CONFIG = cfg


def save_config() -> None:
    if CONFIG_PATH:
        tmp = CONFIG_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(CONFIG, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(CONFIG_PATH)


# ---- files ---------------------------------------------------------------------

def _safe_name(name: str, ext: str = "") -> str:
    stem = Path(name or "").stem or "picture"
    ext = (ext or Path(name or "").suffix).lower()
    if ext == ".jpeg":
        ext = ".jpg"
    stem = re.sub(r"[^\w\- ]+", "", stem, flags=re.UNICODE).strip().replace(" ", "_")[:60] or "picture"
    base, n = stem, 2
    while (PICS_DIR / f"{stem}{ext}").exists():
        stem = f"{base}_{n}"
        n += 1
    return f"{stem}{ext}"


def _sniff(data: bytes) -> str:
    """Extension from the file's own bytes - never trust a name or a header alone."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[4:12] in (b"ftypavif", b"ftypavis"):
        return ".avif"
    if data[:2] == b"BM":
        return ".bmp"
    return ""


def _path_for(name: str) -> Path | None:
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return None
    p = PICS_DIR / name
    return p if p.suffix.lower() in EXTS and p.is_file() else None


def store(data: bytes, filename: str) -> str:
    if len(data) > MAX_BYTES:
        raise ValueError("That picture is over 40 MB")
    ext = _sniff(data)
    if not ext:
        raise ValueError("That isn't a picture Hexcast can show (PNG, JPG, GIF, WebP, AVIF or BMP)")
    name = _safe_name(filename, ext)
    (PICS_DIR / name).write_bytes(data)
    return name


def gallery() -> list[dict]:
    items = []
    for p in PICS_DIR.iterdir():
        if p.is_file() and p.suffix.lower() in EXTS:
            st = p.stat()
            items.append({"name": p.name, "size": st.st_size, "mtime": st.st_mtime,
                          "url": "/pictures/media/" + quote(p.name)})
    items.sort(key=lambda i: i["mtime"], reverse=True)
    return items


async def fetch_url(url: str) -> str:
    import httpx
    u = urlparse(url)
    if u.scheme not in ("http", "https"):
        raise ValueError("Only http(s) links can be imported")
    async with httpx.AsyncClient(follow_redirects=True, timeout=20,
                                 headers={"User-Agent": "Mozilla/5.0 Hexcast-Pictures"}) as c:
        async with c.stream("GET", url) as r:
            r.raise_for_status()
            buf = bytearray()
            async for chunk in r.aiter_bytes():
                buf += chunk
                if len(buf) > MAX_BYTES:
                    raise ValueError("That picture is over 40 MB")
    fname = unquote(Path(u.path).name) or "web_picture"
    return store(bytes(buf), fname)


# ---- on-stream state -------------------------------------------------------------

def show(name: str, seconds: float | None = None) -> None:
    if not _path_for(name):
        raise ValueError(f"No picture called {name!r}")
    STATE["name"] = name
    STATE["token"] += 1
    STATE["shown"] += 1
    secs = float(CONFIG.get("auto_hide") or 0) if seconds is None else float(seconds)
    STATE["until"] = time.time() + secs if secs > 0 else 0.0


def hide() -> None:
    STATE["name"] = ""
    STATE["token"] += 1
    STATE["until"] = 0.0


def _expire() -> None:
    if STATE["name"] and STATE["until"] and time.time() >= STATE["until"]:
        hide()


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


# ---- routes --------------------------------------------------------------------

router = APIRouter(prefix="/pictures", tags=["pictures"])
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


def _err(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"ok": False, "error": msg}, status_code=code)


def _page(name: str) -> HTMLResponse:
    return HTMLResponse((STATIC_DIR / name).read_text(encoding="utf-8"), headers=_NOCACHE)


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def panel():
    return _page("pictures_panel.html")


@router.get("/overlay", response_class=HTMLResponse)
async def overlay():
    return _page("pictures_overlay.html")


@router.get("/media/{name}")
async def media(name: str):
    p = _path_for(name)
    if not p:
        return Response(status_code=404)
    return FileResponse(p, media_type=EXTS[p.suffix.lower()], headers={"Cache-Control": "max-age=3600"})


@router.get("/api/list")
async def api_list():
    return JSONResponse({"ok": True, "pictures": gallery(), "showing": STATE["name"]}, headers=_NOCACHE)


@router.post("/api/upload")
async def api_upload(files: list[UploadFile] = File(...)):
    saved, errors = [], []
    for f in files:
        try:
            data = await f.read(MAX_BYTES + 1)
            saved.append(store(data, f.filename or "picture"))
        except ValueError as e:
            errors.append(f"{f.filename}: {e}")
    if saved and CONFIG.get("show_on_drop"):
        show(saved[0])
    return {"ok": bool(saved), "saved": saved, "errors": errors}


@router.api_route("/api/import", methods=["GET", "POST"])
async def api_import(request: Request):
    p = await _params(request)
    try:
        name = await fetch_url(str(p.get("url") or ""))
    except Exception as e:
        return _err(f"Couldn't import that link: {e}")
    if CONFIG.get("show_on_drop") or str(p.get("show", "")).lower() in ("1", "true", "yes"):
        show(name)
    return {"ok": True, "saved": [name]}


@router.api_route("/api/show", methods=["GET", "POST"])
async def api_show(request: Request):
    p = await _params(request)
    secs = p.get("seconds")
    try:
        secs = float(secs) if secs not in (None, "") else None
        name = str(p.get("name") or "")
        if not name and p.get("url"):
            name = await fetch_url(str(p["url"]))
        show(name, secs)
    except Exception as e:
        return _err(str(e), 404 if "No picture" in str(e) else 400)
    return {"ok": True, "showing": STATE["name"]}


@router.api_route("/api/hide", methods=["GET", "POST"])
async def api_hide():
    hide()
    return {"ok": True}


@router.api_route("/api/delete", methods=["GET", "POST"])
async def api_delete(request: Request):
    p = await _params(request)
    path = _path_for(str(p.get("name") or ""))
    if not path:
        return _err("No such picture", 404)
    if STATE["name"] == path.name:
        hide()
    path.unlink()
    return {"ok": True}


@router.get("/api/state")
async def api_state(request: Request):
    _expire()
    scene = request.query_params.get("scene")
    preview = request.query_params.get("preview")
    if not scene:
        scene = current_scene()
    box = placement_for(scene)
    name = STATE["name"]
    if preview and not name:                         # the placement editor shows something to place
        g = gallery()
        name = g[0]["name"] if g else ""
    visible = bool(name) and (bool(preview) or not box.get("hidden"))
    return JSONResponse({
        "visible": visible,
        "src": ("/pictures/media/" + quote(name)) if name else "",
        "token": STATE["token"], "scene": scene, "box": box,
        "fit": CONFIG.get("fit", "contain"), "transition": CONFIG.get("transition", "fade"),
        "frame": bool(CONFIG.get("frame")),
        "remaining": max(0.0, STATE["until"] - time.time()) if STATE["until"] else 0,
    }, headers=_NOCACHE)


@router.get("/api/status")
async def api_status():
    _expire()
    obs = _obs()
    return JSONResponse({"showing": STATE["name"], "count": len(gallery()), "shown": STATE["shown"],
                         "obs": obs is not None,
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
        return _err("send a JSON object")
    if body.get("fit") in ("contain", "cover"):
        CONFIG["fit"] = body["fit"]
    if body.get("transition") in ("fade", "pop", "slide", "none"):
        CONFIG["transition"] = body["transition"]
    if "auto_hide" in body:
        try:
            CONFIG["auto_hide"] = max(0.0, float(body["auto_hide"] or 0))
        except (TypeError, ValueError):
            return _err("auto_hide is a number of seconds")
    for k in ("frame", "show_on_drop"):
        if k in body:
            CONFIG[k] = bool(body[k])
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


# ---- attach ----------------------------------------------------------------------

def attach(app, config_dir: Path, media_dir: Path, port: int = 4747) -> None:
    global CONFIG_PATH, PICS_DIR
    CONFIG_PATH = Path(config_dir) / "pictures.json"
    PICS_DIR = Path(media_dir) / "pictures"
    PICS_DIR.mkdir(parents=True, exist_ok=True)
    load_config()
    if not CONFIG_PATH.exists():
        save_config()
    app.include_router(router)
    print(f"  Pictures panel:      http://localhost:{port}/pictures", flush=True)
    print(f"  Pictures source:     http://localhost:{port}/pictures/overlay", flush=True)


def detach() -> None:
    hide()
