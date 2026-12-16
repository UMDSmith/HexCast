"""Music: the now-playing card's place per OBS scene."""

import asyncio
import importlib
import json

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("socketio")
pytest.importorskip("aiohttp")


@pytest.fixture
def world(real_world):
    real_world.installer.install("music")
    real_world.host.load_all()
    assert "music" in real_world.host.loaded, real_world.host.errors
    yield real_world
    for name in ("ytmusic.json", "ytmusic_scenes.json"):
        (real_world.config / name).unlink(missing_ok=True)


def test_a_place_per_obs_scene(world):
    ytm = importlib.import_module("hexcast_plugins.music.ytmusic")
    c = TestClient(world.app)

    class WS:
        def __init__(self):
            self.sent = []

        async def send_text(self, text):
            self.sent.append(json.loads(text))

    live, fixed = WS(), WS()
    try:
        assert c.get("/ytm/api/scenes").json()["scenes"] == {}
        assert c.post("/ytm/api/config", json={"scene": "Gaming", "align": "sideways"}).status_code == 400
        r = c.post("/ytm/api/config", json={"scene": "Gaming", "align": "right", "valign": "top", "width": 5000, "hidden": True,
                                            "title_size": 3}).json()
        assert r["own"] == {"align": "right", "valign": "top", "width": 1600, "hidden": True}
        assert r["overlay"]["align"] == "right" and r["overlay"]["title_size"] == ytm.CONFIG["overlay"]["title_size"]
        assert ytm.CONFIG["overlay"]["align"] == "left" and "hidden" not in ytm.CONFIG["overlay"]
        assert ytm.load_scenes() == {"Gaming": r["own"]}

        async def switch():
            ytm.HUB.overlay = {live, fixed}
            ytm.HUB.fixed = {fixed: "Gaming"}
            await ytm.scene_changed("Gaming")
            await ytm.scene_changed("Other")
        asyncio.run(switch())
        assert [m["config"]["overlay"]["align"] for m in live.sent] == ["right", "left"]      # follows OBS
        assert [m["config"]["overlay"].get("hidden") for m in fixed.sent] == [True, True]     # ?scene= keeps to its scene
        r = c.post("/ytm/api/config", json={"scene": "Gaming", "align": None, "hidden": None}).json()
        assert r["own"] == {"valign": "top", "width": 1600}
        assert c.post("/ytm/api/config", json={"scene": "Gaming", "reset": True}).json()["scenes"] == {}
        plugin = importlib.import_module("hexcast_plugins.music.plugin")
        assert asyncio.iscoroutinefunction(plugin.scene_changed)
    finally:
        ytm.HUB.overlay, ytm.HUB.fixed = set(), {}
        ytm.SCENES, ytm.LIVE_SCENE = {}, ""
        ytm.SCENES_PATH.unlink(missing_ok=True)
