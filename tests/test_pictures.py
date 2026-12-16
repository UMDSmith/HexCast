"""Pictures (by JocTeev): the gallery, what is on stream, the settings."""

import importlib
import shutil

import pytest
from fastapi.testclient import TestClient

from test_obs_link import PNG


@pytest.fixture
def world(real_world):
    from hexcast_core import paths
    shutil.rmtree(paths.MEDIA_DIR / "pictures", ignore_errors=True)
    real_world.installer.install("pictures")
    real_world.host.load_all()
    assert "pictures" in real_world.host.loaded, real_world.host.errors
    yield real_world
    shutil.rmtree(paths.MEDIA_DIR / "pictures", ignore_errors=True)
    (real_world.config / "pictures.json").unlink(missing_ok=True)


@pytest.fixture
def mod(world):
    return importlib.import_module("hexcast_plugins.pictures.pictures")


@pytest.fixture
def c(world):
    return TestClient(world.app)


def add(c, name="dot.png", data=PNG):
    return c.post("/pictures/api/upload", files={"files": (name, data, "image/png")}).json()


def test_the_gallery(c, mod):
    assert c.get("/pictures/api/list").json() == {"ok": True, "pictures": [], "showing": ""}
    assert add(c)["saved"] == ["dot.png"]
    assert add(c)["saved"] == ["dot_2.png"]                                   # the same name again gets a number
    assert add(c, "my cat!.jpeg")["saved"] == ["my_cat.png"]                  # the type comes from the bytes, not the name
    r = add(c, "notes.png", b"just some text")
    assert r["ok"] is False and "isn't a picture" in r["errors"][0]
    assert {p["name"] for p in c.get("/pictures/api/list").json()["pictures"]} == {"dot.png", "dot_2.png", "my_cat.png"}
    m = c.get("/pictures/media/dot.png")
    assert m.status_code == 200 and m.headers["content-type"] == "image/png" and m.content == PNG
    assert c.get("/pictures/media/nope.png").status_code == 404
    assert c.get("/pictures/media/..%5Cpictures.json").status_code == 404
    assert c.get("/pictures/api/delete?name=dot_2.png").json()["ok"]
    assert c.get("/pictures/api/delete?name=dot_2.png").status_code == 404
    assert c.get("/pictures/api/status").json()["count"] == 2
    assert c.get("/pictures").status_code == 200 and c.get("/pictures/overlay").status_code == 200


def test_showing_and_hiding(c, mod, monkeypatch):
    add(c)
    assert c.get("/pictures/api/show?name=nope.png").status_code == 404
    assert c.get("/pictures/api/show?name=dot.png").json() == {"ok": True, "showing": "dot.png"}
    s = c.get("/pictures/api/state").json()
    assert s["visible"] and s["src"] == "/pictures/media/dot.png" and s["box"] == mod.DEFAULT_BOX and s["remaining"] == 0
    c.get("/pictures/api/hide")
    assert c.get("/pictures/api/state").json()["visible"] is False

    t = {"now": 1000.0}
    monkeypatch.setattr(mod.time, "time", lambda: t["now"])
    c.post("/pictures/api/show", json={"name": "dot.png", "seconds": 10})   # takes itself down
    assert c.get("/pictures/api/state").json()["remaining"] == 10
    t["now"] += 11
    assert c.get("/pictures/api/state").json()["visible"] is False
    assert c.get("/pictures/api/status").json()["showing"] == ""

    c.get("/pictures/api/show?name=dot.png")
    c.get("/pictures/api/delete?name=dot.png")                               # a deleted picture comes off the stream
    assert c.get("/pictures/api/list").json()["showing"] == ""
    assert c.get("/pictures/api/show?url=ftp://example.com/a.png").status_code == 400


def test_settings(c, mod, world):
    r = c.post("/pictures/api/config", json={"fit": "cover", "transition": "pop", "auto_hide": 5, "frame": True, "show_on_drop": True}).json()
    cfg = r["config"]
    assert (cfg["fit"], cfg["transition"], cfg["auto_hide"], cfg["frame"], cfg["show_on_drop"]) == ("cover", "pop", 5.0, True, True)
    assert c.post("/pictures/api/config", json={"fit": "sideways"}).json()["config"]["fit"] == "cover"
    assert c.post("/pictures/api/config", json={"auto_hide": "soon"}).status_code == 400
    assert c.post("/pictures/api/config", json={"placement": {"scene": "Talk", "box": {"x": "left"}}}).status_code == 400
    assert c.post("/pictures/api/config", json=[1]).status_code == 400
    add(c)                                                                   # show on drop
    s = c.get("/pictures/api/state").json()
    assert s["visible"] and s["fit"] == "cover" and s["transition"] == "pop" and s["frame"] and s["remaining"] > 0
    box = {"x": 10, "y": 20, "w": 30, "h": 40}
    c.post("/pictures/api/config", json={"placement": {"box": box}})        # no scene named: the shared place
    assert c.get("/pictures/api/state").json()["box"] == box
    assert c.get("/pictures/api/state?scene=Talk").json()["box"] == box
    mod.load_config()                                                        # it was saved
    assert mod.CONFIG["placements"]["_default"] == box and mod.CONFIG["fit"] == "cover"
