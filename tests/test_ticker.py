"""Ticker: several tickers each with its own spot and angle, feeds that say which ticker they
scroll on, and lines a bot hides without removing them."""

import importlib
import json

import pytest
from fastapi.testclient import TestClient

API = "/ticker/api"


def load(real_world):
    real_world.installer.install("ticker")
    real_world.host.load_all()
    assert "ticker" in real_world.host.loaded, real_world.host.errors
    return importlib.import_module("hexcast_plugins.ticker.ticker")


@pytest.fixture
def mod(real_world):
    return load(real_world)


@pytest.fixture
def c(real_world, mod):
    return TestClient(real_world.app)


@pytest.fixture
def clock(mod, monkeypatch):
    t = {"now": 1_764_000_000.0}
    monkeypatch.setattr(mod, "_now", lambda: t["now"])
    return t


def scrolling(c, ticker=None):
    """{feed name: [line text, ...]} of what is on air."""
    r = c.get(f"{API}/items", params={"ticker": ticker} if ticker else None).json()
    return {f["name"]: [it["text"] for it in f["items"]] for f in r["feeds"]}


# ------------------------------------------------------------------ several tickers

def test_a_fresh_install_has_one_ticker_called_main(c):
    tickers = c.get(f"{API}/tickers").json()["tickers"]
    assert [t["name"] for t in tickers] == ["main"]
    assert tickers[0]["angle"] == 0 and tickers[0]["glide"] == 0.5
    assert c.get(f"{API}/config").json() == tickers[0]            # the old call still answers: the first ticker


def test_an_old_single_ticker_config_becomes_main(real_world):
    (real_world.config / "ticker.json").write_text(json.dumps(
        {"visible": False, "speed": 180, "box_y": 96.3, "box_h": 3.7, "title": "HEXBANK"}), encoding="utf-8")
    mod = load(real_world)
    assert len(mod.TICKERS) == 1
    t = mod.TICKERS[0]
    assert (t["name"], t["speed"], t["box_y"], t["title"], t["visible"]) == ("main", 180, 96.3, "HEXBANK", False)
    c = TestClient(real_world.app)
    c.post(f"{API}/config", json={"speed": 90})                   # the old way to change the look
    saved = json.loads((real_world.config / "ticker.json").read_text(encoding="utf-8"))
    assert [(t["name"], t["speed"], t["title"]) for t in saved["tickers"]] == [("main", 90, "HEXBANK")]


def test_a_second_ticker_with_its_own_spot_and_angle(c, real_world):
    r = c.post(f"{API}/ticker/top", json={"box_y": 0, "box_h": 6, "angle": -8, "speed": 60}).json()
    assert r["ok"] and r["created"]
    assert (r["ticker"]["name"], r["ticker"]["box_y"], r["ticker"]["angle"], r["ticker"]["speed"]) == ("top", 0, -8, 60)
    assert [t["name"] for t in c.get(f"{API}/tickers").json()["tickers"]] == ["main", "top"]
    assert c.get(f"{API}/config").json()["speed"] == 120          # main is untouched
    # a bot that can only fetch URLs moves and turns it; what it leaves out is kept
    r = c.get(f"{API}/ticker/top/set", params={"box_x": 10, "box_y": 40, "angle": 90}).json()
    assert not r["created"]
    t = c.get(f"{API}/ticker/top").json()["ticker"]
    assert (t["box_x"], t["box_y"], t["angle"], t["speed"], t["box_h"]) == (10, 40, 90, 60, 6)
    assert c.get(f"{API}/config", params={"ticker": "top"}).json() == t
    saved = json.loads((real_world.config / "ticker.json").read_text(encoding="utf-8"))
    assert [t["name"] for t in saved["tickers"]] == ["main", "top"]


def test_a_new_ticker_can_copy_anothers_look(c):
    c.post(f"{API}/config", json={"font_family": "Bangers", "text_color": "#00ff00"})
    t = c.post(f"{API}/ticker/side", json={"copy": "main", "angle": 90}).json()["ticker"]
    assert (t["font_family"], t["text_color"], t["angle"]) == ("Bangers", "#00ff00", 90)
    assert c.post(f"{API}/ticker/other", json={"copy": "nope"}).status_code == 404


