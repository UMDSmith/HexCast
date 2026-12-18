"""Throw: the objects, what a throw is made of, the overlay's socket and its hits, the target, and the
VTube Studio link (against a stand-in for VTube Studio)."""

import asyncio
import importlib
import json
import math
import shutil

import pytest
from fastapi.testclient import TestClient

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40
GIF = b"GIF89a" + b"\x00" * 40


@pytest.fixture
def world(real_world):
    real_world.installer.install("throw")
    real_world.host.load_all()
    assert "throw" in real_world.host.loaded, real_world.host.errors
    yield real_world
    for name in ("throw.json", "throw_vts.json"):
        (real_world.config / name).unlink(missing_ok=True)
    shutil.rmtree(real_world.config / "throw_objects", ignore_errors=True)
    shutil.rmtree(real_world.config / "throw_splats", ignore_errors=True)


@pytest.fixture
def mod(world):
    m = importlib.import_module("hexcast_plugins.throw.throw")
    m.CONFIG = m.clean_config({})
    m.RECENT.clear()
    m._HEARD.clear()
    m.BULL = None
    return m


@pytest.fixture
def c(world, mod):
    return TestClient(world.app)


def ids(c):
    return [o["id"] for o in c.get("/throw/api/objects").json()["objects"]]


def test_starter_objects_and_your_own(c):
    starters = ids(c)
    assert {"tomato", "pie", "heart"} <= set(starters)
    r = c.post("/throw/api/objects?name=My Shoe (2).PNG", content=PNG).json()
    assert r["ok"] and r["object"]["id"] == "my-shoe-2" and r["object"]["on"] and not r["object"]["starter"]
    assert ids(c)[0] == "my-shoe-2"                                    # your own come first
    assert c.get(r["object"]["url"]).content == PNG
    # the same name again replaces the picture, whatever its type
    r = c.post("/throw/api/objects?name=my-shoe-2.gif", content=GIF).json()
    assert r["object"]["kind"] == "gif" and ids(c).count("my-shoe-2") == 1
    assert c.post("/throw/api/objects?name=notes.txt", content=b"hi").status_code == 400
    assert c.post("/throw/api/objects?name=fake.png", content=GIF).status_code == 400    # not really a png
    # out of the mix, and gone
    assert c.post("/throw/api/objects/my-shoe-2", json={"on": False}).json()["object"]["on"] is False
    assert c.delete("/throw/api/objects/my-shoe-2").json()["ok"]
    assert ids(c) == starters and c.get("/throw/api/config").json()["off"] == []
    assert c.delete("/throw/api/objects/tomato").status_code == 400    # a starter is unticked, not deleted
    assert c.delete("/throw/api/objects/nope").status_code == 404


def test_a_throw_reaches_the_overlay_with_the_tabs_settings(c):
    c.post("/throw/api/config", json={"count": 7, "size": 0.6, "from": "top", "sound": "bonk"})
    with c.websocket_connect("/throw/ws/overlay") as ws:
        first = ws.receive_json()
        assert first["type"] == "target" and (first["x"], first["y"], first["mode"]) == (50.0, 32.0, "spot")
        r = c.get("/throw/api/throw").json()
        assert r["ok"] and r["count"] == 7 and r["overlays"] == 1 and "note" not in r
        t = ws.receive_json()["throw"]
        assert t["id"] == r["id"] and t["count"] == 7 and t["size"] == 0.6 and t["from"] == "top" and t["sound"] == "bonk"
        assert {x["id"] for x in t["things"]} == set(ids(c)) and t["seed"] > 0
        # a call says otherwise, and names its objects (a string or a list)
        r = c.get("/throw/api/throw?count=500&items=pie,tomato&from=left&size=1").json()
        assert r["count"] == 60 and r["objects"] == ["pie", "tomato"]
        t = ws.receive_json()["throw"]
        assert [x["id"] for x in t["things"]] == ["pie", "tomato"] and t["from"] == "left" and t["size"] == 1
        assert c.post("/throw/api/throw", json={"items": ["heart"]}).json()["objects"] == ["heart"]
        assert ws.receive_json()["throw"]["things"][0]["url"].endswith("/starter/heart.png")
        c.get("/throw/api/stop")
        assert ws.receive_json() == {"type": "stop"}
    assert c.get("/throw/api/throw?items=nope").status_code == 404
    assert c.get("/throw/api/throw?from=below").status_code == 400
    assert "note" in c.get("/throw/api/throw").json()                  # no overlay open: said, not an error


