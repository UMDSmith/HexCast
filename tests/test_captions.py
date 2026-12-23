"""Captions: what a bot sends (a caption, the prompt that is playing, the queue), what the overlay is told, the
settings, and the Avatars plugin's speech as captions."""

import asyncio
import importlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

HERE = Path(__file__).resolve().parent
OVERLAY = HERE.parent / "catalog" / "captions" / "static" / "captions_overlay.html"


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
            assert cap == [{"type": "caption", "id": "av-s1", "text": "Hi there", "speaker": "", "color": "", "duration": 1.5, "add": False}]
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


def test_a_caption_can_have_a_color_of_its_own(c):
    """A bot with several voices: one color per character. Only a #rrggbb gets through; every caption says its color
    ("" for none) so the overlay never keeps an older one."""
    with c.websocket_connect("/captions/ws/overlay") as ws:
        hello(ws)
        r = c.get("/captions/api/say", params={"text": "Arr", "speaker": "Pirate", "color": " #FFAA00 "}).json()
        assert r["ok"]
        m = ws.receive_json()
        assert (m["speaker"], m["color"], m["text"]) == ("Pirate", "#FFAA00", "Arr")
        for bad in ("red", "#ffaa0", "#ffaa00;background:url(x)", "ffaa00", "#gggggg", 7):
            c.post("/captions/api/say", json={"text": "x", "color": bad})
            assert ws.receive_json()["color"] == "", bad
        c.get("/captions/api/say?text=plain")
        m = ws.receive_json()
        assert "color" in m and m["color"] == ""
    assert "color" in c.get("/captions/api").json()["api"]["GET|POST /captions/api/say"]


def test_how_the_words_come_up_is_a_checked_choice(c, mod):
    assert mod.DEFAULT_CONFIG["cap_reveal"] == "page" and mod.CONFIG["cap_reveal"] == "page"     # as before: all lines together
    assert c.post("/captions/api/config", json={"cap_reveal": "word"}).json()["config"]["cap_reveal"] == "word"
    assert mod.load_config()["cap_reveal"] == "word"
    with c.websocket_connect("/captions/ws/overlay") as ws:              # the overlay is told with the rest
        assert hello(ws)[0]["config"]["cap_reveal"] == "word"
    for bad in ("karaoke", "WORD", "", None, 1, ["word"]):
        assert c.post("/captions/api/config", json={"cap_reveal": "word"}).json()["config"]["cap_reveal"] == "word"
        assert c.post("/captions/api/config", json={"cap_reveal": bad}).json()["config"]["cap_reveal"] == "page", bad
    mod.CONFIG_PATH.write_text('{"cap_reveal": "letters"}', encoding="utf-8")
    assert mod.load_config()["cap_reveal"] == "page"
    assert "cap_reveal" not in mod.SCENE_KEYS                           # the same in every scene


def test_the_name_the_tab_tries_captions_with(c, mod):
    """The tab's try-it caption and the preview's sample are said by a name the streamer picks (AI, the bot's own...)."""
    assert mod.DEFAULT_CONFIG["cap_sample_speaker"] == "AI"
    assert c.post("/captions/api/config", json={"cap_sample_speaker": "  Hex "}).json()["config"]["cap_sample_speaker"] == "Hex"
    assert mod.load_config()["cap_sample_speaker"] == "Hex"
    assert c.post("/captions/api/config", json={"cap_sample_speaker": ""}).json()["config"]["cap_sample_speaker"] == ""
    panel = c.get("/captions").text
    assert 'id="t-spk"' in panel and "speaker: $('t-spk').value" in panel and "speaker: 'AI'" not in panel


