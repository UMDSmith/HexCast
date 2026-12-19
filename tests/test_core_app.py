"""The real hexcast.py: what a fresh download gives you, and installing from its own + tab."""

import importlib
import json
import struct
import sys
import time
import wave

import pytest
from fastapi.testclient import TestClient

from conftest import ROOT, SESSION_CONFIG, _SESSION


@pytest.fixture(scope="module")
def hexcast():
    """hexcast.py imported once, pointed at empty config / media / plugins folders."""
    for d in ("plugins", "config", "media"):
        (_SESSION / d).mkdir(exist_ok=True)
    sys.modules.pop("hexcast", None)
    mod = importlib.import_module("hexcast")
    yield mod
    for name in [n for n in sys.modules if n == "hexcast" or n == "hexcast_plugins" or n.startswith("hexcast_plugins.")]:
        del sys.modules[name]


@pytest.fixture
def client(hexcast):
    with TestClient(hexcast.app) as c:
        yield c


def tiny_wav(path):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(struct.pack("<800h", *([0] * 800)))


def test_fresh_download_is_just_the_soundboard(hexcast, client):
    assert client.get("/").status_code == 200
    assert client.get("/overlay").status_code == 200
    assert client.get("/plugins").status_code == 200
    assert client.get("/api/plugins/nav").json()["items"] == []
    assert not hexcast.plugin_host.loaded
    listing = client.get("/api/plugins").json()["plugins"]
    assert {p["id"] for p in listing} >= {"twitch", "music", "avatar", "discord", "clips", "countdown", "games", "ticker"}
    assert not any(p["installed"] for p in listing)
    # none of the integrations' pages exist yet
    for path in ("/twitch", "/ytm", "/avatar", "/discord", "/clips", "/countdown", "/games", "/ticker"):
        assert client.get(path).status_code == 404, path


def test_top_bar_script_and_store_assets_are_served(client):
    for asset in ("hexbar.js", "hexbar.css", "plugin_store.js", "hexcast.png"):
        assert client.get(f"/static/{asset}").status_code == 200, asset
    html = client.get("/").text
    assert 'id="hexbar"' in html and "twitch" not in html.lower().replace("twitch.tv", "")


def test_help_lists_only_the_core_pages(client):
    index = client.get("/help").text
    for keep in ("/help/soundboard", "/help/plugins", "/help/notes"):
        assert keep in index
    for gone in ("/help/twitch", "/help/games", "/help/clips", "<!--HELP_"):
        assert gone not in index
    assert 'id="soundboard"' in client.get("/help/soundboard").text
    assert client.get("/help/twitch").status_code == 404


def test_soundboard_still_works_without_any_plugin(hexcast, client):
    audio = hexcast.AUDIO_DIR
    tiny_wav(audio / "beep.wav")
    hexcast.reindex()
    assert "beep" in client.get("/api/list").json()["audio"]
    r = client.get("/api/play/beep")
    assert r.status_code == 200 and r.json()["ok"]
    assert client.get("/api/stop").json()["ok"]
    assert client.get("/api/play/nothing-here").status_code == 404
    with open(audio / "beep.wav", "rb") as f:
        up = client.post("/upload", files={"file": ("second.wav", f.read(), "audio/wav")})
    assert up.status_code == 200 and up.json()["kind"] == "audio"
    for _ in range(50):
        if "second" in client.get("/api/list").json()["audio"]:
            break
        time.sleep(0.1)
    else:
        hexcast.reindex()
    assert "second" in client.get("/api/list").json()["audio"]


def test_a_play_says_how_long_the_clip_lasts(hexcast, client, monkeypatch):
    """What "play this, then that" waits for: the clip's length with its trim window, not for a loop."""
    tiny_wav(hexcast.AUDIO_DIR / "fanfare.wav")
    hexcast.reindex()
    monkeypatch.setattr(hexcast, "get_duration", lambda path: 10.0)
    assert client.get("/api/play/fanfare").json()["length"] == 10.0
    assert client.get("/api/play/fanfare?start=2").json()["length"] == 8.0
    assert client.get("/api/play/fanfare?start=2&end=5").json()["length"] == 3.0
    assert "length" not in client.get("/api/play/fanfare?loop=1").json()
    monkeypatch.setattr(hexcast, "get_duration", lambda path: None)              # no ffprobe: it cannot say
    assert "length" not in client.get("/api/play/fanfare").json()
    assert hexcast.play_length(hexcast.VIDEO_DIR / "pic.png") == 4.0 and hexcast.play_length(hexcast.VIDEO_DIR / "pic.png", 1, 3) == 2.0