def test_rain_falls_for_a_while_and_some_objects_splat(c):
    assert {o["id"] for o in c.get("/throw/api/objects").json()["objects"] if o["splat"]} == {"tomato", "snowball", "pie"}
    assert c.post("/throw/api/objects/brick", json={"splat": True}).json()["object"]["splat"] is True
    o = c.post("/throw/api/objects/tomato", json={"splat": False}).json()["object"]
    assert o["splat"] is False and o["on"] is True                    # one switch does not touch the other
    c.post("/throw/api/config", json={"rain_count": 30, "rain_seconds": 4, "spot_radius": 200})
    with c.websocket_connect("/throw/ws/overlay") as ws:
        assert ws.receive_json()["r"] == 200.0                        # what rain can hit, around the spot
        r = c.get("/throw/api/rain").json()
        assert r["ok"] and r["mode"] == "rain" and r["count"] == 30
        t = ws.receive_json()["throw"]
        assert t["mode"] == "rain" and t["count"] == 30 and t["seconds"] == 4
        assert {x["id"]: x["splat"] for x in t["things"]}["brick"] is True and not {x["id"]: x["splat"] for x in t["things"]}["tomato"]
        assert c.get("/throw/api/throw?mode=rain&count=999&seconds=9&items=pie").json()["count"] == 150
        assert ws.receive_json()["throw"]["seconds"] == 9
        assert c.get("/throw/api/throw").json()["mode"] == "throw"     # a plain throw is still a throw
        assert ws.receive_json()["throw"]["count"] == 5
    assert c.get("/throw/api/throw?mode=hail").status_code == 400


def test_a_stream_and_a_giant(c):
    c.post("/throw/api/config", json={"stream_count": 40, "stream_seconds": 4, "giant_size": 2.0, "speed": 1.0, "force": 1.0})
    with c.websocket_connect("/throw/ws/overlay") as ws:
        ws.receive_json()
        r = c.get("/throw/api/stream").json()
        assert r["mode"] == "stream" and r["count"] == 40
        t = ws.receive_json()["throw"]
        assert t["from"] in ("left", "right") and t["interval"] == 0.1 and t["count"] == 40     # one side, for 4 s
        assert c.get("/throw/api/stream?from=right&count=500&seconds=5").json()["count"] == 150
        assert ws.receive_json()["throw"]["from"] == "right"
        r = c.get("/throw/api/giant?item=brick&count=9").json()
        assert r["mode"] == "giant" and r["count"] == 1 and r["objects"] == ["brick"]
        t = ws.receive_json()["throw"]
        assert t["size"] == 2.0 and t["speed"] == 0.45 and t["force"] == 2.5                    # big, slow, hard
        assert c.get("/throw/api/throw?mode=giant&size=3&force=1").json()["ok"]
        t = ws.receive_json()["throw"]
        assert t["size"] == 3 and t["force"] == 1


def test_a_mark_of_its_own_a_splat_sound_and_how_long_it_stays(c, mod, monkeypatch):
    played = []

    async def fake_play(name):
        played.append(name)

    monkeypatch.setattr(mod, "_play", fake_play)
    monkeypatch.setattr(mod, "HIT_SOUND_GAP", 0)
    r = c.post("/throw/api/objects/heart/splat?name=Cream Face.png", content=PNG).json()
    assert r["ok"] and r["object"]["splat"] is True and r["object"]["splat_url"].startswith("/throw/splats/heart.png")
    assert c.get(r["object"]["splat_url"]).content == PNG
    assert c.post("/throw/api/objects/nope/splat?name=a.png", content=PNG).status_code == 404
    assert c.post("/throw/api/objects/heart/splat?name=a.txt", content=b"x").status_code == 400
    c.post("/throw/api/config", json={"sound": "bonk", "splat_sound": "squish", "splat_stay": 45})
    with c.websocket_connect("/throw/ws/overlay") as ws:
        ws.receive_json()
        tid = c.get("/throw/api/throw?count=3&items=heart").json()["id"]
        t = ws.receive_json()["throw"]
        assert t["stay"] == 45 and t["things"][0]["splat_url"] == r["object"]["splat_url"] and t["splat_sound"] == "squish"
        ws.send_json({"type": "hit", "id": tid, "n": 0, "dx": 1, "dy": 0, "splat": True})
        ws.send_json({"type": "hit", "id": tid, "n": 1, "dx": 1, "dy": 0})
        c.get("/throw/api/wipe")
        assert ws.receive_json() == {"type": "wipe"}
    assert played == ["squish", "bonk"]                               # a splat has its own sound, a bounce the hit's
    assert c.delete("/throw/api/objects/heart/splat").json()["ok"]
    heart = next(o for o in c.get("/throw/api/objects").json()["objects"] if o["id"] == "heart")
    assert heart["splat_url"] == "" and heart["splat"] is True        # back to the drawn mark; it still splats