def test_the_captions_box_can_keep_one_size_and_hang_from_any_point(c, mod):
    """1.4: a box always this wide / tall, which point of it is on its spot, where its words sit, the space inside."""
    d = mod.DEFAULT_CONFIG                                              # out of the box: as before
    assert (d["cap_fixed_w"], d["cap_fixed_h"], d["cap_anchor_x"], d["cap_anchor_y"], d["cap_valign"]) == (False, False, "center", "bottom", "top")
    assert (d["cap_pad_x"], d["cap_pad_y"]) == (round(44 * 0.6), round(44 * 0.28))
    cfg = c.post("/captions/api/config", json={"cap_fixed_w": "1", "cap_fixed_h": True, "cap_anchor_x": "left", "cap_anchor_y": "top",
                                                "cap_valign": "middle", "cap_pad_x": 999, "cap_pad_y": -4}).json()["config"]
    assert (cfg["cap_fixed_w"], cfg["cap_fixed_h"], cfg["cap_anchor_x"], cfg["cap_anchor_y"], cfg["cap_valign"]) == (True, True, "left", "top", "middle")
    assert (cfg["cap_pad_x"], cfg["cap_pad_y"]) == (200, 0)
    for k, bad in (("cap_anchor_x", "top"), ("cap_anchor_y", "left"), ("cap_valign", "sideways")):
        assert c.post("/captions/api/config", json={k: bad}).json()["config"][k] == d[k], k
    with c.websocket_connect("/captions/ws/overlay") as ws:
        assert hello(ws)[0]["config"]["cap_fixed_w"] is True
    # settings from 1.3 keep their look: the space inside went with the text size
    mod.CONFIG_PATH.write_text('{"cap_size": 60, "cap_align": "left"}', encoding="utf-8")
    old = mod.load_config()
    assert (old["cap_pad_x"], old["cap_pad_y"], old["cap_fixed_w"], old["cap_anchor_x"]) == (36, 17, False, "center")
    # where the box hangs from and whether it keeps one size can differ per scene; how it looks cannot
    assert {"cap_anchor_x", "cap_anchor_y", "cap_fixed_w", "cap_fixed_h"} <= set(mod.SCENE_KEYS)
    assert not {"cap_valign", "cap_pad_x", "cap_pad_y"} & set(mod.SCENE_KEYS)
    c.post("/captions/api/config", json={"scene": "Gaming", "cap_anchor_x": "right", "cap_pad_x": 5})
    assert mod.SCENES["Gaming"] == {"cap_anchor_x": "right"}
    panel = c.get("/captions").text
    for k in ("cap_fixed_w", "cap_fixed_h", "cap_anchor_x", "cap_anchor_y", "cap_valign", "cap_pad_x", "cap_pad_y"):
        assert "['" + k + "'" in panel, k
    assert 'class="hd" data-e="l"' in panel