def test_placement_numbers_are_kept_in_range(c):
    t = c.post(f"{API}/ticker/x", json={"angle": 270, "box_x": -26.4, "box_w": 500, "glide": 99}).json()["ticker"]
    assert t["angle"] == -90                                      # the same turn, written the short way round
    assert t["box_x"] == -26.4                                    # a turned bar's box can start off stage
    assert t["box_w"] == 300 and t["glide"] == 10
    assert c.post(f"{API}/ticker/x", json={"angle": 180}).json()["ticker"]["angle"] == 180
    assert c.post(f"{API}/ticker/x", json={"angle": "sideways"}).json()["ticker"]["angle"] == 0


def test_ticker_names_and_the_last_ticker(c):
    assert c.post(f"{API}/ticker/Bad Name!", json={}).status_code == 400
    assert c.get(f"{API}/ticker/nope").status_code == 404
    assert c.get(f"{API}/ticker/nope/delete").status_code == 404
    r = c.get(f"{API}/ticker/main/delete")
    assert r.status_code == 400 and r.json()["error"] == "last_ticker"


def test_show_and_hide_one_ticker_or_all(c):
    c.post(f"{API}/ticker/top", json={})
    assert c.get(f"{API}/ticker/top/hide").json() == {"ok": True, "visible": False, "tickers": ["top"]}
    st = c.get(f"{API}/status").json()
    assert st["visible"] and [(t["name"], t["visible"]) for t in st["tickers"]] == [("main", True), ("top", False)]
    assert c.get(f"{API}/hide").json()["tickers"] == ["main", "top"]          # no name: every ticker
    assert not c.get(f"{API}/status").json()["visible"]
    assert c.get(f"{API}/show", params={"ticker": "top"}).json()["tickers"] == ["top"]
    assert [t["visible"] for t in c.get(f"{API}/tickers").json()["tickers"]] == [False, True]
    assert c.get(f"{API}/show", params={"ticker": "nope"}).status_code == 404


# ------------------------------------------------------------------ feeds on tickers

def test_a_feed_scrolls_on_the_ticker_it_names(c):
    c.post(f"{API}/ticker/top", json={})
    c.post(f"{API}/feed/news", json={"items": ["one", "two"]})
    r = c.post(f"{API}/feed/scores", json={"ticker": "top", "items": ["3 - 1"]}).json()
    assert r["feed"]["ticker"] == "top"
    assert scrolling(c, "main") == {"news": ["one", "two"]}
    assert scrolling(c, "top") == {"scores": ["3 - 1"]}
    on = {f["name"]: f["ticker"] for f in c.get(f"{API}/items").json()["feeds"]}
    assert on == {"news": "main", "scores": "top"}
    st = c.get(f"{API}/status").json()
    assert [(t["name"], t["items"]) for t in st["tickers"]] == [("main", 2), ("top", 1)]
    c.post(f"{API}/feed/news", json={"ticker": "top"})            # moving a feed keeps its lines
    assert scrolling(c, "top") == {"news": ["one", "two"], "scores": ["3 - 1"]}
    assert c.post(f"{API}/feed/news", json={"ticker": "nope"}).status_code == 404
    assert c.get(f"{API}/items", params={"ticker": "nope"}).status_code == 404


def test_adding_to_a_new_feed_can_name_its_ticker(c):
    c.post(f"{API}/ticker/top", json={})
    assert c.get(f"{API}/feed/alerts/add", params={"text": "hi", "ticker": "top"}).json()["created_feed"]
    assert scrolling(c, "top") == {"alerts": ["hi"]}
    assert c.get(f"{API}/feed/x/add", params={"text": "hi", "ticker": "nope"}).status_code == 404


def test_deleting_a_ticker_keeps_its_feeds(c):
    c.post(f"{API}/ticker/top", json={})
    c.post(f"{API}/feed/scores", json={"ticker": "top", "items": ["3 - 1"]})
    r = c.get(f"{API}/ticker/top/delete").json()
    assert r == {"ok": True, "deleted": "top", "moved_feeds": ["scores"], "to": "main"}
    assert scrolling(c, "main")["scores"] == ["3 - 1"]
    assert c.get(f"{API}/feed/scores").json()["feed"]["ticker"] == "main"


