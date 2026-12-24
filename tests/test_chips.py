"""Chips: the list a bot pushes, one chip at a time, countdowns that end by themselves, numbers that count
up and down, permanent chips, colours, spots, the socket."""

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
    assert raid == {"id": "raid", "label": "RAID", "ends_at": clock["now"] + 252, "started_at": None,
                    "value": None, "goal": None, "prefix": "", "suffix": "", "decimals": 0,
                    "permanent": False, "hidden": False, "color": "#22d3ee",
                    "font": None, "size": None, "align": None, "width": None,
                    "x": None, "y": None, "anchor": "top-left", "slot": 0}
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


def test_a_number_counts_up_and_down(c, clock):
    r = c.get("/chips/api/set?id=tips&label=TIPS&value=0&goal=500&prefix=%24&decimals=2").json()["chip"]
    assert (r["value"], r["goal"], r["prefix"], r["suffix"], r["decimals"]) == (0.0, 500.0, "$", "", 2)
    assert c.get("/chips/api/add?id=tips&by=5.50").json()["chip"]["value"] == 5.5
    r = c.post("/chips/api/add", json={"id": "tips", "by": 0.1}).json()["chip"]
    assert (r["value"], r["goal"], r["label"], r["decimals"]) == (5.6, 500.0, "TIPS", 2)           # the rest is kept
    assert c.get("/chips/api/sub?id=tips&by=10").json()["chip"]["value"] == -4.4
    assert c.get("/chips/api/add?label=DEATHS").json()["chip"]["value"] == 1.0                     # made on the spot, by 1
    assert c.get("/chips/api/add?label=deaths").json()["chip"]["value"] == 2.0
    assert c.get("/chips/api/sub?label=Deaths").json()["chip"]["value"] == 1.0
    r = c.get("/chips/api/add?id=subs&label=SUBS&by=3&goal=50&suffix=%20subs").json()["chip"]     # set's fields work here too
    assert (r["value"], r["goal"], r["suffix"]) == (3.0, 50.0, " subs")
    assert c.get("/chips/api/add?label=BRB&by=nope").status_code == 400
    assert c.get("/chips/api/add").status_code == 400
    r = c.post("/chips/api/set", json={"id": "tips", "label": "TIP JAR", "goal": None}).json()["chip"]
    assert (r["label"], r["value"], r["goal"]) == ("TIP JAR", -4.4, None)
    assert c.post("/chips/api/set", json={"id": "tips", "value": None}).json()["chip"]["value"] is None   # a plain label again
    assert c.get("/chips/api/set?value=7").json()["chip"]["id"] == "counter"                       # nothing to name it by
    assert c.get("/chips/api/set?id=big&decimals=9&value=1.23456789").json()["chip"]["decimals"] == 4


def test_a_timer_that_counts_up(c, clock):
    r = c.get("/chips/api/set?label=LIVE&elapsed=0").json()["chip"]
    assert r["started_at"] == clock["now"] and r["ends_at"] is None
    assert c.get("/chips/api/set?label=LIVE&elapsed=90").json()["chip"]["started_at"] == clock["now"] - 90
    clock["now"] += 100_000
    assert labels(c) == ["LIVE"]                                                                   # it never runs out
    r = c.get("/chips/api/set?label=LIVE&seconds=30").json()["chip"]                               # one clock per chip
    assert r["ends_at"] == clock["now"] + 30 and r["started_at"] is None
    r = c.post("/chips/api/set", json={"label": "LIVE", "started_at": clock["now"] - 5}).json()["chip"]
    assert r["started_at"] == clock["now"] - 5 and r["ends_at"] is None
    r = c.post("/chips/api/set", json={"label": "LIVE", "color": "#fff"}).json()["chip"]
    assert r["started_at"] == clock["now"] - 5                                                     # still running
    r = c.post("/chips/api/set", json={"label": "LIVE", "ends_at": None}).json()["chip"]
    assert r["started_at"] is None and r["ends_at"] is None                                        # stopped: a plain label


