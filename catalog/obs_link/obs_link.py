"""
OBS Link: one connection from Hexcast to OBS, shared by every plugin that needs to know
what OBS is doing.

OBS has a built-in remote control (Tools > WebSocket Server Settings, "obs-websocket" v5).
This plugin signs in to it once and offers three things to other plugins:

    which scene is live          await OBSC.current_scene()
    the list of scenes           await OBSC.scenes()
    a picture of a scene         await OBSC.screenshot("Scene name")

and, for a plugin that needs more, any obs-websocket request:

    ok, data = await OBSC.req("GetSceneItemId", {"sceneName": ..., "sourceName": ...})

It also does two things for every other plugin, with no code in them:

    Add to OBS      a button next to each plugin's OBS address makes the Browser source in OBS
                    (POST /obs-link/api/source) and puts it in the scenes you pick.
    scene changes   when OBS switches scene, every running plugin whose entry module has a
                    scene_changed(scene) function is told. link.scene() is the live scene.
    scene layout    the tab draws every plugin's pieces on one picture of a scene. A plugin joins by
                    shipping static/scene_layout.js (see docs/obs_link.md); GET /obs-link/api/layouts
                    lists the ones that are running.

A plugin finds the connection like this, and works without it when it is not installed:

    link = ctx.plugin("obs_link")
    obs = getattr(link, "OBSC", None) if link else None

Nothing here raises at the call site: a call that cannot reach OBS answers (False, {}),
"" or [] and the reason is in OBSC.last_error. The connection is made on the first call
and made again after OBS restarts. While OBS cannot be reached it is tried once every
RETRY_AFTER seconds only; the calls in between answer at once, so a closed OBS slows nothing.

Panel: /obs-link        Settings: config/obs_link.json  (host, port, password)
The password can be left out of the file: set the environment variable OBS_WS_PASSWORD.
The password is never sent back to a browser.

Made by JocTeev (https://www.twitch.tv/jocteev).
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

import websockets
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

STATIC_DIR = Path(__file__).resolve().parent / "static"
CONFIG_PATH: Path | None = None
DEFAULTS: dict[str, Any] = {"host": "localhost", "port": 4455, "password": ""}
CONFIG: dict[str, Any] = dict(DEFAULTS)
SCENE_MAX_AGE = 1.0          # seconds a "which scene is live" answer is reused
RETRY_AFTER = 10.0           # seconds before OBS is tried again after it could not be reached


# ---- config ----------------------------------------------------------------

def load_config() -> None:
    global CONFIG
    cfg = dict(DEFAULTS)
    try:
        if CONFIG_PATH and CONFIG_PATH.exists():
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update({k: raw[k] for k in DEFAULTS if k in raw})
    except Exception:
        pass
    CONFIG = _clean(cfg)


def save_config() -> None:
    if CONFIG_PATH:
        CONFIG_PATH.write_text(json.dumps(CONFIG, indent=2), encoding="utf-8")


def _clean(cfg: dict) -> dict:
    host = str(cfg.get("host") or "localhost").strip()[:200] or "localhost"
    try:
        port = int(cfg.get("port") or 4455)
    except (TypeError, ValueError):
        port = 4455
    if not 1 <= port <= 65535:
        port = 4455
    return {"host": host, "port": port, "password": str(cfg.get("password") or "")}


def _password() -> str:
    return CONFIG.get("password") or os.environ.get("OBS_WS_PASSWORD", "")


# ---- obs-websocket v5 --------------------------------------------------------

class OBS:
    """A small obs-websocket client. It connects when first used, connects again when the
    line drops, and never raises at the call site."""

    def __init__(self) -> None:
        self._ws = None
        self._n = 0
        self._lock = asyncio.Lock()
        self.last_error = ""
        self.connected_at = 0.0
        self._scene = ""
        self._scene_at = 0.0
        self._down_until = 0.0

    @property
    def connected(self) -> bool:
        return self._ws is not None

    async def _connect(self) -> None:
        ws = await websockets.connect(f"ws://{CONFIG['host']}:{CONFIG['port']}",
                                      open_timeout=4, ping_interval=20, max_size=16 * 1024 * 1024)
        try:
            hello = json.loads(await asyncio.wait_for(ws.recv(), 6))
            ident: dict[str, Any] = {"rpcVersion": 1}
            auth = (hello.get("d") or {}).get("authentication")
            if auth:
                secret = base64.b64encode(
                    hashlib.sha256((_password() + auth["salt"]).encode()).digest()).decode()
                ident["authentication"] = base64.b64encode(
                    hashlib.sha256((secret + auth["challenge"]).encode()).digest()).decode()
            await ws.send(json.dumps({"op": 1, "d": ident}))
            while json.loads(await asyncio.wait_for(ws.recv(), 6)).get("op") != 2:
                pass
        except BaseException:
            await _close(ws)
            raise
        self._ws = ws
        self.connected_at = time.time()

    async def close(self) -> None:
        async with self._lock:
            ws, self._ws = self._ws, None
            self._scene_at = 0.0
            self._down_until = 0.0
        await _close(ws)

    async def req(self, rtype: str, data: dict | None = None, timeout: float = 10.0) -> tuple[bool, dict]:
        """One obs-websocket request. Answers (True, its data) or (False, {})."""
        async with self._lock:
            if self._ws is None and time.time() < self._down_until:
                return False, {}                     # OBS was just tried and is not there: last_error says why
            for attempt in (1, 2):
                fresh = self._ws is None
                try:
                    if fresh:
                        await self._connect()
                    self._n += 1
                    rid = str(self._n)
                    await self._ws.send(json.dumps(
                        {"op": 6, "d": {"requestType": rtype, "requestId": rid, "requestData": data or {}}}))
                    while True:
                        m = json.loads(await asyncio.wait_for(self._ws.recv(), timeout))
                        if m.get("op") == 7 and m["d"].get("requestId") == rid:
                            status = m["d"].get("requestStatus") or {}
                            ok = bool(status.get("result"))
                            self.last_error = "" if ok else str(status.get("comment") or f"OBS said no to {rtype}")
                            return ok, (m["d"].get("responseData") or {})
                except Exception as exc:
                    ws, self._ws = self._ws, None
                    await _close(ws)
                    self.last_error = _why(exc)
                    if fresh or attempt == 2:        # a line that dropped gets one new connection; no more
                        self._down_until = time.time() + RETRY_AFTER
                        return False, {}
            return False, {}

    async def current_scene(self, max_age: float = SCENE_MAX_AGE) -> str:
        """The scene that is live ("" when OBS cannot be reached). Asked at most once a second."""
        now = time.time()
        if now - self._scene_at < max_age:
            return self._scene
        ok, d = await self.req("GetCurrentProgramScene")
        self._scene_at = time.time()
        self._scene = str(d.get("currentProgramSceneName") or d.get("sceneName") or "") if ok else ""
        return self._scene

    async def scenes(self) -> list[str]:
        """Scene names, top of the OBS list first."""
        ok, d = await self.req("GetSceneList")
        if not ok:
            return []
        names = [str(s.get("sceneName") or "") for s in (d.get("scenes") or [])]
        return [n for n in reversed(names) if n]       # OBS lists them bottom first

    async def screenshot(self, source: str, width: int = 960, quality: int = 70) -> str:
        """A picture of a scene or source as a data: URL ("" when it cannot be made)."""
        ok, d = await self.req("GetSourceScreenshot", {
            "sourceName": source, "imageFormat": "jpg",
            "imageWidth": max(64, min(1920, int(width))),
            "imageCompressionQuality": max(1, min(100, int(quality)))})
        return str(d.get("imageData") or "") if ok else ""

    async def version(self) -> dict:
        ok, d = await self.req("GetVersion")
        return {"obs": d.get("obsVersion", ""), "websocket": d.get("obsWebSocketVersion", "")} if ok else {}


async def _close(ws) -> None:
    if ws is not None:
        try:
            await ws.close()
        except Exception:
            pass


def _why(exc: Exception) -> str:
    text = f"{type(exc).__name__}: {exc}"
    low = text.lower()
    if "refused" in low or "connect call failed" in low or isinstance(exc, (ConnectionRefusedError, OSError)) and "errno" in low:
        return (f"OBS did not answer at {CONFIG['host']}:{CONFIG['port']}. Is OBS running, and is its WebSocket "
                "server switched on (Tools > WebSocket Server Settings)?")
    if "4009" in text or "authentication" in low:
        return "OBS refused the password. Copy it from Tools > WebSocket Server Settings > Show Connect Info."
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return f"OBS at {CONFIG['host']}:{CONFIG['port']} took too long to answer."
    return text[:300]


OBSC = OBS()


# ---- Browser sources: "Add to OBS" ------------------------------------------------
# OBS lists a group as one item of its scene: what is inside a group is only found by asking the group itself
# (its name is the sceneName of the requests). A source in a group of a scene is in that scene.

async def has_item(scene: str, name: str) -> bool:
    """Is the source `name` in `scene`, on its own or inside one of the scene's groups?"""
    if (await OBSC.req("GetSceneItemId", {"sceneName": scene, "sourceName": name}))[0]:
        return True
    _, d = await OBSC.req("GetSceneItemList", {"sceneName": scene})
    for it in d.get("sceneItems") or []:
        if it.get("isGroup") and (await OBSC.req("GetSceneItemId", {"sceneName": str(it.get("sourceName") or ""),
                                                                    "sourceName": name}))[0]:
            return True
    return False