def test_the_overlay_shows_the_words_one_by_one_in_step(mod):
    """The real overlay script under node, with a clock moved by hand (tests/captions_overlay_harness.js)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    r = subprocess.run([node, str(HERE / "captions_overlay_harness.js"), str(OVERLAY)], input=json.dumps(mod.clean_config({})),
                       capture_output=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    w = got["word"]
    # every word holds its place from the start; the caption's color is on its words, not on the speaker's name
    assert w["html"] == ('<span class="spk">Hex:</span><span class="t" style="color:#ff0000"><span class="w on">aa</span> '
                         '<span class="w">bbbb</span> <span class="w">c</span></span>')
    # "aa bbbb c" (9 letters) over 3 s: aa at 0, bbbb at 3/9 x 3 = 1 s, c at 8/9 x 3 = 2.67 s
    assert w["at"] == [[1, 0, 0], [1, 0, 0], [1, 1, 0], [1, 1, 0]]
    assert w["redrawn"]["on"] == [1, 1, 0] and w["redrawn"]["html"].count('class="w on"') == 2   # (no fade again)
    assert w["later"] == [[1, 1, 0], [1, 1, 1]]
    assert got["ended"] == {"before": [[1, 0, 0, 0]], "after": [1, 1, 1, 1]}
    # two pages of 2 s and 1 s: the second page's words are timed from when it went up
    pg = got["pages"]
    assert pg["first"] == "aaaa bbbb cccc dddd" and pg["at"] == [[1, 0, 0, 0], [1, 0, 0, 0], [1, 1, 0, 0], [1, 0]]
    assert pg["second"] == "eeee ffff" and pg["later"] == [[1, 0], [1, 1]]
    # all lines together: plain words, as before
    together = '<span class="spk">Hex:</span><span class="t" style="color:#00ff00">aa bbbb c</span>'
    assert got["page"] == together and got["unknown"] == together
    assert got["badColor"] == "hi"
    assert got["sample"] == '<span class="spk">Hex:</span>This is what a caption looks like'          # one page of it, as on stream
    assert got["sampleNone"].startswith("This is what a caption looks like") and "spk" not in got["sampleNone"]
    # the captions box (1.4): always 900 px wide and a 3-line page tall, its top left on the spot, the words at its bottom
    b = got["box"]
    assert "width:900px" in b["fixed"]["css"] and "max-width" not in b["fixed"]["css"] and b["fixed"]["minHeight"]
    assert "--tx:0%;--ty:0%;padding:9px 30px;justify-content:flex-end" in b["fixed"]["gen"]
    assert "max-width:1300px" in b["fit"]["css"] and b["fit"]["minHeight"] == ""                     # out of the box: as before
    assert "--tx:-50%;--ty:-100%;padding:12px 26px;justify-content:flex-start" in b["fit"]["gen"]
    assert "--tx:-50%;--ty:-100%;padding:9px 30px;justify-content:flex-start" in b["odd"]["gen"]  # (unknown: the usual)
    assert b["fixed"]["reach"] == "" and b["previewOther"]["reach"] == ""                             # only the tab, placing captions
    assert b["preview"]["reach"].startswith("left:50%;top:93%;width:900px;height:") and "--ax:0%;--ay:0%" in b["preview"]["reach"]
    # 1.5: the options of the Twitch chat. Out of the box: a solid box that fades in and out, as before.
    lk = got["look"]                                                             # (the classes the page adds)
    assert lk["hidden"] == ["bgs", "bgs-gradient"]
    assert lk["up"] == ["bgs", "bgs-gradient", "in-zoom", "show"]
    assert lk["going"] == ["bgs", "bgs-gradient", "leaving", "out-up"]
    assert lk["again"] == ["bgs", "bgs-gradient", "in-zoom", "show"]       # (it comes up the same way again)
    assert lk["bogus"] == ["bgs", "bgs-solid", "in-zoom", "show"]          # (a style it does not know: solid)
    assert lk["now"] == ["bgs", "bgs-slice"] and lk["queue"] == ["bgs", "bgs-solid"]   # (a frame with no picture: solid)
    gen = lk["gen"]
    assert "text-transform:capitalize" in gen and "1px 2px 3px rgba(17,34,51,0.5)" in gen
    assert "--bg-color2:rgba(0,255,0,0.72);--bg-angle:90deg" in gen
    assert ";--bg-filter:drop-shadow(0 5px 10px rgba(0,0,0,.55));--in-dur:0.6s;--out-dur:0.4s;" in gen      # (each a declaration of its own)
    assert "#cap .spk,#measure .spk{font-size:1em;font-weight:800;text-transform:lowercase;letter-spacing:0.2em}" in gen
    assert '--bg-image:url("/media/overlays/frame.png")' in gen and "border-left-width:var(--bg-slice-w)" in gen
    assert "padding:calc(0.5em + 10px) calc(0.8em + 10px) calc(0.55em + 10px)" in gen          # (more space inside a picture)
    assert "border-radius:0px" in gen.split("#now{")[1].split("}")[0]                            # (a picture frame has no round corners)
    assert gen.split("#queue{")[1].split("}")[0].count("--out-dur:0s") == 1                     # (exit: vanish)


def test_the_options_of_the_twitch_chat(c, mod):
    """1.5: each part has the Twitch chat's options (the names are the chat's, with the part in front): capitals, a
    drop shadow of its own, a box in the chat's background styles with a picture from the shared library, and how it
    comes up and goes. Each is checked."""
    r = c.post("/captions/api/config", json={
        "cap_transform": "capitalize", "now_transform": "sideways", "q_shadow_blur": 99, "cap_shadow_x": -5.5,
        "now_bg_style": "glass", "q_bg_style": "plaid", "cap_bg_color2": "#12ab34", "now_bg_color2": "green",
        "cap_bg_image": "/media/overlays/frame.png", "now_bg_image": "/x.png\") no-repeat, url(evil", "q_bg_image": "javascript:alert(1)",
        "cap_bg_fit": "tile", "now_bg_position": "upwards", "cap_bg_slice_repeat": "round", "q_bg_shadow": 500,
        "cap_anim": "bounce", "now_anim": "spin", "cap_anim_time": 0, "q_out": "down", "now_out": "explode", "q_out_time": 9,
        "cap_spk_transform": "uppercase", "now_user_spacing": 3}).json()["config"]
    assert (r["cap_transform"], r["now_transform"], r["q_shadow_blur"], r["cap_shadow_x"]) == ("capitalize", "none", 40.0, -5.5)
    assert (r["now_bg_style"], r["q_bg_style"], r["cap_bg_color2"], r["now_bg_color2"]) == ("glass", "solid", "#12ab34", "#5b2a86")
    assert (r["cap_bg_image"], r["now_bg_image"], r["q_bg_image"]) == ("/media/overlays/frame.png", "", "")
    assert (r["cap_bg_fit"], r["now_bg_position"], r["cap_bg_slice_repeat"], r["q_bg_shadow"]) == ("tile", "center", "round", 60)
    assert (r["cap_anim"], r["now_anim"], r["cap_anim_time"], r["q_out"], r["now_out"], r["q_out_time"]) == ("bounce", "fade", 0.05, "down", "fade", 3.0)
    assert (r["cap_spk_transform"], r["now_user_spacing"]) == ("uppercase", 1.0)
    # what a bot or a page of an older Captions sends: ALL CAPITALS on or off
    r = c.post("/captions/api/config", json={"q_upper": True, "now_label_upper": False, "cap_upper": "no"}).json()["config"]
    assert (r["q_transform"], r["now_label_transform"], r["cap_transform"]) == ("uppercase", "none", "none")
    assert not any(k.endswith("_upper") for k in r)
    # out of the box every part looks and moves as before: a solid box that fades in and out in .25 s
    d = mod.DEFAULT_CONFIG
    assert all(d[f"{p}_bg_style"] == "solid" and d[f"{p}_anim"] == d[f"{p}_out"] == "fade" and d[f"{p}_anim_time"] == d[f"{p}_out_time"] == 0.25
               for p in ("cap", "now", "q"))
    assert (d["now_label_transform"], d["cap_transform"], d["now_user_spacing"]) == ("uppercase", "none", 0.02)


def test_settings_of_1_4_look_the_same_in_1_5(mod):
    """Up to 1.4 the shadow under the letters went with the text size (.07em down, .14em blur), the name in front of a
    caption had the caption's letter spacing, and capitals were on or off."""
    mod.CONFIG_PATH.write_text(json.dumps({"cap_size": 80, "now_size": 20, "cap_shadow": True, "cap_spacing": 0.06, "cap_spk_size": 150,
                                           "cap_upper": True, "now_label_upper": False, "q_upper": False}), encoding="utf-8")
    cfg = mod.load_config()
    assert (cfg["cap_shadow_y"], cfg["cap_shadow_blur"], cfg["now_shadow_y"], cfg["now_shadow_blur"]) == (5.6, 11.2, 1.4, 2.8)
    assert (cfg["q_shadow_y"], cfg["q_shadow_blur"], cfg["cap_shadow_opacity"], cfg["cap_shadow_x"]) == (2.1, 4.2, 0.7, 0.0)
    assert cfg["cap_spk_spacing"] == 0.04                                     # 0.06 em of 80 px = 0.04 em of 120 px
    assert (cfg["cap_transform"], cfg["now_label_transform"], cfg["q_transform"], cfg["now_transform"]) == ("uppercase", "none", "none", "none")
    assert cfg["cap_bg_style"] == "solid" and cfg["cap_anim"] == "fade"
    mod.save_config({**cfg, "cap_shadow_y": 1})                              # once saved by 1.5, what was chosen stays
    assert mod.load_config()["cap_shadow_y"] == 1.0
    mod.CONFIG_PATH.unlink()


