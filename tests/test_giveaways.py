"""Giveaways: prizes (with rules of their own), who can win (everyone in chat, or who typed the entry word while
entries were open; followers for long enough, subscribers - any ticked group, every eligible viewer with the same
chance), the exclusions, the show (entries -> draw -> reveal -> away), rerolls and codes, the API and the sockets - on
the shared Twitch connection, without the Twitch plugin. Nothing talks to Twitch: who is in chat, the chat lines, the
follower and subscriber checks and posting in chat are replaced."""

import asyncio
import collections
import importlib
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("websockets")

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "catalog" / "giveaways" / "static"
SCOPES = ["user:read:chat", "user:write:chat", "moderator:read:chatters", "moderator:read:followers",
          "channel:read:subscriptions"]
CONFIGS = ("giveaways.json", "giveaways_entries.json", "twitch_core.json", "twitch_secrets.json")
NOW = time.time()
DAY = 86400


@pytest.fixture
def world(real_world):
    real_world.installer.install("giveaways")
    real_world.host.load_all()
    assert {"giveaways", "twitch_core"} == set(real_world.host.loaded), real_world.host.errors
    yield real_world
    for name in CONFIGS:
        (real_world.config / name).unlink(missing_ok=True)


class Twitch:
    """Who is in chat, who follows since when, who subscribes - and the chat lines posted."""

    def __init__(self):
        self.chat = [("hexacore_ai", "1"), ("alice", "2"), ("bob", "3"), ("carol", "4"), ("nightbot", "5"), ("dave", "6")]
        self.follows = {"2": NOW - 30 * DAY, "3": NOW - 2 * 3600, "6": NOW - 400 * DAY}     # alice 30 days, bob 2 hours, dave
        self.subs = {"4": "1000"}                                                         # carol
        self.sent = []
        self.at = []                                                                      # when each line was posted
        self.follow_checks = 0


@pytest.fixture
def tw(world, monkeypatch):
    gw = importlib.import_module("hexcast_plugins.giveaways.giveaways")
    tc = gw.tc
    t = Twitch()

    async def chatters(channel=""):
        return [{"user_id": uid, "user_login": login, "user_name": login.title()} for login, uid in t.chat]

    async def followed_at(user_id, channel=""):
        t.follow_checks += 1
        return t.follows.get(user_id)

    async def subscribers(user_ids, channel=""):
        return {u: t.subs[u] for u in user_ids if u in t.subs}

    async def send_chat(text, channel=""):
        t.sent.append((text, channel))
        t.at.append(time.time())
        return {"ok": True}

    async def nothing():
        pass

    for name, fn in (("chatters", chatters), ("followed_at", followed_at), ("subscribers", subscribers),
                     ("send_chat", send_chat)):
        monkeypatch.setattr(tc, name, fn)
    monkeypatch.setattr(tc.RUNNER, "ensure_started", nothing)
    tc.CONFIG["channels"] = tc.normalise_channels([{"login": "hexacore_ai"}])
    tc.SECRETS.accounts = {"1": tc.Account({"access_token": "t", "user_id": "1", "user_login": "hexacore_ai", "scopes": SCOPES})}
    tc.STATE.sync_channels()
    # a quick show: no countdown, no hold, no chat delay (the real ones are seconds)
    monkeypatch.setitem(gw.NUMBERS, "countdown", (0, 60))
    gw.CONFIG.update({"countdown": 0, "hold": 0, "announce_delay": 0})
    t.gw = gw
    return t


def run(coro):
    return asyncio.run(coro)


def everyone():
    return {"everyone": True, "followers": False, "follow_seconds": 0, "subs": False}


def prize(gw, **kw):
    p = gw.clean_prize({"name": "Steam key: Hades", "description": "A roguelike", "quantity": 2, "codes": ["AAA", "BBB"], **kw})
    gw.CONFIG["prizes"].append(p)
    return p


