"""Bot-Free Redeems: rows checked, which row a redeem / command / cheer plays, who may and the cooldowns, why a sound
did not play, the status the tab shows, the reward list, the tab's routes, and the Twitch alerts keeping their own
clip quiet for a redeem that plays here. Nothing talks to Twitch (Helix is replaced, the connection never starts)
and nothing reaches a soundboard: its routes are replaced by a fake one that records what played."""

import asyncio
import importlib
import re
import shutil
import subprocess
import types
from pathlib import Path
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("websockets")

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "catalog" / "bot_free_redeems" / "static"
CONFIGS = ("bot_free_redeems.json", "twitch_core.json", "twitch_secrets.json", "twitch.json", "twitch_queue.json")
SCOPES = ["user:read:chat", "channel:read:redemptions", "bits:read"]
CHATTY = SCOPES + ["user:write:chat"]
REDEEM = "channel.channel_points_custom_reward_redemption.add"


@pytest.fixture
def world(real_world):
    real_world.installer.install("bot_free_redeems")
    real_world.host.load_all()
    assert {"bot_free_redeems", "twitch_core"} == set(real_world.host.loaded), real_world.host.errors
    yield real_world
    for name in CONFIGS:
        (real_world.config / name).unlink(missing_ok=True)


class Board:
    """The soundboard's /api/list and /api/play, faked: `played` lists the clips, `reply` (code, body) answers
    every play instead."""

    def __init__(self):
        self.played, self.reply = [], None
        self.clips = {"audio": ["airhorn", "bonk", "ding"], "video": ["wow"]}
        self.things, self.thrown, self.throw_reply = None, [], (200, {"ok": True})    # the Throw plugin (None: not installed)
        self.groups = None                                                            # its groups (Throw 1.5+)

    async def call(self, path, body=None):
        if path == "/api/list":
            return 200, self.clips
        if path == "/throw/api/objects":
            return (404, {}) if self.things is None else (200, {"ok": True, "objects": self.things,
                                                                **({"groups": self.groups} if self.groups is not None else {})})
        if path in ("/throw/api/throw", "/throw/api/bullseye"):
            if self.things is None:
                return 404, {}
            self.thrown.append("bullseye" if path.endswith("bullseye") else body)
            return self.throw_reply
        if self.reply is not None:
            return self.reply
        self.played.append(unquote(path.rsplit("/", 1)[1]))
        return 200, {"ok": True, "delivered": 1}


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def time(self):
        return self.now


def _quiet(tc, monkeypatch):
    async def nothing():
        pass
    monkeypatch.setattr(tc.RUNNER, "ensure_started", nothing)            # no connection to Twitch


@pytest.fixture
def rd(world, monkeypatch):
    mod = importlib.import_module("hexcast_plugins.bot_free_redeems.redeems")
    _quiet(mod.tc, monkeypatch)
    mod.board = Board()
    monkeypatch.setattr(mod, "soundboard", mod.board.call)
    mod.clock = Clock()
    monkeypatch.setattr(mod, "time", types.SimpleNamespace(time=mod.clock.time))
    mod.said, mod.refuse = [], ""

    async def send_chat(text, channel=""):                                  # Twitch's chat, faked: `said` lists the lines
        mod.tc.acting_account(mod.tc.channel_for(channel), "user:write:chat")
        if mod.refuse:
            raise mod.tc.TwitchError(mod.refuse)
        mod.said.append((channel, text))
        return {"ok": True}
    monkeypatch.setattr(mod.tc, "send_chat", send_chat)
    for d in (mod.RECENT, mod.SENT, mod.STATS, mod.LAST_USED, mod.LAST_BY):
        d.clear()
    return mod


def watch(tc, channels=({"login": "hexacore_ai"},), account="hexacore_ai", scopes=SCOPES):
    tc.CONFIG["channels"] = tc.normalise_channels(list(channels))
    tc.SECRETS.accounts = {"11": tc.Account({"access_token": "t", "user_id": "11", "user_login": account,
                                              "scopes": list(scopes)})} if account else {}
    tc.STATE.sync_channels()
    for r in channels:
        tc.STATE.channel(r["login"]).connected = True


def rows(rd, *rows_):
    rd.CONFIG = rd.clean_config({"on": True, "triggers": list(rows_)})
    return rd.CONFIG["triggers"]


def run(coro):
    return asyncio.run(coro)


def chat(rd, text, who="viewer", channel="hexacore_ai", mid="", bits=0, **flags):
    msg = {"id": mid, "text": text, "bits": bits, "user": {"login": who, "name": who.title()},
           "flags": {"broadcaster": False, "mod": False, "vip": False, "sub": False, **flags}, "badges": []}
    run(rd.on_chat(msg, rd.tc.STATE.channel(channel)))


def redeem(rd, reward_id, title, rid="", who="Viewer", channel="hexacore_ai"):
    ev = {"id": rid, "user_name": who, "reward": {"id": reward_id, "title": title}, "user_input": ""}
    run(rd.on_event(REDEEM, ev, None, rd.tc.STATE.channel(channel)))


def last(rd):
    return rd.RECENT[-1]


# ---------------------------------------------------------------- the rows

def test_a_row_is_checked(rd):
    t = rd.clean_trigger({"kind": "command", "command": "Airhorn, !HORN  airhorn", "clips": ["airhorn", " ", "AIRHORN", "bonk"]})
    assert t["command"] == "!airhorn !horn" and t["clips"] == ["airhorn", "bonk"]
    assert re.match(r"^[a-z0-9]{8}$", t["id"]) and t["who"] == "everyone" and t["cooldown"] == 30
    assert rd.clean_trigger({"kind": "redeem", "reward": "  Big   Airhorn  "})["reward"] == "Big Airhorn"
    assert rd.clean_trigger({"kind": "bits", "channel": "#HexacoreAI"})["channel"] == "hexacoreai"
    for bad in ({"kind": "follow"}, {"kind": "command", "who": "friends"}, {"kind": "bits", "bits": 0},
                {"kind": "command", "cooldown": "soon"}, {"kind": "redeem", "reward_id": "no spaces!"},
                {"kind": "command", "command": "!a !b !c !d !e !f"}, {"kind": "bits", "clips": [str(i) for i in range(11)]},
                {"kind": "bits", "channel": "not a channel!"}):
        with pytest.raises(rd.Problem):
            rd.clean_trigger(bad)
    cfg = rd.clean_config({"triggers": [{"id": "abcd1234", "kind": "bits"}, {"id": "abcd1234", "kind": "bits"}]})
    assert len({t["id"] for t in cfg["triggers"]}) == 2                       # a copied row gets an id of its own