def test_an_object_has_a_size_and_a_hit_sound_of_its_own(c, mod, monkeypatch):
    played = []

    async def fake_play(name):
        played.append(name)

    monkeypatch.setattr(mod, "_play", fake_play)
    monkeypatch.setattr(mod, "HIT_SOUND_GAP", 0)
    brick = next(o for o in c.get("/throw/api/objects").json()["objects"] if o["id"] == "brick")
    assert brick["scale"] == 1.0 and brick["sound"] == ""                 # out of the box: as the others
    o = c.post("/throw/api/objects/brick", json={"scale": 2.5, "sound": "clonk"}).json()["object"]
    assert (o["scale"], o["sound"], o["on"], o["splat"]) == (2.5, "clonk", True, False)
    assert c.post("/throw/api/objects/pie", json={"scale": 99}).json()["object"]["scale"] == 4.0      # kept in range
    assert c.post("/throw/api/objects/pie?scale=0.5").json()["object"]["scale"] == 0.5
    assert c.post("/throw/api/objects/nope", json={"scale": 2}).status_code == 404
    cfg = c.get("/throw/api/config").json()
    assert cfg["scales"] == {"brick": 2.5, "pie": 0.5} and cfg["sounds"] == {"brick": "clonk"}
    assert mod.load_config()["scales"] == {"brick": 2.5, "pie": 0.5}      # and it is on disk
    c.post("/throw/api/config", json={"sound": "bonk", "splat_sound": "squish"})
    with c.websocket_connect("/throw/ws/overlay") as ws:
        ws.receive_json()
        tid = c.get("/throw/api/throw?count=4&items=brick,pie,heart").json()["id"]
        t = ws.receive_json()["throw"]
        by = {x["id"]: x for x in t["things"]}
        assert (by["brick"]["scale"], by["brick"]["sound"]) == (2.5, "clonk")
        assert (by["pie"]["scale"], by["pie"]["sound"], by["heart"]["scale"]) == (0.5, "", 1.0)
        assert t["size"] == 0.4                                           # the throw's size is the tab's: each thing scales it
        ws.send_json({"type": "hit", "id": tid, "n": 0, "thing": "brick"})
        ws.send_json({"type": "hit", "id": tid, "n": 1, "thing": "pie", "splat": True})
        ws.send_json({"type": "hit", "id": tid, "n": 2, "thing": "heart"})
        ws.send_json({"type": "hit", "id": tid, "n": 3, "thing": "tomato"})      # (not one of this throw's: the usual sound)
        c.get("/throw/api/status")
        # a sound in the call does not take an object's own away
        tid = c.get("/throw/api/throw?items=brick&sound=thud").json()["id"]
        ws.receive_json()
        ws.send_json({"type": "hit", "id": tid, "n": 0, "thing": "brick"})
        c.get("/throw/api/status")
    assert played == ["clonk", "squish", "bonk", "bonk", "clonk"]
    # back to "as the others": nothing is kept for it
    o = c.post("/throw/api/objects/brick", json={"scale": 1, "sound": ""}).json()["object"]
    assert (o["scale"], o["sound"]) == (1.0, "")
    assert c.get("/throw/api/config").json()["scales"] == {"pie": 0.5} and c.get("/throw/api/config").json()["sounds"] == {}
    # one of your own that is deleted takes its size and sound along
    c.post("/throw/api/objects?name=anvil.png", content=PNG)
    c.post("/throw/api/objects/anvil", json={"scale": 3, "sound": "clang"})
    c.delete("/throw/api/objects/anvil")
    cfg = c.get("/throw/api/config").json()
    assert "anvil" not in cfg["scales"] and "anvil" not in cfg["sounds"]


def test_a_drop_falls_at_each_objects_own_pace_and_a_landing_nudges(c, mod, monkeypatch):
    played, knocks = [], []

    async def fake_play(name):
        played.append(name)

    monkeypatch.setattr(mod, "_play", fake_play)
    monkeypatch.setattr(mod, "HIT_SOUND_GAP", 0)
    monkeypatch.setattr(mod.VTS, "knock", lambda x, y, force, flinch: knocks.append((round(force, 3), flinch)))
    falls = {o["id"]: o["fall"] for o in c.get("/throw/api/objects").json()["objects"]}
    assert (falls["feather"], falls["brick"], falls["tomato"]) == (0.25, 2.2, 1.0)  # a feather drifts, a brick drops
    assert c.post("/throw/api/objects/pie", json={"fall": 99}).json()["object"]["fall"] == 4.0
    assert c.post("/throw/api/objects/brick", json={"fall": 1}).json()["object"]["fall"] == 1.0
    assert "brick" not in c.get("/throw/api/config").json()["falls"]             # 1 = as fast as the drop
    c.post("/throw/api/objects/brick", json={"fall": 2.2})
    c.post("/throw/api/config", json={"drop_count": 8, "drop_seconds": 2, "drop_speed": 1.5, "sound": "bonk",
                                      "splat_sound": "squish", "force": 1})
    with c.websocket_connect("/throw/ws/overlay") as ws:
        ws.receive_json()
        r = c.get("/throw/api/drop?items=feather,brick,tomato&target=vts").json()
        assert r["ok"] and r["mode"] == "drop" and r["count"] == 8
        t = ws.receive_json()["throw"]
        assert (t["from"], t["seconds"], t["speed"], t["count"]) == ("top", 2, 1.5, 8)
        assert {x["id"]: x["fall"] for x in t["things"]} == {"feather": 0.25, "brick": 2.2, "tomato": 1.0}
        for n, thing in enumerate(("brick", "feather", "tomato")):        # each lands once; a tomato does not splat here
            ws.send_json({"type": "hit", "id": t["id"], "n": n, "dx": 0, "dy": 1, "thing": thing, "splat": True})
        ws.send_json({"type": "hit", "id": t["id"], "n": 0, "dx": 0, "dy": 1, "thing": "brick"})
        c.get("/throw/api/status")
        r = c.get("/throw/api/throw?mode=drop&count=500&seconds=9&speed=0.5&items=pie").json()
        assert r["count"] == 150
        t = ws.receive_json()["throw"]
        assert (t["seconds"], t["speed"]) == (9, 0.5)
    assert knocks == [(0.88, False), (0.1, False), (0.4, False)]            # a brick nudges more than a feather; no blink
    assert played == ["bonk", "bonk", "bonk"]
    mod.BULL = {"id": "b", "ends_at": mod.time.time() + 60, "seconds": 60, "hits": 0, "thrown": 0, "by": {}, "spread": 300}
    try:
        assert "aim" not in mod.build_throw({"mode": "drop"})              # a drop is not aimed in a bullseye round
    finally:
        mod.BULL = None