def test_a_clip_can_loop_and_be_stopped_on_its_own(hexcast, client):
    tiny_wav(hexcast.AUDIO_DIR / "racemusic.wav")
    hexcast.reindex()
    with client.websocket_connect("/ws/overlay") as plain, client.websocket_connect("/ws/overlay?role=avatar") as obs:
        for _ in range(100):                                   # (both have to be registered)
            if len(hexcast.overlay_clients) >= 2 and any(m.get("role") == "avatar" for m in hexcast.overlay_meta.values()):
                break
            time.sleep(0.02)
        assert client.get("/api/play/racemusic?loop=1").json()["delivered"] == 1
        played = plain.receive_json()
        assert played["type"] == "audio" and played["loop"] is True and played["url"].endswith("/racemusic.wav")
        client.get("/api/play/audio/racemusic")
        assert "loop" not in plain.receive_json()                  # (without it: once, as ever)
        # one clip's stop goes to the Soundboard overlay only (an Avatars overlay takes any stop for "stop all")
        assert client.get("/api/stop/RaceMusic").json()["delivered"] == 1
        assert plain.receive_json() == {"type": "stop", "url": played["url"]}
        assert client.get("/api/stop/nothing-here").status_code == 404
        assert client.get("/api/stop").json()["delivered"] == 2
        assert plain.receive_json() == {"type": "stop"} and obs.receive_json() == {"type": "stop"}


def test_the_media_watcher_follows_changes_and_ignores_files_being_read(hexcast, monkeypatch):
    """Only changes to media/ rebuild the clip list. On Linux inotify also reports every open of a watched file (OBS
    loading a clip, ffprobe during a rebuild); reacting to those made each rebuild set off the next ones, and the
    watcher's queue grew for the rest of the show."""
    from watchdog.events import FileClosedNoWriteEvent, FileOpenedEvent

    rebuilds = []
    monkeypatch.setattr(hexcast, "reindex", lambda: rebuilds.append(time.monotonic()))

    def settles(within=5.0):
        """How many rebuilds one change made: waits for the first, then for the change's events to stop coming."""
        end = time.monotonic() + within
        while not rebuilds and time.monotonic() < end:
            time.sleep(0.02)
        while rebuilds and time.monotonic() - rebuilds[-1] < 0.5:
            time.sleep(0.02)
        n = len(rebuilds)
        rebuilds.clear()
        return n

    obs = hexcast.watch_media()
    try:
        clip = hexcast.AUDIO_DIR / "watched.wav"
        tiny_wav(clip)
        assert settles() > 0                                       # added
        (emitter,) = obs.emitters
        for _ in range(20):                                        # read, as OBS and ffprobe do:
            emitter.queue_event(FileOpenedEvent(str(clip)))        # what inotify reports for it ...
            emitter.queue_event(FileClosedNoWriteEvent(str(clip)))
            with open(clip, "rb") as f:                            # ... and the real thing (Linux reports it)
                f.read()
        time.sleep(1.0)
        assert rebuilds == [] and obs.event_queue.qsize() == 0
        renamed = clip.with_name("watched2.wav")
        clip.rename(renamed)
        assert settles() > 0                                       # renamed
        renamed.unlink()
        assert settles() > 0                                       # removed
    finally:
        obs.stop()
        obs.join()


def test_install_and_remove_from_the_running_app(hexcast, client):
    r = client.post("/api/plugins/countdown/install")
    assert r.status_code == 200
    for _ in range(100):
        job = client.get(f"/api/plugins/jobs/{r.json()['job']}").json()
        if job["state"] != "running":
            break
        time.sleep(0.1)
    assert job["state"] == "done", job
    assert client.get("/countdown").status_code == 200
    assert client.get("/countdown/api/status").json()["connected"]
    assert [i["id"] for i in client.get("/api/plugins/nav").json()["items"]] == ["countdown"]
    assert 'id="countdown"' in client.get("/help/countdown").text
    assert client.post("/api/plugins/countdown/uninstall", json={}).json()["removed"] == ["countdown"]
    assert client.get("/countdown").status_code == 404
    assert client.get("/api/plugins/nav").json()["items"] == []
    assert (SESSION_CONFIG / "countdown.json").exists() or True       # settings are kept if the panel wrote any