# ---------------------------------------------------------------- redeems

def test_a_redeem_plays_its_rewards_sound(rd):
    watch(rd.tc)
    rows(rd, {"kind": "redeem", "reward_id": "r-1", "reward": "Airhorn", "clips": ["airhorn"]},
         {"kind": "redeem", "reward": "Bonk", "clips": ["bonk"]})
    redeem(rd, "r-1", "Airhorn (renamed on Twitch)", rid="x1")
    assert rd.board.played == ["airhorn"] and last(rd)["result"] == "played" and last(rd)["user"] == "Viewer"
    redeem(rd, "r-9", "bonk", rid="x2")                                        # found by its name
    redeem(rd, "r-9", "bonk", rid="x2")                                        # Twitch sending it twice: once
    assert rd.board.played == ["airhorn", "bonk"]
    redeem(rd, "r-5", "Hydrate", rid="x3")
    assert rd.board.played == ["airhorn", "bonk"]
    assert last(rd)["result"] == "skipped" and "no sound set" in last(rd)["note"] and last(rd)["what"] == "Hydrate"
    assert rd.STATS[rd.CONFIG["triggers"][0]["id"]]["played"] == 1


def test_switched_off_nothing_plays(rd):
    watch(rd.tc)
    rows(rd, {"kind": "redeem", "reward_id": "r-1", "clips": ["airhorn"], "on": False},
         {"kind": "command", "command": "!airhorn", "clips": ["airhorn"]})
    redeem(rd, "r-1", "Airhorn")
    rd.CONFIG["on"] = False
    chat(rd, "!airhorn")
    assert rd.board.played == []
    rd.CONFIG["on"] = True
    chat(rd, "!airhorn")
    assert rd.board.played == ["airhorn"]


# ---------------------------------------------------------------- commands

def test_a_command_is_the_first_word(rd):
    watch(rd.tc)
    rows(rd, {"kind": "command", "command": "!airhorn !horn", "clips": ["airhorn"], "cooldown": 0})
    for text in ("!AIRHORN", "!horn lol", "@hexacore_ai !airhorn"):
        chat(rd, text)
    chat(rd, "lol !airhorn")
    chat(rd, "!airhorns")
    assert rd.board.played == ["airhorn"] * 3


def test_who_may_use_a_command(rd):
    watch(rd.tc)
    rows(rd, {"kind": "command", "command": "!sub", "who": "subs", "clips": ["airhorn"], "cooldown": 0},
         {"kind": "command", "command": "!mod", "who": "mods", "clips": ["bonk"], "cooldown": 0},
         {"kind": "command", "command": "!me", "who": "broadcaster", "clips": ["ding"], "cooldown": 0})
    chat(rd, "!sub")
    assert rd.board.played == [] and "only subscribers" in last(rd)["note"]
    chat(rd, "!sub", sub=True)
    chat(rd, "!sub", vip=True)
    chat(rd, "!mod", vip=True)
    chat(rd, "!mod", mod=True)
    chat(rd, "!me", mod=True)
    chat(rd, "!me", who="hexacore_ai")                                          # the channel's own login
    assert rd.board.played == ["airhorn", "airhorn", "bonk", "ding"]
    msg = {"text": "!sub", "user": {"login": "founder"}, "flags": {}, "badges": [{"set_id": "founder", "id": "0"}]}
    run(rd.on_chat(msg, rd.tc.STATE.channel("hexacore_ai")))                   # a founder is a subscriber
    assert rd.board.played[-1] == "airhorn" and len(rd.board.played) == 5


def test_cooldowns_hold_everyone_and_the_same_viewer_but_never_the_broadcaster(rd):
    watch(rd.tc)
    rows(rd, {"kind": "command", "command": "!airhorn", "clips": ["airhorn"], "cooldown": 30, "user_cooldown": 120})
    chat(rd, "!airhorn", who="alice")
    rd.clock.now += 10
    chat(rd, "!airhorn", who="bob")
    assert rd.board.played == ["airhorn"] and "on cooldown (20 s left)" in last(rd)["note"]
    chat(rd, "!airhorn", who="hexacore_ai", broadcaster=True)                  # never held up
    assert len(rd.board.played) == 2
    rd.clock.now += 31
    chat(rd, "!airhorn", who="alice")
    assert len(rd.board.played) == 2 and "Alice used it" in last(rd)["note"]
    chat(rd, "!airhorn", who="bob")
    assert len(rd.board.played) == 3


def test_a_sound_nobody_heard_does_not_start_the_cooldown(rd):
    watch(rd.tc)
    rows(rd, {"kind": "command", "command": "!airhorn", "clips": ["airhorn"], "cooldown": 300})
    rd.board.reply = (200, {"ok": True, "delivered": 0})
    chat(rd, "!airhorn")
    assert last(rd)["result"] == "failed" and "Soundboard overlay (/overlay) is not open" in last(rd)["note"]
    rd.board.reply = (404, {"detail": "no media named 'airhorn'"})
    chat(rd, "!airhorn")
    assert "no clip 'airhorn' on the Soundboard" in last(rd)["note"]
    rd.board.reply = (200, {"ok": True, "delivered": 0, "suppressed": True, "next_in_ms": 4200})
    chat(rd, "!airhorn")
    assert "Soundboard cooldown (5 s left)" in last(rd)["note"]
    rd.board.reply = None
    chat(rd, "!airhorn")
    chat(rd, "!airhorn")
    assert rd.board.played == ["airhorn"] and "on cooldown" in last(rd)["note"]


# ---------------------------------------------------------------- bits