def test_each_event_has_its_own_objects(c):
    every = set(ids(c))
    c.post("/throw/api/objects?name=anvil.png", content=PNG)
    c.post("/throw/api/config", json={"rain_items": ["snowball"], "drop_items": ["feather", "anvil"], "giant_items": ["brick"],
                                      "stream_items": ["nope"]})
    assert c.get("/throw/api/rain").json()["objects"] == ["snowball"]
    assert c.get("/throw/api/drop").json()["objects"] == ["anvil", "feather"]
    assert c.get("/throw/api/giant").json()["objects"] == ["brick"]
    assert set(c.get("/throw/api/throw").json()["objects"]) == every | {"anvil"}     # no objects of its own: the mix
    assert set(c.get("/throw/api/stream").json()["objects"]) == every | {"anvil"}    # (its own are gone: the mix)
    assert c.get("/throw/api/rain?items=pie").json()["objects"] == ["pie"]           # a call that names some: those
    c.delete("/throw/api/objects/anvil")                                             # deleted: off the event's list too
    assert c.get("/throw/api/config").json()["drop_items"] == ["feather"]
    assert c.get("/throw/api/drop").json()["objects"] == ["feather"]


def test_groups_are_named_sets_of_objects_that_rows_and_calls_throw_from(c, mod):
    every = set(ids(c))
    assert c.get("/throw/api/groups").json()["groups"] == [
        {"id": "mix", "name": "the mix", "items": ids(c), "builtin": True, "call": "mix"}]     # the ticked ones
    r = c.post("/throw/api/groups", json={"name": "Soft things!", "items": ["feather", "heart", "Rubber Duck"]}).json()
    assert r["group"] == {"id": "soft-things", "name": "Soft things!", "items": ["feather", "heart", "rubber-duck"],
                          "builtin": False, "call": "soft-things"}
    assert c.post("/throw/api/groups", json={"name": "soft things"}).json()["group"]["id"] == "soft-things-2"
    assert c.post("/throw/api/groups", json={"name": "Mix"}).json()["group"]["id"] == "mix-2"       # (the mix is built in)
    assert c.post("/throw/api/groups", json={"name": "x", "items": ["shoe"]}).status_code == 404
    c.post("/throw/api/groups", json={"name": "Food", "items": ["tomato", "pie"]})
    # a call names groups with an @ (or group=), objects with them; each object once
    assert c.get("/throw/api/throw?items=@food,brick,pie").json()["objects"] == ["brick", "pie", "tomato"]
    assert c.post("/throw/api/throw", json={"items": ["@food"], "count": 2}).json()["objects"] == ["pie", "tomato"]
    assert c.get("/throw/api/drop?group=soft-things").json()["objects"] == ["feather", "heart", "rubber-duck"]
    assert set(c.get("/throw/api/throw?items=@mix").json()["objects"]) == every
    r = c.get("/throw/api/throw?items=@soft-things-2")                      # an empty group: nothing to throw, said so
    assert r.status_code == 404 and "@soft-things-2" in r.json()["error"]
    r = c.get("/throw/api/throw?items=@nope")
    assert r.status_code == 404 and "@food" in r.json()["groups"]
    # an event's own objects can be a group: it follows the group
    c.post("/throw/api/config", json={"rain_items": ["@food"], "drop_items": ["@food", "brick"]})
    assert c.get("/throw/api/rain").json()["objects"] == ["pie", "tomato"]
    c.post("/throw/api/groups/food", json={"add": "snowball"})
    c.post("/throw/api/groups/food", json={"remove": "pie"})
    assert c.get("/throw/api/rain").json()["objects"] == ["snowball", "tomato"]
    assert c.get("/throw/api/drop").json()["objects"] == ["brick", "snowball", "tomato"]
    # renamed: called by its new name, and by its id still (rows and redeems keep the id)
    g = c.post("/throw/api/groups/food", json={"name": "Snacks"}).json()["group"]
    assert (g["id"], g["call"], g["name"]) == ("food", "snacks", "Snacks")
    assert c.get("/throw/api/throw?items=@snacks").json()["objects"] == c.get("/throw/api/throw?items=@food").json()["objects"]
    assert c.post("/throw/api/groups/snacks", json={"items": ["pie"]}).json()["group"]["items"] == ["pie"]
    assert c.post("/throw/api/groups/food", json={"items": ["shoe"]}).status_code == 404
    # the mix is the ticks: not changed or deleted here
    assert c.post("/throw/api/groups/mix", json={"items": []}).status_code == 400
    assert c.delete("/throw/api/groups/mix").status_code == 400
    assert c.post("/throw/api/groups/nope", json={"name": "x"}).status_code == 404
    # an object deleted: out of every group
    c.post("/throw/api/objects?name=anvil.png", content=PNG)
    c.post("/throw/api/groups/soft-things", json={"add": "anvil"})
    c.delete("/throw/api/objects/anvil")
    assert c.get("/throw/api/config").json()["groups"][0]["items"] == ["feather", "heart", "rubber-duck"]
    # a group deleted: off every event too, which goes back to what else it names (or the mix)
    assert c.delete("/throw/api/groups/food").json()["ok"]
    cfg = c.get("/throw/api/config").json()
    assert cfg["rain_items"] == [] and cfg["drop_items"] == ["brick"]
    assert set(c.get("/throw/api/rain").json()["objects"]) == every
    assert [g["id"] for g in c.get("/throw/api/objects").json()["groups"]] == ["mix", "soft-things", "soft-things-2", "mix-2"]
    # saved settings are cleaned: no id twice, never `mix`, objects once each
    assert mod.clean_config({"groups": [{"name": "A", "items": ["pie", "pie"]}, {"id": "a", "name": "again"},
                                        {"id": "mix", "name": "M"}, "junk", {"name": ""}]})["groups"] == [
        {"id": "a", "name": "A", "items": ["pie"]}]


