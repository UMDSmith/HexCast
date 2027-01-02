"""Slot Machine (the games_slots add-on): the odds, the layout of a roll, bets and the next roll, settlement through
the ledger, the pictures API, uploads, the winner's voice, and what the browser scripts share with the backend.

The game logic is driven directly on a private Slots (own state file + ledger, no event loop: the tests move it on
with skip()); the HTTP part goes through the real plugin host like the other game tests."""

import importlib
import io
import json
import random
import shutil
import struct
import subprocess
import wave
import zlib
from collections import Counter
from fractions import Fraction
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "catalog" / "games_slots" / "static"
API = "/games/api/slots"


@pytest.fixture
def world(real_world):
    real_world.installer.install("games")
    real_world.installer.install("games_slots")
    real_world.host.load_all()
    assert "games_slots" in real_world.host.loaded, real_world.host.errors
    return real_world


@pytest.fixture
def sl(world):
    return importlib.import_module("hexcast_plugins.games_slots.slots")


@pytest.fixture
def core(world):
    return importlib.import_module("hexcast_plugins.games.core")


@pytest.fixture
def game(sl, core, tmp_path):
    g = sl.Slots(path=tmp_path / "slots.json", ledger=core.Ledger(tmp_path / "ledger.jsonl"))
    core.CONFIG["slots"] = g.validate_config({})
    return g


def settings(core, game, **kw):
    core.CONFIG["slots"] = game.validate_config({**core.CONFIG["slots"], **kw})


def rolls(monkeypatch, sl, *results):
    """What the next rolls (in order) come to: (picture, lines), or None for no win."""
    todo, real = list(results), sl.roll_grid
    monkeypatch.setattr(sl, "roll_grid", lambda symbols, rng=None, force=None: real(symbols, rng, todo.pop(0) or (None, 1)))


def ledger(game):
    return [(e["type"], e["user"], e["amount"], e["reason"]) for e in _events(game)]


def _events(game):
    p = game.ledger.path
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def png(w, h):
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress((b"\0" + b"\xff\x20\x20\xff" * w) * h)) + chunk(b"IEND", b"")


def wav(seconds, rate=8000):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes(b"\0\0" * int(rate * seconds))
    return b.getvalue()


# ---------------------------------------------------------------- the maths

def test_the_line_shapes_are_exactly_the_lines_they_say(sl):
    assert sum(sl.LINE_ODDS.values()) == 1 and sl.AVG_LINES == Fraction(121, 100)
    for n, shapes in sl.SHAPES.items():
        assert shapes, n
        for shape in shapes:
            cells = {c for i in shape for c in sl.LINES[i]}
            assert len(shape) == n and tuple(i for i, ln in enumerate(sl.LINES) if set(ln) <= cells) == shape


@pytest.mark.parametrize("n", [3, 5, 8, 20])
def test_a_roll_completes_the_drawn_lines_and_no_others(sl, n):
    rng = random.Random(n)
    syms = [{"id": f"s{i}", "odds": o, "pays": p} for i, (o, p) in enumerate(sl.spread(n))]
    for lines in sl.LINE_ODDS:
        for s in (syms[0]["id"], syms[-1]["id"]):
            for _ in range(60):
                won = sl.won_lines(sl.roll_grid(syms, rng, (s, lines)))
                assert len(won) == lines and set(won.values()) == {s}
    for _ in range(300):
        assert sl.won_lines(sl.roll_grid(syms, rng, (None, 1))) == {}