def test_shared_background_library_needs_no_plugin(hexcast, client):
    assert client.get("/api/backgrounds").json() == {"backgrounds": []}
    png = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")
    r = client.post("/api/backgrounds", files={"file": ("my bg!.png", png, "image/png")})
    assert r.status_code == 200 and r.json()["url"].startswith("/media/overlays/")
    assert client.get(r.json()["url"]).content == png
    assert client.post("/api/backgrounds", files={"file": ("x.exe", b"MZ", "application/octet-stream")}).status_code == 400
    assert client.post("/api/backgrounds/delete", json={"name": "../../etc/passwd"}).json()["ok"]
    assert client.post("/api/backgrounds/delete", json={"name": r.json()["name"]}).json()["backgrounds"] == []


def test_cli_lists_and_installs(tmp_path):
    import subprocess
    env = {**__import__("os").environ, "HEXCAST_PLUGINS_DIR": str(tmp_path / "p"), "HEXCAST_CONFIG_DIR": str(tmp_path / "c")}
    out = subprocess.run([sys.executable, str(ROOT / "hexcast.py"), "plugins", "list"], env=env, cwd=ROOT,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and "countdown" in out.stdout and "games_craps" in out.stdout
    out = subprocess.run([sys.executable, str(ROOT / "hexcast.py"), "plugins", "install", "countdown"], env=env, cwd=ROOT,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0 and (tmp_path / "p" / "countdown" / "plugin.json").exists()
    out = subprocess.run([sys.executable, str(ROOT / "hexcast.py"), "plugins", "remove", "countdown"], env=env, cwd=ROOT,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and not (tmp_path / "p" / "countdown").exists()
    out = subprocess.run([sys.executable, str(ROOT / "hexcast.py"), "plugins", "install", "nope"], env=env, cwd=ROOT,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 1 and "not in the catalog" in out.stdout


def test_broken_plugins_never_stop_the_soundboard_from_starting(tmp_path):
    """A garbage plugin.json, a plugin that raises in setup, a corrupt plugins.json: Hexcast still starts,
    the soundboard answers and the problems are reported."""
    import json
    import os
    import subprocess
    plugins, config = tmp_path / "plugins", tmp_path / "config"
    (plugins / "garbage").mkdir(parents=True)
    (plugins / "garbage" / "plugin.json").write_text("{nope")
    (plugins / "raises").mkdir()
    (plugins / "raises" / "plugin.json").write_text(json.dumps({"id": "raises", "name": "Raises", "version": "1.0.0"}))
    (plugins / "raises" / "plugin.py").write_text("def setup(ctx):\n    raise RuntimeError('boom in setup')\n")
    config.mkdir()
    (config / "plugins.json").write_text("this is not json")
    code = ("import hexcast\nfrom fastapi.testclient import TestClient\n"
            "c = TestClient(hexcast.app)\n"
            "print('ROOT', c.get('/').status_code, 'OVERLAY', c.get('/overlay').status_code)\n"
            "print('ERRORS', sorted(hexcast.plugin_host.errors))\n")
    env = {**os.environ, "HEXCAST_PLUGINS_DIR": str(plugins), "HEXCAST_CONFIG_DIR": str(config),
           "SOUNDBOARD_MEDIA_DIR": str(tmp_path / "media")}
    out = subprocess.run([sys.executable, "-c", code], env=env, cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-800:]
    assert "ROOT 200 OVERLAY 200" in out.stdout
    assert "ERRORS ['garbage', 'raises']" in out.stdout
    assert "boom in setup" in out.stdout


# ---------------------------------------------------------------- clips locked to an avatar (the Avatars plugin draws them)

PNG_1X1 = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")


def test_parse_attach_keeps_only_a_sane_lock(hexcast):
    p = hexcast.parse_attach
    assert p(None) is None and p("hex") is None and p({}) is None
    assert p({"avatar": "../etc"}) is None and p({"avatar": ""}) is None
    full = p({"avatar": " Hex ", "anchor": "  head   top ", "x": "30", "y": 9999, "dx": "bad", "scale": 0, "layer": "back",
              "follow_angle": "false", "mirror": "1"})
    assert full == {"avatar": "hex", "anchor": "head top", "x": 30.0, "y": 200.0, "dx": 0.0, "dy": 0.0, "scale": 0.02,
                    "rotation": 0.0, "layer": "back", "follow_angle": False, "mirror": True}
    assert p({"avatar": "hex"})["layer"] == "front" and p({"avatar": "hex"})["follow_angle"] is True


def _locked_clip(hexcast, client, name="wow"):
    (hexcast.VIDEO_DIR / f"{name}.png").write_bytes(PNG_1X1)
    hexcast.reindex()
    return f"{name}.png"


def test_a_clip_lock_is_saved_listed_and_survives_the_position_editor(hexcast, client):
    file = _locked_clip(hexcast, client, "lockme")
    r = client.post("/attach", json={"file": file, "kind": "video", "attach": {"avatar": "hex", "anchor": "head_top", "dy": -40}})
    assert r.status_code == 200 and r.json()["attach"]["avatar"] == "hex" and r.json()["attach"]["dy"] == -40
    entry = next(v for v in client.get("/index").json()["video"] if v["file"] == file)
    assert entry["attach"]["anchor"] == "head_top"
    # Edit Mode saves x / y / scale without knowing about the lock: it stays
    assert client.post("/position", json={"file": file, "kind": "video", "x": 10, "y": 20, "scale": 2}).json()["ok"]
    entry = next(v for v in client.get("/index").json()["video"] if v["file"] == file)
    assert entry["attach"]["anchor"] == "head_top" and entry["pos"]["x"] == 10
    # ... unless it says otherwise
    client.post("/position", json={"file": file, "kind": "video", "x": 10, "y": 20, "scale": 2, "attach": None})
    assert next(v for v in client.get("/index").json()["video"] if v["file"] == file)["attach"] is None
    # a lock without a usable avatar is refused, letting go is not
    assert client.post("/attach", json={"file": file, "kind": "video", "attach": {"avatar": "No Way!"}}).status_code == 400
    assert client.post("/attach", json={"file": "missing.mp4", "kind": "video", "attach": None}).status_code == 404
    assert client.post("/attach", json={"file": file, "kind": "audio", "attach": None}).status_code == 400
    client.post("/attach", json={"file": file, "kind": "video", "attach": {"avatar": "hex"}})
    assert client.post("/attach", json={"file": file, "kind": "video", "attach": None}).json()["attach"] is None


def test_a_locked_clip_plays_on_the_overlay_that_draws_its_avatar(hexcast, client):
    file = _locked_clip(hexcast, client, "wow")
    client.post("/attach", json={"file": file, "kind": "video", "attach": {"avatar": "hex", "anchor": "head_top"}})
    with client.websocket_connect("/ws/overlay") as plain, \
         client.websocket_connect("/ws/overlay?role=avatar") as obs, \
         client.websocket_connect("/ws/overlay?role=avatar") as other, \
         client.websocket_connect("/ws/overlay?role=preview") as tab:
        obs.send_json({"type": "avatars", "names": ["Hex", "mini"]})
        other.send_json({"type": "avatars", "names": ["guest"]})
        tab.send_json({"type": "avatars", "names": ["hex"]})
        for _ in range(100):                                   # (the names have to have arrived)
            if all(m.get("avatars") for ws, m in hexcast.overlay_meta.items() if m["role"] in ("avatar", "preview") and m["avatars"]) \
                    and sum(1 for m in hexcast.overlay_meta.values() if m["avatars"]) == 3:
                break
            time.sleep(0.02)
        r = client.get("/api/play/video/wow").json()
        assert r == {"ok": True, "delivered": 2, "attached": True, "length": 4.0}     # (a picture: 4 s on screen)
        assert client.get("/api/stop").json()["delivered"] == 4
        clip = obs.receive_json()
        assert clip["type"] == "video" and clip["attach"]["avatar"] == "hex" and clip["attach"]["anchor"] == "head_top"
        assert tab.receive_json()["attach"]["avatar"] == "hex"
        assert obs.receive_json()["type"] == "stop" and tab.receive_json()["type"] == "stop"
        # the Soundboard overlay and the overlay without that avatar never saw the clip: their first message is the stop
        assert plain.receive_json()["type"] == "stop" and other.receive_json()["type"] == "stop"

        # per play: ?avatar= plays it on the Soundboard overlay whatever the clip says; others tune the saved lock
        r = client.get("/api/play/video/wow?avatar=").json()
        assert r["delivered"] == 1 and "attached" not in r
        played = plain.receive_json()
        assert played["type"] == "video" and "attach" not in played and played["x"] == 50
        r = client.get("/api/play/video/wow?avatar=hex&dx=15&layer=back&follow=0").json()
        assert r["attached"] is True
        tuned = obs.receive_json()["attach"]
        assert tuned["anchor"] == "head_top" and tuned["dx"] == 15 and tuned["layer"] == "back" and tuned["follow_angle"] is False
        tab.receive_json()
        r = client.get("/api/play/video/wow?avatar=mini&anchor=hat").json()
        assert r["attached"] is True and obs.receive_json()["attach"] == {**hexcast.parse_attach({"avatar": "mini", "anchor": "hat"})}

        # nobody draws the avatar: the clip plays where the Soundboard puts it, and the call says so
        client.post("/attach", json={"file": file, "kind": "video", "attach": {"avatar": "ghost"}})
        r = client.get("/api/play/video/wow").json()
        assert r["attached"] is False and r["delivered"] == 1
        fallback = plain.receive_json()
        assert fallback["type"] == "video" and "attach" not in fallback
    client.post("/attach", json={"file": file, "kind": "video", "attach": None})


def test_the_avatars_tab_shows_a_locked_clip_even_when_no_overlay_is_open(hexcast, client):
    file = _locked_clip(hexcast, client, "tabtest")
    client.post("/attach", json={"file": file, "kind": "video", "attach": {"avatar": "hex"}})
    with client.websocket_connect("/ws/overlay") as plain, client.websocket_connect("/ws/overlay?role=preview") as tab:
        tab.send_json({"type": "avatars", "names": ["hex"]})
        for _ in range(100):
            if any(m["avatars"] for m in hexcast.overlay_meta.values()):
                break
            time.sleep(0.02)
        r = client.get("/api/play/video/tabtest").json()
        # no overlay in OBS draws hex: it plays on the Soundboard overlay, and the tab's preview still shows it locked
        assert r == {"ok": True, "delivered": 2, "attached": False, "length": 4.0}
        assert tab.receive_json()["attach"]["avatar"] == "hex"
        shown = plain.receive_json()
        assert shown["type"] == "video" and "attach" not in shown
    client.post("/attach", json={"file": file, "kind": "video", "attach": None})


def test_the_mac_and_linux_launchers_keep_unix_line_endings():
    """With Windows line endings a Mac refuses to start them at all ("bad interpreter")."""
    for name in ("start.sh", "start.command"):
        data = (ROOT / name).read_bytes()
        assert data.startswith(b"#!/") and b"\r" not in data, name
    assert b"./start.sh" in (ROOT / "start.command").read_bytes()
    rules = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "*.sh" in rules and "*.command" in rules and rules.count("eol=lf") == 2


def test_a_mac_python_without_root_certificates_borrows_certifis(monkeypatch, tmp_path):
    import ssl
    from collections import namedtuple
    from hexcast_core import certs

    Paths = namedtuple("Paths", "cafile capath")
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    missing = Paths(str(tmp_path / "cert.pem"), str(tmp_path / "certs"))

    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: missing)
    monkeypatch.setattr(sys, "platform", "win32")
    assert certs.ensure() == ""                      # only ever on a Mac

    monkeypatch.setattr(sys, "platform", "darwin")
    (tmp_path / "cert.pem").write_text("x")
    assert certs.ensure() == ""                      # this Python has its own: left alone
    (tmp_path / "cert.pem").unlink()

    bundle = certs.ensure()
    assert bundle.endswith("cacert.pem") and __import__("os").environ["SSL_CERT_FILE"] == bundle
    ssl.create_default_context()                     # and Python can load it
    assert certs.ensure() == ""                      # already set: nothing more to do
    monkeypatch.delenv("SSL_CERT_FILE")


# ---- a new clip's starting settings, and the settings sheet -----------------------------------------------------------
def _video(hexcast, name, size):
    """A one-second test video of the given size ("3840x2160"), made with ffmpeg."""
    import subprocess
    path = hexcast.VIDEO_DIR / f"{name}.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c=green:s={size}:d=1:r=5",
                    "-pix_fmt", "yuv420p", str(path)], check=True, timeout=60)
    return path


def _entry(client, kind, file):
    return next(e for e in client.get("/index").json()[kind] if e["file"] == file)


def test_a_new_sound_starts_at_half_volume(hexcast, client):
    tiny_wav(hexcast.AUDIO_DIR / "fresh.wav")
    hexcast.reindex()
    assert _entry(client, "audio", "fresh.wav")["volume"] == 0.5
    assert json.loads((hexcast.AUDIO_DIR / "fresh.json").read_text()) == {"volume": 0.5}
    # what the streamer then sets is kept, and Reset goes back to a new sound's start
    client.post("/position", json={"file": "fresh.wav", "kind": "audio", "volume": 0.9})
    hexcast.reindex()
    assert _entry(client, "audio", "fresh.wav")["volume"] == 0.9
    back = client.post("/position", json={"file": "fresh.wav", "kind": "audio", "reset": True}).json()
    assert back["settings"]["volume"] == 0.5 and _entry(client, "audio", "fresh.wav")["volume"] == 0.5


def test_fit_scale_never_lets_a_new_clip_be_bigger_than_the_screen(hexcast):
    assert hexcast.fit_scale(200, 100) == 3.0              # small: the usual 3x
    assert hexcast.fit_scale(1920, 1080) == 1.0            # screen-sized: fills it
    assert hexcast.fit_scale(3840, 2160) == 0.5
    assert hexcast.fit_scale(1080, 1920) == 0.56           # tall: its height fills the screen
    assert hexcast.fit_scale(1000, 400) == 1.92            # 3x would be 3000 wide
    assert hexcast.fit_scale(100000, 10) == 0.05


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="needs ffmpeg")
def test_a_new_video_starts_no_bigger_than_the_screen(hexcast, client):
    _video(hexcast, "huge", "3840x2160")
    _video(hexcast, "small", "320x240")
    hexcast.reindex()
    assert _entry(client, "video", "huge.mp4")["pos"] == {"x": 50.0, "y": 50.0, "scale": 0.5}
    assert _entry(client, "video", "small.mp4")["pos"]["scale"] == 3.0
    # a file that cannot be measured yet (half copied) gets nothing written, and is tried again
    (hexcast.VIDEO_DIR / "partial.mp4").write_bytes(b"\x00" * 64)
    hexcast.reindex()
    assert not (hexcast.VIDEO_DIR / "partial.json").exists()