def test_an_announcement_can_go_to_another_ticker(c):
    c.post(f"{API}/ticker/top", json={})
    assert c.get(f"{API}/say", params={"text": "hello"}).json()["feed"] == "announce"
    assert c.get(f"{API}/say", params={"text": "hello main", "ticker": "main"}).json()["feed"] == "announce"
    assert c.get(f"{API}/say", params={"text": "up here", "ticker": "top"}).json()["feed"] == "announce-top"
    assert scrolling(c, "top") == {"announce-top": ["up here"]}
    assert scrolling(c, "main")["announce"] == ["hello", "hello main"]
    assert c.get(f"{API}/say", params={"text": "x", "ticker": "nope"}).status_code == 404


# ------------------------------------------------------------------ hidden lines

def test_a_hidden_line_is_kept_but_does_not_scroll(c, real_world):
    c.post(f"{API}/feed/bank", json={"values": {"alice": 1300, "bob": 250, "carol": 9}})
    r = c.get(f"{API}/feed/bank/hide", params={"key": "bob"}).json()
    assert (r["ok"], r["hidden"], r["matched"], r["changed"]) == (True, True, 1, 1)
    assert scrolling(c)["bank"] == ["alice: 1,300", "carol: 9"]
    feed = c.get(f"{API}/feed/bank").json()["feed"]
    assert [(it["key"], it["hidden"]) for it in feed["items"]] == [("alice", False), ("bob", True), ("carol", False)]
    assert c.get(f"{API}/status").json()["hidden"] == 1
    saved = json.loads((real_world.config / "ticker_feeds.json").read_text(encoding="utf-8"))
    bank = [f for f in saved["feeds"] if f["name"] == "bank"][0]
    assert [it["hidden"] for it in bank["items"]] == [False, True, False]         # it is saved, hidden
    assert c.get(f"{API}/feed/bank/hide", params={"key": "bob"}).json()["changed"] == 0     # already hidden
    bob = feed["items"][1]["id"]
    r = c.get(f"{API}/feed/bank/show", params={"key": "bob"}).json()
    assert r["changed"] == 1 and r["items"] == [{"id": bob, "key": "bob", "display": "bob: 250"}]
    assert scrolling(c)["bank"] == ["alice: 1,300", "bob: 250", "carol: 9"]


def test_lines_are_picked_by_id_keys_text_or_all(c):
    c.post(f"{API}/feed/news", json={"items": ["one", "two", {"key": "k3", "text": "three"}, {"key": "k4", "text": "four"}]})
    ids = [it["id"] for it in c.get(f"{API}/feed/news").json()["feed"]["items"]]
    c.get(f"{API}/feed/news/hide", params={"id": ids[0]})
    c.get(f"{API}/feed/news/hide", params={"text": "two"})
    assert scrolling(c)["news"] == ["three", "four"]
    assert c.get(f"{API}/feed/news/hide", params={"keys": "k3,k4"}).json()["changed"] == 2
    assert "news" not in scrolling(c)                             # nothing of it is left on air
    assert c.post(f"{API}/feed/news/show", json={"ids": ids[:2]}).json()["changed"] == 2
    assert scrolling(c)["news"] == ["one", "two"]
    assert c.get(f"{API}/feed/news/hide", params={"all": 1}).json()["changed"] == 2
    assert c.get(f"{API}/feed/news/show", params={"all": 1}).json()["changed"] == 4
    assert c.get(f"{API}/feed/news/hide").status_code == 400      # nothing named
    assert c.get(f"{API}/feed/nope/hide", params={"all": 1}).status_code == 404
    assert c.get(f"{API}/feed/news/hide", params={"key": "nobody"}).json()["matched"] == 0


def test_writing_to_a_hidden_line_keeps_it_hidden(c):
    c.post(f"{API}/feed/bank", json={"values": {"alice": 1300, "bob": 250}})
    c.get(f"{API}/feed/bank/hide", params={"key": "bob"})
    r = c.get(f"{API}/feed/bank/set", params={"key": "bob", "value": 300}).json()         # one line
    assert r["updated"] and r["item"]["hidden"] and r["item"]["value"] == 300
    c.post(f"{API}/feed/bank", json={"values": {"alice": 1, "bob": 2, "dave": 3}})        # the whole feed
    assert scrolling(c)["bank"] == ["alice: 1", "dave: 3"]
    # saying so brings it back, in a bulk write or on one line
    c.post(f"{API}/feed/bank", json={"items": [{"key": "bob", "value": 2, "hidden": False}]})
    assert scrolling(c)["bank"] == ["bob: 2"]
    c.get(f"{API}/feed/bank/set", params={"key": "bob", "hidden": 1})
    assert "bank" not in scrolling(c)
    c.get(f"{API}/feed/bank/set", params={"key": "bob", "hidden": 0})
    assert scrolling(c)["bank"] == ["bob: 2"]


