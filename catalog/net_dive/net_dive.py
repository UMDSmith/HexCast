"""
Net Dive: an on-screen "looking it up" badge for an AI co-host or bot.

Your bot calls  POST /net-dive/api/start {"kind": "web", "query": "..."}  right
before a search / page read / transcript pull, and  POST /net-dive/api/stop {"id": ...}
right after. The overlay (/net-dive/overlay - ONE full-canvas browser source, added to
every scene) polls /net-dive/api/state and shows the badge where it was placed for
whichever OBS scene is live.

The live OBS scene comes from the OBS Link plugin, and so do the scene tabs in the panel. Without OBS Link everything still works; the
indicator just uses the default placement.

Settings: config/net_dive.json        Panel: /net-dive

Made by JocTeev (https://www.twitch.tv/jocteev).
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse

STATIC_DIR = Path(__file__).resolve().parent / "static"
CONFIG_PATH: Path | None = None
MAX_ACTIVE_SECONDS = 90          # a start without a stop never leaves the badge up forever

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


def load_config() -> None:
    global CONFIG
    cfg = json.loads(json.dumps(DEFAULTS))
    if CONFIG_PATH and CONFIG_PATH.exists():
        try:
            cfg = _merge(cfg, json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    cfg.setdefault("placements", {}).setdefault("_default", dict(DEFAULT_BOX))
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
        "scene": scene, "box": box, "colors": CONFIG.get("colors", {}),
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

def attach(app, config_dir: Path, port: int = 4747) -> None:
    global CONFIG_PATH
    CONFIG_PATH = Path(config_dir) / "net_dive.json"
    load_config()
    if not CONFIG_PATH.exists():
        save_config()
    app.include_router(router)
    print(f"  Net Dive panel:      http://localhost:{port}/net-dive", flush=True)
    print(f"  Net Dive source:     http://localhost:{port}/net-dive/overlay", flush=True)


def detach() -> None:
    ACTIVE.clear()