def test_a_bullseye_round_counts_only_what_lands(c, mod, monkeypatch):
    clock = {"now": 1_800_000_000.0}
    monkeypatch.setattr(mod.time, "time", lambda: clock["now"])
    c.post("/throw/api/config", json={"bullseye_seconds": 30, "bullseye_spread": 300, "spot_radius": 100})
    with c.websocket_connect("/throw/ws/overlay") as ws:
        ws.receive_json()
        r = c.get("/throw/api/bullseye").json()
        assert r["ok"] and r["on"] and r["ends_at"] == clock["now"] + 30 and r["hits"] == 0
        b = ws.receive_json()
        assert b["type"] == "bullseye" and b["on"] and b["now"] == clock["now"]
        r = c.get("/throw/api/throw?count=20&user=Ana").json()
        assert r["bullseye"] is True
        t = ws.receive_json()["throw"]
        assert len(t["aim"]) == 20 and all((x * x + y * y) ** 0.5 <= 300.1 for x, y in t["aim"])
        assert any((x * x + y * y) ** 0.5 > 100 for x, y in t["aim"])     # some of them are off the streamer
        assert ws.receive_json()["thrown"] == 20
        tid = t["id"]
        ws.send_json({"type": "hit", "id": tid, "n": 0})
        ws.send_json({"type": "hit", "id": tid, "n": 0})                  # the same thing twice: once
        ws.send_json({"type": "hit", "id": tid, "n": 3})
        tid2 = c.get("/throw/api/throw?count=1&user=Bo").json()["id"]
        ws.send_json({"type": "hit", "id": tid2, "n": 0})
        s = c.get("/throw/api/status").json()["bullseye"]
        assert (s["hits"], s["thrown"], s["best"], s["scores"]) == (3, 21, {"user": "Ana", "hits": 2}, {"Ana": 2, "Bo": 1})
        assert "aim" not in mod.build_throw({"mode": "rain"}) and c.get("/throw/api/rain").json().get("bullseye") is None
        clock["now"] += 31                                                # the round is over: a throw is a throw again
        assert c.get("/throw/api/status").json()["bullseye"]["on"] is False
        assert "bullseye" not in c.get("/throw/api/throw").json()
        assert c.get("/throw/api/bullseye/stop").json()["hits"] == 3      # the last score is kept
    c.post("/throw/api/config", json={"target": "avatar"})
    assert c.get("/throw/api/bullseye").status_code == 409
    mod.BULL = None


def test_only_ticked_objects_are_in_the_mix(c):
    for oid in ids(c):
        c.post(f"/throw/api/objects/{oid}", json={"on": oid == "pie"})
    assert c.get("/throw/api/throw").json()["objects"] == ["pie"]
    assert c.get("/throw/api/throw?item=brick").json()["objects"] == ["brick"]    # named: ticked or not
    c.post("/throw/api/objects/pie", json={"on": False})
    r = c.get("/throw/api/throw")
    assert r.status_code == 404 and "nothing to throw" in r.json()["error"]
    assert c.get("/throw/api/status").json()["objects"] == 0


