"""Net Dive (by JocTeev): the badge that shows while a bot looks something up."""

import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def world(real_world):
    real_world.installer.install("net_dive")
    real_world.host.load_all()
    assert "net_dive" in real_world.host.loaded, real_world.host.errors
    yield real_world
    (real_world.config / "net_dive.json").unlink(missing_ok=True)


@pytest.fixture
def mod(world, monkeypatch):
    m = importlib.import_module("hexcast_plugins.net_dive.net_dive")
    m.clock = {"now": 1000.0}
    monkeypatch.setattr(m.time, "time", lambda: m.clock["now"])
    return m


@pytest.fixture
def c(world, mod):
    return TestClient(world.app)


def test_start_and_stop(c, mod):
    s = c.get("/net-dive/api/state").json()
    assert s["visible"] is False and s["title"] == "LOOKING IT UP" and s["box"] == mod.DEFAULT_BOX
    sid = c.get("/net-dive/api/start?kind=web&query=  weather   tonight ").json()["id"]
    s = c.get("/net-dive/api/state").json()
    assert s["visible"] and (s["kind"], s["sub"], s["query"]) == ("web", "searching the web", "weather tonight")
    mod.clock["now"] += 1
    c.post("/net-dive/api/stop", json={"id": sid})
    assert c.get("/net-dive/api/state").json()["visible"] is True            # never shorter than min_seconds
    mod.clock["now"] += 2
    assert c.get("/net-dive/api/state").json()["visible"] is False
    st = c.get("/net-dive/api/status").json()
    assert (st["enabled"], st["active"], st["count"]) == (True, 0, 1)


def test_what_is_shown(c, mod):
    c.get("/net-dive/api/start?kind=page&query=https://www.example.com/a/very/long/path?x=1")
    s = c.get("/net-dive/api/state").json()
    assert (s["sub"], s["query"]) == ("reading a page", "example.com")       # the site, never a long address
    c.get("/net-dive/api/start?kind=video&query=dQw4w9WgXcQ")
    s = c.get("/net-dive/api/state").json()
    assert (s["sub"], s["query"]) == ("watching a video", "")               # a bare video id means nothing on screen
    c.get("/net-dive/api/start?kind=nonsense&query=q")
    assert c.get("/net-dive/api/state").json()["kind"] == "web"
    assert c.get("/net-dive/api/status").json()["active"] == 3
    c.get("/net-dive/api/stop")                                              # no id: all of them
    assert c.get("/net-dive/api/status").json()["active"] == 0


def test_a_start_that_is_never_stopped_comes_off(c, mod):
    c.get("/net-dive/api/start?query=q")
    mod.clock["now"] += mod.MAX_ACTIVE_SECONDS + 1
    assert c.get("/net-dive/api/state").json()["visible"] is False
    c.get("/net-dive/api/test?seconds=4")
    assert c.get("/net-dive/api/state").json()["visible"] is True
    mod.clock["now"] += 5
    assert c.get("/net-dive/api/state").json()["visible"] is False


def test_settings(c, mod):
    r = c.post("/net-dive/api/config", json={"title": "ONE MOMENT", "kinds": {"web": "googling"}, "colors": {"a": "#ff0000"},
                                             "show_query": False, "min_seconds": 0}).json()
    cfg = r["config"]
    assert cfg["title"] == "ONE MOMENT" and cfg["kinds"] == {"web": "googling", "page": "reading a page", "video": "watching a video"}
    assert cfg["colors"]["a"] == "#ff0000" and cfg["colors"]["b"] == "#ffffff"
    assert c.post("/net-dive/api/config", json={"min_seconds": "long"}).status_code == 400
    assert c.post("/net-dive/api/config", json={"placement": {"box": {"w": "wide"}}}).status_code == 400
    c.get("/net-dive/api/start?query=secret")
    s = c.get("/net-dive/api/state").json()
    assert s["visible"] and s["query"] == "" and s["sub"] == "googling" and s["title"] == "ONE MOMENT"
    c.post("/net-dive/api/config", json={"placement": {"box": {"x": 1, "y": 2, "w": 30, "h": 10, "hidden": True}}})
    assert c.get("/net-dive/api/state").json()["visible"] is False           # hidden where it is placed
    assert c.get("/net-dive/api/state?preview=1").json()["visible"] is True
    c.post("/net-dive/api/config", json={"enabled": False, "placement": {"box": {"x": 1, "y": 2, "w": 30, "h": 10}}})
    assert c.get("/net-dive/api/state").json()["visible"] is False           # switched off
    mod.load_config()
    assert mod.CONFIG["title"] == "ONE MOMENT" and mod.CONFIG["enabled"] is False
    assert c.get("/net-dive").status_code == 200 and c.get("/net-dive/overlay").status_code == 200
    assert "fonts.googleapis" not in c.get("/net-dive/overlay").text         # nothing is fetched from the internet