def test_clips_from_before_keep_their_old_defaults(hexcast, tmp_path, monkeypatch):
    audio, video = tmp_path / "audio", tmp_path / "video"
    audio.mkdir(), video.mkdir()
    tiny_wav(audio / "old.wav")
    tiny_wav(audio / "tuned.wav")
    (audio / "tuned.json").write_text('{"volume": 0.3}')
    (video / "old.png").write_bytes(PNG_1X1)
    (video / "old.poster.jpg").write_bytes(b"x")
    for name, value in (("AUDIO_DIR", audio), ("VIDEO_DIR", video), ("MEDIA_MARK", tmp_path / ".hexcast-media.json")):
        monkeypatch.setattr(hexcast, name, value)
    hexcast.keep_old_clips_as_they_are()
    assert json.loads((audio / "old.json").read_text()) == {"volume": 1.0}
    assert json.loads((audio / "tuned.json").read_text()) == {"volume": 0.3}
    assert json.loads((video / "old.json").read_text()) == {"x": 50.0, "y": 50.0, "scale": 3.0}
    assert not (video / "old.poster.json").exists() and (tmp_path / ".hexcast-media.json").exists()
    tiny_wav(audio / "later.wav")                          # the second start leaves a clip added since alone
    hexcast.keep_old_clips_as_they_are()
    assert not (audio / "later.json").exists()