def test_an_overlay_from_before_an_update_loads_itself_again(c, mod):
    """After an update Hexcast closes the overlay's socket; the page connects again and, told of a newer Captions,
    loads itself again (an OBS browser source would otherwise keep running the page from before)."""
    assert mod.VERSION == "1.6.0"
    page = c.get("/captions/overlay").text
    assert "PAGE_VERSION = '1.6.0'" in page and "if(outdated(m.version)) return;" in page
    with c.websocket_connect("/captions/ws/overlay") as ws:
        assert hello(ws)[0]["version"] == "1.6.0"


def test_the_prompt_and_the_queue_grow_from_a_side_too(c, mod):
    """1.6: which point of the prompt and of the counter stays put, also per scene. Out of the box: as before."""
    d = mod.DEFAULT_CONFIG
    assert [d[k] for k in ("now_anchor_x", "now_anchor_y", "now_fixed_w", "q_anchor_x", "q_anchor_y")] == ["center", "top", False, "center", "middle"]
    cfg = c.post("/captions/api/config", json={"now_anchor_x": "left", "q_anchor_x": "right", "q_anchor_y": "sideways", "now_fixed_w": 1}).json()["config"]
    assert (cfg["now_anchor_x"], cfg["q_anchor_x"], cfg["q_anchor_y"], cfg["now_fixed_w"]) == ("left", "right", "middle", True)
    assert c.post("/captions/api/config", json={"scene": "Gaming", "q_anchor_x": "left"}).json()["own"] == {"q_anchor_x": "left"}