def test_a_permanent_chip_stays(c, clock, mod):
    c.get("/chips/api/set?id=tips&label=TIPS&value=20&permanent=1")
    c.get("/chips/api/set?label=NEXT&seconds=10&permanent=true")
    c.get("/chips/api/set?label=BRB")
    r = c.put("/chips/api/chips", json=["RAID", {"id": "tips", "goal": 100}]).json()["chips"]      # a bot's new list
    assert [(x["label"], x["permanent"]) for x in r] == [("NEXT", True), ("RAID", False), ("TIPS", True)]
    assert (r[2]["value"], r[2]["goal"]) == (20.0, 100.0)                                          # named in the list: changed, not reset
    clock["now"] += 60
    assert labels(c) == ["NEXT", "RAID", "TIPS"]                                                   # its countdown ended; it stays
    r = c.get("/chips/api/clear").json()
    assert (r["removed"], r["kept"]) == (1, 2) and labels(c) == ["NEXT", "TIPS"]
    assert c.put("/chips/api/chips", json=[]).json()["chips"] == r["chips"]
    c.put("/chips/api/chips", json=[f"c{i}" for i in range(40)])
    assert len(labels(c)) == 24 and labels(c)[:2] == ["NEXT", "TIPS"]
    c.get("/chips/api/clear")
    mod.load_state()                                                                               # a restart
    assert [(x["label"], x["value"], x["permanent"]) for x in mod.live()] == [("NEXT", None, True), ("TIPS", 20.0, True)]
    assert c.get("/chips/api/set?label=NEXT&permanent=0").json()["chip"] is None                   # not permanent any more, and over
    assert c.get("/chips/api/remove?id=tips").json()["removed"] == 1
    c.get("/chips/api/set?label=A&permanent=1")
    assert c.get("/chips/api/clear?all=1").json()["removed"] == 1 and labels(c) == []


def test_a_hidden_chip_keeps_its_number(c, clock):
    c.get("/chips/api/set?label=DEATHS&value=4&permanent=1")
    c.get("/chips/api/set?label=BRB")
    assert c.get("/chips/api/set?label=DEATHS&hidden=1").json()["chip"]["hidden"] is True
    assert c.get("/chips/api/status").json()["chips"] == 1                                         # one on screen
    assert c.get("/chips/api/add?label=DEATHS").json()["chip"]["value"] == 5.0                     # it still counts
    r = c.post("/chips/api/set", json={"label": "DEATHS", "hidden": False}).json()["chip"]
    assert (r["hidden"], r["value"], r["permanent"]) == (False, 5.0, True)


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


def spot(c, label):
    chip = next(x for x in c.get("/chips/api/chips").json()["chips"] if x["label"] == label)
    return chip["x"], chip["y"], chip["anchor"]


def test_a_chip_goes_to_a_key_spot(c, clock, mod):
    c.put("/chips/api/chips", json=["RAID", "BRB"])
    assert spot(c, "RAID") == (None, None, "top-left")
    r = c.get("/chips/api/place?label=RAID&at=center").json()
    assert r["placed"] and r["spot"] == [50.0, 50.0, "center"] and spot(c, "RAID") == (50.0, 50.0, "center")
    # a corner keeps the panel's gap from the edge (24 px of 1920 x 1080 to start with), or the caller's own
    assert c.get("/chips/api/place?label=RAID&at=top-right").json()["spot"] == [98.75, 2.22, "top-right"]
    assert c.get("/chips/api/place?label=RAID&at=bottom-left&margin=0").json()["spot"] == [0.0, 100.0, "bottom-left"]
    assert c.post("/chips/api/config", json={"edge_margin": 96}).json()["config"]["edge_margin"] == 96
    assert c.get("/chips/api/place?label=RAID&at=bottom").json()["spot"] == [50.0, 91.11, "bottom"]
    assert c.post("/chips/api/config", json={"edge_margin": 99999}).json()["config"]["edge_margin"] == 400
    # said in other words
    for said, means in (("Top Right", "top-right"), ("centre", "center"), ("middle", "center"), ("bottom_center", "bottom"),
                        ("center-left", "left"), ("right-top", "top-right"), ("TOP", "top")):
        assert c.post("/chips/api/place", json={"label": "RAID", "at": said}).json()["spot"][2] == means, said
    for bad in ("nowhere", "top-bottom", "left-right", "top-left-right"):
        assert c.get(f"/chips/api/place?label=RAID&at={bad}").json()["error"] == "bad_spot", bad
    assert spot(c, "BRB") == (None, None, "top-left")                                   # the other chip never moved
    # the spot and what holds it come back with the chip
    c.put("/chips/api/chips", json=[])
    assert c.get("/chips/api/set?label=raid").json()["chip"]["anchor"] == "top"                # the last one sent
    mod.load_state()
    assert mod.PLACES["raid"] == [50.0, 37.04, "top"] and spot(c, "raid") == (50.0, 37.04, "top")   # the gap was 400 px by then