def test_a_line_can_be_saved_hidden_for_later(c):
    r = c.get(f"{API}/feed/later/add", params={"text": "Raid incoming", "key": "raid", "hidden": 1, "ttl": 30}).json()
    assert r["item"]["hidden"] and r["item"]["expires_at"] is None
    assert "later" not in scrolling(c)
    c.get(f"{API}/feed/later/show", params={"key": "raid"})
    assert scrolling(c)["later"] == ["Raid incoming"]


def test_a_hidden_line_does_not_run_out_and_starts_again_when_shown(c, clock, mod):
    c.post(f"{API}/feed/later", json={"ttl": 600})
    c.get(f"{API}/feed/later/add", params={"text": "soon", "key": "a"})
    item = lambda: c.get(f"{API}/feed/later").json()["feed"]["items"][0]
    assert item()["expires_at"] == clock["now"] + 600
    c.get(f"{API}/feed/later/hide", params={"key": "a"})
    assert item()["expires_at"] is None
    clock["now"] += 5000
    c.get(f"{API}/feed/later/show", params={"key": "a"})
    assert item()["expires_at"] == clock["now"] + 600             # the feed's lifetime, from now
    c.get(f"{API}/feed/later/hide", params={"key": "a"})
    c.get(f"{API}/feed/later/show", params={"key": "a", "ttl": 30})
    assert item()["expires_at"] == clock["now"] + 30
    c.get(f"{API}/feed/later/hide", params={"key": "a"})
    c.get(f"{API}/feed/later/show", params={"key": "a", "ttl": 0})
    assert item()["expires_at"] is None                           # 0 = until removed
    # the panel's Save (a bulk write) un-hiding a line restarts its lifetime as well
    c.get(f"{API}/feed/later/hide", params={"key": "a"})
    c.post(f"{API}/feed/later", json={"items": [{**item(), "hidden": False}]})
    assert item()["expires_at"] == clock["now"] + 600


def test_the_limit_counts_only_lines_that_scroll(c):
    c.post(f"{API}/feed/top3", json={"sort": "value_desc", "limit": 2, "template": "{key}",
                                     "values": {"a": 30, "b": 20, "c": 10}})
    assert scrolling(c)["top3"] == ["a", "b"]
    c.get(f"{API}/feed/top3/hide", params={"key": "a"})
    assert scrolling(c)["top3"] == ["b", "c"]


def test_a_feeds_file_written_by_hand_can_hide_lines(real_world):
    (real_world.config / "ticker_feeds.json").write_text(json.dumps({"feeds": [
        {"name": "news", "ticker": "gone", "items": ["one", {"text": "two", "hidden": True}]}]}), encoding="utf-8")
    load(real_world)
    c = TestClient(real_world.app)
    assert scrolling(c) == {"news": ["one"]}
    assert c.get(f"{API}/feed/news").json()["feed"]["ticker"] == "main"       # a ticker that is gone: the first one


# ------------------------------------------------------------------ the sockets and the pages

def test_the_overlay_is_told_every_ticker_and_which_feed_is_on_which(c):
    c.post(f"{API}/ticker/top", json={"angle": 12})
    c.post(f"{API}/feed/news", json={"items": ["one", {"text": "two", "hidden": True}]})
    c.post(f"{API}/feed/scores", json={"ticker": "top", "items": ["3 - 1"]})
    with c.websocket_connect("/ticker/ws/overlay") as ws:
        cfg, feeds = ws.receive_json(), ws.receive_json()
    assert cfg["type"] == "config" and [(t["name"], t["angle"]) for t in cfg["tickers"]] == [("main", 0), ("top", 12)]
    assert feeds["type"] == "feeds"
    assert [(f["name"], f["ticker"], [it["text"] for it in f["items"]]) for f in feeds["feeds"]] == \
        [("news", "main", ["one"]), ("scores", "top", ["3 - 1"])]
    with c.websocket_connect("/ticker/ws/panel") as ws:
        cfg, feeds = ws.receive_json(), ws.receive_json()
    assert [t["name"] for t in cfg["tickers"]] == ["main", "top"]
    news = [f for f in feeds["feeds"] if f["name"] == "news"][0]
    assert [it["hidden"] for it in news["items"]] == [False, True]            # the panel sees the hidden line