def test_a_hit_plays_the_sound_once(c, mod, monkeypatch):
    played = []

    async def fake_play(name):
        played.append(name)

    monkeypatch.setattr(mod, "_play", fake_play)
    monkeypatch.setattr(mod, "HIT_SOUND_GAP", 0)
    with c.websocket_connect("/throw/ws/overlay") as a, c.websocket_connect("/throw/ws/overlay?preview=1") as b:
        a.receive_json(), b.receive_json()
        assert c.get("/throw/api/status").json()["overlays"] == 1      # the tab's preview is not an OBS source
        tid = c.get("/throw/api/throw?count=2&sound=bonk").json()["id"]
        a.receive_json(), b.receive_json()
        for ws in (a, b):                                              # both pages saw both things land
            ws.send_json({"type": "hit", "id": tid, "n": 0, "dx": 1, "dy": 0})
            ws.send_json({"type": "hit", "id": tid, "n": 1, "dx": 1, "dy": 0})
        a.send_json({"type": "hit", "id": "unknown", "n": 0})
        c.get("/throw/api/status")                                     # (lets the socket handlers run)
    assert played == ["bonk", "bonk"]


def test_the_target_is_placed_and_shown(c):
    with c.websocket_connect("/throw/ws/overlay") as ws:
        ws.receive_json()
        r = c.get("/throw/api/target?x=25&y=140").json()
        assert (r["x"], r["y"]) == (25.0, 100.0)
        assert ws.receive_json()["x"] == 25.0
        c.post("/throw/api/aim", json={"on": True})
        assert ws.receive_json()["aim"] is True
    assert c.get("/throw/api/target?x=nope").status_code == 400
    cfg = c.get("/throw/api/config").json()
    assert (cfg["spot_x"], cfg["spot_y"]) == (25.0, 100.0)


def test_settings_are_kept_in_range(c):
    cfg = c.post("/throw/api/config", json={"count": 999, "size": -3, "from": "below", "target": "moon",
                                            "vts_host": "bad host!", "junk": 1}).json()["config"]
    assert cfg["count"] == 60 and cfg["size"] == 0.03 and cfg["from"] == "sides" and cfg["target"] == "spot"
    assert cfg["vts_host"] == "localhost" and "junk" not in cfg


def test_without_the_avatars_plugin_the_avatar_target_says_so(c):
    c.post("/throw/api/config", json={"target": "avatar"})
    r = c.get("/throw/api/throw")
    assert r.status_code == 409 and "Avatars plugin is not installed" in r.json()["error"]


def test_a_hexcast_avatar_gets_the_objects_on_its_own_overlay(world, mod):
    world.installer.install("avatar")
    world.host.load_all()
    assert "avatar" in world.host.loaded, world.host.errors
    c = TestClient(world.app)
    try:
        c.post("/throw/api/config", json={"target": "avatar", "size": 0.7})
        r = c.get("/throw/api/throw")
        assert r.status_code == 409 and "no avatars yet" in r.json()["error"]
        c.post("/avatar/api/avatars", json={"name": "main"})
        c.post("/avatar/api/avatars", json={"name": "pet"})
        with c.websocket_connect("/avatar/ws/render") as ws:
            ws.receive_json()
            r = c.get("/throw/api/throw?count=4&items=pie").json()
            assert r["ok"] and r["avatar"] == "main" and r["count"] == 4 and "overlays" not in r
            msg = ws.receive_json()
            assert msg["cmd"] == "throw" and msg["avatar"] == "main" and msg["count"] == 4 and msg["size"] == 0.7
            assert [t["url"] for t in msg["things"].values()] == ["/plugins/throw/static/starter/pie.png"]
            assert msg["things"]["~0"]["splat"] is True and msg["stay"] == 3 and msg["splat_sound"] == ""   # a pie splats there too
            c.post("/throw/api/objects/pie/splat?name=cream.png", content=PNG)
            c.post("/throw/api/config", json={"splat_stay": 30, "splat_sound": "squish"})
            c.get("/throw/api/throw?items=pie,brick")
            msg = ws.receive_json()
            pie, brick = msg["things"]["~0"], msg["things"]["~1"]
            assert pie["mark"].startswith("/throw/splats/pie.png") and "splat" not in brick
            assert msg["stay"] == 30 and msg["splat_sound"] == "squish"
            assert "scale" not in brick and "sound" not in brick       # nothing of its own: nothing sent
            c.post("/throw/api/objects/brick", json={"scale": 2, "sound": "clonk"})
            c.get("/throw/api/throw?items=brick")                      # its own size and sound go to the avatar's overlay
            brick = ws.receive_json()["things"]["~0"]
            assert (brick["scale"], brick["sound"]) == (2, "clonk")
            c.post("/throw/api/objects/brick", json={"scale": 1, "sound": ""})
            r = c.get("/throw/api/drop?count=90&items=feather&seconds=4").json()   # a drop on the avatar's own overlay
            assert r["count"] == 60 and r["mode"] == "drop"
            msg = ws.receive_json()
            assert (msg["mode"], msg["seconds"], msg["count"]) == ("drop", 4, 60) and msg["things"]["~0"]["fall"] == 0.25
            c.get("/throw/api/wipe")                                   # the marks come off the avatar's own overlay
            msg = ws.receive_json()
            assert msg["cmd"] == "throw" and msg["clear"] == "marks" and msg["avatar"] == "main"
            c.get("/throw/api/stop")
            assert ws.receive_json()["clear"] == "all"
            c.delete("/throw/api/objects/pie/splat")
            assert c.get("/throw/api/throw?avatar=pet").json()["avatar"] == "pet"
            assert ws.receive_json()["avatar"] == "pet"
            r = c.get("/throw/api/rain?count=100&seconds=6").json()   # an avatar's overlay only knows a throw: from above
            assert r["count"] == 60 and "from above" in r["note"]
            msg = ws.receive_json()
            assert msg["from"] == "top" and msg["count"] == 60 and msg["interval"] == 0.1
        assert c.get("/throw/api/throw?avatar=nobody").status_code == 404
    finally:
        for name in ("main", "pet"):
            c.delete(f"/avatar/api/avatars/{name}")