def test_left_aligned_captions_of_an_older_version_grow_from_the_left(mod, monkeypatch):
    """Up to 1.5 they grew around the middle of their box. The box at its widest stays where it was, in every scene."""
    def start(cfg, scenes):
        mod.CONFIG_PATH.write_text(json.dumps(cfg), encoding="utf-8")
        mod.SCENES_PATH.write_text(json.dumps(scenes), encoding="utf-8")
        mod.CONFIG, mod.SCENES = mod.load_config(), mod.load_scenes()
        mod._grow_from_the_aligned_side()
        return mod.CONFIG
    old = {"cap_align": "left", "cap_x": 50, "cap_width": 960, "cap_anchor_x": "center"}
    scenes = {"Moved": {"cap_x": 40}, "Narrow": {"cap_width": 480}, "Low": {"cap_y": 80}, "Own": {"cap_x": 5, "cap_anchor_x": "left"}}
    cfg = start(old, scenes)
    assert (cfg["cap_anchor_x"], cfg["cap_x"]) == ("left", 25.0)
    assert mod.SCENES["Moved"] == {"cap_x": 15.0, "cap_anchor_x": "left"}
    assert mod.SCENES["Narrow"] == {"cap_x": 37.5, "cap_width": 480, "cap_anchor_x": "left"}
    assert mod.SCENES["Low"] == {"cap_y": 80.0} and mod.SCENES["Own"] == {"cap_x": 5.0, "cap_anchor_x": "left"}
    kept = (mod.CONFIG, mod.SCENES)                                      # done once: the next start finds it done
    mod.CONFIG, mod.SCENES = mod.load_config(), mod.load_scenes()
    mod._grow_from_the_aligned_side()
    assert (mod.CONFIG, mod.SCENES) == kept
    assert start({**old, "cap_align": "right"}, {})["cap_x"] == 75.0
    assert start({**old, "cap_align": "center"}, {})["cap_x"] == 50.0    # centered captions: nothing moves
    assert start({**old, "cap_anchor_x": "right"}, {})["cap_anchor_x"] == "right"      # somebody chose a side
    assert start({**old, "now_anchor_x": "center"}, {})["cap_anchor_x"] == "center"    # chosen in 1.6