def test_the_pages_have_the_new_bits(c):
    overlay = c.get("/ticker/overlay").text
    for bit in ("function Ticker(", "rotate(", "--glide", "ticker="):
        assert bit in overlay, bit
    panel = c.get("/ticker").text
    for bit in ('id="tk-tabs"', 'id="tk-add"', 'id="g-a"', 'id="g-glide"', "k-ticker", "i-show",
                'id="say-ticker"', "/hide", "overlay?ticker="):
        assert bit in panel, bit
    # every style key the server keeps has a control on the panel
    mod = importlib.import_module("hexcast_plugins.ticker.ticker")
    for key in mod.DEFAULT_CONFIG:
        if key in ("visible", "box_x", "box_y", "box_w", "box_h", "angle", "glide"):
            continue                                              # the placement box / Show-Hide buttons
        assert f"['{key}'," in panel, key


# ------------------------------------------------------------------ a place per OBS scene

def test_a_place_per_obs_scene(c, mod):
    """With OBS Link: in one scene a ticker can sit somewhere else or not be shown; its look is the same everywhere."""
    import asyncio
    plugin = importlib.import_module("hexcast_plugins.ticker.plugin")
    r = c.post(f"{API}/config", json={"scene": "Gaming", "box_y": 0, "angle": 999, "speed": 5, "visible": False}).json()
    assert r["scene"] == "Gaming" and r["own"] == {"box_y": 0.0, "angle": -81.0, "visible": False}   # cleaned; speed is not a place
    assert r["config"]["box_y"] == 0.0 and c.get(f"{API}/config").json()["box_y"] == 91.0
    of = lambda m: {t["name"]: (t["box_y"], t["visible"]) for t in m["tickers"]}
    with c.websocket_connect("/ticker/ws/overlay") as ws, c.websocket_connect("/ticker/ws/overlay?preview=1&scene=Gaming") as pv, \
            c.websocket_connect("/ticker/ws/panel") as pn:
        assert of(ws.receive_json()) == {"main": (91.0, True)} and of(pv.receive_json()) == {"main": (0.0, False)}
        m = pn.receive_json()
        assert of(m) == {"main": (91.0, True)} and m["scenes"] == {"Gaming": {"main": r["own"]}} and m["scene"] == ""
        ws.receive_json(), pv.receive_json(), pn.receive_json()                    # the feeds
        asyncio.run(plugin.scene_changed("Gaming"))                                # OBS goes to Gaming: the overlay follows
        assert of(ws.receive_json()) == {"main": (0.0, False)}
        pv.receive_json(), pn.receive_json()
        assert c.get(f"{API}/status").json()["scene"] == "Gaming"
        c.post(f"{API}/config", json={"scene": "Gaming", "visible": True})
        assert of(ws.receive_json()) == {"main": (0.0, True)}
        c.post(f"{API}/config", json={"speed": 300})                               # the look is every scene's
        got = ws.receive_json()["tickers"][0]
        assert got["speed"] == 300 and got["box_y"] == 0.0
        c.post(f"{API}/config", json={"scene": "Gaming", "reset": True})
        assert of(ws.receive_json()) == {"main": (91.0, True)}
    assert mod.SCENES == {} and "scenes" not in json.loads(mod.CONFIG_PATH.read_text(encoding="utf-8"))
    c.post(f"{API}/config", json={"scene": "Talk", "box_x": 5})
    assert mod.load_scenes() == {"Talk": {"main": {"box_x": 5.0}}}                 # kept in config/ticker.json
    assert c.post(f"{API}/config", json={"scene": "Talk", "ticker": "nope", "box_x": 5}).status_code == 404
    c.post(f"{API}/config", json={"scene": "Talk", "reset": True})
    mod.LIVE_SCENE = ""
