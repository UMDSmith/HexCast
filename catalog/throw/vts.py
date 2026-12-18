"""
The Throw plugin's link to VTube Studio (its public plugin API, a websocket on the same PC - ws://localhost:8001).

What it is used for:
  * where the model is: the `ModelOutlineEvent` (15 times a second) is the model's rough outline in the VTube Studio
    window. The head is a point of that outline's box (`u`, `v`: half-way across, a fifth down - or wherever the
    streamer dragged the target), so it follows the model when it is moved, resized or swapped. The outline itself
    (`hull`) is what a dropped thing lands on and slides along.
  * the knock: a hit adds to the face-angle inputs for a moment (`InjectParameterDataRequest`, mode `add`, so the
    streamer's own tracking keeps running under it) - or, for a model that does not take that, nudges the whole
    model (`MoveModelRequest`).

The streamer allows the plugin once, in a popup inside VTube Studio; the token it hands back is kept in
config/throw_vts.json and used from then on.

Nothing here knows about the rest of the plugin: `Link` reports through `on_change` and is told `knock()`.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from pathlib import Path
from typing import Any, Callable

PLUGIN_NAME = "Hexcast Throw"
PLUGIN_DEVELOPER = "Hexcast"
RETRY = 4.0                     # seconds between attempts while VTube Studio is not there
KNOCK_SECONDS = 0.75            # how long a knock rings
KNOCK_FPS = 30
MOVE_OUT, MOVE_BACK = 0.05, 0.22

OFF, CONNECTING, ALLOW, CONNECTED, DENIED = "off", "connecting", "allow", "connected", "denied"


class Refused(Exception):
    """VTube Studio answered a request with an APIError."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def hull_box(points: Any) -> tuple[float, float, float, float] | None:
    """The outline's box in percent of the screen (left, top, right, bottom; y down). VTube Studio's own
    coordinates run -1..1 with y up, and may leave that range when the model hangs over the window's edge."""
    xs, ys = [], []
    for p in points if isinstance(points, list) else []:
        try:
            x, y = float(p["x"]), float(p["y"])
        except (TypeError, ValueError, KeyError):
            continue
        if math.isfinite(x) and math.isfinite(y):
            xs.append(x)
            ys.append(y)
    if len(xs) < 3:
        return None
    left, right = (min(xs) + 1) * 50, (max(xs) + 1) * 50
    top, bottom = (1 - max(ys)) * 50, (1 - min(ys)) * 50
    if right - left < 0.5 or bottom - top < 0.5:
        return None
    return left, top, right, bottom


MAX_HULL = 48                   # corners of the outline that are passed on


def hull_points(points: Any) -> list[list[float]]:
    """The outline itself, in percent of the screen (y down), going round it: what a dropped thing slides along.
    VTube Studio sends the convex hull of the model; sorted by the angle around its middle, the corners are in order.
    At most MAX_HULL corners (picked evenly from a longer outline)."""
    pts = []
    for p in points if isinstance(points, list) else []:
        try:
            x, y = float(p["x"]), float(p["y"])
        except (TypeError, ValueError, KeyError):
            continue
        if math.isfinite(x) and math.isfinite(y):
            pts.append(((x + 1) * 50, (1 - y) * 50))
    if len(pts) < 3:
        return []
    cx, cy = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
    pts.sort(key=lambda p: math.atan2(p[1] - cy, p[0] - cx))
    if len(pts) > MAX_HULL:
        pts = [pts[int(i * len(pts) / MAX_HULL)] for i in range(MAX_HULL)]
    return [[round(x, 2), round(y, 2)] for x, y in pts]


def point_in(box: tuple[float, float, float, float], u: float, v: float) -> tuple[float, float]:
    """The point `u` across and `v` down a box (0..1 inside it)."""
    return box[0] + (box[2] - box[0]) * u, box[1] + (box[3] - box[1]) * v


def uv_of(box: tuple[float, float, float, float], x: float, y: float) -> tuple[float, float]:
    """The other way round: where a point of the screen is in a box."""
    u = (x - box[0]) / (box[2] - box[0])
    v = (y - box[1]) / (box[3] - box[1])
    return max(-1.0, min(2.0, u)), max(-1.0, min(2.0, v))


def knock_values(knocks: list[dict], now: float) -> dict[str, float]:
    """What the knocks still ringing add to the face inputs right now. A knock is {t0, x, y, a, flinch}: the way
    the thing was going on screen (a unit vector, y down) and how hard. The head turns and tips that way and
    springs back; the eyes shut for a moment."""
    ax = ay = az = 0.0
    shut = 0.0
    for k in knocks:
        t = now - k["t0"]
        if t < 0 or t > KNOCK_SECONDS:
            continue
        ring = math.exp(-t / 0.16) * math.cos(2 * math.pi * t / 0.38) * k["a"]
        ax += k["x"] * 22 * ring
        az += -k["x"] * 12 * ring
        ay += -k["y"] * 14 * ring
        if k.get("flinch") and t < 0.2:
            shut = 1.0
    out = {"FaceAngleX": max(-30.0, min(30.0, ax)), "FaceAngleY": max(-30.0, min(30.0, ay)),
           "FaceAngleZ": max(-30.0, min(30.0, az))}
    if shut:
        out["EyeOpenLeft"] = out["EyeOpenRight"] = -1.0
    return out