def test_the_odds_shown_are_the_odds_rolled(sl):
    syms = [{"id": "a", "odds": 4, "pays": 1.2}, {"id": "b", "odds": 10, "pays": 3}, {"id": "c", "odds": 40, "pays": 9}]
    rng, n = random.Random(7), 40000
    hits, lines = Counter(), Counter()
    for _ in range(n):
        won = sl.won_lines(sl.roll_grid(syms, rng))
        hits[next(iter(won.values()), None)] += 1
        lines[len(won)] += 1
    for s in syms:                                                     # within 5 standard deviations
        p = 1 / s["odds"]
        assert abs(hits[s["id"]] / n - p) < 5 * (p * (1 - p) / n) ** 0.5, (s, hits)
    wins = n - lines[0]
    assert abs(lines[1] / wins - 0.84) < 0.015 and abs(lines[5] / wins - 0.01) < 0.005


@pytest.mark.parametrize("hit,rtp", [(33, 95), (20, 90), (45, 98), (33, 105)])
def test_the_automatic_table_comes_close_and_never_over(sl, hit, rtp):
    for n in range(3, 21):
        rows = sl.spread(n, float(hit), float(rtp))
        syms = [{"id": str(i), "odds": o, "pays": p} for i, (o, p) in enumerate(rows)]
        assert rtp - 1.5 < float(sl.table_rtp(syms)) * 100 <= rtp and abs(float(sl.table_hit(syms)) * 100 - hit) < 2.5, (n, rows)
        assert [o for o, _ in rows] == sorted(o for o, _ in rows) and [p for _, p in rows] == sorted(p for _, p in rows)
        assert rows[0][1] >= 1.2 and sl.table_problem(syms) is None


def test_the_return_is_rounded_down_and_payouts_to_whole_coins(sl):
    syms = [{"id": "a", "odds": 3, "pays": 1.5}]
    assert sl.table_rtp(syms) == Fraction(1, 3) * Fraction(3, 2) * Fraction(121, 100) and sl.rtp_pct(sl.table_rtp(syms)) == 60.5
    assert sl.pays(7, Fraction("1.2") * 2) == 16 and sl.pays(1, Fraction("1.2")) == 1


# ---------------------------------------------------------------- the pictures

def test_symbols_are_cleaned(sl):
    s = sl.clean_symbols([{"name": " Elmo ", "odds": "7.5", "pays": 0, "zoom": 99, "lines": "one\n\ntwo", "sounds": ["/media/slots/a.mp3", {"url": "javascript:x"}],
                           "image": "/media/../secret.png", "talk": "https://x.test/a.png"}, {"name": "Elmo"}, {"name": "!!!"}, 5])
    assert [x["id"] for x in s] == ["elmo", "elmo-2"]
    assert (s[0]["odds"], s[0]["pays"], s[0]["zoom"], s[0]["lines"], s[0]["image"], s[0]["talk"]) == (7.5, 1, 5, ["one", "two"], "", "https://x.test/a.png")
    assert s[0]["sounds"] == [{"url": "/media/slots/a.mp3", "seconds": 0, "name": ""}]
    assert sum(x["on"] for x in sl.clean_symbols([{"name": f"p{i}"} for i in range(30)])) == sl.SYMBOLS_ON_MAX


def test_every_starter_picture_ships_and_is_a_drawing(sl):
    for s in sl.STARTER:
        f = STATIC / "symbols" / s["image"].rsplit("/", 1)[1]
        assert f.is_file() and f.read_text(encoding="utf-8").lstrip().startswith("<svg"), s
        assert s["lines"] and s["on"]
    assert (ROOT / "docs" / "slots.md").is_file()


def test_the_order_makes_the_odds_until_you_set_your_own(sl, core, game):
    first = [(s["odds"], s["pays"]) for s in game.cfg["symbols"]]
    settings(core, game, symbols=list(reversed(game.cfg["symbols"])))
    assert game.cfg["symbols"][0]["id"] == "skull" and [(s["odds"], s["pays"]) for s in game.cfg["symbols"]] == first
    settings(core, game, auto_odds=False, symbols=[{**s, "odds": 9, "pays": 4} for s in game.cfg["symbols"]])
    assert {(s["odds"], s["pays"]) for s in game.cfg["symbols"]} == {(9, 4)}
    assert [(s["odds"], s["pays"]) for s in sl.STARTER] == first       # (the defaults themselves are never touched)