# ---- VTube Studio

class FakeVTS:
    """What VTube Studio does on its socket, as far as the plugin goes."""

    def __init__(self, allow=True, token="tok-1"):
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.sent: list[dict] = []
        self.allow, self.token = allow, token

    async def send(self, raw):
        msg = json.loads(raw)
        self.sent.append(msg)
        kind, data = msg["messageType"], msg.get("data") or {}
        if kind == "AuthenticationRequest":
            self.answer(msg, "AuthenticationResponse", {"authenticated": data.get("authenticationToken") == self.token})
        elif kind == "AuthenticationTokenRequest":
            if self.allow:
                self.answer(msg, "AuthenticationTokenResponse", {"authenticationToken": self.token})
            else:
                self.answer(msg, "APIError", {"errorID": 50, "message": "User has denied API access for your plugin."})
        elif kind == "EventSubscriptionRequest":
            self.answer(msg, "EventSubscriptionResponse", {"subscribedEventCount": 1})

    def answer(self, msg, kind, data):
        self.inbox.put_nowait(json.dumps({"requestID": msg["requestID"], "messageType": kind, "data": data}))

    def event(self, kind, data):
        self.inbox.put_nowait(json.dumps({"requestID": "", "messageType": kind, "data": data}))

    def __aiter__(self):
        return self

    async def __anext__(self):
        raw = await self.inbox.get()
        if raw is None:
            raise StopAsyncIteration
        return raw


@pytest.fixture
def vts(mod):
    return importlib.import_module("hexcast_plugins.throw.vts")


def test_vts_outline_box_and_head(vts):
    # VTube Studio: -1..1, y up. A model filling the middle half of the window:
    hull = [{"x": -0.5, "y": 0.5}, {"x": 0.5, "y": 0.5}, {"x": 0.5, "y": -1.0}, {"x": -0.5, "y": -1.0}]
    box = vts.hull_box(hull)
    assert box == (25.0, 25.0, 75.0, 100.0)
    assert vts.point_in(box, 0.5, 0.2) == (50.0, 40.0)                 # half-way across, a fifth down: the head
    assert vts.uv_of(box, 50.0, 40.0) == pytest.approx((0.5, 0.2))
    assert vts.hull_box([{"x": 0, "y": 0}]) is None and vts.hull_box("junk") is None
    # the outline itself, in order round it (VTube Studio's points come in any order), in percent of the screen
    pts = vts.hull_points([hull[2], hull[0], hull[3], hull[1]])
    assert sorted(map(tuple, pts)) == [(25.0, 25.0), (25.0, 100.0), (75.0, 25.0), (75.0, 100.0)]
    turns = [(b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]) for a, b, c in zip(pts, pts[1:] + pts[:1], pts[2:] + pts[:2])]
    assert all(x > 0 for x in turns) or all(x < 0 for x in turns)       # one way round: a convex outline
    many = [{"x": math.cos(k / 100 * 6.283), "y": math.sin(k / 100 * 6.283)} for k in range(100)]
    assert len(vts.hull_points(many)) == vts.MAX_HULL and vts.hull_points("junk") == []


def test_vts_knock_turns_the_head_the_way_the_thing_flew(vts):
    k = {"t0": 0.0, "x": 1.0, "y": 0.0, "a": 1.0, "flinch": True}
    v = vts.knock_values([k], 0.01)
    assert v["FaceAngleX"] > 10 and v["FaceAngleZ"] < 0 and v["EyeOpenLeft"] == -1.0
    assert vts.knock_values([{**k, "x": -1.0}], 0.01)["FaceAngleX"] < -10
    late = vts.knock_values([k], 0.7)
    assert abs(late["FaceAngleX"]) < 1 and "EyeOpenLeft" not in late   # rung out, eyes open again
    assert abs(vts.knock_values([k] * 10, 0.01)["FaceAngleX"]) <= 30   # a pile of hits stays inside the range


