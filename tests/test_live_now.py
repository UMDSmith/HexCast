"""Live Now (by JocTeev): the channels on a list that are live, as a Ticker feed."""

import asyncio
import importlib

import httpx
import pytest

pytest.importorskip("websockets")


class FakeTwitch:
    """What Live Now uses of the shared Twitch connection."""

    def __init__(self):
        self.live, self.asked, self.account, self.status = {}, [], object(), 200

    def default_account(self):
        return self.account

    def primary_login(self):
        return "Me_Myself"

    async def helix(self, method, path, *, acct, params=None):
        self.asked = [v for k, v in params if k == "user_login"]
        data = [{"type": "live", "user_login": l, "user_name": l.title(), "game_name": g, "title": "hi", "viewer_count": 7}
                for l, g in self.live.items() if l in self.asked]
        return httpx.Response(self.status, json={"data": data})


@pytest.fixture
def world(real_world):
    yield real_world
    for name in ("live_now.json", "ticker.json", "ticker_feeds.json", "twitch_core.json"):
        (real_world.config / name).unlink(missing_ok=True)


def start(world, *pids):
    for pid in pids:
        world.installer.install(pid)
    world.host.load_all()
    assert set(pids) <= set(world.host.loaded), world.host.errors
    return importlib.import_module("hexcast_plugins.live_now.live_now")


def run(world, mod, body):
    async def main():
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=world.app), base_url="http://t")
        try:
            await body(c)
        finally:
            await mod.detach()
    asyncio.run(main())


def test_it_brings_the_twitch_connection_and_finds_it(world):
    mod = start(world, "live_now")
    assert "twitch_core" in world.host.loaded and "ticker" not in world.host.loaded
    assert mod._twitch() is not None and mod._twitch().__name__.endswith("twitch_core.core")


def test_the_list_of_channels(world):
    mod = start(world, "live_now")
    clean = mod._clean_channels
    assert clean("Ana, https://www.twitch.tv/Bo_b\n@cat  twitch.tv/dee/ ana") == ["ana", "bo_b", "cat", "dee"]
    assert clean(["ok_name", "no spaces", "x", "", "ok_name"]) == ["ok_name"]

    async def body(c):
        r = (await c.post("/live-now/api/config", json={"channels": "Ana,bo", "interval": 5, "feed": "My Feed!"})).json()
        assert r["config"]["channels"] == ["ana", "bo"] and r["config"]["interval"] == 30 and r["config"]["feed"] == "myfeed"
        assert (await c.get("/live-now")).status_code == 200
    run(world, mod, body)


def test_live_channels_go_on_the_ticker_and_come_off(world, monkeypatch):
    mod = start(world, "live_now", "ticker")
    tw = FakeTwitch()
    monkeypatch.setattr(mod, "_twitch", lambda: tw)

    async def lines(c):
        feed = (await c.get("/ticker/api/feed/live")).json().get("feed") or {}
        return [(i["key"], i["text"]) for i in feed.get("items", [])]

    async def body(c):
        await c.post("/live-now/api/config", json={"channels": ["ana", "bo", "me_myself"]})
        tw.live = {"bo": "Chess", "ana": "", "me_myself": "Art"}
        r = (await c.post("/live-now/api/check")).json()
        assert tw.asked == ["ana", "bo"]                                       # your own channel is left out
        assert r["error"] == "" and r["ticker_error"] == ""
        assert [l["login"] for l in r["live"]] == ["ana", "bo"]                # in the order of your list
        assert await lines(c) == [("ana", "Ana - Just Chatting"), ("bo", "Bo - Chess")]
        assert (await c.get("/ticker/api/feed/live")).json()["feed"]["label"] == mod.DEFAULTS["label"]

        await c.post("/live-now/api/config", json={"template": "{name} ({viewers})"})
        tw.live = {"bo": "Chess"}                                              # ana ended
        await c.post("/live-now/api/check")
        assert await lines(c) == [("bo", "Bo (7)")]

        tw.status = 500                                                        # Twitch is down: the last good list stays
        r = (await c.post("/live-now/api/check")).json()
        assert "Twitch answered 500" in r["error"] and await lines(c) == [("bo", "Bo (7)")]
        tw.status, tw.account = 200, None
        assert "no Twitch account is signed in" in (await c.post("/live-now/api/check")).json()["error"]

        tw.account, tw.live = object(), {}
        await c.post("/live-now/api/check")
        assert await lines(c) == []                                            # nobody live: an empty feed
        await c.post("/live-now/api/config", json={"enabled": False})
        tw.live = {"bo": "Chess"}
        assert (await c.post("/live-now/api/check")).json()["live"] == []      # switched off
    run(world, mod, body)


def test_without_the_ticker_it_says_so(world, monkeypatch):
    mod = start(world, "live_now")
    tw = FakeTwitch()
    tw.live = {"ana": "Chess"}
    monkeypatch.setattr(mod, "_twitch", lambda: tw)

    async def body(c):
        await c.post("/live-now/api/config", json={"channels": ["ana"]})
        r = (await c.post("/live-now/api/check")).json()
        assert [l["login"] for l in r["live"]] == ["ana"] and r["ticker_error"] == "the Ticker plugin is not running"
    run(world, mod, body)