# ---------------------------------------------------------------- the game

def test_a_bet_starts_the_machine_and_one_roll_pays_everybody(sl, core, game, monkeypatch):
    rolls(monkeypatch, sl, ("horseshoe", 2))
    st, d = game.place({"user": "alice", "amount": 100})
    assert st == 200 and d["next"] is False and d["total"] == 100 and 14000 < d["rolls_in_ms"] <= 15000 and game.g["phase"] == "betting"
    game.place({"user": "bob", "amount": 7}); game.place({"user": "@alice", "amount": 50})
    assert game.g["bets"] == {"alice": 150, "bob": 7}
    game.skip()
    assert game.g["phase"] == "spinning" and game.g["roll"]["win"] == "horseshoe" and len(ledger(game)) == 3       # nothing is paid before the reels stop
    v = game.state_view()["game"]
    assert v["roll"]["say"]["needs_voice"] is True and v["roll"]["say"]["text"] and v["puller"] == "alice"
    game.skip()
    pays = Fraction(str(next(s["pays"] for s in sl.STARTER if s["id"] == "horseshoe"))) * 2
    assert ledger(game)[3:] == [("credit", "alice", int(150 * pays), "payout"), ("credit", "bob", int(7 * pays), "payout")]
    last = game.state_view()["game"]["last"]
    assert last["win"] == "horseshoe" and len(last["lines"]) == 2 and last["total_bet"] == 157 and not last["big"]
    game.skip()
    assert game.g is None and game.stats()["rolls"] == 1 and game.stats()["wins"] == 1
    assert game.history[0]["result"]["text"].startswith("Horseshoe ×") and game.idle_view()["recent"][0]["win"]["id"] == "horseshoe"


def test_no_win_takes_the_bets(sl, game, monkeypatch):
    rolls(monkeypatch, sl, None)
    game.place({"user": "amy", "amount": 30}); game.skip()
    assert game.g["roll"]["win"] is None and game.g["roll"]["say"] is None
    game.skip()
    assert ledger(game) == [("debit", "amy", 30, "bet")] and game.state_view()["game"]["last"]["results"] == [{"user": "amy", "bet": 30, "paid": 0, "net": -30}]
    assert game.history[0]["result"]["house_net"] == 30


def test_a_bet_while_the_reels_turn_is_for_the_next_roll(sl, game, monkeypatch):
    rolls(monkeypatch, sl, None, ("bell", 1))
    game.place({"user": "amy", "amount": 10}); game.skip()
    first = game.g["id"]
    st, d = game.place({"user": "bob", "amount": 20})
    assert st == 200 and d["next"] is True and d["roll"] != first and d["rolls_in_ms"] is None
    game.place({"user": "amy", "amount": 5})
    assert game.g["bets"] == {"amy": 10} and game.state_view()["game"]["next"]["total"] == 25
    game.skip()
    game.place({"user": "cat", "amount": 3})                           # (during the result too)
    assert game.remove({"user": "cat"})[0] == 200
    game.skip()
    assert game.g["phase"] == "betting" and game.g["bets"] == {"bob": 20, "amy": 5} and game.g["id"] == d["roll"]
    game.skip(); game.skip()
    ev = _events(game)
    assert [e["roll_id"] for e in ev if e["reason"] == "payout"] == [d["roll"]] * 2
    assert [h["result"]["total_bet"] for h in game.history] == [25, 10]          # each roll's own money, newest first


def test_no_window_means_the_lever_goes_down_with_the_bet(core, game):
    settings(core, game, bet_seconds=0)
    st, d = game.place({"user": "amy", "amount": 10})
    assert st == 200 and game.g["phase"] == "spinning" and d["rolls_in_ms"] is None and d["player"]["bet"] == 10


