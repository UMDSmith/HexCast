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


def test_the_look(c, mod, world):
    st = c.get("/net-dive/api/state").json()["style"]
    assert st == mod.DEFAULTS["style"] and st["font"] == ""                   # no font picked: nothing is fetched from the internet
    assert (st["bg"], st["working"], st["bar"], st["enter"], st["exit"]) == ("solid", "ring", "scan", "rise", "fade")
    r = c.post("/net-dive/api/config", json={"style": {"font": 'Orbitron";}', "bg": "Glow", "working": "radar", "enter": "glitch",
                                                       "exit": "same", "anim_seconds": 99, "weight": "900", "dots": False,
                                                       "radius": -4, "nonsense": 1}}).json()
    st = r["config"]["style"]
    assert st["font"] == "Orbitron" and (st["bg"], st["working"], st["enter"], st["exit"]) == ("glow", "radar", "glitch", "same")
    assert (st["anim_seconds"], st["weight"], st["dots"], st["radius"]) == (3, 900, False, 0) and "nonsense" not in st
    assert st["bar"] == "scan"                                                # the ones not sent are kept
    for bad in ({"bg": "plaid"}, {"working": "spinny"}, {"angle": "steep"}):
        r = c.post("/net-dive/api/config", json={"style": bad})
        assert r.status_code == 400 and r.json()["ok"] is False
    assert c.get("/net-dive/api/state").json()["style"]["bg"] == "glow"
    mod.load_config()
    assert mod.CONFIG["style"]["working"] == "radar"
    # a settings file edited by hand: what cannot be used is left at what it was out of the box
    cfg = dict(mod.CONFIG, style={"bg": "plaid", "bar": "fill"})
    mod.CONFIG_PATH.write_text(__import__("json").dumps(cfg), encoding="utf-8")
    mod.load_config()
    assert (mod.CONFIG["style"]["bg"], mod.CONFIG["style"]["bar"], mod.CONFIG["style"]["enter"]) == ("solid", "fill", "rise")
    page = c.get("/net-dive/overlay").text
    for group, names in mod.STYLE_CHOICES.items():                            # every choice is drawn by the overlay
        prefix = {"bg": ".bg-", "working": ".w-", "bar": ".b-", "enter": "nd-in-", "exit": "nd-out-"}[group]
        for n in names:
            if n in ("solid", "same") or (n == "none" and group in ("enter", "exit")):
                continue
            assert prefix + n in page, (group, n)
    panel = c.get("/net-dive").text
    for group, names in mod.STYLE_CHOICES.items():
        for n in names:
            assert f'<option value="{n}">' in panel, (group, n)


def test_fonts_and_pictures(c, mod, world):
    font_dir = mod.OVERLAY_DIR / "fonts"
    try:
        assert c.post("/net-dive/api/fonts", files={"file": ("notes.txt", b"hello")}).status_code == 400
        assert c.post("/net-dive/api/fonts", files={"file": ("fake.ttf", b"not a font")}).status_code == 400
        r = c.post("/net-dive/api/fonts", files={"file": ("My_Cool-Font.woff2", b"wOF2" + b"\0" * 20)}).json()
        assert r["ok"] and r["name"] == "My Cool Font" and r["file"] == "My_Cool-Font.woff2"
        f = [x for x in c.get("/net-dive/api/fonts").json()["fonts"] if x["name"] == "My Cool Font"][0]
        assert f["url"] == "/media/overlays/fonts/My_Cool-Font.woff2" and f["format"] == "woff2"
        assert c.post("/net-dive/api/pictures", files={"file": ("a.exe", b"MZ")}).status_code == 400
        r = c.post("/net-dive/api/pictures", files={"file": ("../my panel.png", b"\x89PNG")}).json()
        assert r["ok"] and r["url"] == "/media/overlays/my_panel.png"
        assert (mod.OVERLAY_DIR / "my_panel.png").is_file()
        assert "my_panel.png" in [p["name"] for p in c.get("/net-dive/api/pictures").json()["pictures"]]
        assert "My_Cool-Font.woff2" not in [p["name"] for p in c.get("/net-dive/api/pictures").json()["pictures"]]
    finally:
        (font_dir / "My_Cool-Font.woff2").unlink(missing_ok=True)
        (mod.OVERLAY_DIR / "my_panel.png").unlink(missing_ok=True)
