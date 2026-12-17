"""Captions: what a bot sends (a caption, the prompt that is playing, the queue), what the overlay is told, the
settings, and the Avatars plugin's speech as captions."""

import asyncio
import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def world(real_world):
    real_world.installer.install("captions")
    real_world.host.load_all()
    assert "captions" in real_world.host.loaded, real_world.host.errors
    yield real_world
    (real_world.config / "captions.json").unlink(missing_ok=True)
    (real_world.config / "captions_scenes.json").unlink(missing_ok=True)


@pytest.fixture
def mod(world):
    m = importlib.import_module("hexcast_plugins.captions.captions")
    m.CONFIG = m.clean_config({})
    m.NOW = m.CAPTION = None
    m.SCENES, m.LIVE_SCENE = {}, ""
    m.QUEUE = 0
    return m


@pytest.fixture
def c(world, mod):
    return TestClient(world.app)


def hello(ws):
    """What an overlay gets when it connects: the settings, the queue, the prompt."""
    return [ws.receive_json() for _ in range(3)]


def test_an_overlay_is_told_where_things_stand(c):
    c.get("/captions/api/queue?count=4")
    c.get("/captions/api/now?text=tell me a joke&user=Ana")
    with c.websocket_connect("/captions/ws/overlay") as ws:
        cfg, q, now = hello(ws)
        assert cfg["type"] == "config" and cfg["config"]["cap_on"] is True
        assert q == {"type": "queue", "count": 4}
        assert now["now"]["text"] == "tell me a joke" and now["now"]["user"] == "Ana" and now["now"]["label"] == "NOW ANSWERING"
        assert c.get("/captions/api/status").json()["overlays"] == 1
    with c.websocket_connect("/captions/ws/overlay?preview=1") as ws:      # the tab's own preview is not an OBS source
        hello(ws)
        assert c.get("/captions/api/status").json()["overlays"] == 0


def test_a_caption(c, mod):
    assert c.get("/captions/api/say").status_code == 400
    with c.websocket_connect("/captions/ws/overlay") as ws:
        hello(ws)
        r = c.get("/captions/api/say?text=  Hello   chat  &duration=2.5&speaker=Hex").json()
        assert r["ok"] and r["seconds"] == 2.5 and r["overlays"] == 1 and "note" not in r
        m = ws.receive_json()
        assert (m["type"], m["text"], m["speaker"], m["duration"], m["add"]) == ("caption", "Hello chat", "Hex", 2.5, False)
        assert c.get("/captions/api/status").json()["caption"] == "Hello chat"
        r = c.post("/captions/api/caption", json={"text": "x" * 170, "add": True}).json()      # no length: the reading speed
        assert r["seconds"] == 10.0
        m = ws.receive_json()
        assert m["duration"] == 0 and m["add"] is True
        c.get("/captions/api/clear?cut=1")
        assert ws.receive_json() == {"type": "caption_end", "id": "", "cut": True}
        assert c.get("/captions/api/status").json()["caption"] == ""
        c.post("/captions/api/config", json={"cap_on": False})
        ws.receive_json()
        assert "switched off" in c.get("/captions/api/say?text=hi").json()["note"]


def test_the_prompt_stays_until_the_bot_says_it_is_done(c, mod):
    assert c.get("/captions/api/now").status_code == 400
    with c.websocket_connect("/captions/ws/overlay") as ws:
        hello(ws)
        r = c.post("/captions/api/now", json={"prompt": "Sing a song about soup", "user": "Bo", "queue": 3}).json()
        assert r["ok"] and r["for"] == 180 and r["queue"] == 3
        assert ws.receive_json() == {"type": "queue", "count": 3}
        m = ws.receive_json()
        assert m["type"] == "now" and m["now"]["text"] == "Sing a song about soup" and m["now"]["until"] == pytest.approx(m["now"]["at"] + 180)
        s = c.get("/captions/api/status").json()
        assert s["now"]["user"] == "Bo" and s["queue"] == 3
        r = c.get("/captions/api/now?text=another&label=UP NEXT&for=0").json()      # the next one takes its place; 0 = until told
        m = ws.receive_json()
        assert m["now"]["label"] == "UP NEXT" and m["now"]["until"] == 0 and r["for"] == 0
        r = c.get("/captions/api/done?sub=1").json()
        assert r == {"ok": True, "was_up": True, "queue": 2}
        assert ws.receive_json() == {"type": "queue", "count": 2}
        assert ws.receive_json()["now"] is None
        assert c.get("/captions/api/status").json()["now"] is None
        assert c.get("/captions/api/now/done").json()["was_up"] is False


def test_a_prompt_nobody_ends_comes_off_by_itself(mod):
    sent = []

    async def fake_send(group, payload):
        sent.append(payload)

    async def run():
        mod.HUB.send = fake_send
        try:
            await mod.now_show({"text": "stuck", "for": 0.05})
            assert mod.status()["now"]["text"] == "stuck"
            await asyncio.sleep(0.2)
            assert mod.NOW is None and sent[-2]["type"] == "now" and sent[-2]["now"] is None
            await mod.now_show({"text": "first", "for": 0.05})       # a newer prompt is not taken off by the older one's clock
            await mod.now_show({"text": "second", "for": 30})
            await asyncio.sleep(0.2)
            assert mod.NOW["text"] == "second"
            await mod.now_done()
        finally:
            del mod.HUB.send

    asyncio.run(run())