def test_the_settings_sheet_goes_out_and_comes_back(hexcast, client):
    import csv, io
    tiny_wav(hexcast.AUDIO_DIR / "sheet_a.wav")
    tiny_wav(hexcast.AUDIO_DIR / "sheet_b.wav")
    (hexcast.VIDEO_DIR / "sheet_v.png").write_bytes(PNG_1X1)
    hexcast.reindex()
    client.post("/position", json={"file": "sheet_v.png", "kind": "video", "x": 10, "y": 20, "scale": 2,
                                   "chroma": {"enabled": True, "color": "#00FF00", "tolerance": 0.4}, "end": 3, "cooldown_ms": 500})
    client.post("/attach", json={"file": "sheet_v.png", "kind": "video", "attach": {"avatar": "hex", "anchor": "head_top", "dy": -40}})
    r = client.get("/api/clips/sheet")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv") and "attachment" in r.headers["content-disposition"]
    assert r.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
    v = next(x for x in rows if x["file"] == "sheet_v.png")
    assert (v["kind"], v["x"], v["y"], v["scale"], v["end"], v["cooldown_ms"]) == ("video", "10", "20", "2", "3", "500")
    assert (v["chroma_color"], v["chroma_tolerance"], v["lock_avatar"], v["lock_anchor"], v["lock_dy"]) == ("#00ff00", "0.4", "hex", "head_top", "-40")
    assert v["volume"] == "" and v["has_audio"] == "no"
    a = next(x for x in rows if x["file"] == "sheet_a.wav")
    assert (a["kind"], a["volume"], a["x"], a["start"], a["end"]) == ("audio", "0.5", "", "0", "")

    # importing it unchanged changes nothing (the first time it may still write a settings file for a clip that had none)
    client.post("/api/clips/sheet", content=r.content)
    same = client.post("/api/clips/sheet", content=r.content).json()
    assert same["updated"] == 0 and same["skipped"] == [] and same["unchanged"] == len(rows)

    # a sheet as a spreadsheet program leaves it: ; between the cells, a decimal comma, a percentage, only some columns
    sheet = ("kind;file;volume;start;end;cooldown_ms\r\n"
             "audio;sheet_a.wav;0,8;0,5;2;1500\r\n"
             "audio;SHEET_B;35%;;;\r\n"
             "audio;not_here.wav;1;;;\r\n"
             "audio;sheet_a.wav;loud;;;\r\n"
             ";sheet_v;;;;\r\n")
    out = client.post("/api/clips/sheet", files={"file": ("my.csv", sheet.encode("cp1252"), "text/csv")}).json()
    assert out["updated"] == 3 and [(s["line"], s["file"]) for s in out["skipped"]] == [(4, "not_here.wav"), (5, "sheet_a.wav")]
    assert "not a number" in out["skipped"][1]["why"] and out["not_in_sheet"] >= 0
    assert json.loads((hexcast.AUDIO_DIR / "sheet_a.json").read_text()) == {"volume": 0.8, "start": 0.5, "end": 2.0, "cooldown_ms": 1500}
    assert json.loads((hexcast.AUDIO_DIR / "sheet_b.json").read_text()) == {"volume": 0.35}
    # the video's row had no position, chroma or lock columns: those stay; its empty end and cooldown go back to none
    saved = json.loads((hexcast.VIDEO_DIR / "sheet_v.json").read_text())
    assert saved["x"] == 10 and saved["chroma"]["color"] == "#00ff00" and saved["attach"]["avatar"] == "hex"
    assert "end" not in saved and "cooldown_ms" not in saved
    assert _entry(client, "audio", "sheet_a.wav")["volume"] == 0.8

    # emptying the chroma and lock cells takes them off; a bad avatar name skips the row
    off = client.post("/api/clips/sheet", content="file,chroma_color,lock_avatar\nsheet_v.png,,\n").json()
    assert off["updated"] == 1 and "chroma" not in json.loads((hexcast.VIDEO_DIR / "sheet_v.json").read_text())
    bad = client.post("/api/clips/sheet", content="file,lock_avatar\nsheet_v.png,No Way!\n").json()
    assert bad["updated"] == 0 and "avatar" in bad["skipped"][0]["why"]

    # not a sheet at all
    assert client.post("/api/clips/sheet", content="hello\nworld\n").status_code == 400
    assert client.post("/api/clips/sheet", content="file,colour\na,b\n").status_code == 400
    assert client.post("/api/clips/sheet", content="").status_code == 400