async def source_where(name: str) -> dict:
    """Which scenes hold the source called `name`."""
    names = await OBSC.scenes()
    if not names:
        return {"ok": False, "connected": OBSC.connected, "error": OBSC.last_error or "OBS has no scenes", "scenes": []}
    live = await OBSC.current_scene()
    exists, _ = await OBSC.req("GetInputSettings", {"inputName": name})
    out = []
    for sc in names:
        has = exists and await has_item(sc, name)
        out.append({"name": sc, "live": sc == live, "has": bool(has)})
    OBSC.last_error = ""                            # "not in this scene" is an answer, not a fault
    return {"ok": True, "connected": True, "exists": bool(exists), "scenes": out, "error": ""}


async def source_add(name: str, url: str, scenes: Any = None, width: int = 1920, height: int = 1080) -> dict:
    """Make the Browser source `name` showing `url` (or point the one that is there at `url`) and put it in
    `scenes`: a list of scene names, "all", or nothing for the scene that is live. It never removes anything."""
    names = await OBSC.scenes()
    if not names:
        return {"ok": False, "error": OBSC.last_error or "OBS has no scenes"}
    if scenes == "all":
        targets = list(names)
    elif scenes:
        targets = [s for s in names if s in set(map(str, scenes if isinstance(scenes, list) else [scenes]))]
    else:
        targets = [s for s in [await OBSC.current_scene(max_age=0)] if s]
    if not targets:
        return {"ok": False, "error": "OBS has no scene with that name"}
    exists, cur = await OBSC.req("GetInputSettings", {"inputName": name})
    if exists and cur.get("inputKind") != "browser_source":
        return {"ok": False, "error": f'OBS already has a source called "{name}" that is not a Browser source. Rename it in OBS.'}
    if exists and (cur.get("inputSettings") or {}).get("url") != url:
        await OBSC.req("SetInputSettings", {"inputName": name, "inputSettings": {"url": url}, "overlay": True})
    _, video = await OBSC.req("GetVideoSettings")
    canvas = (int(video.get("baseWidth") or 0), int(video.get("baseHeight") or 0))
    added, had = [], []
    for sc in targets:
        if exists and await has_item(sc, name):        # (inside a group of the scene counts: no second one is made)
            had.append(sc)
            continue
        if exists:
            ok, d = await OBSC.req("CreateSceneItem", {"sceneName": sc, "sourceName": name})
        else:
            ok, d = await OBSC.req("CreateInput", {
                "sceneName": sc, "inputName": name, "inputKind": "browser_source", "sceneItemEnabled": True,
                "inputSettings": {"url": url, "width": int(width), "height": int(height),
                                  "shutdown": False, "restart_when_active": False}})
            exists = exists or ok
        if not ok:
            return {"ok": False, "error": OBSC.last_error or f"OBS would not add it to {sc}", "added": added, "had": had}
        added.append(sc)
        if all(canvas) and canvas != (int(width), int(height)) and d.get("sceneItemId") is not None:
            await OBSC.req("SetSceneItemTransform", {           # a canvas of another size: fill it
                "sceneName": sc, "sceneItemId": d["sceneItemId"],
                "sceneItemTransform": {"positionX": 0, "positionY": 0, "alignment": 5, "boundsType": "OBS_BOUNDS_SCALE_INNER",
                                       "boundsAlignment": 0, "boundsWidth": canvas[0], "boundsHeight": canvas[1]}})
    OBSC.last_error = ""
    return {"ok": True, "name": name, "url": url, "added": added, "had": had}