def test_a_chip_is_held_by_a_point(c, clock, mod):
    c.put("/chips/api/chips", json=["RAID"])
    assert c.get("/chips/api/place?label=RAID&x=50&anchor=top").json()["error"] == "no_spot_yet"
    assert c.get("/chips/api/place?label=RAID&x=30&y=40").json()["spot"] == [30.0, 40.0, "top-left"]   # as it always was
    assert c.get("/chips/api/place?label=RAID&x=50&anchor=top").json()["spot"] == [50.0, 40.0, "top"]  # one line only
    assert c.get("/chips/api/place?label=RAID&y=50").json()["spot"] == [50.0, 50.0, "top"]
    assert c.get("/chips/api/place?label=RAID&anchor=centre").json()["spot"] == [50.0, 50.0, "center"]
    assert c.get("/chips/api/place?label=RAID&x=5&y=5&anchor=sideways").json()["error"] == "bad_anchor"
    assert spot(c, "RAID") == (50.0, 50.0, "center")
    # a write that doesn't mention the spot keeps it, and what holds it
    assert c.get("/chips/api/set?label=RAID&value=3").json()["chip"]["anchor"] == "center"
    c.put("/chips/api/chips", json=[{"label": "RAID", "permanent": True}])
    c.put("/chips/api/chips", json=[{"label": "RAID"}])
    assert spot(c, "RAID") == (50.0, 50.0, "center")
    # a caller's own spot wins, and x, y alone still mean the top-left corner
    assert c.get("/chips/api/set?label=RAID&x=10&y=20").json()["chip"]["anchor"] == "top-left"
    r = c.post("/chips/api/set", json={"label": "RAID", "x": 90, "y": 90, "anchor": "bottom right"}).json()["chip"]
    assert (r["x"], r["y"], r["anchor"]) == (90.0, 90.0, "bottom-right")
    # a chip that isn't on screen can be placed too; a part of a spot then builds on the remembered one
    c.get("/chips/api/place?label=LATER&at=left")
    assert c.get("/chips/api/place?label=LATER&y=80").json()["spot"] == [1.25, 80.0, "left"]
    assert c.get("/chips/api/set?label=later").json()["chip"]["anchor"] == "left"
    r = c.get("/chips/api/place?label=later").json()
    assert not r["placed"] and r["spot"] is None and spot(c, "later") == (None, None, "top-left")


def test_spots_from_before_anchors_still_load(c, clock, mod):
    mod.STATE_PATH.write_text(json.dumps({
        "chips": [{"id": "raid", "label": "RAID", "x": 12, "y": 34, "slot": 0}, {"id": "brb", "label": "BRB"}],
        "places": {"raid": [12, 34], "brb": [70, 80], "odd": [1, 2, "upside-down"], "bad": [1]}}), encoding="utf-8")
    mod.load_state()
    assert mod.PLACES == {"raid": [12.0, 34.0, "top-left"], "brb": [70.0, 80.0, "top-left"], "odd": [1.0, 2.0, "top-left"]}
    assert spot(c, "RAID") == (12.0, 34.0, "top-left") and spot(c, "BRB") == (70.0, 80.0, "top-left")


def test_the_pages_have_the_key_spots(c, mod):
    panel, overlay = c.get("/chips").text, c.get("/chips/overlay").text
    for name in mod.ANCHORS:
        assert f"'{name}'" in panel and f"'{name}'" in overlay, name
    for bit in ('id="spot-grid"', 'id="sp-cx"', 'id="sp-cy"', 'id="sp-margin"', 'id="sp-anchor"', "at=center"):
        assert bit in panel, bit
    assert "anchor: c.anchor" in overlay


def test_chips_and_spots_survive_a_restart(c, clock, mod):
    c.put("/chips/api/chips", json=[{"label": "A", "seconds": 5}, "B", {"label": "C", "seconds": 500}])
    c.put("/chips/api/chips", json=["B", {"label": "C", "seconds": 500}, {"label": "A", "seconds": 5}])   # slots 1, 2, 0
    c.get("/chips/api/place?label=C&x=40&y=60")
    saved = json.loads(mod.STATE_PATH.read_text(encoding="utf-8"))
    assert [x["label"] for x in saved["chips"]] == ["B", "C", "A"] and saved["places"] == {"c": [40.0, 60.0, "top-left"]}
    clock["now"] += 6                                                                   # A ran out while it was off
    mod.load_state()
    assert [(x["label"], x["slot"], x["x"]) for x in mod.live()] == [("B", 1, None), ("C", 2, 40.0)]
    mod.STATE_PATH.write_text("{not json", encoding="utf-8")
    mod.load_state()
    assert mod.live() == [] and mod.PLACES == {}


def test_the_default_colours_are_a_setting(c, mod):
    cfg = c.get("/chips/api/config").json()
    assert cfg["colors"] == ["#22d3ee", "#4ade80", "#a78bfa"] and cfg["visible"] is True and cfg["goal_bar"] is True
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