def wait_for(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    raise AssertionError("timed out")


# ---------------------------------------------------------------- prizes and settings

def test_a_prize_is_checked(tw):
    gw = tw.gw
    p = gw.clean_prize({"name": "  Hoodie ", "codes": "X1\n\n X2 \n", "image": "/media/giveaways/hoodie.png", "quantity": "3"})
    assert (p["name"], p["codes"], p["quantity"], p["image"]) == ("Hoodie", ["X1", "X2"], 3, "/media/giveaways/hoodie.png")
    for bad, why in (({"quantity": -1}, "quantity"), ({"image": "file:///etc/passwd"}, "picture"), ({"image": "/media/../x"}, "picture"),
                     ({"codes": 7}, "codes")):
        with pytest.raises(gw.Problem, match=why):
            gw.clean_prize(bad)
    assert gw.public_prize(p)["codes"] == 2                                   # what the overlay and bots see: a count


def test_the_api_keeps_prizes_and_settings_and_never_lets_the_winners_list_be_written(world, tw):
    gw = tw.gw
    c = TestClient(world.app)
    r = c.post("/giveaways/api/prizes", json={"name": "Hoodie", "codes": ["C1"], "id": "mine"})
    pid = r.json()["prize"]["id"]
    assert r.status_code == 200 and pid != "mine"
    assert c.post("/giveaways/api/prizes", json={"description": "no name"}).json()["error"] == "a prize needs its name"
    assert c.post(f"/giveaways/api/prizes/{pid}", json={"quantity": 5}).json()["prize"]["codes"] == ["C1"]
    assert c.post("/giveaways/api/prizes/nope", json={"quantity": 5}).status_code == 404
    r = c.post("/giveaways/api/config", json={"eligible": {"followers": True}, "look": {"accent": "#00ff00"},
                                              "history": [{"id": "fake"}], "exclude": "NightBot\n@StreamElements, nightbot"})
    cfg = r.json()["config"]
    assert cfg["eligible"]["followers"] is True and cfg["eligible"]["everyone"] is True       # merged, not replaced
    assert cfg["look"]["accent"] == "#00ff00" and cfg["look"]["title"] == "GIVEAWAY"
    assert cfg["history"] == [] and cfg["exclude"] == "nightbot, streamelements"
    for bad in ({"countdown": -1}, {"look": {"accent": "red"}}, {"look": {"position": "sideways"}}, {"channel": "no way"}):
        assert c.post("/giveaways/api/config", json=bad).status_code == 400, bad
    status = c.get("/giveaways/api/status").json()
    assert "C1" not in str(status) and status["prizes"][0]["codes"] == 1                     # never the codes
    assert c.get("/giveaways/api/config").json()["prizes"][0]["codes"] == ["C1"]             # (the tab's own call has them)
    assert c.post(f"/giveaways/api/prizes/{pid}/delete").json() == {"ok": True} and gw.CONFIG["prizes"] == []


# ---------------------------------------------------------------- who can win

def test_the_broadcaster_hexcast_and_bots_never_win(tw):
    gw = tw.gw
    tw.chat.append(("hexbot", "9"))
    gw.tc.SECRETS.accounts["9"] = gw.tc.Account({"access_token": "t", "user_id": "9", "user_login": "HexBot", "scopes": SCOPES})
    pool, in_chat = run(gw.pool("hexacore_ai"))
    assert in_chat == 7 and {u["login"] for u in pool} == {"alice", "bob", "carol", "dave"}


def test_everyone_in_chat_has_the_same_chance(tw):
    gw = tw.gw
    pool, _ = run(gw.pool("hexacore_ai"))
    seen = collections.Counter(run(gw.pick(pool, everyone(), "hexacore_ai"))["login"] for _ in range(2000))
    assert set(seen) == {"alice", "bob", "carol", "dave"} and min(seen.values()) > 380              # ~500 each


def test_followers_for_long_enough_or_subscribers(tw):
    gw = tw.gw
    pool, _ = run(gw.pool("hexacore_ai"))
    followers_week = {"everyone": False, "followers": True, "follow_seconds": 7 * DAY, "subs": False}
    wins = {run(gw.pick(pool, followers_week, "hexacore_ai"))["login"] for _ in range(200)}
    assert wins == {"alice", "dave"}                                                         # bob followed 2 hours ago
    any_follower = {**followers_week, "follow_seconds": 0}
    assert {run(gw.pick(pool, any_follower, "hexacore_ai"))["login"] for _ in range(200)} == {"alice", "bob", "dave"}
    subs = {"everyone": False, "followers": False, "follow_seconds": 0, "subs": True}
    assert {run(gw.pick(pool, subs, "hexacore_ai"))["login"] for _ in range(50)} == {"carol"}
    both = {**followers_week, "subs": True}
    seen = collections.Counter(run(gw.pick(pool, both, "hexacore_ai"))["login"] for _ in range(1500))
    assert set(seen) == {"alice", "carol", "dave"} and min(seen.values()) > 380              # the union, evenly
    with pytest.raises(gw.Problem, match="tick who can win"):
        run(gw.pick(pool, {"everyone": False, "followers": False, "follow_seconds": 0, "subs": False}, "hexacore_ai"))


def test_followers_are_looked_up_only_as_names_come_up(tw):
    gw = tw.gw
    tw.chat = [(f"viewer{i}", str(100 + i)) for i in range(3000)]
    tw.follows = {str(100 + i): NOW - DAY for i in range(3000)}                            # everyone follows
    pool, _ = run(gw.pool("hexacore_ai"))
    run(gw.pick(pool, {"everyone": False, "followers": True, "follow_seconds": 0, "subs": False}, "hexacore_ai"))
    assert tw.follow_checks == 1                                                            # not 3000
    tw.follows = {}
    with pytest.raises(gw.Problem, match="first 500"):
        run(gw.pick(pool, {"everyone": False, "followers": True, "follow_seconds": 0, "subs": False}, "hexacore_ai"))


# ---------------------------------------------------------------- the show

def test_a_draw_reveals_records_announces_and_hands_out_a_code(world, tw):
    gw = tw.gw
    p = prize(gw)
    gw.CONFIG["message"] = "GG @{winner} ({login}) - {prize}!"
    with TestClient(world.app) as c, c.websocket_connect("/giveaways/ws/overlay") as ov, c.websocket_connect("/giveaways/ws") as panel:
        assert ov.receive_json()["show"]["state"] == "idle"
        panel.receive_json(), panel.receive_json()                                            # hello, status
        r = c.post("/giveaways/api/draw", json={"prize": p["id"]})
        assert r.status_code == 200
        d = r.json()["draw"]
        who, names = gw.SHOW["winner"], gw.SHOW["names"]
        winner = who["login"]
        assert "winner" not in d and winner in {"alice", "bob", "carol", "dave"} and d["pool"] == 4 and d["in_chat"] == 6
        assert who["name"] not in names or len(names) == 1                 # the jumble is everyone else
        drawing = ov.receive_json()["show"]
        assert drawing["state"] == "drawing" and "AAA" not in str(drawing) and drawing["prize"]["codes"] == 2
        wait_for(lambda: gw.SHOW.get("state") == "revealed" or gw.SHOW.get("state") == "idle")
        event = next(m for m in iter(panel.receive_json, None) if m.get("type") == "event")
        assert event["event"] == "winner" and event["winner"]["login"] == winner
        wait_for(lambda: tw.sent)
        shown = c.get("/giveaways/api/status").json()["show"]
        assert shown["entry"] == gw.CONFIG["history"][0]["id"] and "AAA" not in str(shown)   # the tab finds the code by it
    entry = gw.CONFIG["history"][0]
    assert entry["winner"]["login"] == winner and entry["code"] == "AAA" and entry["prize"] == "Steam key: Hades"
    assert gw.CONFIG["prizes"][0]["quantity"] == 1 and gw.CONFIG["prizes"][0]["codes"] == ["BBB"]
    assert tw.sent == [(f"GG @{winner.title()} ({winner}) - Steam key: Hades!", "hexacore_ai")]


def test_nobody_but_the_overlay_hears_who_won_while_the_names_roll(world, tw):
    gw = tw.gw
    p = prize(gw)
    gw.CONFIG["countdown"] = 1
    with TestClient(world.app) as c, c.websocket_connect("/giveaways/ws") as bot, c.websocket_connect("/giveaways/ws/overlay") as ov:
        ov.receive_json(), bot.receive_json(), bot.receive_json()
        said = [c.post("/giveaways/api/draw", json={"prize": p["id"]}).json(), c.get("/giveaways/api/status").json()]
        assert said[1]["show"]["state"] == "drawing"
        assert ov.receive_json()["show"]["winner"]                                # the reel has to know where to land
        for m in iter(bot.receive_json, None):
            if m.get("event") == "winner":
                break
            said.append(m)
        login = m["winner"]["login"]
        assert len(said) >= 3 and login not in str(said).lower() and "names" not in str(said)
        after = next(m for m in iter(bot.receive_json, None) if m["type"] == "status")["status"]
        assert (after["show"]["state"], after["show"]["winner"]["login"]) == ("revealed", login)


def test_a_reroll_gives_the_prize_back_and_draws_without_that_winner(world, tw):
    gw = tw.gw
    p = prize(gw, quantity=1, codes=["ONLY"])
    gw.CONFIG["exclude_winners"] = False
    with TestClient(world.app) as c:
        c.post("/giveaways/api/draw", json={"prize": p["id"]})
        first = gw.SHOW["winner"]["login"]
        wait_for(lambda: gw.CONFIG["history"])
        assert gw.CONFIG["prizes"][0]["quantity"] == 0
        assert "no Steam key: Hades left" in c.post("/giveaways/api/draw", json={"prize": p["id"]}).json()["error"]
        r = c.post("/giveaways/api/reroll")                                                 # allowed with none left
        assert r.status_code == 200
        second = gw.SHOW["winner"]["login"]
        wait_for(lambda: len(gw.CONFIG["history"]) == 2)
    assert second != first
    new, old = gw.CONFIG["history"]
    assert old["rerolled"] is True and new["code"] == "ONLY" and new["winner"]["login"] == second
    assert gw.CONFIG["prizes"][0]["quantity"] == 0 and gw.CONFIG["prizes"][0]["codes"] == []
    with TestClient(world.app) as c:
        assert "already drawn again" in c.post("/giveaways/api/reroll", json={"entry": old["id"]}).json()["error"]


def test_past_winners_sit_out_until_the_list_is_cleared(world, tw):
    gw = tw.gw
    p = prize(gw, quantity=10, codes=[])
    tw.chat = [("hexacore_ai", "1"), ("alice", "2"), ("bob", "3")]
    with TestClient(world.app) as c:
        winners = []
        for _ in range(2):
            c.post("/giveaways/api/draw", json={"prize": p["id"]})
            winners.append(gw.SHOW["winner"]["login"])
            wait_for(lambda: gw.SHOW.get("state") != "drawing")
        assert sorted(winners) == ["alice", "bob"]
        r = c.post("/giveaways/api/draw", json={"prize": p["id"]})
        assert r.status_code == 400 and "none left after the exclusions" in r.json()["error"]
        c.post("/giveaways/api/history/clear")
        assert c.post("/giveaways/api/draw", json={"prize": p["id"]}).status_code == 200


def test_nobody_who_qualifies_is_said_in_numbers(world, tw):
    gw = tw.gw
    p = prize(gw)
    tw.subs = {}
    c = TestClient(world.app)
    r = c.post("/giveaways/api/draw", json={"prize": p["id"], "eligible": {"everyone": False, "subs": True}})
    assert r.status_code == 400 and r.json()["error"] == "nobody can win: 6 in chat, 4 after the exclusions, none of them subscribers"
    assert gw.SHOW == {"state": "idle"} and gw.CONFIG["eligible"]["everyone"] is True       # a one-off, settings untouched


def test_one_draw_at_a_time_and_cancel_means_nobody_wins(world, tw):
    gw = tw.gw
    p = prize(gw)
    gw.CONFIG["countdown"] = 30
    with TestClient(world.app) as c:
        assert c.post("/giveaways/api/draw", json={"prize": p["id"]}).status_code == 200
        assert c.post("/giveaways/api/draw", json={"prize": p["id"]}).status_code == 409
        assert c.post("/giveaways/api/hide").status_code == 409                              # a countdown is cancelled, not hidden
        assert c.post("/giveaways/api/cancel").json() == {"ok": True}
        assert gw.SHOW == {"state": "idle"} and c.post("/giveaways/api/cancel").status_code == 400
    assert gw.CONFIG["history"] == [] and gw.CONFIG["prizes"][0]["quantity"] == 2 and tw.sent == []


def test_show_the_prize_then_hide_it(world, tw):
    gw = tw.gw
    p = prize(gw)
    with TestClient(world.app) as c, c.websocket_connect("/giveaways/ws/overlay") as ov:
        ov.receive_json()
        assert c.post("/giveaways/api/show", json={"prize": p["id"]}).status_code == 200
        shown = ov.receive_json()["show"]
        assert shown["state"] == "showing" and shown["prize"]["name"] == "Steam key: Hades" and "AAA" not in str(shown)
        assert c.post("/giveaways/api/hide").json() == {"ok": True}
        assert ov.receive_json()["show"] == {"state": "idle"}


def test_a_test_in_the_preview_reaches_only_the_preview(world, tw):
    gw = tw.gw
    prize(gw)
    with TestClient(world.app) as c, c.websocket_connect("/giveaways/ws/overlay") as obs, \
            c.websocket_connect("/giveaways/ws/overlay?preview=1") as pv:
        obs.receive_json(), pv.receive_json()
        r = c.post("/giveaways/api/test", json={"where": "preview"})
        assert r.status_code == 200 and r.json()["draw"]["test"] is True
        m = pv.receive_json()
        assert m["preview_only"] is True and m["show"]["state"] == "drawing" and m["show"]["winner"]["name"] in gw.TEST_NAMES
        assert gw.SHOW == {"state": "idle"}                                                # the stream's overlay never saw it
        c.post("/giveaways/api/show", json={"prize": gw.CONFIG["prizes"][0]["id"]})
        assert obs.receive_json()["show"]["state"] == "showing"                            # (the first thing OBS got)
    assert gw.CONFIG["history"] == [] and tw.sent == []


def test_who_can_win_right_now(world, tw):
    gw = tw.gw
    c = TestClient(world.app)
    assert c.get("/giveaways/api/pool").json() == {"ok": True, "channel": "hexacore_ai", "in_chat": 6, "pool": 4,
                                                   "subs": None, "groups": "everyone in chat"}
    gw.CONFIG["eligible"] = {"everyone": False, "followers": True, "follow_seconds": 3 * DAY, "subs": True}
    d = c.get("/giveaways/api/pool").json()
    assert d["subs"] == 1 and d["groups"] == "followers (for 3 days) or subscribers"


def test_status_says_why_a_draw_cannot_work(world, tw):
    gw = tw.gw
    c = TestClient(world.app)
    assert c.get("/giveaways/api/status").json()["problem"] == ""
    gw.tc.SECRETS.accounts["1"].rec["scopes"] = ["user:read:chat"]                          # signed in before Giveaways
    gw.CONFIG["draw_from"] = "chat"                                                         # a draw from who is in chat
    assert "moderator:read:chatters" in c.get("/giveaways/api/status").json()["problem"]
    gw.CONFIG["draw_from"] = "entries"                      # who types the word is seen without it; saying how is not
    assert "user:write:chat" in c.get("/giveaways/api/status").json()["problem"]
    gw.CONFIG.update(enter_posts=0, enter_closed="")
    assert c.get("/giveaways/api/status").json()["problem"] == ""


def test_the_socket_draws_for_a_bot(world, tw):
    gw = tw.gw
    p = prize(gw)
    with TestClient(world.app) as c, c.websocket_connect("/giveaways/ws") as ws:
        assert "draw" in ws.receive_json()["commands"]
        ws.receive_json()
        ws.send_json({"cmd": "draw", "prize": p["id"], "rid": 7})
        r = next(m for m in iter(ws.receive_json, None) if m.get("type") == "result")
        assert r["ok"] and r["rid"] == 7 and r["draw"]["pool"] == 4 and "winner" not in r["draw"]
        ws.send_json({"cmd": "pool", "rid": 8})
        r = next(m for m in iter(ws.receive_json, None) if m.get("type") == "result" and m.get("rid") == 8)
        assert r["ok"] and r["in_chat"] == 6
        ws.send_json({"cmd": "update_prize", "rid": 9, "quantity": 3})
        r = next(m for m in iter(ws.receive_json, None) if m.get("type") == "result" and m.get("rid") == 9)
        assert r["ok"] is False and "needs `id`" in r["error"]


def test_prize_pictures_are_uploaded_listed_and_deleted(world, tw, monkeypatch, tmp_path):
    gw = tw.gw
    monkeypatch.setattr(gw, "IMAGE_DIR", tmp_path / "giveaways")
    c = TestClient(world.app)
    assert c.get("/giveaways/api/images").json() == {"images": []}
    up = c.post("/giveaways/api/images", files={"file": ("../My Prize!.PNG", b"\x89PNG....", "image/png")})
    assert up.status_code == 200 and up.json()["url"] == "/media/giveaways/My_Prize.png"
    assert c.post("/giveaways/api/images", files={"file": ("x.exe", b"MZ", "application/octet-stream")}).status_code == 400
    assert c.post("/giveaways/api/images/delete", json={"name": "../../My_Prize.png"}).json()["images"] == []


def test_how_a_picture_sits_on_the_card_is_kept_and_checked(tw):
    gw = tw.gw
    p = gw.clean_prize({"name": "Mobo", "image": "/media/giveaways/a.png"})
    assert p["pic"] == gw.PIC_DEFAULTS and p["cut"] is None                    # one from before 1.3 looks as it did
    p = gw.clean_prize({"pic": {"zoom": 150.4, "frame": False, "fit": "contain"},
                        "cut": {"src": "/media/giveaways/raw.jpg", "tolerance": 30, "spots": [[0.5, 2]]}}, p)
    assert p["pic"] == {"fit": "contain", "zoom": 150, "x": 0, "y": 0, "size": 300, "frame": False}
    assert p["cut"] == {"src": "/media/giveaways/raw.jpg", "tolerance": 30, "shadows": True, "everywhere": False,
                        "spots": [[0.5, 1.0]]}
    assert gw.clean_prize({"pic": {"x": -20}}, p)["pic"]["zoom"] == 150         # only what is sent changes
    assert gw.clean_prize({"name": "Board"}, p)["cut"] == p["cut"]
    assert gw.clean_prize({"image": "/media/giveaways/b.png"}, p)["cut"] is None  # another picture: not cut out
    for bad in ({"pic": {"zoom": 5}}, {"pic": {"x": "left"}}, {"pic": {"fit": "squash"}}, {"pic": 3}, {"cut": {"src": "file:///x"}},
                {"cut": {"tolerance": 3}}, {"cut": {"src": "/media/x.png", "spots": [1]}}):
        with pytest.raises(gw.Problem):
            gw.clean_prize(bad)
    assert gw.PIC_DEFAULTS["zoom"] == 100
    seen = gw.public_prize(p)
    assert seen["pic"]["zoom"] == 150 and "cut" not in seen


def test_a_picture_changed_while_it_is_on_the_overlay_changes_there(world, tw):
    gw = tw.gw
    c = TestClient(world.app)
    pid = c.post("/giveaways/api/prizes", json={"name": "PSU", "image": "/media/giveaways/a.png"}).json()["prize"]["id"]
    with c.websocket_connect("/giveaways/ws/overlay") as ws:
        ws.receive_json()
        first = c.post("/giveaways/api/show", json={"prize": pid}).json()["show"]
        assert ws.receive_json()["show"]["prize"]["pic"]["zoom"] == 100
        c.post(f"/giveaways/api/prizes/{pid}", json={"image": "/media/giveaways/b.png", "pic": {"zoom": 140}})
        show = ws.receive_json()["show"]
        assert (show["id"], show["prize"]["image"], show["prize"]["pic"]["zoom"]) == (first["id"], "/media/giveaways/b.png", 140)
        assert gw.SHOW["state"] == "showing"


def test_a_linked_picture_is_copied_into_the_library(world, tw, monkeypatch, tmp_path):
    gw = tw.gw
    monkeypatch.setattr(gw, "IMAGE_DIR", tmp_path / "giveaways")
    real = gw.httpx.AsyncClient

    def site(request):
        if request.url.path == "/psu.jpg":
            return gw.httpx.Response(200, content=b"JPG", headers={"content-type": "image/jpeg"})
        return gw.httpx.Response(200, content=b"<html>", headers={"content-type": "text/html"}) if request.url.path == "/page" else gw.httpx.Response(403)

    monkeypatch.setattr(gw.httpx, "AsyncClient", lambda **kw: real(**{**kw, "transport": gw.httpx.MockTransport(site)}))
    c = TestClient(world.app)
    fetch = lambda url: c.post("/giveaways/api/images/fetch", json={"url": url})
    assert fetch("https://shop.example/psu.jpg?w=9").json()["url"] == "/media/giveaways/psu.jpg"
    again = fetch("https://shop.example/psu.jpg").json()                       # never over one that is there
    assert again["url"] != "/media/giveaways/psu.jpg" and len(again["images"]) == 2
    assert "not a png" in fetch("https://shop.example/page").json()["error"]
    assert "403" in fetch("https://shop.example/x").json()["error"]
    assert fetch("/media/giveaways/psu.jpg").status_code == 400


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_background_is_cut_out_but_not_the_white_on_the_product(tmp_path):
    js = tmp_path / "cut.js"
    js.write_text((STATIC / "cutout.js").read_text(encoding="utf-8") + """
const W = 60, H = 40, d = new Uint8ClampedArray(W * H * 4);
const put = (x, y, v) => { const o = (y * W + x) * 4; d[o] = d[o + 1] = d[o + 2] = v; d[o + 3] = 255; };
for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) put(x, y, 250 + (x + y) % 5);          // white, a little noisy
for (let y = 10; y < 30; y++) for (let x = 15; x < 45; x++) put(x, y, 20);                      // a black box
for (let y = 10; y < 30; y++) put(14, y, 135);                                                  // its soft left edge
for (let y = 17; y < 23; y++) for (let x = 25; x < 35; x++) put(x, y, 255);                     // a white label on it
const a = (r, x, y) => r.data[(y * W + x) * 4 + 3], c = (r, x, y) => r.data[(y * W + x) * 4];
const need = (ok, why) => { if (!ok) { console.error(why); process.exit(1); } };
let r = HexCutout.run(d, W, H, {tolerance: 20});
need(a(r, 0, 0) === 0 && a(r, 59, 39) === 0, 'the background stays');
need(a(r, 20, 12) === 255 && a(r, 30, 20) === 255, 'the product or its label went');
need(a(r, 14, 20) > 90 && a(r, 14, 20) < 170 && c(r, 14, 20) < 40, 'the soft edge keeps a light fringe');
need(JSON.stringify(r.box) === '[14,10,31,20]', 'box ' + r.box);
need(a(HexCutout.run(d, W, H, {tolerance: 20, everywhere: true}), 30, 20) === 0, 'everywhere left the label');
r = HexCutout.run(d, W, H, {tolerance: 20, spots: [[0.5, 0.5]]});
need(a(r, 30, 20) === 0 && a(r, 20, 12) === 255, 'the clicked spot');
need(HexCutout.run(new Uint8ClampedArray(W * H * 4).fill(255), W, H, {}).box === null, 'all gone: no box');
need(HexCutout.plainWhite(d, W, H) && !HexCutout.plainWhite(new Uint8ClampedArray(W * H * 4), W, H), 'plainWhite');
// a soft shadow under the box, getting darker towards it
for (let y = 30; y < 38; y++) for (let x = 15; x < 45; x++) put(x, y, 250 - 7 * (38 - y));
need(a(HexCutout.run(d, W, H, {tolerance: 5}), 30, 30) === 0, 'the shadow stays');
need(a(HexCutout.run(d, W, H, {tolerance: 5}), 30, 29) === 255 && a(HexCutout.run(d, W, H, {tolerance: 5}), 30, 20) === 255, 'the shadow took the product');
need(a(HexCutout.run(d, W, H, {tolerance: 5, shadows: false}), 30, 30) > 0, 'shadows: false');
const big = new Uint8ClampedArray(200 * 200 * 4).fill(255), dot = (x, y) => big.set([20, 20, 20], (y * 200 + x) * 4);
for (let y = 50; y < 150; y++) for (let x = 50; x < 150; x++) dot(x, y);
dot(20, 20); dot(21, 20);
r = HexCutout.run(big, 200, 200, {});
need(JSON.stringify(r.box) === '[50,50,100,100]', 'a stray speck stays: ' + r.box);
need(d[3] === 255, 'the original was changed');
""", encoding="utf-8")
    r = subprocess.run(["node", str(js)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


def test_the_tab_overlay_and_dot(world, tw):
    c = TestClient(world.app)
    page = c.get("/giveaways").text
    assert "TwitchConnect.mount" in page and "moderator:read:chatters" in page
    assert "/giveaways/ws/overlay" in c.get("/giveaways/overlay").text
    nav = [i for i in world.host.nav_items() if i["id"] == "giveaways"]
    assert nav and nav[0]["href"] == "/giveaways"


def _node():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    return node


@pytest.mark.parametrize("page", ["giveaways_panel.html", "giveaways_overlay.html"])
def test_the_page_scripts_are_valid_javascript(page, tmp_path):
    html = (STATIC / page).read_text(encoding="utf-8")
    js = tmp_path / (page + ".js")
    js.write_text("\n".join(re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S)), encoding="utf-8")
    for f in (js, STATIC / "nav.js"):
        r = subprocess.run([_node(), "--check", str(f)], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr


def test_the_overlay_lands_the_reel_on_the_winner():
    """The overlay's own logic in node: the strip ends with the winner, and the reveal shows them."""
    out = subprocess.run([_node(), "-e", r"""
      const fs = require('fs'), vm = require('vm');
      const html = fs.readFileSync(%s, 'utf8');
      const js = [...html.matchAll(/<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/g)].map(m => m[1]).join('\n');
      const els = {};
      const el = (id) => els[id] || (els[id] = { id, style: { setProperty(){}, }, classList: { add(){}, remove(){}, toggle(){} },
        setAttribute(k, v){ this[k] = v; }, getAttribute(k){ return this[k]; }, innerHTML: '', textContent: '', className: '',
        children: [], getContext(){ return { clearRect(){}, save(){}, restore(){}, translate(){}, rotate(){}, fillRect(){} }; },
        querySelector(){ return null; }, getBoundingClientRect(){ return { left: 0, top: 0, width: 100, height: 100 }; } });
      const sb = { document: { getElementById: el }, window: { innerWidth: 1920, innerHeight: 1080, addEventListener(){} },
        location: { search: '', protocol: 'http:', host: 'h', origin: 'http://h' }, performance: { now: () => 0 },
        requestAnimationFrame(){ return 1; }, cancelAnimationFrame(){}, setTimeout(){ return 1; }, clearTimeout(){},
        WebSocket: function(){ }, Math, JSON, String, encodeURIComponent, parseInt, console };
      sb.window.addEventListener = () => {}; sb.addEventListener = () => {};
      vm.createContext(sb);
      vm.runInContext(js.replace("window.addEventListener('message'", "(()=>{})('message'"), sb);
      const show = { state: 'drawing', id: 'x', countdown: 5, elapsed: 0, hold: 0, names: ['A', 'B', 'C'],
                     winner: { name: 'Winner', login: 'winner' }, prize: { name: 'P' } };
      const n = sb.buildStrip(show);
      const strip = els['strip'].innerHTML;
      sb.reveal(show, false);
      console.log(JSON.stringify({ n, last: strip.split('<div>').pop(), foot: els['foot'].textContent, cls: els['card'].className }));
    """ % repr(str(STATIC / "giveaways_overlay.html"))], capture_output=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    import json
    r = json.loads(out.stdout)
    assert r["n"] == 35 and r["last"] == "Winner</div>" and r["foot"] == "@Winner wins!" and "revealed" in r["cls"]


def test_a_place_per_obs_scene(world, tw):
    """With the OBS Link plugin the card can sit somewhere else in a scene, be another size, or stay hidden."""
    gv = importlib.import_module("hexcast_plugins.giveaways.giveaways")
    c = TestClient(world.app)
    try:
        assert c.get("/giveaways/api/scenes").json()["scenes"] == {}
        assert c.post("/giveaways/api/config", json={"scene": "Gaming", "position": "sideways"}).status_code == 400
        r = c.post("/giveaways/api/config", json={"scene": "Gaming", "position": "top", "scale": 500, "hidden": True, "title": "X"}).json()
        assert r["own"] == {"position": "top", "scale": 200, "hidden": True}
        assert r["look"]["position"] == "top" and r["look"]["title"] == gv.CONFIG["look"]["title"]
        assert gv.CONFIG["look"]["position"] == "center" and "hidden" not in gv.CONFIG["look"]
        assert gv.load_scenes() == {"Gaming": r["own"]}
        with c.websocket_connect("/giveaways/ws/overlay") as live, c.websocket_connect("/giveaways/ws/overlay?scene=Gaming") as fixed, \
                c.websocket_connect("/giveaways/ws/overlay?preview=1") as preview:
            assert live.receive_json()["look"]["position"] == "center"
            assert fixed.receive_json()["look"]["hidden"] is True
            assert "hidden" not in preview.receive_json()["look"]
            asyncio.run(gv.scene_changed("Gaming"))
            assert live.receive_json()["look"]["position"] == "top"
            assert fixed.receive_json()["look"]["position"] == "top"
            assert preview.receive_json()["look"]["position"] == "center"          # the tab's preview is sent its look by the tab
        # a key sent as null goes back to the Look's; reset drops the scene's own
        r = c.post("/giveaways/api/config", json={"scene": "Gaming", "position": None, "hidden": None}).json()
        assert r["own"] == {"scale": 200}
        assert c.post("/giveaways/api/config", json={"scene": "Gaming", "reset": True}).json()["scenes"] == {}
        plugin = importlib.import_module("hexcast_plugins.giveaways.plugin")
        assert asyncio.iscoroutinefunction(plugin.scene_changed)
    finally:
        gv.SCENES, gv.LIVE_SCENE = {}, ""
        gv.SCENES_PATH.unlink(missing_ok=True)


# ---------------------------------------------------------------- entries: who types the word is in

def chat(c, gw, login, text, channel="hexacore_ai"):
    """A chat line, through the Twitch connection's own hook (in the app's event loop)."""
    msg = {"type": "chat", "channel": channel, "text": text,
           "user": {"id": f"u-{login}", "login": login, "name": login.title()}}
    c.portal.call(gw.tc._emit, gw.tc.HOOKS.chat, msg, gw.tc.ChannelRT(channel))


def events(ws, until):
    """The panel socket's events, up to and with the one named `until`."""
    out = []
    for m in iter(ws.receive_json, None):
        if m.get("type") == "event":
            out.append(m)
            if m["event"] == until:
                return out


def test_a_prize_has_rules_of_its_own_and_the_entry_settings_are_checked(world, tw):
    gw = tw.gw
    p = gw.clean_prize({"name": "GPU", "rules": "  Lower 48 US\n   only. ", "quantity": 1})
    assert p["rules"] == "Lower 48 US only." and gw.public_prize(p)["rules"] == "Lower 48 US only."
    assert len(gw.clean_prize({"rules": "x" * 999})["rules"]) == 300
    assert gw.DEFAULT_CONFIG["draw_from"] == "entries" and gw.DEFAULT_CONFIG["enter_word"] == "!enter"
    c = TestClient(world.app)
    cfg = c.post("/giveaways/api/config", json={"enter_word": " !Ticket ", "enter_seconds": 30, "enter_posts": "2",
                                                "draw_from": "chat"}).json()["config"]
    assert (cfg["enter_word"], cfg["enter_seconds"], cfg["enter_posts"], cfg["draw_from"]) == ("!Ticket", 30, 2, "chat")
    for bad in ({"enter_word": "two words"}, {"enter_word": ""}, {"enter_seconds": 5}, {"enter_posts": 6},
                {"draw_from": "raffle"}):
        assert c.post("/giveaways/api/config", json=bad).status_code == 400, bad


def test_how_to_enter_is_said_spread_out_to_a_last_call(tw):
    gw = tw.gw
    assert gw.post_times(60, 3) == [0, 25, 50]                      # as entries open, halfway-ish, 10 seconds left
    assert gw.post_times(30, 3) == [0, 10, 20]
    assert gw.post_times(120, 5) == [0, 27.5, 55, 82.5, 110]
    assert gw.post_times(60, 1) == [0] and gw.post_times(60, 0) == []


def test_entries_take_who_types_the_word_once_and_the_draw_is_from_them_only(world, tw):
    gw = tw.gw
    p = prize(gw, rules="Lower 48 US only.")
    gw.CONFIG["message"] = "GG @{winner}: {prize}. {rules}"
    with TestClient(world.app) as c, c.websocket_connect("/giveaways/ws/overlay") as ov, \
            c.websocket_connect("/giveaways/ws") as panel:
        ov.receive_json(), panel.receive_json(), panel.receive_json()
        r = c.post("/giveaways/api/open", json={"prize": p["id"]})
        assert r.status_code == 200 and r.json()["entries"]["count"] == 0
        show = ov.receive_json()["show"]
        assert (show["state"], show["word"], show["seconds"], show["count"], show["closed"]) == ("entries", "!enter", 60, 0, False)
        assert show["prize"]["rules"] == "Lower 48 US only." and "AAA" not in str(show)
        wait_for(lambda: tw.sent)                                       # how to enter, as entries open
        assert tw.sent == [("Giveaway: Steam key: Hades! Type !enter in chat to enter - 60 seconds left. Lower 48 US only.",
                            "hexacore_ai")]
        for login, text, channel in (("alice", "!enter", "hexacore_ai"), ("alice", "!ENTER please", "hexacore_ai"),  # once
                                     ("bob", "hi", "hexacore_ai"), ("dave", "!enterx", "hexacore_ai"),     # not the word
                                     ("carol", "!enter", "hexacore_ai_beta"),                            # another channel
                                     ("nightbot", "!enter", "hexacore_ai"), ("hexacore_ai", "!enter", "hexacore_ai"),
                                     ("eve", "  !Enter", "hexacore_ai")):          # not in Twitch's chatters list: in
            chat(c, gw, login, text, channel)
        e = c.get("/giveaways/api/entries").json()
        assert e["open"] and e["count"] == 2 and e["latest"] == ["Eve", "Alice"] and e["word"] == "!enter"
        assert next(m for m in iter(ov.receive_json, None) if m["show"].get("count") == 2)["show"]["state"] == "entries"
        assert c.post("/giveaways/api/close").json() == {"ok": True, "entries": 2}
        seen = events(panel, "winner")
        wait_for(lambda: len(tw.sent) == 3)
    assert [m["event"] for m in seen] == ["entries_open", "entries_closed", "winner"]
    entry = gw.CONFIG["history"][0]
    assert entry["winner"]["login"] in {"alice", "eve"} and entry["code"] == "AAA"
    assert (entry["how"], entry["entries"], entry["pool"]) == ("entries", 2, 2)       # not the 4 in chat
    assert gw.CONFIG["prizes"][0]["quantity"] == 1 and gw.ROUND is None
    assert set(tw.sent[1:]) == {("Entries are closed: 2 entered. Good luck!", "hexacore_ai"),
                                (f"GG @{entry['winner']['name']}: Steam key: Hades. Lower 48 US only.", "hexacore_ai")}


def test_entries_close_by_themselves_with_the_last_call_on_time(world, tw, monkeypatch):
    gw = tw.gw
    p = prize(gw)
    monkeypatch.setitem(gw.NUMBERS, "enter_seconds", (1, 600))
    gw.CONFIG.update(enter_posts=3, enter_message="{word}: {left} left", enter_closed="")
    with TestClient(world.app) as c:
        t0 = time.time()
        assert c.post("/giveaways/api/open", json={"prize": p["id"], "seconds": 3}).status_code == 200
        chat(c, gw, "bob", "!enter")
        wait_for(lambda: gw.CONFIG["history"], timeout=8)
        took = time.time() - t0
        wait_for(lambda: len(tw.sent) == 4)
    assert 2.9 <= took < 4.5
    assert [t for t, _ in tw.sent[:3]] == ["!enter: 3 seconds left", "!enter: 2 seconds left", "!enter: 1 second left"]
    gaps = [round(a - tw.at[0], 1) for a in tw.at[1:3]]
    assert 0.8 <= gaps[0] <= 1.4 and 1.8 <= gaps[1] <= 2.4, gaps
    assert gw.CONFIG["history"][0]["winner"]["login"] == "bob"           # (and no closing line: it was left empty)


def test_nobody_entered_puts_the_prize_back_up(world, tw):
    gw = tw.gw
    p = prize(gw)
    with TestClient(world.app) as c, c.websocket_connect("/giveaways/ws") as panel:
        panel.receive_json(), panel.receive_json()
        c.post("/giveaways/api/open", json={"prize": p["id"]})
        c.post("/giveaways/api/close")
        failed = events(panel, "entries_failed")[-1]
        wait_for(lambda: gw.ROUND is None)
    assert failed["error"] == "nobody entered" and failed["entries"] == 0
    assert gw.SHOW["state"] == "showing" and gw.SHOW["prize"]["id"] == p["id"]
    assert gw.CONFIG["history"] == [] and gw.CONFIG["prizes"][0]["quantity"] == 2
    assert len(tw.sent) == 1                                            # the how-to line; no "closed: 0 entered"


def test_while_entries_are_open_nothing_else_starts_and_cancel_means_nobody_wins(world, tw):
    gw = tw.gw
    p = prize(gw)
    empty = prize(gw, name="Hoodie", quantity=0)
    with TestClient(world.app) as c:
        assert "no Hoodie left" in c.post("/giveaways/api/open", json={"prize": empty["id"]}).json()["error"]
        assert c.post("/giveaways/api/open", json={"prize": p["id"]}).status_code == 200
        for path, body in (("open", {"prize": p["id"]}), ("draw", {"prize": p["id"]}), ("show", {"prize": p["id"]}),
                           ("hide", None), ("test", {"where": "stream"}), ("reroll", None)):
            r = c.post(f"/giveaways/api/{path}", json=body)
            assert r.status_code in (409, 400) and "entries are open" in r.json()["error"] or path == "reroll", (path, r.json())
        assert c.post("/giveaways/api/test", json={"where": "preview"}).status_code == 200   # the tab's own preview
        chat(c, gw, "alice", "!enter")
        assert c.post("/giveaways/api/cancel").json() == {"ok": True}
        assert gw.SHOW == {"state": "idle"} and gw.ROUND is None
        chat(c, gw, "bob", "!enter")                                    # too late: nothing is open
        assert c.post("/giveaways/api/close").json()["error"] == "no entries are open"
        assert c.post("/giveaways/api/enter", json={"login": "bob"}).json()["error"] == "no entries are open"
    assert gw.CONFIG["history"] == [] and gw.CONFIG["prizes"][0]["quantity"] == 2


def test_a_reroll_draws_again_from_the_same_entrants(world, tw):
    gw = tw.gw
    p = prize(gw, quantity=1, codes=[])
    with TestClient(world.app) as c:
        c.post("/giveaways/api/open", json={"prize": p["id"]})
        chat(c, gw, "alice", "!enter")
        chat(c, gw, "eve", "!enter")
        c.post("/giveaways/api/close")
        wait_for(lambda: gw.CONFIG["history"])
        first = gw.CONFIG["history"][0]["winner"]["login"]
        r = c.post("/giveaways/api/reroll")
        assert r.status_code == 200
        d = r.json()["draw"]
        wait_for(lambda: len(gw.CONFIG["history"]) == 2)
        assert {first, gw.CONFIG["history"][0]["winner"]["login"]} == {"alice", "eve"}             # never someone who only sat in chat
        assert (d["entries"], d["pool"]) == (2, 1) and "entrants" not in d and "entrants" not in str(gw.status())
        kept = gw.load_entrants()                                            # (kept on disk: a restart keeps them)
        assert [sorted(u["login"] for u in kept[h["id"]]) for h in gw.CONFIG["history"]] == [["alice", "eve"]] * 2
        c.post("/giveaways/api/history/clear")
    assert gw.ENTRANTS == {} and not gw.ENTRANTS_PATH.exists()


def test_a_bot_enters_people_and_reads_the_entries(world, tw, monkeypatch):
    gw = tw.gw
    p = prize(gw)
    looked = []

    async def lookup_user(login, acct):
        looked.append(login)
        return {"id": "77", "login": login} if login == "zed" else None

    monkeypatch.setattr(gw.tc, "lookup_user", lookup_user)
    with TestClient(world.app) as c, c.websocket_connect("/giveaways/ws") as ws:
        assert {"open", "close", "enter", "entries"} <= set(ws.receive_json()["commands"])
        ws.receive_json()
        assert c.get("/giveaways/api/entries").json() == {"ok": True, "open": False}
        c.post("/giveaways/api/open", json={"prize": p["id"], "eligible": {"everyone": False, "followers": True}})
        r = c.post("/giveaways/api/enter", json={"login": "@Zed", "name": "Zed"}).json()
        assert r == {"ok": True, "entered": True, "why": "", "count": 1} and looked == ["zed"]   # followers need the id
        assert c.post("/giveaways/api/enter", json={"login": "nobody_here"}).json()["error"] == "Twitch has no user 'nobody_here'"
        r = c.post("/giveaways/api/enter", json={"login": "zed", "id": "77"}).json()
        assert r["entered"] is False and r["why"] == "zed is in already"
        assert "never wins" in c.post("/giveaways/api/enter", json={"login": "nightbot", "id": "5"}).json()["why"]
        ws.send_json({"cmd": "entries", "rid": 3})
        got = next(m for m in iter(ws.receive_json, None) if m.get("type") == "result" and m.get("rid") == 3)
        assert got["ok"] and got["count"] == 1 and got["latest"] == ["Zed"] and got["left"] > 50
        assert gw.ROUND["entrants"]["zed"]["id"] == "77"
        c.post("/giveaways/api/cancel")


def test_who_can_win_is_said_in_words(tw):
    who = tw.gw.who_can_win
    e = {"everyone": False, "followers": True, "follow_seconds": 7 * DAY, "subs": False}
    assert who(e) == "followers of 7+ days" and who({**e, "follow_seconds": DAY}) == "followers of 1+ days"
    assert who({**e, "follow_seconds": 0, "subs": True}) == "followers or subscribers"
    assert who({**e, "followers": False, "subs": True}) == "subscribers" and who(everyone()) == ""


def test_entries_say_who_can_win_and_how_many_of_them_can(world, tw, monkeypatch):
    gw = tw.gw
    monkeypatch.setattr(gw, "CHECK_PAUSE", 0)
    tw.follows.update({"u-alice": NOW - 30 * DAY, "u-bob": NOW - 3600})
    tw.subs["u-carol"] = "1000"
    p = prize(gw)
    rule = {"everyone": False, "followers": True, "follow_seconds": 7 * DAY, "subs": True}
    with TestClient(world.app) as c:
        none = {"everyone": False, "followers": False, "subs": False}
        assert "tick who can win" in c.post("/giveaways/api/open", json={"prize": p["id"], "eligible": none}).json()["error"]
        show = c.post("/giveaways/api/open", json={"prize": p["id"], "eligible": rule}).json()["show"]
        assert (show["who"], show["qualified"]) == ("followers of 7+ days or subscribers", 0)
        wait_for(lambda: tw.sent)
        assert tw.sent[0][0].endswith("60 seconds left. Only followers of 7+ days or subscribers can win.")
        for login in ("alice", "bob", "carol", "eve"):                        # bob: an hour; eve: does not follow
            chat(c, gw, login, "!enter")
        wait_for(lambda: tw.follow_checks == 3 and gw.SHOW.get("qualified") == 2)
        e = c.get("/giveaways/api/entries").json()
        assert (e["count"], e["qualified"], e["who"]) == (4, 2, show["who"])
        r = gw.ROUND
        gw.CONFIG["enter_message"] = "{word}: {who} only"                     # said where the message wants it
        assert gw.how_to_enter(r, 5) == "!enter: followers of 7+ days or subscribers only"
        gw.CONFIG["enter_message"] = "x" * 500
        assert len(gw.how_to_enter(r, 5)) == 500 and gw.how_to_enter(r, 5).endswith("can win.")
        gw.CONFIG["enter_message"] = ""
        assert gw.how_to_enter(r, 5) == ""
        c.post("/giveaways/api/close")
        wait_for(lambda: gw.CONFIG["history"])
        assert gw.CONFIG["history"][0]["winner"]["login"] in {"alice", "carol"}
        gw.CONFIG["show_qualified"] = False                                   # not asked for: nobody is looked up
        wait_for(lambda: gw.ROUND is None)
        before = tw.follow_checks
        show = c.post("/giveaways/api/open", json={"prize": p["id"], "eligible": rule}).json()["show"]
        chat(c, gw, "bob", "!enter")
        time.sleep(0.5)
        assert show["qualified"] is None and show["who"] and tw.follow_checks == before
        c.post("/giveaways/api/cancel")


def test_an_overlay_from_before_an_update_is_noticed(world, tw):
    gw = tw.gw
    with TestClient(world.app) as c:
        assert gw.VERSION and f"PAGE_VERSION = '{gw.VERSION}'" in c.get("/giveaways/overlay").text
        old = lambda: c.get("/giveaways/api/status").json()["old_overlays"]
        with c.websocket_connect(f"/giveaways/ws/overlay?v={gw.VERSION}") as new, \
                c.websocket_connect("/giveaways/ws/overlay?preview=1") as pv:
            assert new.receive_json()["version"] == gw.VERSION and pv.receive_json() and old() == 0
            with c.websocket_connect("/giveaways/ws/overlay") as ws:            # a page from 1.3 or older
                ws.receive_json()
                assert old() == 1
            wait_for(lambda: old() == 0)


def test_a_refusal_by_twitch_only_loses_the_number(world, tw, monkeypatch):
    gw = tw.gw
    p = prize(gw)

    async def refused(user_id, channel=""):
        raise gw.tc.TwitchError("no")

    monkeypatch.setattr(gw.tc, "followed_at", refused)
    with TestClient(world.app) as c:
        c.post("/giveaways/api/open", json={"prize": p["id"], "eligible": {"everyone": False, "followers": True}})
        chat(c, gw, "bob", "!enter")
        wait_for(lambda: gw.SHOW.get("qualified", 0) is None)
        assert c.get("/giveaways/api/entries").json()["count"] == 1 and gw.SHOW["state"] == "entries"
        c.post("/giveaways/api/cancel")


def test_a_test_with_entries_plays_them_first_and_in_the_preview_only(world, tw, monkeypatch):
    gw = tw.gw
    monkeypatch.setattr(gw, "TEST_ENTRY_SECONDS", 1)
    prize(gw)
    with TestClient(world.app) as c, c.websocket_connect("/giveaways/ws/overlay") as obs, \
            c.websocket_connect("/giveaways/ws/overlay?preview=1") as pv:
        obs.receive_json(), pv.receive_json()
        r = c.post("/giveaways/api/test", json={"where": "preview", "entries": True}).json()
        assert r["draw"]["state"] == "entries" and r["draw"]["test"] is True
        seen = []
        for m in iter(pv.receive_json, None):
            assert m["preview_only"] is True
            seen.append(m["show"])
            if m["show"]["state"] == "drawing":
                break
        assert seen[0]["state"] == "entries" and seen[0]["count"] == 0 and seen[0]["word"] == "!enter"
        assert [s["closed"] for s in seen[:-1]][-1] is True and seen[-1]["test"] is True
        assert gw.SHOW == {"state": "idle"}                                  # the stream's overlay never saw it
        c.post("/giveaways/api/show", json={"prize": gw.CONFIG["prizes"][0]["id"]})
        assert obs.receive_json()["show"]["state"] == "showing"              # (the first thing OBS got)
        assert c.post("/giveaways/api/test", json={"where": "stream", "entries": True}).status_code == 200
        assert gw.SHOW["state"] == "entries" and gw.SHOW["test"] is True and gw.ROUND is None
        assert c.post("/giveaways/api/cancel").json() == {"ok": True}
    assert gw.CONFIG["history"] == [] and tw.sent == []


def test_the_overlay_shows_the_word_the_time_and_who_is_in():
    """The overlay's entries card in node: the word, the count, then closed; a prize's rules as small print."""
    out = subprocess.run([_node(), "-e", r"""
      const fs = require('fs'), vm = require('vm');
      const html = fs.readFileSync(%s, 'utf8');
      const js = [...html.matchAll(/<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/g)].map(m => m[1]).join('\n');
      const els = {};
      const el = (id) => els[id] || (els[id] = { id, style: { setProperty(){}, }, classList: { add(){}, remove(){}, toggle(){} },
        setAttribute(k, v){ this[k] = v; }, getAttribute(k){ return this[k]; }, innerHTML: '', textContent: '', className: '',
        children: [], getContext(){ return { clearRect(){}, save(){}, restore(){}, translate(){}, rotate(){}, fillRect(){} }; },
        querySelector(){ return null; }, getBoundingClientRect(){ return { left: 0, top: 0, width: 100, height: 100 }; } });
      let frame = null;
      const sb = { document: { getElementById: el }, window: { innerWidth: 1920, innerHeight: 1080, addEventListener(){} },
        location: { search: '', protocol: 'http:', host: 'h', origin: 'http://h' }, performance: { now: () => 0 },
        requestAnimationFrame(fn){ frame = fn; return 1; }, cancelAnimationFrame(){}, setTimeout(){ return 1; }, clearTimeout(){},
        WebSocket: function(){ }, Math, JSON, String, encodeURIComponent, parseInt, console };
      sb.addEventListener = () => {};
      vm.createContext(sb);
      vm.runInContext(js.replace("window.addEventListener('message'", "(()=>{})('message'"), sb);
      const out = {};
      const show = { state: 'entries', id: 'r1', word: '!enter', seconds: 60, elapsed: 15, count: 0, closed: false,
                     prize: { name: 'GPU', description: 'A card', rules: 'Lower 48 <US> only' } };
      sb.play(show, false);
      frame(0);
      out.open = { cls: els['card'].className, word: els['word'].textContent, a: els['call-a'].textContent,
                   foot: els['foot'].textContent, num: String(els['enum'].textContent), rules: els['rules'].innerHTML };
      sb.play(Object.assign({}, show, { count: 3 }), false);
      out.three = els['foot'].textContent;
      out.nowho = els['who'].textContent;
      sb.play(Object.assign({}, show, { count: 3, who: 'followers of 7+ days', qualified: 2 }), false);
      out.who = [els['who'].textContent, els['foot'].textContent];
      sb.play(Object.assign({}, show, { count: 3, closed: true }), false);
      frame(1000);
      out.closed = { cls: els['card'].className, a: els['call-a'].textContent, num: String(els['enum'].textContent), foot: els['foot'].textContent };
      sb.play({ state: 'showing', id: 's1', prize: { name: 'Mug' } }, false);
      out.norules = els['rules'].innerHTML;
      console.log(JSON.stringify(out));
    """ % repr(str(STATIC / "giveaways_overlay.html"))], capture_output=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    import json
    r = json.loads(out.stdout)
    assert r["open"] == {"cls": "on entries", "word": "!enter", "a": "Type", "foot": "Be the first to enter!", "num": "45",
                         "rules": "<b>Rules</b>Lower 48 &lt;US&gt; only"}
    assert r["three"] == "3 entered" and r["nowho"] == ""
    assert r["who"] == ["Only followers of 7+ days can win", "3 entered - 2 can win"]
    assert r["closed"] == {"cls": "on entries closed", "a": "Entries are closed", "num": "0", "foot": "3 entered"}
    assert r["norules"] == ""