def overlay_key(url: str) -> tuple:
    """What makes two addresses the same overlay: the port and the path. localhost, 127.0.0.1 and the PC's
    own address are one Hexcast, and ?scene= or ?preview= do not make another overlay."""
    from urllib.parse import urlsplit
    try:
        u = urlsplit(str(url or ""))
        return (u.port or (443 if u.scheme == "https" else 80), u.path.rstrip("/") or "/")
    except ValueError:
        return (0, "")


async def scene_sources() -> dict:
    """The Browser sources of every scene, those inside its groups too: {scenes: [{name, live, sources: [{name, url,
    id, group, where, own, group_on, enabled}]}]}. group: the group it is in ("" for none); where: the group, or the
    scene (what its id belongs to); own: its own eye; group_on: the group's eye in this scene (True with no group);
    enabled: it shows, its own eye and its group's both on."""
    names = await OBSC.scenes()
    if not names:
        return {"ok": False, "connected": OBSC.connected, "error": OBSC.last_error or "OBS has no scenes", "scenes": []}
    live, urls, groups, out = await OBSC.current_scene(), {}, {}, []

    async def browser(it: dict, sc: str, group: str, group_on: bool) -> dict | None:
        if it.get("inputKind") != "browser_source":
            return None
        nm = str(it.get("sourceName") or "")
        if nm not in urls:
            _, cur = await OBSC.req("GetInputSettings", {"inputName": nm})
            urls[nm] = str((cur.get("inputSettings") or {}).get("url") or "")
        own = bool(it.get("sceneItemEnabled", True))
        return {"name": nm, "url": urls[nm], "id": it.get("sceneItemId"), "group": group, "where": group or sc,
                "own": own, "group_on": group_on, "enabled": own and group_on}

    for sc in names:
        _, d = await OBSC.req("GetSceneItemList", {"sceneName": sc})
        found = []
        for it in d.get("sceneItems") or []:
            if it.get("isGroup"):
                g = str(it.get("sourceName") or "")
                if g not in groups:                     # (a group's contents are the same in every scene it is in)
                    _, gd = await OBSC.req("GetGroupSceneItemList", {"sceneName": g})
                    groups[g] = gd.get("sceneItems") or []
                g_on = bool(it.get("sceneItemEnabled", True))
                found += [s for s in [await browser(x, sc, g, g_on) for x in groups[g]] if s]
            else:
                s = await browser(it, sc, "", True)
                if s:
                    found.append(s)
        out.append({"name": sc, "live": sc == live, "sources": found})
    OBSC.last_error = ""
    return {"ok": True, "connected": True, "scenes": out, "error": ""}