def test_limits_take_back_and_too_few_pictures(core, game):
    assert game.place({"user": "amy", "amount": 251})[0] == 400 and game.g is None
    game.place({"user": "amy", "amount": 200})
    assert game.place({"user": "amy", "amount": 51})[0] == 400
    assert game.place({"user": "", "amount": 5})[0] == 400 and game.place({"user": "x", "amount": "lots"})[0] == 400
    assert game.remove({"user": "amy"})[0] == 200 and ledger(game)[-1] == ("credit", "amy", 200, "refund")
    game.skip()
    assert game.g is None and game.history == []                       # nobody left: no roll
    settings(core, game, symbols=game.cfg["symbols"][:2])
    st, d = game.place({"user": "amy", "amount": 5})
    assert st == 400 and "at least 3" in d["error"] and game.idle_view()["problem"]


def test_stop_pays_a_turning_roll_and_refunds_the_rest(sl, game, monkeypatch):
    rolls(monkeypatch, sl, ("skull", 1))
    game.place({"user": "amy", "amount": 2}); game.skip()
    game.place({"user": "bob", "amount": 9})
    assert game.stop() is True and game.g is None
    assert ledger(game) == [("debit", "amy", 2, "bet"), ("debit", "bob", 9, "bet"), ("credit", "amy", 120, "payout"), ("credit", "bob", 9, "refund")]


@pytest.mark.parametrize("phase", ["betting", "spinning", "over"])
def test_a_restart_settles_the_roll_that_was_on(sl, core, game, tmp_path, monkeypatch, phase):
    rolls(monkeypatch, sl, ("cherries", 1))
    game.place({"user": "amy", "amount": 10})
    if phase != "betting":
        game.skip(); game.place({"user": "bob", "amount": 4})
    if phase == "over":
        game.skip()
    again = sl.Slots(path=tmp_path / "slots.json", ledger=core.Ledger(tmp_path / "ledger.jsonl"))
    again.resume()
    want = {("credit", "amy", 10, "refund")} if phase == "betting" else {("credit", "amy", 12, "payout"), ("credit", "bob", 4, "refund")}
    assert again.g is None and {x for x in ledger(again) if x[0] == "credit"} == want and sum(x[0] == "credit" for x in ledger(again)) == len(want)


def test_a_damaged_state_file_does_not_stop_the_plugin(sl, core, tmp_path):
    for i, raw in enumerate(["{", "[]", '{"game": 5}', json.dumps({"game": {"id": "sl-1", "phase": "spinning", "bets": {"amy": 5}, "roll": {"grid": [["x"]]}, "log": 3}})]):
        p = tmp_path / f"bad{i}.json"
        p.write_text(raw)
        g = sl.Slots(path=p, ledger=core.Ledger(tmp_path / f"l{i}.jsonl"))
        g.resume()
        assert g.g is None and g.place({"user": "amy", "amount": 1})[0] == 200


def test_a_test_roll_writes_nothing_and_can_be_told_who_wins(game):
    st, d = game.test_roll({"symbol": "crown", "lines": 5})
    assert st == 200 and game.g["phase"] == "spinning" and game.g["roll"]["grid"] == [["crown"] * 3] * 3
    game.skip()
    assert game.g["last"]["big"] is True and game.g["last"]["mult"] == game.g["last"]["results"][0]["paid"] / 100
    game.skip()
    assert ledger(game) == [] and game.g is None and game.stats()["rolls"] == 0
    assert game.test_roll({"symbol": "nobody"})[0] == 404
    game.test_roll({"symbol": "none"})
    assert game.g["roll"]["win"] is None and game.test_roll({})[0] == 409


def test_a_real_roll_cannot_be_steered(sl, game, monkeypatch):
    seen = []
    real = sl.roll_grid
    monkeypatch.setattr(sl, "roll_grid", lambda symbols, rng=None, force=None: seen.append(force) or real(symbols, rng, force))
    game.start_game({"symbol": "skull", "force": ["skull", 5], "test": False})
    game.place({"user": "amy", "amount": 1, "symbol": "skull", "force": ["skull", 5]}); game.skip()
    assert seen == [None]