def test_a_chip_has_its_own_look(c, clock, mod):
    def look(chip):
        return tuple(chip[k] for k in ("font", "size", "align", "width"))
    r = c.get("/chips/api/set?label=RAID&font=Bebas Neue&size=60&align=Centre&width=400").json()["chip"]
    assert look(r) == ("Bebas Neue", 60, "center", 400)
    assert look(c.get("/chips/api/add?label=RAID").json()["chip"]) == look(r)             # a change leaves it alone
    r2 = c.put("/chips/api/chips", json=["BRB", "RAID"]).json()["chips"]                  # so does a bot's new list
    assert look(r2[0]) == (None,) * 4 and look(r2[1]) == look(r)
    c.get("/chips/api/remove?label=RAID")
    mod.load_state()
    assert look(c.get("/chips/api/set?label=raid").json()["chip"]) == look(r)             # remembered by name
    r = c.post("/chips/api/set", json={"label": "RAID", "font": "", "size": None}).json()["chip"]
    assert look(r) == (None, None, "center", 400)                                         # empty = the shared one
    r = c.post("/chips/api/set", json={"label": "X", "font": 'A";}<b', "size": 9999, "align": "up", "width": 9999}).json()["chip"]
    assert look(r) == ("Ab", 300, None, 1920)
    c.post("/chips/api/set", json={"label": "X", "size": "", "font": "", "width": 0})
    assert "x" not in mod.LOOKS


def test_the_pages_are_served(c):
    for page in ("/chips", "/chips/overlay"):
        r = c.get(page)
        assert r.status_code == 200 and "text/html" in r.headers["content-type"]


def test_a_place_per_obs_scene(c, mod):
    """With OBS Link: in one scene a chip can sit somewhere else or not be shown; everywhere else it is as it was."""
    mod.SCENE_PLACES.clear()
    mod.LIVE_SCENE = ""
    c.get("/chips/api/set?label=RAID")
    c.get("/chips/api/set?label=BRB")
    c.get("/chips/api/place?label=RAID&x=10&y=10")
    r = c.get("/chips/api/place?label=RAID&scene=Gaming&at=bottom-right").json()
    assert r["scene"] == "Gaming" and r["placed"] and r["spot"][2] == "bottom-right"
    assert mod.PLACES["raid"] == [10.0, 10.0, "top-left"]                       # its own spot is not touched
    assert c.get("/chips/api/place?label=BRB&scene=Gaming&hide=1").json()["hidden"] is True
    by = lambda chips: {x["id"]: (x["x"], x["y"], x["hidden"]) for x in chips}
    with c.websocket_connect("/chips/ws/overlay") as ws, c.websocket_connect("/chips/ws/overlay?preview=1&scene=Gaming") as pv:
        ws.receive_json(), pv.receive_json()
        assert by(ws.receive_json()["chips"]) == {"raid": (10.0, 10.0, False), "brb": (None, None, False)}
        seen = pv.receive_json()["chips"]
        assert by(seen)["raid"][:2] == tuple(r["spot"][:2]) and by(seen)["brb"][2] is True
        assert [x.get("scene_hidden") for x in seen] == [None, True]

        import asyncio
        plugin = __import__("importlib").import_module("hexcast_plugins.chips.plugin")
        asyncio.run(plugin.scene_changed("Gaming"))                              # OBS goes to Gaming: the overlay follows
        assert by(ws.receive_json()["chips"])["raid"][:2] == tuple(r["spot"][:2])
        assert c.get("/chips/api/status").json()["scene"] == "Gaming"
        c.get("/chips/api/place?label=RAID&scene=Gaming&x=50")                   # one number: along that line, from the scene's spot
        got = by(ws.receive_json()["chips"])["raid"]
        assert got[0] == 50.0 and got[1] == r["spot"][1]
        pv.receive_json()
        c.get("/chips/api/place?label=RAID&scene=Gaming")                        # nothing: the same as every scene again
        assert by(ws.receive_json()["chips"])["raid"][:2] == (10.0, 10.0)
        asyncio.run(plugin.scene_changed("Talk"))
        assert by(ws.receive_json()["chips"])["brb"][2] is False                 # shown again outside Gaming
    assert mod.SCENE_PLACES == {"Gaming": {"brb": "hidden"}}
    with c.websocket_connect("/chips/ws/panel") as pn:                           # the tab gets the plain list and the scenes
        pn.receive_json()
        m = pn.receive_json()
        assert m["scenes"] == {"Gaming": {"brb": "hidden"}} and m["scene"] == "Talk" and by(m["chips"])["brb"][2] is False
    mod.load_state()                                                             # kept through a restart
    assert mod.SCENE_PLACES == {"Gaming": {"brb": "hidden"}}
    c.get("/chips/api/place?label=BRB&scene=Gaming")
    assert mod.SCENE_PLACES == {}
    mod.LIVE_SCENE = ""
