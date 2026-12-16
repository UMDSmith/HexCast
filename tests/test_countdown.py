"""Countdown: a place per OBS scene (the timer itself is driven by the panel and its API)."""

import asyncio
import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def world(real_world):
    real_world.installer.install("countdown")
    real_world.host.load_all()
    assert "countdown" in real_world.host.loaded, real_world.host.errors
    yield real_world
    for name in ("countdown.json", "countdown_scenes.json"):
        (real_world.config / name).unlink(missing_ok=True)


@pytest.fixture
def cd(world):
    m = importlib.import_module("hexcast_plugins.countdown.countdown")
    yield m
    m.SCENES, m.LIVE_SCENE = {}, ""


def test_a_place_per_obs_scene(world, cd):
    c = TestClient(world.app)
    base = c.get("/countdown/api/config").json()
    assert base["scenes"] == {} and "hidden" in base["scene_keys"]
    r = c.post("/countdown/api/config", json={"scene": "Gaming", "box_x": 150, "box_y": "high", "hidden": 1, "font_size": 5}).json()
    assert r["own"] == {"box_x": 100.0, "hidden": True}                       # only the place is a scene's own
    assert r["config"]["box_x"] == 100.0 and r["config"]["box_y"] == base["box_y"]
    assert cd.CONFIG["box_x"] == base["box_x"] and "hidden" not in cd.CONFIG
    assert cd.load_scenes() == {"Gaming": r["own"]}
    assert c.get("/countdown/api/config", params={"scene": "Gaming"}).json()["own"] == r["own"]

    with c.websocket_connect("/countdown/ws/overlay") as live, c.websocket_connect("/countdown/ws/overlay?scene=Gaming") as fixed:
        assert live.receive_json()["config"]["box_x"] == base["box_x"]
        live.receive_json()                                                    # the timer
        assert fixed.receive_json()["config"]["hidden"] is True
        fixed.receive_json()
        asyncio.run(cd.scene_changed("Gaming"))
        assert live.receive_json()["config"]["box_x"] == 100.0
        asyncio.run(cd.scene_changed("Other"))
        assert live.receive_json()["config"]["box_x"] == base["box_x"]

    # the panel's Save: the shared settings and every scene's place at once; "hidden" is never a shared setting
    r = c.post("/countdown/api/config", json={"box_x": 10, "hidden": True, "scenes": {"Talk": {"bg_full": True}, "Junk": {"font_size": 1}}}).json()
    assert r["scenes"] == {"Talk": {"bg_full": True}} and r["config"]["box_x"] == 10
    assert "hidden" not in cd.CONFIG and "scenes" not in cd.CONFIG
    assert c.post("/countdown/api/config", json={"scene": "Talk", "reset": True}).json()["own"] == {}
    assert cd.SCENES == {}
    plugin = importlib.import_module("hexcast_plugins.countdown.plugin")
    assert asyncio.iscoroutinefunction(plugin.scene_changed)