# ---------------------------------------------------------------- the winner's voice

def test_the_voice_keeps_the_result_on_screen(sl, core, game, monkeypatch):
    rolls(monkeypatch, sl, ("bell", 1), ("clover", 1), None)
    game.place({"user": "amy", "amount": 1})
    assert game.set_voice("/media/slots/x.mp3", 20, "")[0] == 409                   # nothing rolls yet
    game.skip()
    st, d = game.set_voice("/media/slots/x.mp3", 20, "Ding!")
    assert st == 200 and (d["say"]["text"], d["say"]["at_ms"], d["say"]["needs_voice"], d["say"]["by"]) == ("Ding!", 0, False, "overlay")
    game.skip()
    assert game.g["ends_at"] - game.g["phase_at"] == pytest.approx(21.2, abs=0.1)
    game.skip()
    game.place({"user": "amy", "amount": 1}); game.skip(); game.skip()
    st, d = game.set_voice("/media/slots/y.mp3", 30, "")                            # late: it plays now, the result stays for it
    assert st == 200 and game.g["ends_at"] - game.g["phase_at"] >= 31
    game.skip()
    game.place({"user": "amy", "amount": 1}); game.skip()
    assert game.set_voice("/media/slots/y.mp3", 3, "")[0] == 409                    # nothing won


def test_a_picture_says_its_own_lines_with_its_own_clip(sl, core, game, monkeypatch):
    settings(core, game, symbols=[{**s, "lines": ["{name}: {win} for {user}!"], "sounds": [{"url": "/media/slots/v.mp3", "seconds": 2.5}]} for s in game.cfg["symbols"]])
    rolls(monkeypatch, sl, ("bell", 1))
    game.place({"user": "bob", "amount": 10}); game.place({"user": "amy", "amount": 100}); game.skip()
    say = game.g["roll"]["say"]
    win = int(100 * Fraction(str(next(s["pays"] for s in game.cfg["symbols"] if s["id"] == "bell"))))
    assert say["text"] == f"Bell: {win} coins for @amy!" and (say["url"], say["seconds"], say["needs_voice"]) == ("/media/slots/v.mp3", 2.5, False)


def test_voice_over_http(world):
    c = TestClient(world.app)
    assert c.post(f"{API}/voice", json={"text": "hi"}).status_code == 409
    c.post(f"{API}/test", json={"symbol": "bell"})
    assert c.post(f"{API}/voice", json={}).status_code == 400
    r = c.post(f"{API}/voice", files={"audio": ("a.wav", wav(1.5), "audio/wav")}, data={"text": "From a file"}).json()
    assert r["ok"] and r["say"]["text"] == "From a file" and r["say"]["seconds"] == pytest.approx(1.5, abs=0.05)
    got = c.get(r["say"]["url"])
    assert got.status_code == 200 and got.headers["content-type"] == "audio/wav" and got.content == wav(1.5)
    r = c.post(f"{API}/voice", content=wav(0.5), headers={"content-type": "audio/wav"}).json()          # the raw audio
    assert r["say"]["seconds"] == pytest.approx(0.5, abs=0.05)
    assert c.post(f"{API}/voice", json={"url": "file:///c:/x.wav"}).status_code == 400
    assert c.post(f"{API}/voice", json={"url": "http://x.test/a.wav", "seconds": 2, "roll": "another"}).status_code == 409
    assert c.get(f"{API}/voice/nope").status_code == 404
    c.post(f"{API}/stop")


# ---------------------------------------------------------------- HTTP