def test_the_biggest_bits_amount_a_cheer_reaches_wins(rd):
    watch(rd.tc)
    rows(rd, {"kind": "bits", "bits": 100, "clips": ["bonk"]}, {"kind": "bits", "bits": 1000, "clips": ["airhorn"]})
    chat(rd, "Cheer500 nice", bits=500, mid="a")
    chat(rd, "Cheer1500", bits=1500, mid="b")
    chat(rd, "Cheer1500", bits=1500, mid="b")                                  # the same line twice: once
    chat(rd, "Cheer50", bits=50, mid="c")
    assert rd.board.played == ["bonk", "airhorn"]
    assert last(rd)["result"] == "skipped" and last(rd)["what"] == "50 bits"
    assert rd.claims("channel.cheer", {"bits": 100}, "hexacore_ai") and not rd.claims("channel.cheer", {"bits": 99}, "hexacore_ai")


def test_several_sounds_never_play_the_same_one_twice_running(rd):
    watch(rd.tc)
    rows(rd, {"kind": "command", "command": "!fart", "clips": ["airhorn", "bonk"], "cooldown": 0})
    for _ in range(8):
        chat(rd, "!fart")
    p = rd.board.played
    assert len(p) == 8 and all(a != b for a, b in zip(p, p[1:]))


def test_rows_listen_in_their_own_channel(rd):
    watch(rd.tc, [{"login": "hexacore_ai"}, {"login": "hexacoreai", "label": "beta"}])
    rows(rd, {"kind": "command", "command": "!p", "clips": ["airhorn"], "cooldown": 0},
         {"kind": "command", "command": "!b", "clips": ["bonk"], "cooldown": 0, "channel": "hexacoreai"},
         {"kind": "command", "command": "!all", "clips": ["ding"], "cooldown": 0, "channel": "all"})
    for ch in ("hexacore_ai", "hexacoreai"):
        for cmd in ("!p", "!b", "!all"):
            chat(rd, cmd, channel=ch)
    assert rd.board.played == ["airhorn", "ding", "bonk", "ding"]


# ---------------------------------------------------------------- a line said in chat

def test_a_command_answers_in_chat(rd):
    watch(rd.tc, scopes=CHATTY)
    rows(rd, {"kind": "command", "command": "!discord", "message": "  Hi {user}:   https://discord.gg/x  (#{channel}, {nope}) "},
         {"kind": "command", "command": "!both", "clips": ["airhorn"], "message": "honk"})
    assert rd.CONFIG["triggers"][0]["message"] == "Hi {user}: https://discord.gg/x (#{channel}, {nope})"
    chat(rd, "!discord", who="ann", mid="1")
    assert rd.said == [("hexacore_ai", "Hi Ann: https://discord.gg/x (#hexacore_ai, {nope})")] and rd.board.played == []
    assert last(rd)["result"] == "played" and last(rd)["said"] and last(rd)["clip"] == ""
    chat(rd, "!discord", who="bob", mid="2")                                  # a text-only answer starts the cooldown too
    assert len(rd.said) == 1 and "on cooldown" in last(rd)["note"]
    chat(rd, "!both", mid="3")
    assert rd.board.played == ["airhorn"] and rd.said[-1] == ("hexacore_ai", "honk")
    assert last(rd)["clip"] == "airhorn" and last(rd)["said"] and last(rd)["note"] == ""
    assert run(rd.status())["triggers"][0]["problem"] == ""
    with pytest.raises(rd.Problem):
        rd.clean_trigger({"kind": "command", "command": "!x", "message": "x" * 501})


def test_redeems_and_cheers_say_their_line(rd):
    watch(rd.tc, scopes=CHATTY)
    rows(rd, {"kind": "redeem", "reward": "Hydrate", "message": "{user} redeemed {reward}!"},
         {"kind": "bits", "bits": 100, "message": "{bits} bits from {user}"})
    redeem(rd, "r1", "Hydrate", rid="a", who="Ann")
    chat(rd, "cheer250", who="bob", bits=250, mid="9")
    assert [t for _, t in rd.said] == ["Ann redeemed Hydrate!", "250 bits from Bob"]
    # a row that only talks plays no sound: the Twitch alert keeps its own clip
    assert not rd.claims(REDEEM, {"reward": {"id": "r1", "title": "Hydrate"}}, "hexacore_ai")
    assert not rd.claims("channel.cheer", {"bits": 250}, "hexacore_ai")
    rows(rd, {"kind": "bits", "bits": 100, "message": "ty", "clips": ["ding"]})
    assert rd.claims("channel.cheer", {"bits": 250}, "hexacore_ai")


def test_hexcasts_own_line_does_not_set_the_command_off_again(rd):
    watch(rd.tc, scopes=CHATTY)
    rows(rd, {"kind": "command", "command": "!discord", "message": "!discord is https://discord.gg/x", "cooldown": 0})
    chat(rd, "!discord", who="ann", mid="1")
    chat(rd, "!discord is https://discord.gg/x", who="hexacore_ai", mid="2", broadcaster=True)     # the answer, coming back
    assert len(rd.said) == 1
    chat(rd, "!discord", who="hexacore_ai", mid="3", broadcaster=True)        # the streamer typing it is a real use
    assert len(rd.said) == 2
    rd.clock.now += 60
    chat(rd, "!discord is https://discord.gg/x", who="hexacore_ai", mid="4", broadcaster=True)     # (typed by hand, later)
    assert len(rd.said) == 3


def test_a_chat_message_needs_a_sign_in(rd):
    watch(rd.tc, account="")                                                  # anonymous chat: reads, cannot post
    rows(rd, {"kind": "command", "command": "!a", "message": "hi"},
         {"kind": "command", "command": "!b", "message": "hi", "clips": ["bonk"], "cooldown": 0})
    got = [t["problem"] for t in run(rd.status())["triggers"]]
    assert got[0] == got[1] == "chat message: not signed in to Twitch - connect an account in the Twitch connection box"
    chat(rd, "!a", mid="1")
    assert last(rd)["result"] == "failed" and "not signed in" in last(rd)["note"]
    chat(rd, "!a", mid="2")                                                   # nothing went out: no cooldown
    assert "not signed in" in last(rd)["note"]
    chat(rd, "!b", mid="3")                                                   # the sound still plays
    assert rd.board.played == ["bonk"] and last(rd)["result"] == "played" and not last(rd)["said"]
    assert "not signed in" in last(rd)["note"]
    watch(rd.tc)                                                              # signed in long ago, without the permission
    assert "user:write:chat" in run(rd.status())["triggers"][0]["problem"]
    watch(rd.tc, scopes=CHATTY)
    rd.refuse = "Twitch dropped the chat message: blocked term"
    chat(rd, "!a", mid="4")
    assert last(rd)["note"] == "chat message: Twitch dropped the chat message: blocked term"


