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


# ---------------------------------------------------------------- a media cue can hide the countdown while its clip plays

def test_the_manifest_version_was_bumped():
    import json
    from pathlib import Path
    manifest = json.loads((Path(__file__).resolve().parent.parent / "catalog" / "countdown" / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["version"] == "1.2.1"


def test_a_cue_keeps_its_hide_tick_box(world, cd):
    assert cd._norm_cue({"name": "intro"})["hide"] is False                                   # cues from before: they hide nothing
    c = TestClient(world.app)
    r = c.post("/countdown/api/config", json={"media_cues": [{"kind": "video", "name": "intro", "hide": True},
                                                              {"kind": "audio", "name": "beep"}]}).json()
    assert [q["hide"] for q in r["config"]["media_cues"]] == [True, False]
    assert [q["hide"] for q in cd.load_config()["media_cues"]] == [True, False]


@pytest.fixture
def played(cd, monkeypatch):
    """The soundboard is faked: what it is asked to play, what it answers, how long each clip is; and every timer
    message the overlays would get."""
    out = {"answer": True, "says": None, "length": 0.4, "played": [], "sent": []}

    async def fire(kind, name):
        out["played"].append((kind, name))
        return out["answer"], out["says"]

    async def length(kind, name):
        return out["length"]

    async def broadcast():
        out["sent"].append(cd.timer_snapshot()["cue_hidden"])

    monkeypatch.setattr(cd, "_fire_media_clip", fire)
    monkeypatch.setattr(cd, "_clip_play_seconds", length)
    monkeypatch.setattr(cd.HUB, "broadcast_timer", broadcast)
    yield out
    cd.show_timer()


def test_a_hiding_cue_hides_the_numbers_while_its_clip_plays(cd, played):
    async def main():
        await cd._cue_runner(0, "video", "intro", 0, hide=True, length=None)     # a "start at" cue: its length is read now
        assert cd.cue_hidden() and cd.timer_snapshot()["cue_hidden"] is True
        await asyncio.sleep(0.25)
        assert cd.cue_hidden()
        await asyncio.sleep(0.3)                                                    # 0.4 s clip: over
        assert not cd.cue_hidden()
        await cd._cue_runner(1, "audio", "beep", 0, hide=False, length=5)           # a cue without the tick: nothing hidden
        assert not cd.cue_hidden()

    cd.TIMER.update(running=True, ends_at=1e12)
    cd.MEDIA_FIRED.clear()
    try:
        asyncio.run(main())
    finally:
        cd.TIMER.update(running=False, ends_at=None)
    assert played["played"] == [("video", "intro"), ("audio", "beep")]
    assert played["sent"] == [True, False]                                          # told once when hidden, once when shown


def test_overlapping_cues_show_the_numbers_after_the_last_one(cd, played):
    async def main():
        await cd._cue_runner(0, "video", "long", 0, hide=True, length=0.6)
        await cd._cue_runner(1, "video", "short", 0, hide=True, length=0.2)        # inside the first one: changes nothing
        await asyncio.sleep(0.35)
        assert cd.cue_hidden()
        await asyncio.sleep(0.4)
        assert not cd.cue_hidden()

    cd.TIMER.update(running=True, ends_at=1e12)
    cd.MEDIA_FIRED.clear()
    try:
        asyncio.run(main())
    finally:
        cd.TIMER.update(running=False, ends_at=None)
    assert played["sent"] == [True, False]


def test_a_clip_that_did_not_play_hides_nothing_and_an_unknown_length_waits_for_a_reset(world, cd, played):
    async def main():
        played["answer"] = False                                                    # not in the library, or on its cooldown
        await cd._cue_runner(0, "video", "missing", 0, hide=True, length=3)
        assert not cd.cue_hidden()
        played["answer"], played["length"] = True, None                             # a clip whose length cannot be read
        await cd._cue_runner(1, "video", "odd", 0, hide=True)
        assert cd.cue_hidden() and cd.CUE_HIDE["until"] == float("inf")

    cd.TIMER.update(running=True, ends_at=1e12)
    cd.MEDIA_FIRED.clear()
    try:
        asyncio.run(main())
    finally:
        cd.TIMER.update(running=False, ends_at=None)
    c = TestClient(world.app)
    with c.websocket_connect("/countdown/ws/overlay") as ws:                         # an overlay that connects now hides them too
        assert ws.receive_json()["type"] == "config" and ws.receive_json()["cue_hidden"] is True
    assert c.post("/countdown/api/timer", json={"action": "pause"}).json()["timer"]["cue_hidden"] is True   # the clip plays on
    assert c.post("/countdown/api/timer", json={"action": "reset"}).json()["timer"]["cue_hidden"] is False


def test_starting_again_shows_the_numbers(world, cd, played):
    async def main():
        await cd._hide_timer_for(None)

    asyncio.run(main())
    c = TestClient(world.app)
    r = c.post("/countdown/api/timer", json={"action": "start", "seconds": 60}).json()
    assert r["timer"]["cue_hidden"] is False and r["timer"]["running"] is True
    c.post("/countdown/api/timer", json={"action": "reset"})


def test_the_overlay_and_the_tab_know_about_hiding():
    from pathlib import Path
    static = Path(__file__).resolve().parent.parent / "catalog" / "countdown" / "static"
    ov = (static / "countdown_overlay.html").read_text(encoding="utf-8")
    assert "#box.cue-hidden{ opacity:0; }" in ov and "T.cueHidden = !!m.cue_hidden;" in ov
    panel = (static / "countdown_panel.html").read_text(encoding="utf-8")
    assert 'class="c-hide"> Hide countdown timer while it plays' in panel and "hide:    row.querySelector('.c-hide').checked" in panel


def test_the_length_the_soundboard_answers_comes_first(cd, played):
    async def main():
        played["says"] = 0.2                                                        # the soundboard played it for 0.2 s
        await cd._cue_runner(0, "video", "intro", 0, hide=True, length=9)
        assert cd.cue_hidden()
        await asyncio.sleep(0.3)
        assert not cd.cue_hidden()

    cd.TIMER.update(running=True, ends_at=1e12)
    cd.MEDIA_FIRED.clear()
    try:
        asyncio.run(main())
    finally:
        cd.TIMER.update(running=False, ends_at=None)


def test_the_soundboard_answer_is_read(world, cd, monkeypatch):
    """_fire_media_clip against the real soundboard routes: a missing clip is not played."""
    cd._APP = world.app
    assert asyncio.run(cd._fire_media_clip("video", "no such clip")) == (False, None)
    assert asyncio.run(cd._fire_media_clip("video", "")) == (False, None)


def test_an_end_at_zero_cue_hides_the_numbers_until_zero(cd, played):
    """The usual case: a clip set to End at 0 s left starts its length before zero and hides the timer until zero."""
    async def main():
        cd.CONFIG["media_cues"] = [cd._norm_cue({"kind": "audio", "name": "intro", "anchor": "end", "offset": 0, "hide": True})]
        played["length"] = 0.3                                                      # /index: a 0.3 s clip
        cd.TIMER.update(running=True, ends_at=__import__("time").time() + 0.5)      # 0.5 s left: it starts in 0.2 s
        await cd._schedule_media_cues(reset_fired=True)
        await asyncio.sleep(0.1)
        assert not cd.cue_hidden()
        await asyncio.sleep(0.2)
        assert cd.cue_hidden() and played["played"] == [("audio", "intro")]
        await asyncio.sleep(0.35)                                                   # zero: the clip is over
        assert not cd.cue_hidden()

    old = cd.CONFIG.get("media_cues")
    cd.MEDIA_FIRED.clear()
    try:
        asyncio.run(main())
    finally:
        cd.CONFIG["media_cues"] = old
        cd.TIMER.update(running=False, ends_at=None)
    assert played["sent"] == [True, False]


def test_saving_the_cues_while_the_countdown_runs_takes_effect_in_that_run(world, cd, played):
    """The tick box (or any cue change) saved while a countdown is already running counts for that run: the cues
    are armed again. One that already played does not play again, and a new one whose moment is gone is not
    played the moment Save is pressed."""
    import time
    import httpx

    def cue(name, hide, offset=0, anchor="end"):
        return {"enabled": True, "kind": "audio", "name": name, "anchor": anchor, "offset": offset, "hide": hide}

    async def main():
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=world.app), base_url="http://hexcast.test")
        await c.post("/countdown/api/config", json={"media_cues": [cue("intro", False)]})
        played["length"] = 0.3
        cd.TIMER.update(running=True, ends_at=time.time() + 0.6)                  # it plays in 0.3 s, without hiding
        await cd._schedule_media_cues(reset_fired=True)
        await asyncio.sleep(0.05)
        r = await c.post("/countdown/api/config", json={"media_cues": [cue("intro", True)]})    # the tick, mid-run
        assert r.json()["config"]["media_cues"][0]["hide"] is True
        await asyncio.sleep(0.35)
        assert played["played"] == [("audio", "intro")] and cd.cue_hidden()
        # saved again after it played: it does not play twice; a cue added for 5 s left (gone by) is not played now
        await c.post("/countdown/api/config", json={"media_cues": [cue("late", True, offset=5, anchor="start"), cue("intro", True)]})
        await asyncio.sleep(0.1)
        assert played["played"] == [("audio", "intro")]
        await c.aclose()

    cd.MEDIA_FIRED.clear()
    try:
        asyncio.run(main())
    finally:
        cd._cancel_media_cues()
        cd.TIMER.update(running=False, ends_at=None)