def test_the_whole_thing_over_http(world):
    c = TestClient(world.app)
    r = c.get(f"{API}/bet?user=alice&amount=100").json()
    assert r["ok"] and r["debits"][0]["amount"] == 100 and r["state"]["state"] == "betting" and r["state"]["visible"] is True
    assert c.get(f"{API}/user/alice").json()["player"]["bet"] == 100
    r = c.post(f"{API}/pull").json()
    grid = r["state"]["game"]["roll"]["grid"]
    assert r["skipped"] == "betting" and len(grid) == 3 and all(len(x) == 3 for x in grid)
    r = c.post(f"{API}/next").json()["state"]["game"]
    assert r["phase"] == "over" and r["last"]["total_bet"] == 100
    paid = sum(e["amount"] for e in c.get(f"{API}/ledger?since=0").json()["events"] if e["type"] == "credit")
    assert paid == r["last"]["total_paid"] == int(100 * Fraction(str(r["roll"]["mult"])))
    c.post(f"{API}/next")
    assert c.get(f"{API}/table").json()["game"] is None and c.get(f"{API}/history").json()["stats"]["rolls"] == 1
    b = c.get(f"{API}/bets").json()
    assert b["rtp_pct"] == 94.82 and sum(s["rtp_pct"] for s in b["symbols"]) == pytest.approx(94.82, abs=0.02) and b["average_lines"] == 1.21
    v = c.get(f"{API}/validate?amount=10").json()
    assert v["valid"] and v["pays"][-1]["one_line"] == 600 and c.get(f"{API}/validate?amount=999").json()["valid"] is False


def test_symbols_over_http(world):
    c = TestClient(world.app)
    d = c.get(f"{API}/symbols").json()
    assert d["on"] == 8 and d["auto_odds"] is True and d["problem"] is None
    r = c.post(f"{API}/symbols/skull", json={"on": False}).json()                   # seven left: worked out again
    assert r["on"] == 7 and r["auto_odds"] is True and r["symbols"][6]["id"] == "seven" and r["symbols"][6]["pays"] > d["symbols"][6]["pays"]
    r = c.post(f"{API}/symbols/bell", json={"pays": 9}).json()                      # a number of your own: from here on yours
    assert r["auto_odds"] is False and r["symbol"]["pays"] == 9
    assert c.post(f"{API}/symbols", json={"auto_odds": True}).json()["symbols"][3]["pays"] != 9
    r = c.post(f"{API}/symbols/spread", json={"hit": 25, "return": 90}).json()
    assert 88 < r["rtp_pct"] <= 90 and abs(r["hit_pct"] - 25) < 2.5 and r["auto_hit"] == 25
    assert c.post(f"{API}/symbols", json={"symbols": [{"name": f"p{i}"} for i in range(21)]}).status_code == 400
    assert c.post(f"{API}/symbols", json={"symbols": "x"}).status_code == 400 and c.post(f"{API}/symbols/none", json={}).status_code == 404
    assert c.post(f"{API}/symbols/none/delete").status_code == 404 and len(c.post(f"{API}/symbols/clover/delete").json()["symbols"]) == 7
    r = c.post(f"{API}/symbols/reset").json()
    assert [s["id"] for s in r["symbols"]] == [s["id"] for s in d["symbols"]] and r["rtp_pct"] == d["rtp_pct"] and r["auto_hit"] == 33
    # the settings card saves the section without the pictures: they stay
    c.post(f"{API}/symbols/skull/delete")
    c.post("/games/api/config", json={"slots": {"bet_seconds": 5}})
    assert len(c.get(f"{API}/symbols").json()["symbols"]) == 7