def test_the_test_button_says_the_line_too(world, rd):
    watch(rd.tc, scopes=CHATTY)
    c = TestClient(world.app)
    assert c.post("/redeems/api/test", json={"clips": ["wow"], "message": "hi {user}"}).json() == {"ok": True, "clip": "wow", "said": True}
    assert rd.said == [("hexacore_ai", "hi hexacore_ai")]
    assert c.post("/redeems/api/test", json={"message": "only words"}).json() == {"ok": True, "clip": "", "said": True}
    assert c.post("/redeems/api/test", json={"clips": []}).status_code == 400
    watch(rd.tc, account="")
    r = c.post("/redeems/api/test", json={"clips": ["wow"], "message": "hi"})
    assert r.status_code == 400 and r.json()["clip"] == "wow" and "not signed in" in r.json()["error"]


# ---------------------------------------------------------------- what the tab shows

def test_the_status_says_what_stops_a_row(rd):
    watch(rd.tc, account="")                                                   # anonymous chat
    rows(rd, {"kind": "command", "command": "!a", "clips": ["airhorn"]},
         {"kind": "command", "command": "!a !b", "clips": ["bonk"]},
         {"kind": "command", "command": "", "clips": ["bonk"]},
         {"kind": "bits", "bits": 100, "clips": []},
         {"kind": "bits", "bits": 200, "clips": ["gone"]},
         {"kind": "redeem", "clips": ["airhorn"]},
         {"kind": "redeem", "reward": "Airhorn", "clips": ["airhorn"]})
    got = [t["problem"] for t in run(rd.status())["triggers"]]
    assert got[0] == ""                                                         # commands need no sign-in
    assert "a row above uses the same command" in got[1]
    assert got[2].startswith("type a command") and got[3] == "pick a sound or type a chat message"
    assert "not on the Soundboard" in got[4] and "gone" in got[4]
    assert got[5] == "pick a reward" and got[6] == "redeems: not signed in to Twitch - connect an account in the Twitch connection box"
    watch(rd.tc, account="somebody_else")
    assert "own account" in run(rd.status())["triggers"][6]["problem"]
    watch(rd.tc)
    s = run(rd.status())
    assert s["triggers"][6]["problem"] == "" and s["channels"][0]["redeems"] == ""
    rd.tc.STATE.channel("hexacore_ai").subs_failed = [f"{REDEEM} (403 subscription missing proper authorization)"]
    assert "Twitch refused the redeem events (403" in run(rd.status())["triggers"][6]["problem"]
    rd.tc.STATE.channel("hexacore_ai").connected = False
    assert "not connected to #hexacore_ai's chat" in run(rd.status())["triggers"][0]["problem"]
    rd.tc.CONFIG["channels"] = []
    rd.tc.SECRETS.accounts = {}
    rd.tc.STATE.sync_channels()
    assert run(rd.status())["triggers"][0]["problem"].startswith("no channel")


def test_the_tabs_routes(world, rd):
    watch(rd.tc)
    c = TestClient(world.app)
    r = c.post("/redeems/api/config", json={"triggers": [{"kind": "command", "command": "horn", "clips": ["airhorn"]}]})
    assert r.status_code == 200 and r.json()["config"]["triggers"][0]["command"] == "!horn"
    assert c.get("/redeems/api/config").json()["triggers"][0]["clips"] == ["airhorn"]
    assert (world.config / "bot_free_redeems.json").is_file()
    assert c.post("/redeems/api/config", json={"triggers": [{"kind": "raid"}]}).status_code == 400
    assert c.post("/redeems/api/test", json={"clips": ["wow"]}).json() == {"ok": True, "clip": "wow", "said": False}
    assert rd.board.played == ["wow"] and last(rd)["kind"] == "test"
    assert c.post("/redeems/api/test", json={"clips": []}).status_code == 400
    rd.board.reply = (200, {"delivered": 0})
    r = c.post("/redeems/api/test", json={"clips": ["wow"]})
    assert r.status_code == 400 and "not open in OBS" in r.json()["error"]
    s = c.get("/redeems/api/status").json()
    assert s["on"] and s["clips"] == ["airhorn", "bonk", "ding", "wow"] and s["recent"][0]["result"] == "failed"
    with c.websocket_connect("/redeems/ws") as ws:
        m = ws.receive_json()
        assert m["type"] == "status" and m["status"]["triggers"][0]["command"] == "!horn"


def test_the_reward_list_comes_from_twitch(world, rd, monkeypatch):
    watch(rd.tc)
    rd.tc.STATE.channel("hexacore_ai").id = "11"
    asked = []

    class R:
        def __init__(self, code, body):
            self.status_code, self._body = code, body

        def json(self):
            return self._body

    answer = [R(200, {"data": [
        {"id": "b", "title": "Hydrate", "cost": 500, "is_enabled": True, "is_paused": False, "image": None,
         "default_image": {"url_1x": "https://x/1.png"}, "background_color": "#00C7AC"},
        {"id": "a", "title": "Airhorn", "cost": 100, "is_enabled": False, "is_paused": False, "image": None,
         "default_image": {}, "background_color": ""}]})]

    async def helix(method, path, *, acct, params=None, json_body=None, retry=True):
        asked.append((method, path, params, acct.user_login))
        return answer[0]

    monkeypatch.setattr(rd.tc, "helix", helix)
    c = TestClient(world.app)
    d = c.get("/redeems/api/rewards").json()
    assert d["ok"] and [w["title"] for w in d["rewards"]] == ["Airhorn", "Hydrate"]           # cheapest first
    assert d["rewards"][0]["enabled"] is False and d["rewards"][1]["image"] == "https://x/1.png"
    assert asked == [("GET", "/channel_points/custom_rewards", {"broadcaster_id": "11"}, "hexacore_ai")]
    answer[0] = R(403, {"message": "The broadcaster must have partner or affiliate status."})
    d = c.get("/redeems/api/rewards").json()
    assert not d["ok"] and "Affiliate or Partner" in d["error"] and "partner or affiliate status" in d["error"]
    watch(rd.tc, account="somebody_else")
    assert "own account" in c.get("/redeems/api/rewards").json()["error"]


# ---------------------------------------------------------------- who may use a command: followers, and the line in chat

