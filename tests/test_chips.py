"""Chips: the list a bot pushes, one chip at a time, countdowns that end by themselves, colours, spots, the socket."""

import importlib
import json

import pytest
from fastapi.testclient import TestClient

CONFIGS = ("chips.json", "chips_list.json")


@pytest.fixture
def world(real_world):
    real_world.installer.install("chips")
    real_world.host.load_all()
    assert "chips" in real_world.host.loaded, real_world.host.errors
    yield real_world
    for name in CONFIGS:
        (real_world.config / name).unlink(missing_ok=True)


@pytest.fixture
def mod(world):
    return importlib.import_module("hexcast_plugins.chips.chips")


@pytest.fixture
def c(world):
    return TestClient(world.app)


@pytest.fixture
def clock(mod, monkeypatch):
    t = {"now": 1_764_000_000.0}
    monkeypatch.setattr(mod, "_now", lambda: t["now"])
    return t


def labels(c):
    return [x["label"] for x in c.get("/chips/api/chips").json()["chips"]]


def test_the_list_replaces_and_reads_back(c, clock):
    r = c.put("/chips/api/chips", json={"chips": [
        {"label": "RAID", "ends_at": clock["now"] + 252, "color": "#22d3ee"},
        {"label": "BRB"},
        {"label": "XP", "seconds": 30},
    ]}).json()
    assert r["ok"] and r["now"] == clock["now"]
    raid, brb, xp = r["chips"]
    assert raid == {"id": "raid", "label": "RAID", "ends_at": clock["now"] + 252, "color": "#22d3ee",
                    "x": None, "y": None, "slot": 0}
    assert brb["ends_at"] is None and brb["color"] is None and brb["slot"] == 1
    assert xp["ends_at"] == clock["now"] + 30
    assert c.get("/chips/api/chips").json()["chips"] == r["chips"]
    assert c.get("/chips/api/status").json()["chips"] == 3
    assert c.put("/chips/api/chips", json={"chips": []}).json()["chips"] == []          # an empty list clears
    assert c.put("/chips/api/chips", json={"nope": 1}).status_code == 400
    assert labels(c) == []


def test_a_bare_list_and_odd_entries(c, clock):
    r = c.put("/chips/api/chips", json=["ONE", {"label": "  two   words "}, {}, 7, {"label": "gone", "seconds": 0},
                                        {"ends_at": (clock["now"] + 60) * 1000}, {"label": "one", "color": "red"}]).json()
    assert [(x["id"], x["label"]) for x in r["chips"]] == [("two words", "two words"), ("timer", ""), ("one", "one")]
    assert r["chips"][1]["ends_at"] == pytest.approx(clock["now"] + 60)                            # milliseconds were meant as seconds
    assert len(c.put("/chips/api/chips", json=[f"c{i}" for i in range(40)]).json()["chips"]) == 24


def test_a_countdown_ends_by_itself(c, clock):
    c.put("/chips/api/chips", json={"chips": [{"label": "A", "seconds": 10}, {"label": "B"}, {"label": "C", "seconds": 20}]})
    clock["now"] += 10
    assert labels(c) == ["B", "C"]
    clock["now"] += 10
    assert labels(c) == ["B"] and c.get("/chips/api/status").json()["chips"] == 1


def test_a_chip_keeps_its_colour_when_the_others_change(c, clock):
    c.put("/chips/api/chips", json=["A", "B", "C"])
    r = c.put("/chips/api/chips", json=["B", "C", "D"]).json()["chips"]
    assert [(x["label"], x["slot"]) for x in r] == [("B", 1), ("C", 2), ("D", 0)]       # D takes the colour A left
    r = c.get("/chips/api/set?label=E").json()
    assert r["chip"]["slot"] == 3


def test_one_chip_at_a_time(c, clock):
    assert c.get("/chips/api/set").status_code == 400
    r = c.get("/chips/api/set?label=BRB&seconds=300&color=%23ff9f1c").json()
    assert r["chip"]["ends_at"] == clock["now"] + 300 and r["chip"]["color"] == "#ff9f1c"
    r = c.post("/chips/api/set", json={"label": "brb", "x": 80, "y": 5}).json()["chip"]   # same chip: the rest is kept
    assert (r["label"], r["ends_at"], r["color"], r["x"], r["y"]) == ("brb", clock["now"] + 300, "#ff9f1c", 80.0, 5.0)
    assert c.post("/chips/api/set", json={"label": "BRB", "ends_at": None}).json()["chip"]["ends_at"] is None
    c.get("/chips/api/set?id=boss&label=BOSS%2080%25")
    c.get("/chips/api/set?id=boss&label=BOSS%2060%25")
    assert labels(c) == ["BRB", "BOSS 60%"]
    assert c.get("/chips/api/set?label=BRB&seconds=0").json()["chip"] is None           # over already: it goes
    assert c.get("/chips/api/remove?id=boss").json()["removed"] == 1
    assert c.get("/chips/api/remove?label=nobody").json()["removed"] == 0
    c.get("/chips/api/set?label=X")
    assert c.get("/chips/api/clear").json()["removed"] == 1 and labels(c) == []