def test_the_queue(c):
    with c.websocket_connect("/captions/ws/overlay") as ws:
        hello(ws)
        assert c.get("/captions/api/queue").json()["count"] == 0
        assert c.get("/captions/api/queue?count=5").json()["count"] == 5
        assert ws.receive_json() == {"type": "queue", "count": 5}
        assert c.post("/captions/api/queue", json={"add": 2}).json()["count"] == 7
        assert c.get("/captions/api/queue?sub=10").json()["count"] == 0          # never below nothing
        assert c.get("/captions/api/queue?count=abc").json()["count"] == 0
        c.get("/captions/api/queue?count=9")
        c.get("/captions/api/now?text=x")
        c.get("/captions/api/reset")
        s = c.get("/captions/api/status").json()
        assert (s["queue"], s["now"], s["caption"]) == (0, None, "")


def test_settings_are_checked_and_kept(c, mod, world):
    r = c.post("/captions/api/config", json={"cap_size": 9999, "cap_color": "red", "now_font": "Comic Sans MS", "q_text": "{count} waiting",
                                             "cap_align": "sideways", "cap_x": 12.345, "nope": 1, "now_bg": "#ABCDEF", "q_font": "x;}body{"}).json()
    cfg = r["config"]
    assert (cfg["cap_size"], cfg["cap_color"], cfg["now_font"], cfg["q_text"]) == (160, "#ffffff", "Comic Sans MS", "{count} waiting")
    assert (cfg["cap_align"], cfg["cap_x"], cfg["now_bg"], cfg["q_font"]) == ("center", 12.345, "#ABCDEF", "") and "nope" not in cfg
    assert mod.load_config() == cfg
    assert c.post("/captions/api/config", content=b"[1]").status_code == 400
    assert c.post("/captions/api/config", json={"reset": True}).json()["config"] == mod.DEFAULT_CONFIG
    assert set(c.get("/captions/api").json()["api"]) >= {"GET|POST /captions/api/say", "GET|POST /captions/api/now"}
    assert "Captions" in c.get("/captions").text and "caption" in c.get("/captions/overlay").text


def test_what_an_avatar_says_is_captioned(mod):
    sent = []

    async def fake_send(group, payload):
        sent.append(payload)

    async def run():
        mod.HUB.send = fake_send
        try:
            await mod._avatar_event({"event": "speech_start", "id": "s1", "text": "Hi there", "duration": 1.5, "avatar": "main"})
            await mod._avatar_event({"event": "speech_start", "id": "s2", "text": "", "duration": 1})      # no words: no caption
            await mod._avatar_event({"event": "motion_end", "id": "m"})
            cap = [m for m in sent if m["type"] == "caption"]
            assert cap == [{"type": "caption", "id": "av-s1", "text": "Hi there", "speaker": "", "duration": 1.5, "add": False}]
            await mod._avatar_event({"event": "speech_error", "id": "s1"})
            assert {"type": "caption_end", "id": "av-s1", "cut": True} in sent and mod.CAPTION is None
        finally:
            del mod.HUB.send

    asyncio.run(run())


def test_a_place_per_obs_scene(c, mod):
    """With OBS Link: a scene can have its own place, size and on/off; an overlay shows the live scene's."""
    r = c.post("/captions/api/config", json={"scene": "Gaming", "cap_y": 20, "cap_size": 999, "q_on": False, "cap_color": "#ff0000"}).json()
    assert r["own"] == {"cap_y": 20.0, "cap_size": 160, "q_on": False}             # cleaned; colors are the same everywhere
    assert r["config"]["cap_y"] == 20.0 and r["config"]["cap_color"] == "#ffffff"
    assert c.get("/captions/api/config").json()["config"]["cap_y"] == 93.0         # every other scene is as it was
    assert c.get("/captions/api/config?scene=Gaming").json()["config"]["cap_y"] == 20.0
    assert c.get("/captions/api/config?scene=Talk").json()["own"] == {}
    with c.websocket_connect("/captions/ws/overlay") as ws, c.websocket_connect("/captions/ws/overlay?preview=1&scene=Gaming") as pv:
        assert hello(ws)[0]["config"]["cap_y"] == 93.0                              # no scene is known yet
        assert hello(pv)[0]["config"]["cap_y"] == 20.0                              # the tab's preview of one scene
        import asyncio
        plugin = __import__("importlib").import_module("hexcast_plugins.captions.plugin")
        asyncio.run(plugin.scene_changed("Talk"))                                   # nothing differs in Talk: nothing is sent
        assert c.get("/captions/api/status").json()["scene"] == "Talk"
        c.post("/captions/api/config", json={"cap_x": 40})                          # a shared setting reaches both
        assert ws.receive_json()["config"]["cap_x"] == 40.0
        m = pv.receive_json()["config"]
        assert m["cap_x"] == 40.0 and m["cap_y"] == 20.0
        c.post("/captions/api/config", json={"scene": "Gaming", "reset": True})
        assert ws.receive_json()["config"]["cap_y"] == 93.0 and pv.receive_json()["config"]["cap_y"] == 93.0
    assert c.post("/captions/api/config", json={"scene": "Gaming", "now_x": 10}).json()["own"] == {"now_x": 10.0}
    assert mod.load_scenes() == {"Gaming": {"now_x": 10.0}}                         # kept in config/captions_scenes.json
    c.post("/captions/api/config", json={"reset": True})
    assert mod.SCENES == {} and mod.load_scenes() == {}