SEES_FOLLOWERS = CHATTY + ["moderator:read:followers"]


@pytest.fixture
def fans(rd, monkeypatch):
    """Twitch's follower list, faked: fans.of[channel] = the user ids, fans.asked what was asked, fans.down an error."""
    f = types.SimpleNamespace(of={}, asked=[], down=None, slow=0)

    async def followed_at(uid, channel=""):
        f.asked.append((channel, uid))
        if f.slow:
            await asyncio.sleep(f.slow)
        if f.down:
            raise f.down
        return 1.0 if uid in f.of.get(channel, ()) else None
    monkeypatch.setattr(rd.tc, "followed_at", followed_at)
    watch(rd.tc, scopes=SEES_FOLLOWERS)
    return f


def line(text, who="ann", uid="5", mid="", bits=0, **flags):
    return {"id": mid, "text": text, "bits": bits, "user": {"id": uid, "login": who, "name": who.title()}, "flags": flags, "badges": []}


def types_(rd, *msgs, channel="hexacore_ai"):
    """Chat lines one after the other, then whatever waits for Twitch's answer runs to its end."""
    async def go():
        for m in msgs:
            await rd.on_chat(m, rd.tc.STATE.channel(channel))
        while rd.JOBS:
            await asyncio.gather(*rd.JOBS)
    run(go())


def test_a_followers_command(rd, fans):
    rows(rd, {"kind": "command", "command": "!horn", "who": "followers", "clips": ["airhorn"], "cooldown": 0})
    fans.of["hexacore_ai"] = {"7"}
    types_(rd, line("!horn"))
    assert rd.board.played == [] and last(rd)["note"] == "only followers can use it" and last(rd)["said"]
    assert rd.said == [("hexacore_ai", "@Ann that one is for followers. Hit follow and try it again, it works right away!")]
    types_(rd, line("!horn", who="fan", uid="7"))
    assert rd.board.played == ["airhorn"]
    asked = len(fans.asked)
    types_(rd, line("!horn", who="sub", uid="8", sub=True), line("!horn", who="vip", uid="9", vip=True),
           line("!horn", who="mod", uid="10", mod=True), line("!horn", who="hexacore_ai", uid="11"))
    assert len(rd.board.played) == 5 and len(fans.asked) == asked            # they need not follow, and Twitch is not asked
    ch = rd.tc.STATE.channel("hexacore_ai")
    run(rd.on_event("channel.follow", {"user_id": "5"}, "e1", ch))           # Ann follows: it works right away
    types_(rd, line("!horn"))
    assert len(rd.board.played) == 6


def test_who_follows_is_remembered_and_a_no_is_asked_again_soon(rd, fans):
    rows(rd, {"kind": "command", "command": "!horn", "who": "followers", "clips": ["airhorn"], "cooldown": 0})
    types_(rd, line("!horn"))
    types_(rd, line("!horn"))
    assert len(fans.asked) == 1
    fans.of["hexacore_ai"] = {"5"}
    rd.clock.now += rd.NOT_FOR + 1
    types_(rd, line("!horn"))
    rd.clock.now += rd.FOLLOWS_FOR - 1
    types_(rd, line("!horn"))
    assert rd.board.played == ["airhorn"] * 2 and len(fans.asked) == 2


def test_the_channel_it_was_typed_in_counts(rd, fans):
    watch(rd.tc, ({"login": "hexacore_ai"}, {"login": "second_one"}), scopes=SEES_FOLLOWERS)
    rows(rd, {"kind": "command", "command": "!horn", "who": "followers", "clips": ["airhorn"], "cooldown": 0, "channel": "all"})
    fans.of["second_one"] = {"5"}
    types_(rd, line("!horn"), channel="second_one")
    assert rd.board.played == ["airhorn"] and rd.said == []
    types_(rd, line("!horn", who="bob", uid="6"), channel="second_one")
    assert [c for c, _ in rd.said] == ["second_one"] and {c for c, _ in fans.asked} == {"second_one"}


def test_without_an_answer_from_twitch_everybody_may_and_the_row_says_so(world, rd, fans, monkeypatch):
    t = rows(rd, {"kind": "command", "command": "!horn", "who": "followers", "clips": ["airhorn"], "cooldown": 0})[0]
    c = TestClient(world.app)

    def says():
        return c.get("/redeems/api/status").json()["triggers"][0]["problem"]
    assert says() == ""
    fans.down = rd.tc.TwitchError("Twitch would not say who follows (503)")
    types_(rd, line("!horn"))
    assert rd.board.played == ["airhorn"] and "everybody can use it" in says() and "503" in says()
    fans.down = None
    types_(rd, line("!horn", who="bob", uid="6"))
    assert rd.board.played == ["airhorn"] and says() == ""                   # back: the limit holds again
    monkeypatch.setattr(rd, "ASK_MAX", 0.02)
    fans.slow = 5
    types_(rd, line("!horn", who="cat", uid="7"))
    assert len(rd.board.played) == 2 and "did not answer" in says()
    # Twitch shows the followers only to the channel and its mods: an empty answer to anybody else means nothing
    fans.slow, n = 0, len(fans.asked)
    rd.FOLLOW_ERR.clear()
    no = ["channel.follow (403 subscription missing proper authorization)"]
    rd.tc.STATE.channel("hexacore_ai").subs_failed = no
    types_(rd, line("!horn", who="dan", uid="8"))
    assert len(rd.board.played) == 3 and len(fans.asked) == n and "connect hexacore_ai again" in says()
    watch(rd.tc, account="my_bot", scopes=SEES_FOLLOWERS)
    rd.tc.STATE.channel("hexacore_ai").subs_failed = no
    assert "make it a moderator of #hexacore_ai" in says()
    watch(rd.tc, scopes=CHATTY)                                              # a sign-in from before the permission
    types_(rd, line("!horn", who="eve", uid="9"))
    assert len(rd.board.played) == 4 and "moderator:read:followers" in says()
    assert t["who"] == "followers"


def test_chat_does_not_wait_for_twitch(rd, fans):
    rows(rd, {"kind": "command", "command": "!horn", "who": "followers", "clips": ["airhorn"], "cooldown": 0},
         {"kind": "command", "command": "!bonk", "clips": ["bonk"], "cooldown": 0})
    fans.of["hexacore_ai"], fans.slow = {"5"}, 0.05
    types_(rd, line("!horn"), line("!bonk", who="bob", uid="6"))
    assert rd.board.played == ["bonk", "airhorn"]