def test_vts_signs_in_follows_the_model_and_knocks(vts, tmp_path):
    seen = []

    async def go():
        link = vts.Link(tmp_path / "token.json", seen.append)
        fake = FakeVTS()
        task = asyncio.create_task(link.session(fake))
        for _ in range(50):
            await asyncio.sleep(0)
            if link.state == vts.CONNECTED:
                break
        assert link.state == vts.CONNECTED
        kinds = [m["messageType"] for m in fake.sent]
        assert kinds[0] == "AuthenticationTokenRequest" and kinds[1] == "AuthenticationRequest"   # no token yet: asked
        assert json.loads((tmp_path / "token.json").read_text())["token"] == "tok-1"
        assert [m["data"]["eventName"] for m in fake.sent[2:]] == ["ModelOutlineEvent", "ModelLoadedEvent", "ModelMovedEvent"]

        fake.event("ModelOutlineEvent", {"modelName": "Hiyori", "convexHull": [
            {"x": -0.5, "y": 0.5}, {"x": 0.5, "y": 0.5}, {"x": 0.5, "y": -1.0}, {"x": -0.5, "y": -1.0}]})
        for _ in range(5):
            await asyncio.sleep(0)
        assert link.box == (25.0, 25.0, 75.0, 100.0) and link.model == "Hiyori" and "box" in seen

        link.knock(1.0, 0.0, 1.0, True)
        await asyncio.sleep(0.08)
        inject = [m for m in fake.sent if m["messageType"] == "InjectParameterDataRequest"]
        assert inject and inject[0]["data"]["mode"] == "add"
        assert {p["id"] for p in inject[0]["data"]["parameterValues"]} >= {"FaceAngleX", "FaceAngleY", "FaceAngleZ", "EyeOpenLeft"}

        fake.event("ModelLoadedEvent", {"modelLoaded": False})
        for _ in range(5):
            await asyncio.sleep(0)
        assert link.box is None
        fake.inbox.put_nowait(None)                                    # VTube Studio closes
        await task
        if link.pump:
            link.pump.cancel()

    asyncio.run(go())


def test_vts_uses_its_token_next_time_and_a_deny_is_a_deny(vts, tmp_path):
    async def go():
        (tmp_path / "token.json").write_text(json.dumps({"token": "tok-1"}))
        link = vts.Link(tmp_path / "token.json", lambda what: None)
        fake = FakeVTS()
        task = asyncio.create_task(link.session(fake))
        for _ in range(50):
            await asyncio.sleep(0)
        assert link.state == vts.CONNECTED
        assert [m["messageType"] for m in fake.sent][:2] == ["AuthenticationRequest", "EventSubscriptionRequest"]
        fake.inbox.put_nowait(None)
        await task

        (tmp_path / "token.json").unlink()
        link = vts.Link(tmp_path / "token.json", lambda what: None)
        with pytest.raises(vts.Refused) as exc:
            await link.session(FakeVTS(allow=False))
        assert exc.value.code == 50 and not (tmp_path / "token.json").exists()

    asyncio.run(go())


def test_on_a_vts_model_the_target_follows_the_outline(c, mod, vts, monkeypatch):
    monkeypatch.setattr(mod, "sync_vts", lambda: None)                 # (no real connection in a test)
    c.post("/throw/api/config", json={"target": "vts"})
    assert c.get("/throw/api/target?x=10&y=10").status_code == 409     # no model yet
    mod.VTS.box = (25.0, 25.0, 75.0, 100.0)
    try:
        s = c.get("/throw/api/status").json()
        assert s["at"] == {"x": 50.0, "y": 40.0}
        c.get("/throw/api/target?x=50&y=62.5")                         # dragged to the middle of the model
        cfg = c.get("/throw/api/config").json()
        assert (cfg["vts_u"], cfg["vts_v"]) == (0.5, 0.5)
        assert mod.hit_radius() == 192.0                               # a fifth of the model's width (50 % of 1920 px)
        mod.VTS.box = (0.0, 0.0, 50.0, 100.0)                          # the model moved: so does the target
        assert c.get("/throw/api/status").json()["at"] == {"x": 25.0, "y": 50.0}
        mod.VTS._hull = [[0.0, 0.0], [50.0, 0.0], [50.0, 100.0], [0.0, 100.0]]
        assert mod.target_msg()["hull"] == mod.VTS._hull                   # the outline a drop lands on
        c.post("/throw/api/config", json={"target": "spot"})
        assert mod.target_msg()["hull"] == []                             # a spot: its circle
    finally:
        mod.VTS.box = None
        mod.VTS._hull = []