async def source_active(name: str, url: str, scene: str, on: bool) -> dict:
    """Show or stop showing the overlay at `url` in one scene. On: the source that is there is switched on (the
    eye in OBS), or the Browser source is made and added. Off: it is switched off in that scene, never removed.
    A source inside a group is switched in its group; one whose group is switched off is not shown by switching it
    on, and the group's eye is the streamer's to change: that is said, and nothing is made."""
    got = await scene_sources()
    if not got["ok"]:
        return {"ok": False, "error": got["error"]}
    sc = next((s for s in got["scenes"] if s["name"] == scene), None)
    if sc is None:
        return {"ok": False, "error": "OBS has no scene with that name"}
    key = overlay_key(url)
    mine = [s for s in sc["sources"] if overlay_key(s["url"]) == key]
    if on and not mine:
        # the source another scene already has for this overlay is the one to share, whatever it is called;
        # a source of that name that shows something else (a second Hexcast) is left alone
        other = next((s for x in got["scenes"] for s in x["sources"] if overlay_key(s["url"]) == key), None)
        if other:
            name, url = other["name"], other["url"]
        else:
            exists, cur = await OBSC.req("GetInputSettings", {"inputName": name})
            if exists and overlay_key((cur.get("inputSettings") or {}).get("url")) != key:
                name = f"{name} {key[0]}"[:120]
        r = await source_add(name, url, [scene])
        return {**r, "active": bool(r.get("ok"))}
    if on and not any(s["group_on"] for s in mine):
        s = mine[0]
        return {"ok": False, "group": s["group"],
                "error": f'"{s["name"]}" is in the group "{s["group"]}", which is switched off in {scene}: '
                         "switch the group on in OBS"}
    for s in mine:
        if on and not s["group_on"]:                    # (another one of it, in a group that is on, does the showing)
            continue
        if s["own"] != bool(on):
            ok, _ = await OBSC.req("SetSceneItemEnabled", {"sceneName": s["where"], "sceneItemId": s["id"], "sceneItemEnabled": bool(on)})
            if not ok:
                return {"ok": False, "error": OBSC.last_error or "OBS would not change it"}
    return {"ok": True, "active": bool(on), "scene": scene}