def test_two_followers_at_once_share_the_cooldown(rd, fans):
    rows(rd, {"kind": "command", "command": "!horn", "who": "followers", "clips": ["airhorn"], "cooldown": 30})
    fans.of["hexacore_ai"], fans.slow = {"5", "6"}, 0.02
    types_(rd, line("!horn"), line("!horn", who="bob", uid="6"))
    assert rd.board.played == ["airhorn"] and "on cooldown" in last(rd)["note"]
    n = len(fans.asked)
    types_(rd, line("!horn", who="cat", uid="7"))                            # on cooldown anyway: nobody is looked up
    assert len(fans.asked) == n and "on cooldown" in last(rd)["note"] and rd.said == []


def test_a_sound_nobody_heard_gives_a_follower_the_cooldown_back(rd, fans):
    rows(rd, {"kind": "command", "command": "!horn", "who": "followers", "clips": ["airhorn"], "cooldown": 30})
    fans.of["hexacore_ai"] = {"5"}
    rd.board.reply = (200, {"delivered": 0})
    types_(rd, line("!horn"))
    assert rd.LAST_USED == {} and rd.LAST_BY == {}
    rd.board.reply = None
    types_(rd, line("!horn"))
    assert rd.board.played == ["airhorn"] and len(rd.LAST_USED) == 1


def test_the_line_in_chat(rd, fans):
    rows(rd, {"kind": "command", "command": "!sub", "who": "subs", "clips": ["airhorn"]},
         {"kind": "command", "command": "!me", "who": "broadcaster", "clips": ["ding"]})
    types_(rd, line("!sub"))
    assert rd.said == [("hexacore_ai", "@Ann that one is for subscribers.")]
    types_(rd, line("!sub"))                                                 # the same viewer: not again for 2 minutes
    types_(rd, line("!sub", who="bob", uid="6"))                             # somebody else a moment later: not yet
    assert len(rd.said) == 1 and not last(rd)["said"]
    rd.clock.now += rd.TELL_ALL
    types_(rd, line("!sub", who="bob", uid="6"))
    assert len(rd.said) == 2
    rd.clock.now += rd.TELL_ONE
    types_(rd, line("!me"))                                                  # a command that is only the streamer's: a secret
    assert len(rd.said) == 2 and "only the broadcaster" in last(rd)["note"]
    rd.CONFIG.update(say_others="{user}: {command} in {channel} is for {who}, {what}")
    types_(rd, line("@bob !SUB please"))                                     # (a reply: the command, not the name)
    assert rd.said[-1][1] == "Ann: !sub in hexacore_ai is for subscribers, {what}" and last(rd)["what"] == "!sub"
    rd.clock.now += rd.TELL_ONE
    rd.CONFIG["tell"] = False
    types_(rd, line("!sub"))
    rd.CONFIG.update(tell=True, on=False)
    types_(rd, line("!sub"))
    assert len(rd.said) == 3


def test_a_cheer_does_not_get_past_a_limit(rd, fans):
    rows(rd, {"kind": "command", "command": "!horn", "who": "mods", "clips": ["airhorn"]},
         {"kind": "bits", "bits": 1, "clips": ["ding"]})
    types_(rd, line("!horn Cheer1", bits=1))
    assert rd.board.played == ["ding"]                                       # the bits sound they paid for, and only that


def test_the_lines_are_settings(world, rd):
    c = TestClient(world.app)
    cfg = c.get("/redeems/api/config").json()
    assert cfg["tell"] is True and "{user}" in cfg["say_followers"] and "{who}" in cfg["say_others"]
    cfg = c.post("/redeems/api/config", json={"tell": False, "say_followers": "  follow  first ", "say_others": ""}).json()["config"]
    assert cfg["tell"] is False and cfg["say_followers"] == "follow first" and cfg["say_others"] == rd.DEFAULT_CONFIG["say_others"]
    assert c.post("/redeems/api/config", json={"say_others": "x" * 501}).status_code == 400
    assert rd.load_config() == rd.CONFIG == cfg


# ---------------------------------------------------------------- the commands of a bot

NO_FLAGS = {"mod": False, "vip": False, "sub": False}


def test_a_bot_asks_who_may_use_its_command(world, rd, fans):
    c = TestClient(world.app)
    r = c.post("/redeems/api/hello", json={"command": "Shame", "what": "the wall", "by": "My bot", "who": "followers"}).json()
    assert r == {"ok": True, "command": "!shame", "who": "followers"}
    fans.of["hexacore_ai"] = {"7"}

    def may(**more):
        return c.post("/redeems/api/may", json={"command": "!shame", "flags": NO_FLAGS, **more}).json()
    assert may(id="5", name="Ann") == {"ok": False, "command": "!shame", "who": "followers", "told": True}
    assert rd.said[-1][1].startswith("@Ann that one is for followers") and last(rd)["what"] == "!shame"
    assert may(id="5", name="Ann")["told"] is False                          # told a moment ago
    assert may(id="7", name="Fan")["ok"] and may(id="5", name="Ann", flags={"sub": True})["ok"]
    rd.tc.STATE.channel("hexacore_ai").id = "11"
    assert may(id="11", name="Hexacore_AI")["ok"] and may(id="11", name="ヘクサ")["ok"]      # the streamer, always
    r = may(name="Ann")
    assert r["ok"] and "user id" in r["note"]
    fans.down = rd.tc.TwitchError("no")
    assert may(id="99", name="Zed")["ok"] and "everybody may" in may(id="99", name="Zed")["note"]
    assert c.post("/redeems/api/may", json={"id": "5"}).status_code == 400
    assert c.post("/redeems/api/may", json={"command": "x", "channel": "not_watched"}).status_code == 400
    assert c.post("/redeems/api/hello", json={"command": "x", "who": "friends"}).status_code == 400


