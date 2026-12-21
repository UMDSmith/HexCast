"""OBS Link (by JocTeev): the one connection to OBS, against a pretend OBS, and the plugins that place
things per scene through it (Pictures, Net Dive)."""

import asyncio
import base64
import hashlib
import importlib
import json
import shutil
import socket
import subprocess
from pathlib import Path

import httpx
import pytest

websockets = pytest.importorskip("websockets")

PW = "s3cret"
SCENES = ["Gaming", "Talk", "Start"]                       # OBS lists them bottom first
JPG = base64.b64encode(b"\xff\xd8\xff\xe0fakejpeg").decode()
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


class FakeOBS:
    """obs-websocket v5, as much of it as the plugin uses."""

    def __init__(self):
        self.scene, self.auth, self.conns, self.server, self.port = "Talk", True, 0, None, 0
        self.inputs, self.items, self.transforms, self.canvas = {"Mic": {"kind": "wasapi_input_capture", "settings": {}}}, {}, [], (1920, 1080)
        self.off = set()                                         # (scene or group, item id) switched off
        self.groups = {}                                         # group name: [source names]; a scene lists a group as one item

    def listing(self, where):
        """The items of a scene or of a group, as OBS lists them (a group: isGroup, no inputKind; an input: isGroup null)."""
        names = self.items.get(where, []) if where in SCENES else self.groups.get(where, [])
        return [{"sourceName": n, "sceneItemId": i + 1, "inputKind": None if n in self.groups else self.inputs[n]["kind"],
                 "isGroup": True if n in self.groups else None, "sceneItemEnabled": (where, i + 1) not in self.off}
                for i, n in enumerate(names)]

    async def start(self, port=0):
        self.server = await websockets.serve(self.serve, "127.0.0.1", port)
        self.port = self.server.sockets[0].getsockname()[1]

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()

    async def serve(self, ws):
        self.conns += 1
        hello = {"op": 0, "d": {"rpcVersion": 1}}
        if self.auth:
            hello["d"]["authentication"] = {"salt": "salt", "challenge": "chal"}
        await ws.send(json.dumps(hello))
        ident = json.loads(await ws.recv())
        if self.auth:
            sec = base64.b64encode(hashlib.sha256((PW + "salt").encode()).digest()).decode()
            want = base64.b64encode(hashlib.sha256((sec + "chal").encode()).digest()).decode()
            if ident["d"].get("authentication") != want:
                await ws.close(4009, "Authentication failed.")
                return
        await ws.send(json.dumps({"op": 2, "d": {"negotiatedRpcVersion": 1}}))
        async for raw in ws:
            m = json.loads(raw)["d"]
            t, d, res, out = m["requestType"], m.get("requestData") or {}, True, {}
            if t == "GetCurrentProgramScene":
                out = {"currentProgramSceneName": self.scene}
            elif t == "GetSceneList":
                out = {"currentProgramSceneName": self.scene, "scenes": [{"sceneName": s} for s in SCENES]}
            elif t == "GetSourceScreenshot":
                res = d["sourceName"] in SCENES
                out = {"imageData": "data:image/jpg;base64," + JPG} if res else {}
            elif t == "GetVersion":
                out = {"obsVersion": "31.0.0", "obsWebSocketVersion": "5.5.4"}
            elif t == "GetVideoSettings":
                out = {"baseWidth": self.canvas[0], "baseHeight": self.canvas[1]}
            elif t == "GetInputSettings":
                res = d["inputName"] in self.inputs
                out = {"inputKind": self.inputs[d["inputName"]]["kind"], "inputSettings": self.inputs[d["inputName"]]["settings"]} if res else {}
            elif t == "SetInputSettings":
                self.inputs[d["inputName"]]["settings"].update(d["inputSettings"])
            elif t in ("CreateInput", "CreateSceneItem"):
                name = d.get("inputName") or d.get("sourceName")
                res = d["sceneName"] in SCENES and ((t == "CreateInput") != (name in self.inputs))
                if res:
                    if t == "CreateInput":
                        self.inputs[name] = {"kind": d["inputKind"], "settings": dict(d["inputSettings"])}
                    self.items.setdefault(d["sceneName"], []).append(name)
                    out = {"sceneItemId": len(self.items[d["sceneName"]])}
            elif t == "GetSceneItemId":                          # in a scene: its own items only, not what its groups hold
                names = [x["sourceName"] for x in self.listing(d["sceneName"])]
                res = d["sourceName"] in names
                out = {"sceneItemId": names.index(d["sourceName"]) + 1} if res else {}
            elif t == "GetSceneItemList":                        # scenes only: a group is asked with GetGroupSceneItemList
                res = d["sceneName"] in SCENES
                out = {"sceneItems": self.listing(d["sceneName"])} if res else {}
            elif t == "GetGroupSceneItemList":
                res = d["sceneName"] in self.groups
                out = {"sceneItems": self.listing(d["sceneName"])} if res else {}
            elif t == "SetSceneItemEnabled":
                res = 1 <= d["sceneItemId"] <= len(self.listing(d["sceneName"]))
                if res:
                    (self.off.discard if d["sceneItemEnabled"] else self.off.add)((d["sceneName"], d["sceneItemId"]))
            elif t == "SetSceneItemTransform":
                self.transforms.append((d["sceneName"], d["sceneItemTransform"]))
            else:
                res = False
            await ws.send(json.dumps({"op": 5, "d": {"eventType": "Noise"}}))     # an event in between is skipped
            await ws.send(json.dumps({"op": 7, "d": {"requestId": m["requestId"], "responseData": out,
                                                     "requestStatus": {"result": res, "comment": "" if res else "no such thing"}}}))