# ---- scene changes, told to the other plugins -------------------------------------

LIVE_SCENE = ""
_WATCH: asyncio.Task | None = None
_PLUGINS = lambda: []                 # the entry modules of the running plugins (set in attach)
_LAYOUTS = lambda: []                 # [{id, name, src}]: the running plugins that ship static/scene_layout.js


def scene() -> str:
    """The scene that is live, as last seen ("" when OBS has not answered yet)."""
    return LIVE_SCENE


async def _tell(name: str) -> None:
    for mod in _PLUGINS():
        fn = getattr(mod, "scene_changed", None)
        if callable(fn):
            try:
                r = fn(name)
                if inspect.isawaitable(r):
                    await r
            except Exception as exc:
                print(f"[obs_link] {getattr(mod, '__name__', mod)}.scene_changed failed: {type(exc).__name__}: {exc}", flush=True)


async def check_scene() -> str:
    """Ask OBS which scene is live; tell the plugins if it is another one than last time."""
    global LIVE_SCENE
    now = await OBSC.current_scene(max_age=0)
    if now and now != LIVE_SCENE:
        LIVE_SCENE = now
        await _tell(now)
    return LIVE_SCENE


async def _watch() -> None:
    while True:
        try:
            await check_scene()
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        await asyncio.sleep(1.0)


def start() -> None:
    """Begin watching the live scene. Hexcast calls this once it is serving."""
    global _WATCH
    if _WATCH is None or _WATCH.done():
        _WATCH = asyncio.get_running_loop().create_task(_watch())


# ---- routes ------------------------------------------------------------------

router = APIRouter(prefix="/obs-link", tags=["obs-link"])
_NOCACHE = {"Cache-Control": "no-store"}


def _public_config() -> dict:
    return {"host": CONFIG["host"], "port": CONFIG["port"], "has_password": bool(CONFIG.get("password")),
            "password_from_env": bool(not CONFIG.get("password") and os.environ.get("OBS_WS_PASSWORD"))}


async def _status(ask: bool = True) -> dict:
    scene = await OBSC.current_scene(max_age=0 if ask else SCENE_MAX_AGE) if ask else OBSC._scene
    return {"connected": OBSC.connected, "scene": scene, "error": OBSC.last_error,
            "connected_at": OBSC.connected_at, "config": _public_config()}


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def panel():
    return HTMLResponse((STATIC_DIR / "obs_link_panel.html").read_text(encoding="utf-8"), headers=_NOCACHE)


@router.get("/api/status")
async def api_status():
    return JSONResponse(await _status(), headers=_NOCACHE)


@router.get("/api/layouts")
async def api_layouts():
    """The running plugins that can be placed on the tab's scene layout: [{id, name, src}]; `src` is the script
    that puts the plugin's adapter in window.HexLayout[id]."""
    try:
        found = list(_LAYOUTS())
    except Exception:
        found = []
    return JSONResponse({"ok": True, "layouts": found}, headers=_NOCACHE)


@router.get("/api/scenes")
async def api_scenes():
    names = await OBSC.scenes()
    return JSONResponse({"ok": bool(names) or not OBSC.last_error, "scenes": names,
                         "current": await OBSC.current_scene(), "error": OBSC.last_error}, headers=_NOCACHE)


@router.get("/api/screenshot")
async def api_screenshot(scene: str = "", width: int = 960):
    scene = scene or await OBSC.current_scene()
    if not scene:
        return JSONResponse({"ok": False, "error": OBSC.last_error or "no scene"}, status_code=503, headers=_NOCACHE)
    img = await OBSC.screenshot(scene, width)
    return JSONResponse({"ok": bool(img), "scene": scene, "image": img, "error": "" if img else OBSC.last_error},
                        status_code=200 if img else 503, headers=_NOCACHE)