def test_the_tab_decides_about_a_bots_command_and_can_take_it_off(world, rd, fans):
    c = TestClient(world.app)
    c.post("/redeems/api/hello", json={"command": "shame", "who": "followers"})
    assert c.post("/redeems/api/outside", json={"command": "!shame", "who": "mods"}).json()["ok"]
    assert c.post("/redeems/api/hello", json={"command": "shame", "who": "everyone"}).json()["who"] == "mods"
    s = c.get("/redeems/api/status").json()["outside"]
    assert [(o["command"], o["who"], o["by"], o["problem"]) for o in s] == [("!shame", "mods", "Another program", "")]
    c.post("/redeems/api/config", json={"on": True, "triggers": []})         # saving the rows leaves them alone
    assert len(rd.load_config()["outside"]) == 1
    assert c.post("/redeems/api/outside", json={"command": "!shame", "remove": True}).json() == {"ok": True, "outside": []}
    assert c.post("/redeems/api/outside", json={"command": "!shame", "who": "mods"}).status_code == 404
    assert c.post("/redeems/api/may", json={"command": "!new", "id": "5", "name": "Ann"}).json()["ok"]    # asking adds it too
    assert [o["command"] for o in rd.CONFIG["outside"]] == ["!new"]
    for i in range(rd.MAX_OUTSIDE):
        r = c.post("/redeems/api/hello", json={"command": f"c{i}"})
    assert r.status_code == 400 and len(rd.CONFIG["outside"]) == rd.MAX_OUTSIDE


def test_a_bot_asks_over_the_socket(world, rd, fans):
    with TestClient(world.app).websocket_connect("/redeems/ws") as ws:
        def call(**msg):
            ws.send_json(msg)
            while (m := ws.receive_json())["type"] != "result":
                pass
            return m
        assert ws.receive_json()["type"] == "status"
        assert call(cmd="hello", command="shame", who="followers", rid=1) == {
            "type": "result", "cmd": "hello", "ok": True, "command": "!shame", "who": "followers", "rid": 1}
        r = call(cmd="may", command="shame", id="5", name="Ann", flags=NO_FLAGS, rid="b")
        assert r["ok"] is False and r["rid"] == "b"
        assert "one of hello, may" in call(cmd="draw")["error"] and not call(cmd="may")["ok"]
        ws.send_text("nonsense")
        assert ws.receive_json()["error"] == "not JSON"


def test_the_tab_credits_jocteev(world, rd):
    page = TestClient(world.app).get("/redeems").text
    assert "https://www.twitch.tv/jocteev" in page.split('id="recent"')[1].split("</main>")[0]     # at the bottom
    assert "jocteev" in (STATIC.parent / "help.html").read_text(encoding="utf-8")


def test_the_tab_and_its_dot(world, rd):
    c = TestClient(world.app)
    page = c.get("/redeems").text
    assert "/plugins/twitch_core/static/twitch_connect.js" in page and "TwitchConnect.mount" in page
    assert "/overlay" in page and "Add New Custom Reward" in page                              # the set-up steps
    nav = [i for i in world.host.nav_items() if i["id"] == "bot_free_redeems"]
    assert nav and nav[0]["href"] == "/redeems" and nav[0]["label"] == "Redeems" and nav[0]["state"] == "running"


def test_stopping_it_takes_its_listeners_along(world, rd):
    hooks = rd.tc.HOOKS
    before = (len(hooks.chat), len(hooks.event), len(hooks.status))
    asyncio.run(world.host.unload("bot_free_redeems"))
    assert (len(hooks.chat), len(hooks.event), len(hooks.status)) == tuple(n - 1 for n in before)
    assert "twitch_core" in world.host.loaded


def _node():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    return node