def test_uploads_are_checked_shrunk_and_swept(world, sl):
    c = TestClient(world.app)
    r = c.post(f"{API}/upload", files={"file": ("My Elmo!.png", png(900, 600), "image/png")}).json()
    assert r["ok"] and r["kind"] == "image" and r["url"].startswith("/media/slots/My_Elmo-") and r["url"].endswith(".png")
    f = sl._local_file(r["url"])
    if shutil.which("ffmpeg"):
        assert max(sl._picture_size(f.read_bytes(), ".png")) == sl.IMAGE_SIDE
    small = c.post(f"{API}/upload", files={"file": ("s.png", png(64, 48), "image/png")}).json()
    assert sl._local_file(small["url"]).read_bytes() == png(64, 48)                 # small already: as it is
    snd = c.post(f"{API}/upload", files={"file": ("hi.wav", wav(1.2), "audio/wav")}).json()
    assert snd["kind"] == "sound" and snd["seconds"] == pytest.approx(1.2, abs=0.05)
    assert c.post(f"{API}/upload", files={"file": ("x.png", b"not a picture", "image/png")}).status_code == 400
    assert c.post(f"{API}/upload", files={"file": ("x.exe", b"MZ", "application/x")}).status_code == 400
    c.post(f"{API}/symbols/bell", json={"image": r["url"], "sounds": [{"url": snd["url"], "seconds": 1.2}]})
    assert f.is_file()
    c.post(f"{API}/symbols/bell", json={"image": small["url"]})                     # another picture: the first is not used any more
    assert not f.is_file() and sl._local_file(snd["url"]) is not None
    c.post(f"{API}/symbols/bell/delete")
    assert sl._local_file(snd["url"]) is None and sl._local_file(small["url"]) is None
    assert sl._local_file("/media/slots/../../config/games.json") is None


def test_the_avatars_module_is_an_option(world, sl):
    c = TestClient(world.app)
    assert c.get(f"{API}/avatars").json() == {"ok": True, "available": False, "models": []}
    rig = {"default_state": "a", "states": {"a": {"idle": "my face.png", "talk": "b.png"}}}
    assert sl._png_faces(rig, "/avatar/lib/models/x/pngtuber.json?v=1", "") == ("/avatar/lib/models/x/my%20face.png", "/avatar/lib/models/x/b.png")
    for bad in (None, {}, {"states": []}, {"states": {"a": 3}}):
        assert sl._png_faces(bad, "/avatar/lib/models/x/p.json", "/avatar/lib/i.png") == ("/avatar/lib/i.png", "")


def test_the_config_survives_a_reload(world, sl, core):
    c = TestClient(world.app)
    c.post("/games/api/config", json={"slots": {"theme": "neon", "color_light": "#00FF88", "color_body": "red", "title": "Lucky", "spin_seconds": 99}})
    c.post(f"{API}/symbols/bell", json={"name": "Ding"})
    saved = json.loads((world.config / "games.json").read_text(encoding="utf-8"))["slots"]
    again = sl.SLOTS.validate_config(saved)
    assert (again["theme"], again["color_light"].lower(), again["color_body"], again["title"], again["spin_seconds"]) == ("neon", "#00ff88", "", "Lucky", 15)
    assert next(s for s in again["symbols"] if s["id"] == "bell")["name"] == "Ding" and again == sl.SLOTS.cfg


# ---------------------------------------------------------------- the browser scripts (checked with node when it is installed)

def node_json(script):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    r = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_the_renderer_and_the_backend_agree(sl):
    out = node_json("const s = require(%s); console.log(JSON.stringify({w: s.BASE_W, h: s.BASE_H, a: s.APPEARANCE, d: s.DEFAULTS, t: Object.keys(s.THEMES), l: s.LINES}));"
                    % json.dumps(str(STATIC / "slots.js")))
    assert (out["w"], out["h"]) == (1300, 980) and out["a"] == list(sl.Slots.APPEARANCE) == sl.OVERLAY["appearance"]
    assert out["d"] == sl.OVERLAY["defaults"] and out["t"] == list(sl._SL_THEMES) and out["l"] == [[list(c) for c in ln] for ln in sl.LINES]