@router.get("/api/screenshot.jpg")
async def api_screenshot_jpg(scene: str = "", width: int = 960):
    """The same picture as a plain image (for an <img> or a CSS background)."""
    scene = scene or await OBSC.current_scene()
    img = await OBSC.screenshot(scene, width) if scene else ""
    if "," not in img:
        return Response(status_code=404, headers=_NOCACHE)
    return Response(base64.b64decode(img.split(",", 1)[1]), media_type="image/jpeg", headers=_NOCACHE)


@router.get("/api/source")
async def api_source_where(name: str = ""):
    if not name.strip():
        return JSONResponse({"ok": False, "error": "name is needed"}, status_code=400)
    return JSONResponse(await source_where(name.strip()[:120]), headers=_NOCACHE)


@router.post("/api/source")
async def api_source_add(request: Request):
    """{"name": "Hexcast chips", "url": "http://localhost:4747/chips/overlay", "scenes": ["Talk"] | "all"}.
    No scenes: the scene that is live."""
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "send a JSON object"}, status_code=400)
    name, url = str(body.get("name") or "").strip()[:120], str(body.get("url") or "").strip()
    if not name or not url.lower().startswith(("http://", "https://")):
        return JSONResponse({"ok": False, "error": "name and url (http...) are needed"}, status_code=400)
    try:
        w, h = int(body.get("width") or 1920), int(body.get("height") or 1080)
    except (TypeError, ValueError):
        w, h = 1920, 1080
    r = await source_add(name, url, body.get("scenes"), max(16, min(7680, w)), max(16, min(4320, h)))
    return JSONResponse(r, status_code=200 if r["ok"] else 503, headers=_NOCACHE)


@router.get("/api/scene-sources")
async def api_scene_sources():
    """The Browser sources in every OBS scene, and whether each is switched on there."""
    return JSONResponse(await scene_sources(), headers=_NOCACHE)


@router.post("/api/source/active")
async def api_source_active(request: Request):
    """{"url": "http://localhost:4747/chips/overlay", "scene": "Talk", "on": true, "name": "Hexcast chips"}.
    On adds the Browser source to the scene (or switches it back on); off switches it off there."""
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "send a JSON object"}, status_code=400)
    url, scene = str(body.get("url") or "").strip(), str(body.get("scene") or "").strip()
    name = str(body.get("name") or "").strip()[:120] or "Hexcast"
    if not scene or not url.lower().startswith(("http://", "https://")):
        return JSONResponse({"ok": False, "error": "url (http...) and scene are needed"}, status_code=400)
    r = await source_active(name, url, scene, bool(body.get("on")))
    return JSONResponse(r, status_code=200 if r["ok"] else 503, headers=_NOCACHE)


@router.post("/api/config")
async def api_config(request: Request):
    """Save host / port / password and connect again. A password that is not sent is kept;
    send "" to clear it."""
    global CONFIG
    body = await request.json()
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "send a JSON object"}, status_code=400)
    cfg = dict(CONFIG)
    for k in ("host", "port"):
        if k in body:
            cfg[k] = body[k]
    if isinstance(body.get("password"), str):
        cfg["password"] = body["password"]
    CONFIG = _clean(cfg)
    save_config()
    await OBSC.close()
    return JSONResponse({"ok": True, **(await _status())}, headers=_NOCACHE)


@router.post("/api/test")
async def api_test():
    await OBSC.close()
    ver = await OBSC.version()
    return JSONResponse({"ok": bool(ver), "version": ver, **(await _status())}, headers=_NOCACHE)


# ---- attach ------------------------------------------------------------------

def attach(app, config_dir: Path, port: int = 4747) -> None:
    global CONFIG_PATH
    CONFIG_PATH = Path(config_dir) / "obs_link.json"
    load_config()
    if not CONFIG_PATH.exists():
        save_config()
    app.include_router(router)
    print(f"  OBS Link panel:      http://localhost:{port}/obs-link", flush=True)


async def detach() -> None:
    global _WATCH, LIVE_SCENE
    task, _WATCH, LIVE_SCENE = _WATCH, None, ""
    if task and not task.done():
        task.cancel()
        try:
            await task
        except BaseException:
            pass
    await OBSC.close()