def test_a_spot_is_remembered_by_name(c, clock, mod):
    c.put("/chips/api/chips", json=["RAID", "BRB"])
    r = c.post("/chips/api/place", json={"id": "raid", "x": 80.126, "y": 150}).json()
    assert r["placed"] and r["chips"][0]["x"] == 80.13 and r["chips"][0]["y"] == 100.0
    c.put("/chips/api/chips", json=[])
    r = c.put("/chips/api/chips", json=["BRB", "Raid"]).json()["chips"]                 # back again: same spot
    assert (r[1]["x"], r[1]["y"]) == (80.13, 100.0) and r[0]["x"] is None
    assert c.get("/chips/api/set?label=later").json()["chip"]["x"] is None
    c.get("/chips/api/place?label=later&x=1&y=2")
    c.get("/chips/api/remove?label=later")
    assert c.get("/chips/api/set?label=LATER").json()["chip"]["x"] == 1.0
    r = c.put("/chips/api/chips", json=[{"label": "RAID", "x": 10, "y": 20}]).json()["chips"][0]
    assert (r["x"], r["y"]) == (10.0, 20.0)                                             # the caller's own spot wins
    r = c.get("/chips/api/place?label=RAID").json()                                     # forget it: back to the stack
    assert not r["placed"] and r["chips"][0]["x"] is None and "raid" not in mod.PLACES
    assert c.get("/chips/api/place").status_code == 400


def test_chips_and_spots_survive_a_restart(c, clock, mod):
    c.put("/chips/api/chips", json=[{"label": "A", "seconds": 5}, "B", {"label": "C", "seconds": 500}])
    c.put("/chips/api/chips", json=["B", {"label": "C", "seconds": 500}, {"label": "A", "seconds": 5}])   # slots 1, 2, 0
    c.get("/chips/api/place?label=C&x=40&y=60")
    saved = json.loads(mod.STATE_PATH.read_text(encoding="utf-8"))
    assert [x["label"] for x in saved["chips"]] == ["B", "C", "A"] and saved["places"] == {"c": [40.0, 60.0]}
    clock["now"] += 6                                                                   # A ran out while it was off
    mod.load_state()
    assert [(x["label"], x["slot"], x["x"]) for x in mod.live()] == [("B", 1, None), ("C", 2, 40.0)]
    mod.STATE_PATH.write_text("{not json", encoding="utf-8")
    mod.load_state()
    assert mod.live() == [] and mod.PLACES == {}


def test_the_default_colours_are_a_setting(c, mod):
    cfg = c.get("/chips/api/config").json()
    assert cfg["colors"] == ["#22d3ee", "#4ade80", "#a78bfa"] and cfg["visible"] is True
    r = c.post("/chips/api/config", json={"colors": ["#FF9F1C", "nope", "#abc"], "font_size": "48", "bg_style": "weird",
                                          "home_x": 250, "junk": 1}).json()["config"]
    assert r["colors"] == ["#ff9f1c", "#abc"] and r["font_size"] == 48 and r["bg_style"] == "solid" and r["home_x"] == 100.0
    assert "junk" not in r
    assert c.post("/chips/api/config", json={"colors": "#111111, #222222"}).json()["config"]["colors"] == ["#111111", "#222222"]
    assert c.post("/chips/api/config", json={"colors": []}).json()["config"]["colors"] == ["#22d3ee", "#4ade80", "#a78bfa"]
    assert json.loads(mod.CONFIG_PATH.read_text(encoding="utf-8"))["font_size"] == 48
    assert c.post("/chips/api/config", json=[1]).status_code == 400
    assert c.get("/chips/api/hide").json() == {"ok": True, "visible": False}
    assert c.get("/chips/api/status").json()["visible"] is False
    assert c.post("/chips/api/show").json()["visible"] is True


def test_the_overlay_hears_about_changes(c, clock):
    c.put("/chips/api/chips", json=["A"])
    with c.websocket_connect("/chips/ws/overlay") as ws, c.websocket_connect("/chips/ws/overlay?preview=1") as pv:
        assert ws.receive_json()["type"] == "config"
        first = ws.receive_json()
        assert first["type"] == "chips" and first["now"] == clock["now"] and [x["label"] for x in first["chips"]] == ["A"]
        pv.receive_json(), pv.receive_json()
        assert c.get("/chips/api/status").json()["overlays"] == 1                        # the panel's preview isn't counted
        c.get("/chips/api/set?label=B&seconds=30")
        assert [x["label"] for x in ws.receive_json()["chips"]] == ["A", "B"]
        c.post("/chips/api/config", json={"colors": ["#123456"]})
        assert ws.receive_json()["config"]["colors"] == ["#123456"]
    with c.websocket_connect("/chips/ws/panel") as ws:
        assert ws.receive_json()["type"] == "config" and ws.receive_json()["type"] == "chips"
        c.get("/chips/api/clear")
        assert ws.receive_json()["chips"] == []


def test_the_pages_are_served(c):
    for page in ("/chips", "/chips/overlay"):
        r = c.get(page)
        assert r.status_code == 200 and "text/html" in r.headers["content-type"]