def test_a_page_from_before_an_update_is_noticed_and_cannot_undo_the_tick(world, cd):
    """An OBS overlay (or the tab) opened before Countdown was updated keeps running the old page. The pages carry
    their version and are told the running one when they connect: the overlay loads itself again, the tab says to
    reload. And an old page's Save or Start, which sends the cues without the tick box, leaves the tick as saved."""
    c = TestClient(world.app)
    assert cd.VERSION == "1.2.1"
    for path in ("/countdown/overlay", "/countdown"):
        page = c.get(path).text
        assert "PAGE_VERSION = '1.2.1'" in page and "__COUNTDOWN_VERSION__" not in page
    assert "if(outdated(m.version)) return;" in c.get("/countdown/overlay").text
    assert 'id="stale"' in c.get("/countdown").text
    with c.websocket_connect("/countdown/ws/overlay") as ov:
        assert ov.receive_json()["version"] == "1.2.1"
    with c.websocket_connect("/countdown/ws/panel") as pn:
        assert pn.receive_json()["version"] == "1.2.1"

    c.post("/countdown/api/config", json={"media_cues": [{"kind": "video", "name": "Intro", "anchor": "end", "offset": 0, "hide": True},
                                                          {"kind": "audio", "name": "beep", "anchor": "start", "offset": 10, "hide": False}]})
    old_page = [{"enabled": True, "kind": "audio", "name": "beep", "anchor": "start", "offset": 10},        # (reordered)
                {"enabled": True, "kind": "video", "name": "intro", "anchor": "end", "offset": "0"},
                {"enabled": True, "kind": "video", "name": "outro", "anchor": "end", "offset": 0}]      # new: no tick
    r = c.post("/countdown/api/config", json={"media_cues": old_page}).json()
    assert [(q["name"], q["hide"]) for q in r["config"]["media_cues"]] == [("beep", False), ("intro", True), ("outro", False)]
    # a page that knows the tick box can still take it off
    r = c.post("/countdown/api/config", json={"media_cues": [{"kind": "video", "name": "intro", "anchor": "end", "offset": 0, "hide": False}]}).json()
    assert r["config"]["media_cues"][0]["hide"] is False
