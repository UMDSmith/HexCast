"""
Live Now: which of your friends are streaming right now, as a Ticker feed.

Every `interval` seconds, asks Twitch (Helix GET /streams, using the Twitch plugin's
signed-in account) which of the channels on your list are live, and writes the result
to the Ticker feed `feed` (default "live"): one line per live channel, keyed by login,
so a channel that goes live appears and one that ends drops off. An empty list empties
the feed, which takes it off the ticker entirely.

Talks to the Ticker over HTTP in-process, exactly like a bot would - the Ticker plugin
does not need to know this exists, and if it is not installed this just reports so.

Panel: /live-now        Settings: config/live_now.json

Made by JocTeev (https://www.twitch.tv/jocteev).
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse

STATIC_DIR = Path(__file__).resolve().parent / "static"
CONFIG_PATH: Path | None = None
LOGIN_RE = re.compile(r"^[a-z0-9_]{2,25}$")

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "channels": [],                       # Twitch logins to watch; set them in the panel
    "interval": 60,                       # seconds between checks (min 30)
    "feed": "live",                       # ticker feed name
    "label": "🔴 ALSO LIVE",              # badge in front of the feed (set only when the feed is created)
    "template": "{name} - {game}",        # {name} {login} {game} {title} {viewers}
    "skip_self": True,                    # never list the channel Hexcast is watching
}

CONFIG: dict[str, Any] = dict(DEFAULTS)
STATE: dict[str, Any] = {"live": [], "checked_at": 0.0, "error": "", "ticker_error": ""}
_APP = None
_TASK: asyncio.Task | None = None
_WAKE: asyncio.Event | None = None


# ---- config ----------------------------------------------------------------

def _clean_channels(raw: Any) -> list[str]:
    if isinstance(raw, str):
        raw = re.split(r"[\s,]+", raw)
    out: list[str] = []
    for c in raw or []:
        c = str(c).strip().lower()
        c = re.sub(r"^(https?://)?(www\.)?twitch\.tv/", "", c).strip("/@ ")
        if LOGIN_RE.match(c) and c not in out:
            out.append(c)
    return out[:100]                      # one Helix call holds 100 logins


def load_config() -> None:
    global CONFIG
    cfg = dict(DEFAULTS)
    if CONFIG_PATH and CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception as exc:
            STATE["error"] = f"config/live_now.json is not valid JSON ({exc}); using defaults"
    cfg["channels"] = _clean_channels(cfg.get("channels"))
    cfg["interval"] = max(30, int(cfg.get("interval") or 60))
    CONFIG = cfg


def save_config() -> None:
    if CONFIG_PATH:
        CONFIG_PATH.write_text(json.dumps(CONFIG, indent=2, ensure_ascii=False), encoding="utf-8")


# ---- twitch + ticker ---------------------------------------------------------

def _twitch():
    # Sign-in and Helix calls belong to the shared twitch_core plugin.
    try:
        from hexcast_core import running_plugin
        mod = getattr(running_plugin("twitch_core"), "core", None)
    except Exception:
        mod = None
    if mod is not None and all(hasattr(mod, a) for a in ("helix", "default_account", "primary_login")):
        return mod
    return None


async def fetch_live() -> list[dict]:
    tw = _twitch()
    if tw is None:
        raise RuntimeError("the Twitch plugin is not running")
    acct = tw.default_account()
    if acct is None:
        raise RuntimeError("no Twitch account is signed in (Twitch tab)")
    logins = list(CONFIG["channels"])
    if CONFIG.get("skip_self"):
        me = (tw.primary_login() or "").lower()
        logins = [l for l in logins if l != me]
    if not logins:
        return []
    r = await tw.helix("GET", "/streams", acct=acct,
                       params=[("user_login", l) for l in logins] + [("first", "100")])
    if r.status_code != 200:
        raise RuntimeError(f"Twitch answered {r.status_code}: {r.text[:160]}")
    order = {l: i for i, l in enumerate(logins)}
    live = [s for s in r.json().get("data", []) if s.get("type") == "live"]
    live.sort(key=lambda s: order.get(s.get("user_login", "").lower(), 999))
    return live


def _line(s: dict) -> str:
    vals = {
        "name": s.get("user_name") or s.get("user_login", ""),
        "login": s.get("user_login", ""),
        "game": s.get("game_name") or "Just Chatting",
        "title": s.get("title", ""),
        "viewers": s.get("viewer_count", 0),
    }
    try:
        text = str(CONFIG.get("template") or DEFAULTS["template"]).format(**vals)
    except Exception:
        text = f"{vals['name']} - {vals['game']}"
    return text.replace("  ", " ").strip(" -")[:300]


async def _ticker(method: str, path: str, **kw) -> httpx.Response:
    transport = httpx.ASGITransport(app=_APP)
    async with httpx.AsyncClient(transport=transport, base_url="http://hexcast.internal", timeout=10) as c:
        return await c.request(method, path, **kw)


async def push(live: list[dict]) -> None:
    feed = CONFIG["feed"]
    items = [{"key": s.get("user_login", ""), "text": _line(s), "ttl": 0} for s in live]
    body: dict[str, Any] = {"items": items}
    if (await _ticker("GET", "/ticker/api/status")).status_code != 200:
        raise RuntimeError("the Ticker plugin is not running")
    r = await _ticker("GET", f"/ticker/api/feed/{feed}")
    if r.status_code != 200:                         # feed does not exist yet: create it with our badge
        body.update({"label": CONFIG.get("label", ""), "ttl": 0, "sort": "none", "enabled": True})
    else:
        have = [(i.get("key"), i.get("text")) for i in (r.json().get("feed") or {}).get("items", [])]
        if have == [(i["key"], i["text"]) for i in items]:
            return                                   # nothing changed: leave the scrolling lines alone
    r = await _ticker("POST", f"/ticker/api/feed/{feed}", json=body)
    if r.status_code >= 400:
        raise RuntimeError(f"Ticker answered {r.status_code}: {r.text[:160]}")


async def check_once() -> None:
    try:
        live = await fetch_live() if CONFIG.get("enabled", True) else []
        STATE["error"] = ""
    except Exception as exc:
        STATE["error"] = str(exc)
        return                                       # keep the last good list on the ticker
    finally:
        STATE["checked_at"] = time.time()
    STATE["live"] = [{"login": s.get("user_login"), "line": _line(s),
                      "viewers": s.get("viewer_count", 0)} for s in live]
    try:
        await push(live)
        STATE["ticker_error"] = ""
    except Exception as exc:
        STATE["ticker_error"] = str(exc)


async def _loop() -> None:
    await asyncio.sleep(5)                           # let Twitch and Ticker finish starting
    while True:
        await check_once()
        try:
            await asyncio.wait_for(_WAKE.wait(), timeout=CONFIG["interval"])
        except asyncio.TimeoutError:
            pass
        _WAKE.clear()


def start() -> None:
    """Begin checking. Hexcast calls this once it is serving (ctx.when_serving)."""
    _ensure_started()


def _ensure_started() -> None:
    global _TASK, _WAKE
    if _TASK is None or _TASK.done():
        _WAKE = asyncio.Event()
        _TASK = asyncio.get_running_loop().create_task(_loop())


# ---- routes -----------------------------------------------------------------

router = APIRouter(prefix="/live-now", tags=["live-now"])
_NOCACHE = {"Cache-Control": "no-store"}


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def panel():
    _ensure_started()
    return HTMLResponse((STATIC_DIR / "live_now_panel.html").read_text(encoding="utf-8"), headers=_NOCACHE)


@router.get("/api/status")
async def api_status():
    _ensure_started()
    return JSONResponse({**STATE, "config": CONFIG,
                         "next_in": max(0, int(STATE["checked_at"] + CONFIG["interval"] - time.time()))},
                        headers=_NOCACHE)


@router.post("/api/config")
async def api_config(request: Request):
    body = await request.json()
    for k in ("enabled", "interval", "feed", "label", "template", "skip_self", "channels"):
        if k in body:
            CONFIG[k] = body[k]
    CONFIG["channels"] = _clean_channels(CONFIG["channels"])
    CONFIG["interval"] = max(30, int(CONFIG.get("interval") or 60))
    CONFIG["feed"] = re.sub(r"[^a-z0-9_-]", "", str(CONFIG.get("feed") or "live").lower())[:40] or "live"
    save_config()
    _ensure_started()
    _WAKE.set()                                      # check right away
    return JSONResponse({"ok": True, "config": CONFIG})


@router.post("/api/check")
async def api_check():
    _ensure_started()
    await check_once()
    return JSONResponse({**STATE})


# ---- attach -------------------------------------------------------------------

def attach(app, config_dir: Path, port: int = 4747) -> None:
    global _APP, CONFIG_PATH
    _APP = app
    CONFIG_PATH = Path(config_dir) / "live_now.json"
    load_config()
    if not CONFIG_PATH.exists():
        save_config()
    app.include_router(router)
    print(f"  Live Now panel:      http://localhost:{port}/live-now", flush=True)


async def detach() -> None:
    global _TASK
    if _TASK and not _TASK.done():
        _TASK.cancel()
        try:
            await _TASK
        except BaseException:
            pass
    _TASK = None