def test_the_reels_stop_on_the_servers_pictures_left_to_right():
    out = node_json("""
      const s = require(%s), bad = []; let n = 0;
      for (const ms of [4000, 5000, 6500, 9000, 15000]) for (const seed of [0, 1, 77, 2147483647]) {
        const p = s.planRoll({ms, seed, grid: [['a','b','c'],['a','a','b'],['c','b','a']]}), D = ms / 1000;
        p.reels.forEach((R, i) => {
          let last = -1;
          for (let t = 0; t <= D + 0.3; t += 0.004) { n++;
            const [pos, v] = s.reelAt(R, t);
            if (t < R.a && pos !== 2) bad.push(['moved early', ms, i, t]);
            if (pos < last - 0.012) bad.push(['jumped back', ms, i, t, last, pos]);
            if (last >= 0 && pos - last > 0.2) bad.push(['jumped', ms, i, t, last, pos]);
            if (t > R.b + 0.001 && (pos !== R.F || v !== 0)) bad.push(['not still', ms, i, t, pos]);
            last = pos;
          }
          if (R.b > D) bad.push(['late', ms, i]);
          if (i && R.b <= p.reels[i - 1].b) bad.push(['order', ms, i]);
        });
        if (!p.hot) bad.push('hot');
      }
      console.log(JSON.stringify({n, bad: bad.slice(0, 5)}));
    """ % json.dumps(str(STATIC / "slots.js")))
    assert out["n"] > 5000 and out["bad"] == []


def test_the_panel_settings_match_the_backend(sl):
    out = node_json("""
      const vm = require('vm'), fs = require('fs');
      let def = null;
      const RC = {register: d => { def = d; }, num: (v, d) => { v = parseFloat(v); return isFinite(v) ? v : d; }, clamp: (v, a, b) => Math.max(a, Math.min(b, v)),
                  fmt: String, signed: String, sum: () => 0, roundState: (g, i) => ({game: g, idle: i})};
      const sandbox = {window: {GamesPage: {round: RC, esc: s => String(s), toast() {}}}, console};
      vm.createContext(sandbox);
      vm.runInContext(fs.readFileSync(%s, 'utf8'), sandbox);
      console.log(JSON.stringify({a: def.appearance, look: def.look, base: def.base, settings: def.settings.map(s => s.slice(0, 4)), themes: def.themes.map(t => t[0]), checks: def.extraChecks, colors: def.colors.map(c => c[0])}));
    """ % json.dumps(str(STATIC / "slots_panel.js")))
    assert out["a"] == list(sl.Slots.APPEARANCE) and out["base"] == [1300, 980] and out["themes"] == list(sl._SL_THEMES)
    assert out["look"] == {k: sl.Slots.DEFAULTS[k] for k in sl.Slots.APPEARANCE}
    assert set(out["checks"] + out["colors"]) <= set(sl.Slots.APPEARANCE)
    for key, _label, kind, extra in [(s + [None])[:4] for s in out["settings"]]:
        schema = sl.Slots.SCHEMA[key]
        assert {"num": "num", "int": "int", "bool": "bool", "text": schema[0], "clip": "str"}[kind] == schema[0], key
        if kind in ("num", "int"):
            assert [float(x) for x in extra] == [float(x) for x in schema[1:]], key
        elif kind == "text":
            assert extra == schema[1], key


def test_every_theme_is_in_the_docs_and_can_be_worn(sl, core, game):
    docs = (ROOT / "docs" / "slots.md").read_text(encoding="utf-8")
    assert {"cyberpunk", "neon"} <= set(sl._SL_THEMES)
    for t in sl._SL_THEMES:
        settings(core, game, theme=t)
        assert game.cfg["theme"] == t and f"| `{t}` |" in docs


def test_the_drawn_pictures_are_listed_in_the_docs_and_lists():
    for f, words in {"README.md": ["docs/slots.md", "games_slots"], "docs/games.md": ["slots.md", "games_slots"], "catalog/games/help.html": ["games_slots"],
                     "catalog/games/static/nav.js": ["slots: {"]}.items():
        text = (ROOT / f).read_text(encoding="utf-8")
        assert all(w in text for w in words), f