def test_the_overlay_follows_the_live_scene(c, mod):
    c.post("/captions/api/config", json={"scene": "Gaming", "cap_y": 20})
    mod.LIVE_SCENE = "Gaming"
    with c.websocket_connect("/captions/ws/overlay") as ws:
        assert hello(ws)[0]["config"]["cap_y"] == 20.0
    mod.LIVE_SCENE = "Talk"
    with c.websocket_connect("/captions/ws/overlay") as ws, c.websocket_connect("/captions/ws/overlay?scene=") as base:
        assert hello(ws)[0]["config"]["cap_y"] == 93.0 and hello(base)[0]["config"]["cap_y"] == 93.0


def test_the_type_of_each_part_and_its_headings(c, mod):
    r = c.post("/captions/api/config", json={"cap_weight": 740, "cap_italic": 1, "cap_spacing": 9, "cap_line": 1.5, "now_align": "right",
                                             "cap_spk_color": "#FF0000", "now_user_color": "blue", "now_label_font": "Bebas Neue",
                                             "now_label_size": 5, "q_outline": True, "q_outline_width": 99, "q_outline_color": "x",
                                             "cap_spk_font": "a{b", "now_radius": 400, "q_weight": "bold"}).json()["config"]
    assert (r["cap_weight"], r["cap_italic"], r["cap_spacing"], r["cap_line"], r["now_align"]) == (700, True, 1.0, 1.5, "right")
    assert (r["cap_spk_color"], r["now_user_color"], r["now_label_font"], r["now_label_size"]) == ("#FF0000", "", "Bebas Neue", 20)
    assert (r["q_outline"], r["q_outline_width"], r["q_outline_color"], r["cap_spk_font"]) == (True, 12.0, "#000000", "")
    assert (r["now_radius"], r["q_weight"]) == (99, 700)
    with c.websocket_connect("/captions/ws/overlay") as ws:              # the overlay gets them with the rest
        assert hello(ws)[0]["config"]["now_label_font"] == "Bebas Neue"


def test_settings_of_an_older_version_look_the_same(mod):
    """1.0 / 1.1 drew the corners of a box by its text size, and the edge around the captions with a shadow."""
    mod.CONFIG_PATH.write_text('{"cap_size": 80, "now_size": 20, "cap_outline": true}', encoding="utf-8")
    cfg = mod.load_config()
    assert (cfg["cap_radius"], cfg["now_radius"], cfg["cap_shadow"], cfg["q_radius"]) == (24, 8, True, 99)
    mod.save_config({**cfg, "cap_shadow": False, "cap_radius": 0})        # once saved by 1.2, what was chosen stays
    cfg = mod.load_config()
    assert (cfg["cap_radius"], cfg["cap_shadow"]) == (0, False)
    mod.CONFIG_PATH.unlink()
    assert mod.load_config() == mod.DEFAULT_CONFIG and mod.DEFAULT_CONFIG["cap_shadow"] is False


def test_font_files(c, mod, tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "FONT_DIR", tmp_path / "fonts")
    assert c.get("/captions/api/fonts").json() == {"ok": True, "fonts": []}
    font = b"wOF2" + b"\0" * 64
    assert c.post("/captions/api/fonts", files={"file": ("notes.txt", font)}).status_code == 400
    assert c.post("/captions/api/fonts", files={"file": ("fake.ttf", b"hello there")}).status_code == 400
    r = c.post("/captions/api/fonts", files={"file": ("../My_Nice-Font!.woff2", font)}).json()
    assert r["ok"] and r["name"] == "My Nice Font" and r["file"] == "My_Nice-Font.woff2"
    assert r["fonts"] == [{"name": "My Nice Font", "file": "My_Nice-Font.woff2", "format": "woff2",
                           "url": "/media/overlays/fonts/My_Nice-Font.woff2"}]
    assert (tmp_path / "fonts" / "My_Nice-Font.woff2").read_bytes() == font
    assert c.post("/captions/api/config", json={"cap_font": "My Nice Font"}).json()["config"]["cap_font"] == "My Nice Font"
    assert c.post("/captions/api/fonts/delete", json={"file": "../../captions.json"}).status_code == 400
    assert c.post("/captions/api/fonts/delete", json={"file": "My_Nice-Font.woff2"}).json()["fonts"] == []