def test_the_tab_script_is_valid_javascript(tmp_path):
    html = (STATIC / "redeems_panel.html").read_text(encoding="utf-8")
    js = tmp_path / "panel.js"
    js.write_text("\n".join(re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S)), encoding="utf-8")
    for f in (js, STATIC / "nav.js"):
        r = subprocess.run([_node(), "--check", str(f)], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr


# ---------------------------------------------------------------- with the Twitch plugin

def test_a_twitch_alert_keeps_its_clip_quiet_for_a_sound_played_here(real_world, monkeypatch):
    real_world.installer.install("twitch")
    real_world.installer.install("bot_free_redeems")
    real_world.host.load_all()
    assert {"twitch", "bot_free_redeems", "twitch_core"} <= set(real_world.host.loaded), real_world.host.errors
    try:
        tw = importlib.import_module("hexcast_plugins.twitch.twitch")
        rd = importlib.import_module("hexcast_plugins.bot_free_redeems.redeems")
        _quiet(rd.tc, monkeypatch)
        watch(rd.tc)
        rows(rd, {"kind": "redeem", "reward_id": "r-1", "clips": ["airhorn"]}, {"kind": "bits", "bits": 100, "clips": ["bonk"]})
        tw.CONFIG["alerts"]["redeem"].update(on=True, clips=["ding"])
        tw.CONFIG["alerts"]["cheer"].update(on=True, clips=["ding"], min_amount=1)
        alerts = []

        async def enqueue(alert, msg_id=None):
            alerts.append(alert)

        monkeypatch.setattr(tw.ALERT_QUEUE, "enqueue", enqueue)
        ch = rd.tc.STATE.channel("hexacore_ai")

        async def go():
            await tw.on_event(REDEEM, {"user_name": "V", "reward": {"id": "r-1", "title": "Airhorn"}}, "n1", ch)
            await tw.on_event(REDEEM, {"user_name": "V", "reward": {"id": "r-2", "title": "Hydrate"}}, "n2", ch)
            await tw.on_event("channel.cheer", {"user_name": "V", "bits": 500}, "n3", ch)
            await tw.on_event("channel.cheer", {"user_name": "V", "bits": 50}, "n4", ch)
            rd.CONFIG["on"] = False                                             # switched off: the alerts play theirs
            await tw.on_event(REDEEM, {"user_name": "V", "reward": {"id": "r-1", "title": "Airhorn"}}, "n5", ch)

        run(go())
        assert [(a["kind"], a["clip"]) for a in alerts] == [("redeem", ""), ("redeem", "ding"), ("cheer", ""),
                                                              ("cheer", "ding"), ("redeem", "ding")]
    finally:
        for name in CONFIGS:
            (real_world.config / name).unlink(missing_ok=True)


# ---------------------------------------------------------------- throwing (the Throw plugin)

THINGS = [{"id": "tomato", "name": "tomato", "url": "/t.png", "on": True}, {"id": "pie", "name": "pie", "url": "/p.png", "on": True}]


def test_a_row_throws_so_many_and_bits_throw_one_for_every_n(rd):
    watch(rd.tc)
    rd.board.things = THINGS
    rows(rd, {"kind": "redeem", "reward": "Tomatoes", "throw": 8, "throw_items": "Tomato, tomato"},
         {"kind": "command", "command": "!pie", "throw": 3, "clips": ["bonk"]},
         {"kind": "bits", "bits": 100, "throw": 20, "throw_per_bits": 100})
    assert rd.CONFIG["triggers"][0]["throw_items"] == ["tomato"]
    redeem(rd, "r-1", "Tomatoes", rid="t1")
    assert rd.board.thrown == [{"count": 8, "items": ["tomato"], "user": "Viewer"}] and last(rd)["result"] == "played"
    chat(rd, "!pie", mid="t2")                                                # a throw and a sound on one row
    assert rd.board.thrown[-1] == {"count": 3, "user": "Viewer"} and rd.board.played == ["bonk"] and last(rd)["clip"] == "bonk"
    chat(rd, "cheer500", mid="t3", bits=500)
    assert rd.board.thrown[-1]["count"] == 5                                # one for every 100 bits
    chat(rd, "cheer150", mid="t4", bits=150)
    assert rd.board.thrown[-1]["count"] == 1
    chat(rd, "cheer9000", mid="t5", bits=9000)
    assert rd.board.thrown[-1]["count"] == 20                               # never more than the row's number
    t = rd.clean_trigger({"kind": "bits", "throw": 7})
    assert rd.throw_count(t, 5000) == 7 and rd.throw_count(rd.clean_trigger({"kind": "bits"}), 5000) == 0
    with pytest.raises(rd.Problem):
        rd.clean_trigger({"kind": "redeem", "throw": 151})
    rows(rd, {"kind": "command", "command": "!rain", "throw": 80, "throw_rain": True},     # (1.4.0's switch still reads)
         {"kind": "command", "command": "!hose", "throw": 50, "throw_how": "stream"},
         {"kind": "command", "command": "!big", "throw": 1, "throw_how": "giant", "throw_items": ["pie"]},
         {"kind": "command", "command": "!bullseye", "throw": 1, "throw_how": "bullseye"},
         {"kind": "command", "command": "!feathers", "throw": 30, "throw_how": "drop", "throw_items": ["feather"]})
    assert rd.CONFIG["triggers"][0]["throw_how"] == "rain" and "throw_rain" not in rd.CONFIG["triggers"][0]
    chat(rd, "!rain", mid="t6")
    assert rd.board.thrown[-1] == {"count": 80, "mode": "rain", "user": "Viewer"}             # rained, not thrown
    chat(rd, "!hose", mid="t7")
    assert rd.board.thrown[-1] == {"count": 50, "mode": "stream", "user": "Viewer"}
    chat(rd, "!big", mid="t8")
    assert rd.board.thrown[-1] == {"count": 1, "items": ["pie"], "mode": "giant", "user": "Viewer"}
    chat(rd, "!bullseye", mid="t9")
    assert rd.board.thrown[-1] == "bullseye" and last(rd)["result"] == "played"
    chat(rd, "!feathers", mid="t10")
    assert rd.board.thrown[-1] == {"count": 30, "items": ["feather"], "mode": "drop", "user": "Viewer"}
    with pytest.raises(rd.Problem):
        rd.clean_trigger({"kind": "redeem", "throw": 5, "throw_how": "hail"})


def test_a_row_can_throw_the_throw_tabs_groups(rd):
    watch(rd.tc)
    rd.board.things = THINGS
    rd.board.groups = [{"id": "mix", "name": "the mix", "items": ["tomato", "pie"], "builtin": True},
                       {"id": "food", "name": "Food", "items": ["pie"]}, {"id": "empty", "name": "Empty", "items": []}]
    s = run(rd.status())
    assert s["throw"][:3] == [{"id": "@mix", "name": "the mix", "group": True, "items": ["tomato", "pie"], "url": "/t.png"},
                              {"id": "@food", "name": "Food", "group": True, "items": ["pie"], "url": "/p.png"},
                              {"id": "@empty", "name": "Empty", "group": True, "items": [], "url": ""}]
    assert s["throw"][3:] == THINGS                                         # the groups first, then the objects
    rows(rd, {"kind": "command", "command": "!food", "throw": 6, "throw_items": ["@Food", "tomato"]})
    assert rd.CONFIG["triggers"][0]["throw_items"] == ["@food", "tomato"]
    assert run(rd.status())["triggers"][0]["problem"] == ""
    chat(rd, "!food", mid="g1")
    assert rd.board.thrown[-1] == {"count": 6, "items": ["@food", "tomato"], "user": "Viewer"}    # Throw opens the group
    rd.board.groups = rd.board.groups[:1]                                   # the group was deleted in the Throw tab
    p = run(rd.status())["triggers"][0]["problem"]
    assert "not in the Throw tab" in p and "@food" in p
    rd.board.groups = None                                                  # an older Throw, with no groups: only objects
    assert run(rd.status())["throw"] == THINGS


def test_a_throw_that_nobody_saw_is_said(rd):
    watch(rd.tc)
    rows(rd, {"kind": "command", "command": "!t", "throw": 4})
    s = run(rd.status())
    assert s["throw"] is None and "Throw plugin is not installed" in s["triggers"][0]["problem"]
    chat(rd, "!t", mid="n1")
    assert last(rd)["result"] == "failed" and "not installed" in last(rd)["note"]
    rd.board.things = THINGS
    assert run(rd.status())["triggers"][0]["problem"] == ""
    rd.board.throw_reply = (200, {"ok": True, "note": "nobody saw it - the Throw overlay (/throw/overlay) is not open in OBS"})
    chat(rd, "!t", mid="n2")
    assert last(rd)["result"] == "failed" and "not open in OBS" in last(rd)["note"]
    rd.board.throw_reply = (404, {"ok": False, "error": "no object 'shoe'"})
    chat(rd, "!t", mid="n3")
    assert "no object 'shoe'" in last(rd)["note"]
    rows(rd, {"kind": "command", "command": "!t", "throw": 4, "throw_items": ["shoe"]})
    assert "not in the Throw tab" in run(rd.status())["triggers"][0]["problem"]