class Link:
    """One connection to VTube Studio, kept up for as long as `start()` asked for it."""

    def __init__(self, token_path: Path, on_change: Callable[[str], None]):
        self.token_path = token_path
        self.on_change = on_change              # called with "state" or "box" when either changed
        self.url = "ws://localhost:8001"
        self.state, self.note, self.model = OFF, "", ""
        self.box: tuple[float, float, float, float] | None = None
        self._hull: list[list[float]] = []      # the outline (see hull)
        self.rest: dict | None = None           # the model's own position (see _nudge)
        self.mode = "params"                    # how a knock shows: params | move
        self.ws: Any = None
        self.task: asyncio.Task | None = None
        self.pending: dict[str, asyncio.Future] = {}
        self.knocks: list[dict] = []
        self.pump: asyncio.Task | None = None
        self.nudging_until = 0.0
        self._n = 0

    # ---- what the plugin asks for

    def start(self, host: str, port: int) -> None:
        url = f"ws://{host}:{port}"
        if self.task and not self.task.done() and url == self.url:
            return
        self.stop()
        self.url = url
        self.task = asyncio.get_running_loop().create_task(self._run())

    def stop(self) -> None:
        for t in (self.task, self.pump):
            if t and not t.done():
                t.cancel()
        self.task = self.pump = None
        self.ws, self.box, self.model, self.rest = None, None, "", None
        self._set(OFF, "")

    def retry(self) -> None:
        """Ask again after a "Deny" (or right now, without waiting for the next attempt)."""
        host, _, port = self.url[5:].rpartition(":")
        self.stop()
        self.start(host, int(port))

    @property
    def hull(self) -> list[list[float]]:
        """The model's outline right now (percent of the screen, in order round it); [] while no model is seen."""
        return self._hull if self.box is not None else []

    def info(self) -> dict:
        return {"state": self.state, "note": self.note, "model": self.model, "url": self.url,
                "sees_model": self.box is not None}

    def knock(self, x: float, y: float, force: float, flinch: bool) -> None:
        if self.state != CONNECTED or not force > 0:
            return
        if self.mode == "move":
            asyncio.get_running_loop().create_task(self._nudge(x, y, force))
            return
        if len(self.knocks) >= 16:
            self.knocks.pop(0)
        self.knocks.append({"t0": time.monotonic(), "x": x, "y": y, "a": force, "flinch": flinch})
        if not self.pump or self.pump.done():
            self.pump = asyncio.get_running_loop().create_task(self._pump())

    # ---- the connection

    def _set(self, state: str, note: str = "") -> None:
        if (state, note) != (self.state, self.note):
            self.state, self.note = state, note
            self.on_change("state")

    def _token(self) -> str:
        try:
            return str(json.loads(self.token_path.read_text(encoding="utf-8")).get("token") or "")
        except (OSError, ValueError, AttributeError):
            return ""

    async def _run(self) -> None:
        import websockets                       # (comes with Hexcast: uvicorn's websocket library)
        while True:
            self._set(CONNECTING, self.note if self.state == CONNECTING else "")
            try:
                async with websockets.connect(self.url, open_timeout=4, max_size=2 ** 21) as ws:
                    await self.session(ws)
                why = "VTube Studio closed the connection"
            except asyncio.CancelledError:
                raise
            except Refused as exc:
                if exc.code == 50:              # the streamer pressed Deny: asking again would be a nag
                    self._set(DENIED, "You pressed Deny in VTube Studio. Press Connect here to be asked again.")
                    return
                why = f"VTube Studio said: {exc.message}"
            except Exception:
                why = (f"VTube Studio is not answering at {self.url[5:]}. Start it and switch on "
                       f"\"Start API (allow plugins)\" in its settings.")
            self.ws, self.box, self.model = None, None, ""
            self._set(CONNECTING, why)
            self.on_change("box")
            await asyncio.sleep(RETRY)

    async def session(self, ws: Any) -> None:
        """Sign in, ask for the events, then listen until the socket closes."""
        self.ws, self.pending = ws, {}
        reader = asyncio.get_running_loop().create_task(self._read(ws))
        try:
            await self._sign_in()
            for event in ("ModelOutlineEvent", "ModelLoadedEvent", "ModelMovedEvent"):
                cfg = {"draw": False} if event == "ModelOutlineEvent" else {}
                await self.request("EventSubscriptionRequest", {"eventName": event, "subscribe": True, "config": cfg})
            self._set(CONNECTED, "")
            await reader
        finally:
            reader.cancel()
            self.ws = None

    async def _sign_in(self) -> None:
        who = {"pluginName": PLUGIN_NAME, "pluginDeveloper": PLUGIN_DEVELOPER}
        token = self._token()
        if token:
            r = await self.request("AuthenticationRequest", {**who, "authenticationToken": token})
            if r.get("authenticated"):
                return
        self._set(ALLOW, "Look at VTube Studio: it is asking whether to allow \"Hexcast Throw\". Press Allow.")
        r = await self.request("AuthenticationTokenRequest", who, timeout=None)
        token = str(r.get("authenticationToken") or "")
        self.token_path.write_text(json.dumps({"token": token}), encoding="utf-8")
        r = await self.request("AuthenticationRequest", {**who, "authenticationToken": token})
        if not r.get("authenticated"):
            raise Refused(0, str(r.get("reason") or "the sign-in was not accepted"))

    def _send(self, kind: str, data: dict, rid: str) -> str:
        return json.dumps({"apiName": "VTubeStudioPublicAPI", "apiVersion": "1.0", "requestID": rid,
                           "messageType": kind, "data": data})

    async def request(self, kind: str, data: dict, timeout: float | None = 6) -> dict:
        self._n += 1
        rid = f"hx{self._n}"
        fut = self.pending[rid] = asyncio.get_running_loop().create_future()
        try:
            await self.ws.send(self._send(kind, data, rid))
            return await asyncio.wait_for(fut, timeout)
        finally:
            self.pending.pop(rid, None)

    async def tell(self, kind: str, data: dict) -> None:
        """A request nobody waits for (a knock's frames): an error only leaves a note."""
        ws = self.ws
        if ws is not None:
            try:
                await ws.send(self._send(kind, data, "hx-tell"))
            except Exception:
                pass

    async def _read(self, ws: Any) -> None:
        try:
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    self._got(msg)
        finally:
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("VTube Studio closed the connection"))

    def _got(self, msg: dict) -> None:
        kind, data = msg.get("messageType"), msg.get("data")
        data = data if isinstance(data, dict) else {}
        fut = self.pending.get(str(msg.get("requestID") or ""))
        if kind == "APIError":
            err = Refused(int(data.get("errorID") or 0), str(data.get("message") or "error"))
            if fut and not fut.done():
                fut.set_exception(err)
            elif msg.get("requestID") == "hx-tell" and self.state == CONNECTED and self.note != err.message:
                self.note = err.message         # (the knock was refused: say why on the tab)
                self.on_change("state")
        elif fut and not fut.done():
            fut.set_result(data)
        elif kind == "ModelOutlineEvent":
            self._outline(data)
        elif kind == "ModelLoadedEvent":
            if not data.get("modelLoaded"):
                self.box, self.model, self.rest = None, "", None
                self.on_change("box")
                self.on_change("state")
        elif kind == "ModelMovedEvent":
            pos = data.get("modelPosition")
            if isinstance(pos, dict) and time.monotonic() > self.nudging_until:
                self.rest = pos

    def _outline(self, data: dict) -> None:
        box = hull_box(data.get("convexHull"))
        name = str(data.get("modelName") or "")
        if name != self.model:
            self.model = name
            self.box = None                     # (another model: no easing over from the old one's outline)
            self.on_change("state")
        if box is None:
            return
        self._hull = hull_points(data.get("convexHull"))
        old = self.box
        if old is not None:                     # hair and sleeves swing the outline about: ease it
            box = tuple(o + (b - o) * 0.45 for o, b in zip(old, box))
            if max(abs(o - b) for o, b in zip(old, box)) < 0.05:
                return
        self.box = box
        self.on_change("box")

    # ---- the knock

    async def _pump(self) -> None:
        """While a knock rings: its values, 30 times a second. Then nothing - VTube Studio lets go by itself."""
        while True:
            now = time.monotonic()
            self.knocks = [k for k in self.knocks if now - k["t0"] <= KNOCK_SECONDS]
            if not self.knocks or self.state != CONNECTED:
                self.knocks = []
                return
            values = [{"id": k, "value": round(v, 3)} for k, v in knock_values(self.knocks, now).items()]
            await self.tell("InjectParameterDataRequest", {"mode": "add", "parameterValues": values})
            await asyncio.sleep(1 / KNOCK_FPS)

    async def _nudge(self, x: float, y: float, force: float) -> None:
        """The whole model is pushed a little the way the thing was going, and goes back to where it was."""
        rest = self.rest
        if not rest:
            return
        try:
            px, py = float(rest["positionX"]), float(rest["positionY"])
        except (TypeError, ValueError, KeyError):
            return
        self.nudging_until = time.monotonic() + MOVE_OUT + MOVE_BACK + 0.5
        push = 0.035 * min(force, 3.0)
        await self.tell("MoveModelRequest", {"timeInSeconds": MOVE_OUT, "valuesAreRelativeToModel": False,
                                             "positionX": px + x * push, "positionY": py - y * push})
        await asyncio.sleep(MOVE_OUT + 0.02)
        await self.tell("MoveModelRequest", {"timeInSeconds": MOVE_BACK, "valuesAreRelativeToModel": False,
                                             "positionX": px, "positionY": py})