def free_port():
    """A port nothing listens on."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def world(real_world, monkeypatch):
    from hexcast_core import paths
    monkeypatch.delenv("OBS_WS_PASSWORD", raising=False)
    shutil.rmtree(paths.MEDIA_DIR / "pictures", ignore_errors=True)
    yield real_world
    shutil.rmtree(paths.MEDIA_DIR / "pictures", ignore_errors=True)
    for name in ("obs_link.json", "pictures.json", "net_dive.json"):
        (real_world.config / name).unlink(missing_ok=True)


def start(world, *pids):
    for pid in pids:
        world.installer.install(pid)
    world.host.load_all()
    assert set(pids) <= set(world.host.loaded), world.host.errors
    return [importlib.import_module(f"hexcast_plugins.{pid}.{pid}") for pid in pids]


def client(world):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=world.app), base_url="http://t")


def test_the_connection(world, monkeypatch):
    (L,) = start(world, "obs_link")
    saved = lambda: json.loads((world.config / "obs_link.json").read_text(encoding="utf-8"))
    assert saved() == {"host": "127.0.0.1", "port": 1, "password": ""}        # conftest: never the real OBS on this machine
    assert L.DEFAULTS == {"host": "localhost", "port": 4455, "password": ""}
    from hexcast_core import running_plugin
    assert running_plugin("obs_link").OBSC is L.OBSC          # how another plugin finds it

    async def main():
        obs = FakeOBS()
        await obs.start()
        c, o = client(world), L.OBSC
        r = (await c.post("/obs-link/api/config", json={"host": "127.0.0.1", "port": free_port()})).json()
        assert r["connected"] is False and "Is OBS running" in r["error"]              # nothing listening: a plain reason
        r = (await c.post("/obs-link/api/config", json={"host": "127.0.0.1", "port": obs.port, "password": "wrong"})).json()
        assert r["connected"] is False and "password" in r["error"].lower()
        r = (await c.post("/obs-link/api/config", json={"password": PW})).json()
        assert r["connected"] and r["scene"] == "Talk" and r["error"] == ""
        assert PW not in json.dumps(r)                                                  # the password is never sent back
        assert r["config"] == {"host": "127.0.0.1", "port": obs.port, "has_password": True, "password_from_env": False}
        assert saved()["password"] == PW
        r = (await c.post("/obs-link/api/config", json={"host": "127.0.0.1"})).json()   # a save without a password keeps it
        assert r["connected"] and saved()["password"] == PW

        r = (await c.get("/obs-link/api/scenes")).json()
        assert r["scenes"] == ["Start", "Talk", "Gaming"] and r["current"] == "Talk"    # top of the OBS list first
        r = (await c.get("/obs-link/api/screenshot", params={"scene": "Talk"})).json()
        assert r["ok"] and r["image"].startswith("data:image/jpg")
        r = await c.get("/obs-link/api/screenshot", params={"scene": "Nope"})
        assert r.status_code == 503 and r.json()["error"] == "no such thing"
        r = (await c.post("/obs-link/api/test")).json()
        assert r["ok"] and r["version"] == {"obs": "31.0.0", "websocket": "5.5.4"}

        # what other plugins call
        n0 = obs.conns
        a = await o.current_scene()
        obs.scene = "Gaming"
        assert (a, await o.current_scene(), await o.current_scene(max_age=0)) == ("Talk", "Talk", "Gaming")   # reused for a second
        assert await o.req("GetVersion") == (True, {"obsVersion": "31.0.0", "obsWebSocketVersion": "5.5.4"})
        assert (await o.req("Bogus"))[0] is False and o.last_error == "no such thing"
        assert obs.conns == n0                                                          # one connection, reused
        await o._ws.close()                                                             # OBS restarts
        assert await o.current_scene(max_age=0) == "Gaming" and obs.conns == n0 + 1

        await obs.stop()
        await o.close()
        assert await o.current_scene(max_age=0) == "" and await o.scenes() == [] and await o.screenshot("Talk") == ""
        assert await o.req("GetVersion") == (False, {})                                 # OBS gone: nothing raises
        tries = []
        connect = o._connect
        monkeypatch.setattr(o, "_connect", lambda: (tries.append(1), connect())[1])
        r = (await c.get("/obs-link/api/status")).json()
        assert r["connected"] is False and "Is OBS running" in r["error"]
        assert tries == []                                                              # a closed OBS is not tried on every call

        obs.auth = False
        await obs.start(obs.port)
        assert await o.current_scene(max_age=0) == ""                                   # ... but again after RETRY_AFTER
        o._down_until = 0
        assert await o.current_scene(max_age=0) == "Gaming" and tries == [1]            # an OBS with no password set
        monkeypatch.setenv("OBS_WS_PASSWORD", PW)
        obs.auth = True
        await c.post("/obs-link/api/config", json={"password": ""})
        r = (await c.get("/obs-link/api/status")).json()
        assert r["connected"] and r["config"]["password_from_env"] and r["config"]["has_password"] is False
        assert L._clean({"port": "abc", "host": ""}) == {"host": "localhost", "port": 4455, "password": ""}
        assert (await c.get("/obs-link")).status_code == 200
        await o.close()
        await obs.stop()

    asyncio.run(main())


def test_pictures_and_net_dive_work_without_obs_link(world):
    ND, PI = start(world, "net_dive", "pictures")
    assert "obs_link" not in world.host.loaded and ND._obs() is None and PI._obs() is None

    async def main():
        c = client(world)
        for path in ("/net-dive/api/scenes", "/pictures/api/scenes", "/pictures/api/screenshot?scene=Talk"):
            assert (await c.get(path)).status_code == 404          # they keep no OBS routes of their own: OBS Link has them
        sid = (await c.post("/net-dive/api/start", json={"kind": "web", "query": "q"})).json()["id"]
        s = (await c.get("/net-dive/api/state")).json()
        assert s["visible"] and s["box"] == ND.DEFAULT_BOX and s["query"] == "q"
        await c.post("/net-dive/api/stop", json={"id": sid})
        assert (await c.get("/net-dive/api/status")).json()["obs"] is False
        assert (await c.get("/pictures/api/status")).json()["obs"] is False

    asyncio.run(main())


def test_a_place_per_scene_follows_the_live_scene(world):
    L, ND, PI = start(world, "obs_link", "net_dive", "pictures")
    assert ND._obs() is L.OBSC and PI._obs() is L.OBSC

    async def fresh():                # what OBS Link's watcher does every second
        L.OBSC._scene_at = 0
        await L.check_scene()

    async def main():
        obs = FakeOBS()
        obs.auth = False
        await obs.start()
        c = client(world)
        await c.post("/obs-link/api/config", json={"host": "127.0.0.1", "port": obs.port})
        r = (await c.get("/obs-link/api/scenes")).json()                               # what their scene tabs are drawn from
        assert r["ok"] and r["scenes"] == ["Start", "Talk", "Gaming"] and r["current"] == "Talk"

        box = {"x": 70, "y": 10, "w": 20, "h": 20}
        await c.post("/net-dive/api/config", json={"placement": {"scene": "Gaming", "box": box}})
        await c.post("/pictures/api/config", json={"placement": {"scene": "Gaming", "box": box}})
        await c.post("/net-dive/api/start", json={"query": "q"})
        name = (await c.post("/pictures/api/upload", files={"files": ("dot.png", PNG, "image/png")})).json()["saved"][0]
        await c.get("/pictures/api/show", params={"name": name})
        await fresh()
        s = (await c.get("/net-dive/api/state")).json()
        assert s["scene"] == "Talk" and s["box"] == ND.DEFAULT_BOX                      # Talk has no place of its own
        assert (await c.get("/pictures/api/state")).json()["box"] == PI.DEFAULT_BOX
        obs.scene = "Gaming"
        await fresh()
        s = (await c.get("/net-dive/api/state")).json()
        assert s["scene"] == "Gaming" and s["box"]["x"] == 70 and s["visible"]
        s = (await c.get("/pictures/api/state")).json()
        assert s["scene"] == "Gaming" and s["box"]["x"] == 70 and s["visible"]
        await c.post("/pictures/api/config", json={"placement": {"scene": "Gaming", "box": {**box, "hidden": True}}})
        assert (await c.get("/pictures/api/state")).json()["visible"] is False          # hidden in this scene
        assert (await c.get("/pictures/api/state", params={"preview": 1})).json()["visible"] is True
        await c.post("/pictures/api/config", json={"placement": {"scene": "Gaming", "box": None}})
        assert (await c.get("/pictures/api/state")).json()["box"] == PI.DEFAULT_BOX     # back to the shared place
        assert (await c.get("/net-dive/api/status")).json()["obs"] is True

        await obs.stop()                                                                # OBS closes
        await L.OBSC._ws.close()
        await fresh()
        s = (await c.get("/net-dive/api/state")).json()
        assert s["scene"] == "Gaming" and s["box"]["x"] == 70                           # the last known scene is kept

    asyncio.run(main())


def test_add_to_obs_makes_the_browser_source(world):
    (L,) = start(world, "obs_link")
    URL = "http://localhost:4747/chips/overlay"

    async def main():
        obs = FakeOBS()
        obs.auth = False
        c = client(world)
        r = await c.post("/obs-link/api/source", json={"name": "Hexcast chips", "url": URL})
        assert r.status_code == 503 and r.json()["ok"] is False                        # OBS is not there: a reason, no crash
        assert (await c.post("/obs-link/api/source", json={"name": "x", "url": "file:///c:/x"})).status_code == 400
        assert (await c.get("/obs-link/api/source")).status_code == 400
        await obs.start()
        await c.post("/obs-link/api/config", json={"host": "127.0.0.1", "port": obs.port})

        r = (await c.get("/obs-link/api/source", params={"name": "Hexcast chips"})).json()
        assert r["ok"] and r["exists"] is False
        assert r["scenes"] == [{"name": "Start", "live": False, "has": False}, {"name": "Talk", "live": True, "has": False},
                               {"name": "Gaming", "live": False, "has": False}]
        r = (await c.post("/obs-link/api/source", json={"name": "Hexcast chips", "url": URL})).json()
        assert r["ok"] and r["added"] == ["Talk"] and r["had"] == []                  # no scene named: the live one
        made = obs.inputs["Hexcast chips"]
        assert made["kind"] == "browser_source"
        assert made["settings"] == {"url": URL, "width": 1920, "height": 1080, "shutdown": False, "restart_when_active": False}
        assert obs.items == {"Talk": ["Hexcast chips"]} and obs.transforms == []       # a 1920x1080 canvas: left as it is

        r = (await c.post("/obs-link/api/source", json={"name": "Hexcast chips", "url": URL, "scenes": "all"})).json()
        assert r["added"] == ["Start", "Gaming"] and r["had"] == ["Talk"]              # the same source, not a second one
        assert len(obs.inputs) == 2 and obs.items == {"Talk": ["Hexcast chips"], "Start": ["Hexcast chips"], "Gaming": ["Hexcast chips"]}
        r = (await c.get("/obs-link/api/source", params={"name": "Hexcast chips"})).json()
        assert r["exists"] and all(s["has"] for s in r["scenes"])
        r = (await c.post("/obs-link/api/source", json={"name": "Hexcast chips", "url": URL + "?x=1", "scenes": ["Talk"]})).json()
        assert r["added"] == [] and obs.inputs["Hexcast chips"]["settings"]["url"] == URL + "?x=1"   # a new address is passed on
        assert obs.inputs["Hexcast chips"]["settings"]["width"] == 1920

        r = await c.post("/obs-link/api/source", json={"name": "Mic", "url": URL})     # the name is taken by something else
        assert r.status_code == 503 and "not a Browser source" in r.json()["error"] and obs.inputs["Mic"]["kind"] == "wasapi_input_capture"
        r = await c.post("/obs-link/api/source", json={"name": "Hexcast chips", "url": URL, "scenes": ["Nope"]})
        assert r.status_code == 503 and "no scene" in r.json()["error"]

        obs.canvas = (1280, 720)                                                        # a smaller canvas: the source fills it
        r = (await c.post("/obs-link/api/source", json={"name": "Hexcast ticker", "url": "http://localhost:4747/ticker/overlay", "scenes": ["Start"]})).json()
        assert r["added"] == ["Start"]
        sc, tr = obs.transforms[-1]
        assert sc == "Start" and (tr["boundsType"], tr["boundsWidth"], tr["boundsHeight"]) == ("OBS_BOUNDS_SCALE_INNER", 1280, 720)
        img = await c.get("/obs-link/api/screenshot.jpg", params={"scene": "Talk"})
        assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg" and img.content.startswith(b"\xff\xd8")
        assert (await c.get("/obs-link/api/screenshot.jpg", params={"scene": "Nope"})).status_code == 404
        await L.detach()
        await obs.stop()

    asyncio.run(main())


def test_the_other_plugins_are_told_when_the_scene_changes(world):
    L, ND = start(world, "obs_link", "net_dive")
    from hexcast_core import running_plugin
    link, heard = running_plugin("obs_link"), []
    running_plugin("net_dive").scene_changed = heard.append                           # any plugin with this function is told

    async def main():
        obs = FakeOBS()
        obs.auth = False
        await obs.start()
        c = client(world)
        assert link.scene() == ""
        await c.post("/obs-link/api/config", json={"host": "127.0.0.1", "port": obs.port})
        assert await L.check_scene() == "Talk" and link.scene() == "Talk" and heard == ["Talk"]
        await L.check_scene()
        assert heard == ["Talk"]                                                       # only changes
        obs.scene = "Gaming"
        await L.check_scene()
        assert heard == ["Talk", "Gaming"] and link.scene() == "Gaming"
        running_plugin("net_dive").scene_changed = lambda s: 1 / 0                     # one that fails stops nothing
        obs.scene = "Start"
        assert await L.check_scene() == "Start"
        await obs.stop()
        await L.OBSC._ws.close()
        assert await L.check_scene() == "Start"                                        # OBS gone: the last one stands
        await L.detach()

    asyncio.run(main())


LAYOUT_PLUGINS = ("captions", "chips", "clips", "countdown", "giveaways", "music", "net_dive", "pictures", "ticker", "twitch")


def test_the_scene_layout_lists_the_running_plugins_that_can_be_placed(world):
    """The tab's scene layout draws every plugin's pieces on one picture. A plugin joins by shipping
    static/scene_layout.js; OBS Link lists the ones that are running and serves nothing itself."""
    start(world, "obs_link", "net_dive", "ticker", "chips")
    from fastapi.testclient import TestClient
    c = TestClient(world.app)
    try:
        found = {x["id"]: x for x in c.get("/obs-link/api/layouts").json()["layouts"]}
        assert {"net_dive", "ticker", "chips"} <= set(found) and "obs_link" not in found
        assert found["net_dive"]["name"] == "Net Dive" and found["net_dive"]["src"].startswith("/plugins/net_dive/static/scene_layout.js?v=")
        for x in found.values():
            js = c.get(x["src"])
            assert js.status_code == 200 and f"L.{x['id']} = " in js.text
        # what the adapters read: the pieces as they are in a scene, and what the scene sets itself
        c.post("/ticker/api/config", json={"scene": "Gaming", "ticker": "main", "box_y": 5})
        t = c.get("/ticker/api/tickers", params={"scene": "Gaming"}).json()
        assert t["own"] == {"main": {"box_y": 5.0}} and t["tickers"][0]["box_y"] == 5.0
        assert c.get("/ticker/api/tickers", params={"scene": ""}).json()["own"] == {}
        assert "own" not in c.get("/ticker/api/tickers").json()
        c.post("/chips/api/set", json={"label": "Deaths", "x": 10, "y": 10})
        c.post("/chips/api/place", json={"id": "deaths", "x": 60, "y": 40, "scene": "Gaming"})
        ch = c.get("/chips/api/chips", params={"scene": "Gaming"}).json()
        assert ch["own"] == {"deaths": [60.0, 40.0, "top-left"]} and ch["chips"][0]["x"] == 60.0
        assert c.get("/chips/api/chips").json()["chips"][0]["x"] == 10.0
    finally:
        c.post("/chips/api/clear")
        for name in ("ticker.json", "chips_list.json", "chips.json"):
            (world.config / name).unlink(missing_ok=True)


def test_every_layout_adapter_has_the_same_shape():
    """Each plugin's scene_layout.js puts {tab, overlays, load, reset, and move or set} in HexLayout under its own id."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    catalog = Path(__file__).resolve().parent.parent / "catalog"
    files = {pid: catalog / pid / "static" / "scene_layout.js" for pid in LAYOUT_PLUGINS}
    assert all(f.is_file() for f in files.values()), [p for p, f in files.items() if not f.is_file()]
    script = """
      const fs = require('fs'), vm = require('vm'); const files = %s; const out = {};
      const sb = { window: {}, fetch: () => Promise.resolve({ json: () => Promise.resolve({}) }), encodeURIComponent, JSON, Object, Math, Promise };
      vm.createContext(sb);
      for (const [id, f] of Object.entries(files)) vm.runInContext(fs.readFileSync(f, 'utf8'), sb);
      for (const [id, a] of Object.entries(sb.window.HexLayout)) out[id] = { tab: a.tab, overlays: (a.overlays || []).map(o => o.url),
        fns: ['load', 'move', 'set', 'hide', 'reset'].filter(k => typeof a[k] === 'function') };
      console.log(JSON.stringify(out));
    """ % json.dumps({k: str(v) for k, v in files.items()})
    r = subprocess.run([node, "-e", script], capture_output=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert set(got) == set(LAYOUT_PLUGINS)
    for pid, a in got.items():
        assert a["tab"].startswith("/") and a["overlays"], pid
        assert {"load", "hide", "reset"} <= set(a["fns"]) and ({"move", "set"} & set(a["fns"])), (pid, a["fns"])


def test_an_overlay_is_switched_on_and_off_per_scene(world):
    """The scene layout's tick boxes: on adds the Browser source to that scene (or switches it back on),
    off switches it off there. Nothing is removed, and the address may say localhost or 127.0.0.1."""
    (L,) = start(world, "obs_link")
    URL = "http://localhost:4747/chips/overlay"

    async def main():
        obs = FakeOBS()
        obs.auth = False
        await obs.start()
        c = client(world)
        await c.post("/obs-link/api/config", json={"host": "127.0.0.1", "port": obs.port})
        assert (await c.post("/obs-link/api/source/active", json={"url": URL})).status_code == 400

        async def there():
            d = (await c.get("/obs-link/api/scene-sources")).json()
            assert d["ok"]
            return {s["name"]: [(x["name"], x["enabled"]) for x in s["sources"]] for s in d["scenes"]}

        assert not any((await there()).values())
        r = (await c.post("/obs-link/api/source/active", json={"url": URL, "scene": "Talk", "on": True, "name": "Hexcast chips"})).json()
        assert r["ok"] and r["active"] and r["added"] == ["Talk"]
        assert (await there())["Talk"] == [("Hexcast chips", True)] and (await there())["Gaming"] == []
        same = "http://127.0.0.1:4747/chips/overlay?scene=Talk"                         # the same overlay, said another way
        assert (await c.post("/obs-link/api/source/active", json={"url": same, "scene": "Talk", "on": False})).json()["active"] is False
        assert (await there())["Talk"] == [("Hexcast chips", False)] and obs.items["Talk"] == ["Hexcast chips"]   # off, not removed
        await c.post("/obs-link/api/source/active", json={"url": URL, "scene": "Talk", "on": True, "name": "Another name"})
        assert (await there())["Talk"] == [("Hexcast chips", True)]                     # switched back on, no second source
        await c.post("/obs-link/api/source/active", json={"url": URL, "scene": "Gaming", "on": True, "name": "Hexcast chips"})
        assert (await there())["Gaming"] == [("Hexcast chips", True)] and list(obs.inputs).count("Hexcast chips") == 1
        assert (await c.post("/obs-link/api/source/active", json={"url": URL, "scene": "Nope", "on": True})).status_code == 503
        # a second Hexcast on another port: its own source, the first one's address is not changed
        r = (await c.post("/obs-link/api/source/active", json={"url": URL.replace("4747", "4799"), "scene": "Talk", "on": True, "name": "Hexcast chips"})).json()
        assert r["ok"] and r["name"] == "Hexcast chips 4799" and obs.inputs["Hexcast chips"]["settings"]["url"] == URL
        # the same overlay under the name the streamer gave it in another scene: that source is shared
        r = (await c.post("/obs-link/api/source/active", json={"url": URL.replace("4747", "4799"), "scene": "Gaming", "on": True, "name": "Whatever"})).json()
        assert r["name"] == "Hexcast chips 4799" and "Whatever" not in obs.inputs
        assert L.overlay_key("http://localhost:4747/overlay") != L.overlay_key("http://localhost:4747/games/overlay")
        assert L.overlay_key("http://localhost:4747/overlay") != L.overlay_key("http://localhost:4748/overlay")
        await obs.stop()
        await L.detach()

    asyncio.run(main())


def test_an_overlay_inside_an_obs_group(world):
    """OBS lists a group as one item of its scene, so a Browser source inside a group looked missing from the scene:
    Add to OBS and the scene tick boxes made a second source. It counts as in the scene, is switched inside its
    group, and a group that is switched off is named instead of a source being made."""
    (L,) = start(world, "obs_link")
    URL = "http://localhost:4747/chips/overlay"

    async def main():
        obs = FakeOBS()
        obs.auth = False
        obs.inputs["Chips Overlay"] = {"kind": "browser_source", "settings": {"url": URL}}
        obs.inputs["Camera"] = {"kind": "dshow_input", "settings": {}}
        obs.groups["Master"] = ["Camera", "Chips Overlay"]
        obs.items["Talk"] = ["Mic", "Master"]           # the group is item 2 of Talk, the overlay item 2 of the group
        await obs.start()
        c = client(world)
        await c.post("/obs-link/api/config", json={"host": "127.0.0.1", "port": obs.port})

        async def talk():
            d = (await c.get("/obs-link/api/scene-sources")).json()
            assert d["ok"]
            return next(s for s in d["scenes"] if s["name"] == "Talk")["sources"]

        assert await talk() == [{"name": "Chips Overlay", "url": URL, "id": 2, "group": "Master", "where": "Master",
                                 "own": True, "group_on": True, "enabled": True}]
        r = (await c.get("/obs-link/api/source", params={"name": "Chips Overlay"})).json()
        assert [s["name"] for s in r["scenes"] if s["has"]] == ["Talk"]                   # it counts as in Talk
        r = (await c.post("/obs-link/api/source", json={"name": "Chips Overlay", "url": URL, "scenes": ["Talk"]})).json()
        assert r["ok"] and r["added"] == [] and r["had"] == ["Talk"]                       # Add to OBS: no second one
        assert obs.items == {"Talk": ["Mic", "Master"]}

        # the scene tick box: off and on again, inside the group (not item 2 of Talk, which is the group itself)
        r = (await c.post("/obs-link/api/source/active", json={"url": URL, "scene": "Talk", "on": False})).json()
        assert r["ok"] and r["active"] is False and obs.off == {("Master", 2)}
        assert (await talk())[0]["enabled"] is False and (await talk())[0]["own"] is False
        r = (await c.post("/obs-link/api/source/active", json={"url": URL, "scene": "Talk", "on": True, "name": "Hexcast chips"})).json()
        assert r["ok"] and r["active"] and "added" not in r and obs.off == set()
        assert obs.items == {"Talk": ["Mic", "Master"]} and "Hexcast chips" not in obs.inputs
        assert obs.groups == {"Master": ["Camera", "Chips Overlay"]}

        # the group switched off in OBS: its eye is the streamer's; switching the overlay on says so and makes nothing
        obs.off.add(("Talk", 2))
        assert await talk() == [{"name": "Chips Overlay", "url": URL, "id": 2, "group": "Master", "where": "Master",
                                 "own": True, "group_on": False, "enabled": False}]
        r = await c.post("/obs-link/api/source/active", json={"url": URL, "scene": "Talk", "on": True, "name": "Hexcast chips"})
        assert r.status_code == 503 and "Master" in r.json()["error"] and "switch the group on in OBS" in r.json()["error"]
        assert obs.items == {"Talk": ["Mic", "Master"]} and "Hexcast chips" not in obs.inputs and obs.off == {("Talk", 2)}
        r = (await c.post("/obs-link/api/source/active", json={"url": URL, "scene": "Talk", "on": False})).json()
        assert r["ok"] and obs.off == {("Talk", 2), ("Master", 2)}                         # off still switches its own eye

        # a scene without the group: the overlay's source is shared there, not made again under another name
        r = (await c.post("/obs-link/api/source/active", json={"url": URL, "scene": "Gaming", "on": True, "name": "Hexcast chips"})).json()
        assert r["ok"] and r["name"] == "Chips Overlay" and r["added"] == ["Gaming"]
        assert obs.items["Gaming"] == ["Chips Overlay"] and "Hexcast chips" not in obs.inputs
        await obs.stop()
        await L.detach()

    asyncio.run(main())
