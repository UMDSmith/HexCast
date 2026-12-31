"""The Avatars plugin: its library (models, items, VTube Studio settings) and its API - no browser."""

import asyncio
import base64
import io
import itertools
import json
import re
import shutil
import struct
import subprocess
import time
import zipfile
import zlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def _png(w=8, h=6) -> bytes:
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\x00\x00\x00\x00" * w for _ in range(h))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def _model_zip(moc_version=3, vts=True, nested="My Model/runtime/", extra_rows=(), vts_extra=None) -> bytes:
    model3 = {"Version": 3, "FileReferences": {"Moc": "m.moc3", "Textures": ["m.2048/texture_00.png"],
                                               "Expressions": [{"Name": "Smile", "File": "smile.exp3.json"}],
                                               "Motions": {"Idle": [{"File": "motions/idle.motion3.json"}]}}}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(nested + "m.model3.json", json.dumps(model3))
        z.writestr(nested + "m.moc3", b"MOC3" + bytes([moc_version]) + b"\x00" * 64)
        z.writestr(nested + "m.2048/texture_00.png", _png())
        z.writestr(nested + "smile.exp3.json", json.dumps({"Type": "Live2D Expression", "Parameters": [
            {"Id": "ParamMouthForm", "Value": 1, "Blend": "Add"}]}))
        z.writestr(nested + "angry.exp3.json", json.dumps({"Type": "Live2D Expression", "Parameters": []}))
        z.writestr(nested + "motions/idle.motion3.json", json.dumps({"Version": 3, "Curves": []}))
        z.writestr(nested + "extra/wave.motion3.json", json.dumps({"Version": 3, "Curves": []}))
        z.writestr("../evil.txt", b"outside")                       # must never land outside the model
        if vts:
            z.writestr(nested + "m.vtube.json", json.dumps({
                "Name": "Test Model",
                "FileReferences": {"Model": "m.model3.json", "IdleAnimation": "motions/idle.motion3.json"},
                "PhysicsSettings": {"Use": False},
                "ParameterSettings": [{"Name": "Mouth Open", "Input": "MouthOpen", "OutputLive2D": "ParamMouthOpenY",
                                       "InputRangeLower": 0, "InputRangeUpper": 1, "OutputRangeLower": 0,
                                       "OutputRangeUpper": 2.1, "Smoothing": 0}, *extra_rows],
                "Hotkeys": [{"Name": "Angry", "Action": "ToggleExpression", "File": "angry.exp3.json"}],
                **(vts_extra or {}),
            }))
    return buf.getvalue()


@pytest.fixture
def av(real_world):
    real_world.installer.install("avatar")
    real_world.host.load_all()
    assert "avatar" in real_world.host.loaded, real_world.host.errors
    from hexcast_plugins.avatar import avatar, library
    import shutil
    shutil.rmtree(library.ROOT, ignore_errors=True)               # a fresh library for every test
    library.ensure_dirs()
    avatar.CONFIG.update({"avatars": [], "overlays": ["main"], "stage": avatar.norm_stage({}), "spout": avatar.norm_spout({}, ["main"])})
    avatar.LIVE.clear()
    avatar.SPOUT.clear()                                          # (no test ever starts a hidden browser: they fake the output)
    c = TestClient(real_world.app)
    c.mod, c.lib = avatar, library
    yield c


def _upload(c, data=None, name="model.zip"):
    r = c.post("/avatar/api/models/upload", files={"file": (name, data or _model_zip(), "application/zip")})
    assert r.status_code == 200, r.text
    return r.json()["model"]


def test_procedural_control_limits(av, tmp_path, monkeypatch):
    from hexcast_core import paths
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
    trusted = tmp_path / "avatar_renderers"
    trusted.mkdir()
    (trusted / "wide.html").write_text("installed")
    folder = av.lib.MODELS_DIR / "wide"
    folder.mkdir()
    keys = [f"Joint{i}" for i in range(513)]
    ranges = {key: [-1, 1, 0] for key in keys}
    (folder / "procedural.json").write_text(json.dumps({
        "version": 1, "inputs": keys, "ranges": ranges, "motions": keys, "expressions": keys,
    }))
    url = "/avatar/api/models/wide"
    engine = av.get(url + "/engine").json()
    assert engine["inputs"] == keys[:512]
    assert list(engine["ranges"]) == keys[:512]
    av.post("/avatar/api/avatars", json={"name": "main", "model": "wide"}).raise_for_status()
    base = "/avatar/api/avatars/main"
    info = av.get(base + "/info").json()
    assert info["custom_inputs"] == keys[:512]
    assert len(info["motions"]) == len(info["expressions"]) == 128
    av.post(base + "/params", json={"values": dict.fromkeys(keys[:512], 0.5)}).raise_for_status()


def _procedural_zip(manifest, html=b"<canvas></canvas>", **extra):
    files = {"demo/procedural.json": json.dumps(manifest), **extra}
    if html is not None:
        files["demo/renderer.html"] = html
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_procedural_import(av, tmp_path, monkeypatch):
    from hexcast_core import paths
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
    manifest = {"version": 1, "name": "Clock Bird", "inputs": ["Lift"]}
    html = b"<canvas id='bird'></canvas>"
    model = _upload(av, _procedural_zip(manifest, html, **{"demo/unused.js": b"ignored"}))
    assert model["id"] == "clock-bird" and model["ok"]
    assert model["inputs"] == ["Lift"]
    assert av.get("/avatar/api/models/clock-bird/renderer").content == html
    assert [f.name for f in (av.lib.MODELS_DIR / "clock-bird").iterdir()] == ["procedural.json"]
    files = {"demo/procedural.json": json.dumps(manifest).encode(), "demo/renderer.html": html}
    folder = [("files", (Path(name).name, content)) for name, content in files.items()]
    folder.extend(("paths", (None, name)) for name in files)
    url = "/avatar/api/models/upload"
    assert av.post(url, files=folder).json()["model"]["id"] == "clock-bird"

    # A changed drawing or control list can ship without a new plugin.
    revised = _procedural_zip(manifest, b"<canvas id='blue'></canvas>")
    assert _upload(av, revised)["id"] == "clock-bird-2"
    assert _upload(av, revised)["id"] == "clock-bird-2"
    assert _upload(av, _procedural_zip(dict(manifest, motions=["Hop"]), html))["id"] == "clock-bird-3"
    assert av.get("/avatar/api/models/clock-bird/renderer").content == html
    other = _upload(av, _procedural_zip({"version": 1, "name": "Pet", "id": "My Puppet"}))
    assert other["id"] == "my-puppet"


def test_procedural_moving_pins_and_user_offsets(av, tmp_path, monkeypatch):
    from hexcast_core import paths
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
    m = _upload(av, _procedural_zip({"version": 1, "name": "Sparrow",
                                    "anchors": ["beak", "Beak", "wing_tip", None, ""]}))
    assert list(m["anchors"]) == ["beak", "wing_tip"]
    assert m["anchors"]["beak"]["mesh"] == "rig:beak"
    mid = m["id"]
    av.post("/avatar/api/avatars", json={"name": "bird", "model": mid})
    path = f"/avatar/api/models/{mid}/anchors"
    assert av.get("/avatar/api/avatars/bird/info").json()["anchors"] == ["beak", "wing_tip"]
    item = av.post("/avatar/api/items/upload", files={"file": ("Twig.png", _png(), "image/png")}).json()["item"]
    r = av.post("/avatar/api/avatars/bird/item_add", json={"item": item["id"], "anchor": "BEAK"})
    assert r.status_code == 200
    pin = dict(m["anchors"]["beak"], bary=[0.25, -0.5, 0], angle0=0.35)
    assert av.post(path, json={"name": "Beak", "pin": pin}).status_code == 400
    assert av.post(path + "/wing_tip/delete").status_code == 400
    assert av.post(path, json={"name": "Twig", "pin": pin}).status_code == 200
    saved = av.get(path).json()["anchors"]
    assert saved["Twig"] == {k: v for k, v in pin.items() if k != "builtin"}
    assert saved["beak"] == m["anchors"]["beak"]
    assert av.post(path + "/twig/delete").status_code == 200
    assert not (av.lib.model_dir(mid) / "hexcast.anchors.json").exists()
    assert av.get(path).json()["anchors"] == m["anchors"]


def test_items_go_in_the_gaps_a_model_offers(av, tmp_path, monkeypatch):
    from hexcast_core import paths
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
    m = _upload(av, _procedural_zip({"version": 1, "name": "Sparrow", "gaps": ["under_wing", "behind_beak", "Under_Wing", "no good", 7]}))
    assert m["gaps"] == ["under_wing", "behind_beak"]                                  # bottom up, as the manifest lists them
    av.post("/avatar/api/avatars", json={"name": "bird", "model": m["id"]})
    base = "/avatar/api/avatars/bird"
    assert av.get(base + "/info").json()["gaps"] == ["under_wing", "behind_beak"]
    item = av.post("/avatar/api/items/upload", files={"file": ("Twig.png", _png(), "image/png")}).json()["item"]["id"]

    def send(kind, **kw):
        r = av.post(f"{base}/{kind}", json={"id": "twig", **kw})
        return r.status_code, (r.json()["items"][0] if r.status_code == 200 else r.json()["error"])

    code, it = send("item_add", item=item, gap="UNDER_WING")                           # naming a gap is enough
    assert code == 200 and (it["layer"], it["gap"]) == ("between", "under_wing")
    assert send("item_update", x=20)[1]["gap"] == "under_wing"
    it = send("item_update", layer="between", gap="behind_beak")[1]
    assert (it["layer"], it["gap"]) == ("between", "behind_beak")
    for layer in ("back", "front"):
        it = send("item_update", layer=layer)[1]
        assert (it["layer"], it["gap"]) == (layer, "")
    code, error = send("item_update", gap="tail")
    assert code == 404 and "under_wing, behind_beak" in error
    code, error = send("item_update", layer="between")
    assert code == 400 and "under_wing, behind_beak" in error
    # the avatar shows something else for a while: the item keeps its gap and can still be moved
    send("item_update", gap="under_wing")
    av.post(base, json={"model": ""})
    code, it = send("item_update", x=30)
    assert code == 200 and (it["x"], it["layer"], it["gap"]) == (30, "between", "under_wing")
    code, error = send("item_update", gap="under_wing")
    assert code == 404 and "no gaps" in error


def test_a_bad_gap_list_is_an_import_error(av, tmp_path, monkeypatch):
    from hexcast_core import paths
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
    r = av.post("/avatar/api/models/upload", files={"file": ("b.zip", _procedural_zip({"version": 1, "gaps": "hand"}), "application/zip")})
    assert r.status_code == 400 and "gaps" in r.json()["error"]
    av.post("/avatar/api/avatars", json={"name": "main", "model": _upload(av)["id"]})
    assert av.get("/avatar/api/avatars/main/info").json()["gaps"] == []                # a Live2D model offers none


@pytest.fixture(scope="module")
def gaps():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    r = subprocess.run([node, str(HERE / "avatar_engine_gaps.js"), str(ROOT / "catalog" / "avatar" / "static" / "avatar_engine.js")],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_a_renderer_only_hears_of_gaps_that_are_in_use(gaps):
    assert gaps["plain"] == {"packet": False, "drawn": "halo < whole < hat", "pictures": 1}
    assert gaps["cut"]["asked"] == ["under_outfit"]
    assert gaps["moved"] == {"asked": None, "drawn": "whole < hat < plush", "pictures": 1}       # (and the extra picture is let go of)
    assert gaps["hiddenAsks"] is None


def test_an_item_is_drawn_between_the_pieces_of_a_frame(gaps):
    assert gaps["waits"] == "whole < hat"                             # not in front of the avatar until the first cut frame is there
    assert gaps["cut"]["drawn"] == "body < plush < outfit+head < hat" and gaps["cut"]["size"] == 1.8
    assert gaps["three"]["asked"] == ["in_hand", "under_outfit", "behind_bangs"]
    assert gaps["three"]["drawn"] == "palm < mug < body < plush < outfit+face < clip < bangs"
    assert gaps["reordered"] == "face < clip < bangs < plush < palm < mug < hand"
    assert gaps["picked"] is True and gaps["pickedBack"] is False


def test_a_frame_without_a_gap_still_shows_everything(gaps):
    assert gaps["missing"] == "palm < mug < body+outfit+face < plush < clip < bangs"
    assert gaps["extra"] == "palm < mug < extra < body < plush < face < clip < top"
    assert gaps["ignored"] == gaps["noGap"]["drawn"] == "whole < plush" and gaps["noGap"]["asked"] is None
    assert gaps["disposed"] == "plush"
    assert gaps["open"] == 0                                          # no picture is left behind in memory


def test_procedural_import_preserves_existing_ids(av, tmp_path, monkeypatch):
    from hexcast_core import paths
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
    renderers = tmp_path / "avatar_renderers"
    renderers.mkdir()
    existing = av.lib.MODELS_DIR / "original-id"
    existing.mkdir()
    manifest = {"version": 1, "name": "New Name"}
    (existing / "procedural.json").write_text(json.dumps(manifest))
    (renderers / "original-id.html").write_bytes(b"<canvas></canvas>")
    assert _upload(av, _procedural_zip(manifest))["id"] == "original-id"
    mid = "a" * 40
    target = renderers / (mid + ".html")
    target.write_bytes(b"older operator install")
    source = tmp_path / "puppet"
    source.mkdir()
    (source / "procedural.json").write_text(json.dumps(dict(manifest, id=mid)))
    (source / "renderer.html").write_bytes(b"<canvas></canvas>")
    model = av.post("/avatar/api/models/import", json={"path": str(source)}).json()["model"]
    assert model["id"] == "a" * 38 + "-2" and model["ok"]
    assert target.read_bytes() == b"older operator install"


def test_procedural_import_format_errors(av, tmp_path, monkeypatch):
    from hexcast_core import paths
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
    for data in (_procedural_zip([]), _procedural_zip({"version": 2}),
                 _procedural_zip({"version": 1, "inputs": 3}),
                 _procedural_zip({"version": 1}, None), _procedural_zip({"version": 1}, b""),
                 _procedural_zip({"version": 1}, **{"other/procedural.json": "{}"})):
        response = av.post("/avatar/api/models/upload", files={"file": ("bad.zip", data)})
        assert response.status_code == 400
    assert not (tmp_path / "avatar_renderers").exists()
    assert not list(av.lib.MODELS_DIR.iterdir())


def test_local_procedural_renderer(av, tmp_path, monkeypatch):
    from hexcast_core import paths
    from hexcast_plugins.avatar import runtime
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(runtime, "DIR", tmp_path / "runtime")
    runtime.DIR.mkdir()
    (runtime.DIR / "pixi.min.js").write_text("// Pixi only")
    panel = av.get("/avatar").text
    assert "pixi.min.js?v=" in panel and "avatar_procedural.js" in panel
    assert "/avatar/runtime/live2dcubismcore" not in panel
    folder = av.lib.MODELS_DIR / "artist"
    folder.mkdir()
    manifest = {"version": 1, "name": "Example", "motions": ["Clap"], "inputs": ["Lift"],
                "expressions": ["Happy"], "url": "https://invalid.example", "file": "custom.html",
                "ranges": {"Lift": [-1, 1, 0], "Unexpected": [0, 1, 0]}}
    (folder / "procedural.json").write_text(json.dumps(manifest))
    (folder / "custom.html").write_text("untrusted")
    url = "/avatar/api/models/artist"
    assert not av.get(url).json()["ok"]
    assert av.get(url + "/renderer").status_code == 404
    assert av.get(url + "/engine").status_code == 400
    trusted = tmp_path / "avatar_renderers"
    trusted.mkdir()
    (trusted / "artist.html").write_text("installed")
    info = av.get(url).json()
    assert info["ok"] and info["type"] == "procedural"
    assert info["motions"][0]["name"] == "Clap"
    assert av.get(url + "/engine").json() == {
        "type": "procedural", "inputs": ["Lift"], "ranges": {"Lift": [-1, 1, 0]}}
    av.post("/avatar/api/avatars", json={"name": "main", "model": "artist"}).raise_for_status()
    base = "/avatar/api/avatars/main"
    assert av.get(base + "/info").json()["custom_inputs"] == ["Lift"]
    assert av.post(base + "/motion", json={"name": "Clap"}).status_code == 200
    assert av.post(base + "/params", json={"values": {"Lift": 0.5}}).status_code == 200
    assert av.post(base + "/expression", json={"name": "Happy"}).status_code == 200
    served = av.get(url + "/renderer")
    assert served.text == "installed"
    assert "sandbox allow-scripts" in served.headers["content-security-policy"]
    assert "worker-src blob:" in served.headers["content-security-policy"]
    assert "allow-same-origin" not in served.headers["content-security-policy"]
    assert av.get("/avatar/api/models/unknown/renderer").status_code == 404
    assert av.post(url + "/settings", json={"name": "bad"}).status_code == 400
    (folder / "procedural.json").write_text('{"version":2}')
    assert not av.get(url).json()["ok"]


def test_status_and_pages(av):
    s = av.get("/avatar/api/status").json()
    assert s["connected"] is False and s["avatars"] == [] and s["runtime"] is False
    assert av.get("/avatar").status_code == 200
    assert "the Live2D runtime is not installed yet" in av.get("/avatar/overlay").text
    assert "routes" in av.get("/avatar/api").json()


def test_zip_import_keeps_the_model_folder_and_reads_vtube_studio(av):
    m = _upload(av)
    assert m["id"] == "test-model" and m["name"] == "Test Model" and m["ok"] and m["moc_version"] == 3
    folder = av.lib.MODELS_DIR / m["id"]
    assert (folder / "m.model3.json").is_file()
    assert not any(p.name == "evil.txt" for p in av.lib.ROOT.parent.rglob("evil.txt"))
    assert {e["name"] for e in m["expressions"]} == {"Smile", "angry"}       # declared + found in the folder
    assert {x["name"] for x in m["motions"]} == {"idle", "wave"}
    assert m["mappings_from"] == "vts" and m["hotkeys"][0]["action"] == "expression"
    st = av.lib.model_settings(m["id"])
    assert st["mappings"][0]["out"] == [0.0, 2.1] and st["physics"] is False
    eng = av.get(f"/avatar/api/models/{m['id']}/engine").json()
    assert eng["url"].endswith("/avatar/lib/models/test-model/m.model3.json")
    assert "Physics" not in eng["FileReferences"]
    assert {e["Name"] for e in eng["FileReferences"]["Expressions"]} == {"Smile", "angry"}
    assert eng["FileReferences"]["Motions"]["wave"] == [{"File": "extra/wave.motion3.json"}]


def test_model_without_vts_settings_gets_the_default_mappings(av):
    m = _upload(av, _model_zip(vts=False, nested=""), "plain.zip")
    assert m["mappings_from"] == "default"
    outs = {x["output"] for x in av.lib.model_settings(m["id"])["mappings"]}
    assert {"ParamAngleX", "ParamEyeLOpen", "ParamMouthOpenY", "ParamA", "ParamBreath"} <= outs


def test_cubism_53_models_are_refused_with_a_reason(av):
    m = _upload(av, _model_zip(moc_version=6), "new.zip")
    assert m["ok"] is False and "5.3" in m["problem"]


def test_not_a_model(av):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("readme.txt", "hi")
    r = av.post("/avatar/api/models/upload", files={"file": ("x.zip", buf.getvalue(), "application/zip")})
    assert r.status_code == 400 and "model3.json" in r.json()["error"]


def test_import_refuses_other_web_pages(av):
    r = av.post("/avatar/api/models/import", json={"path": "C:/"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


def test_avatars_and_commands(av):
    m = _upload(av)
    r = av.post("/avatar/api/avatars", json={"name": "Main!", "model": m["id"]})
    assert r.status_code == 400
    r = av.post("/avatar/api/avatars", json={"name": "main", "model": m["id"]})
    assert r.status_code == 200
    a = r.json()["avatar"]
    assert a["emotions"]["angry"]["expressions"] == ["angry"]              # guessed from the expression name
    assert av.post("/avatar/api/avatars", json={"name": "main"}).status_code == 409

    ok = av.post("/avatar/api/avatars/main/params", json={"values": {"ParamMouthOpenY": "0.8", "MouthSmile": 1}, "for": 2})
    assert ok.status_code == 200 and ok.json()["values"] == {"ParamMouthOpenY": 0.8, "MouthSmile": 1.0}
    live = av.get("/avatar/api/avatars").json()["live"]["main"]
    assert set(live["params"]) == {"ParamMouthOpenY", "MouthSmile"}
    assert av.post("/avatar/api/avatars/main/params", json={"values": {"X": "loud"}}).status_code == 400
    assert av.post("/avatar/api/avatars/main/params", json={"values": {"X": 1}, "layer": "top"}).status_code == 400
    av.post("/avatar/api/avatars/main/release", json={})
    assert av.get("/avatar/api/avatars").json()["live"]["main"]["params"] == {}

    assert av.post("/avatar/api/avatars/main/expression", json={"name": "Smile", "state": "toggle"}).json()["state"] == "on"
    assert av.post("/avatar/api/avatars/main/expression", json={"name": "Smile", "state": "toggle"}).json()["state"] == "off"
    e = av.post("/avatar/api/avatars/main/emotion", json={"name": "angry", "for": 3}).json()
    assert e["expressions"] == ["angry"] and e["face"]["brows"] == -1.0
    assert av.post("/avatar/api/avatars/main/emotion", json={"name": "furious"}).status_code == 400
    assert av.post("/avatar/api/avatars/main/look", json={"at": "chat"}).status_code == 400
    assert av.post("/avatar/api/avatars/main/look", json={"stage_x": 90, "stage_y": 20}).json()["stage_x"] == 90
    assert av.post("/avatar/api/avatars/main/gesture", json={"name": "nod"}).status_code == 200
    assert av.post("/avatar/api/avatars/main/gesture", json={"name": "dab"}).status_code == 400
    t = av.post("/avatar/api/avatars/main/transform", json={"x": 70, "duration": 1}).json()
    assert t["transform"] == {"x": 70.0}
    assert av.get("/avatar/api/avatars/main").json()["avatar"]["x"] == 50     # not saved ...
    av.post("/avatar/api/avatars/main/transform", json={"x": 70, "save": True})
    assert av.get("/avatar/api/avatars/main").json()["avatar"]["x"] == 70     # ... unless asked
    assert av.post("/avatar/api/avatars/ghost/params", json={"values": {"A": 1}}).status_code == 404
    assert av.post("/avatar/api/avatars/main/dance", json={}).status_code in (404, 405)
    assert av.post("/avatar/api/avatars/main/command", json={"cmd": "dance"}).status_code == 400


def test_several_expressions_in_one_call(av):
    m = _upload(av)
    av.post("/avatar/api/avatars", json={"name": "main", "model": m["id"]})
    r = av.post("/avatar/api/avatars/main/expression", json={"names": ["smile", "ANGRY"]}).json()   # any case
    assert r["states"] == {"Smile": "on", "angry": "on"} and r["active"] == ["Smile", "angry"]
    r = av.post("/avatar/api/avatars/main/expression", json={"names": ["angry"], "only": True}).json()
    assert r["states"] == {"angry": "on", "Smile": "off"} and r["active"] == ["angry"]
    r = av.post("/avatar/api/avatars/main/expression", json={"names": ["Smile", "angry"], "state": "toggle"}).json()
    assert r["states"] == {"Smile": "on", "angry": "off"}
    bad = av.post("/avatar/api/avatars/main/expression", json={"names": ["Smile", "Wink"]})
    assert bad.status_code == 400 and "'Wink'" in bad.json()["error"] and "Smile" in bad.json()["error"]
    assert av.get("/avatar/api/avatars").json()["live"]["main"]["expressions"] == {"Smile": 0}     # a failed call changes nothing
    # an emotion can bring several expressions
    av.post("/avatar/api/avatars/main", json={"emotions": {"happy": {"face": {"smile": 1}, "expressions": ["Smile", "angry"]}}})
    assert av.post("/avatar/api/avatars/main/emotion", json={"name": "happy"}).json()["expressions"] == ["Smile", "angry"]


def test_an_emotions_expressions_are_on_like_any_other_and_go_off_one_by_one(av):
    m = _upload(av)
    av.post("/avatar/api/avatars", json={"name": "main", "model": m["id"]})
    av.post("/avatar/api/avatars/main", json={"emotions": {"happy": {"face": {"smile": 1}, "expressions": ["Smile", "angry"]}},
                                              "replace_expressions": False})              # (stacking, the way VTube Studio does)
    live = lambda: av.get("/avatar/api/avatars").json()["live"]["main"]
    expr = lambda body: av.post("/avatar/api/avatars/main/expression", json=body).json()

    av.post("/avatar/api/avatars/main/emotion", json={"name": "happy"})
    assert sorted(live()["expressions"]) == ["Smile", "angry"]               # on, so the tab shows them lit and `active` lists them
    r = expr({"name": "angry", "state": "toggle"})                           # (it answered "on" before: the server did not know it was on)
    assert r["state"] == "off" and r["active"] == ["Smile"]
    assert live()["emotion"]["expressions"] == ["Smile"]                     # the emotion let go of it: a renderer that joins late does not switch it back on
    assert expr({"name": "angry", "state": "toggle"})["state"] == "on"       # and it is its own now
    assert live()["emotion"]["expressions"] == ["Smile"]
    # the next emotion switches off what the last one had, not what was switched on by itself in between
    av.post("/avatar/api/avatars/main/emotion", json={"name": "neutral"})
    assert list(live()["expressions"]) == ["angry"]
    # "only" and "all off" also take the emotion's expressions with them
    av.post("/avatar/api/avatars/main/emotion", json={"name": "happy"})
    r = expr({"names": ["Smile"], "only": True})
    assert r["states"] == {"Smile": "on", "angry": "off"} and r["active"] == ["Smile"]
    av.post("/avatar/api/avatars/main/emotion", json={"name": "happy"})
    assert av.post("/avatar/api/avatars/main/clear_expressions", json={}).status_code == 200
    assert live()["expressions"] == {} and live()["emotion"]["expressions"] == []
    # an emotion's `for` is its expressions' too (they run out with it)
    av.post("/avatar/api/avatars/main/emotion", json={"name": "happy", "for": 30})
    assert all(u > 0 for u in live()["expressions"].values()) and len(live()["expressions"]) == 2


def test_a_new_expression_replaces_the_others_unless_the_avatar_stacks_them(av):
    m = _upload(av)
    a = av.post("/avatar/api/avatars", json={"name": "main", "model": m["id"]}).json()["avatar"]
    assert a["replace_expressions"] is True                                  # a new avatar: Cubism's way
    av.post("/avatar/api/avatars/main", json={"emotions": {"happy": {"face": {}, "expressions": ["Smile"]}}})
    live = lambda: av.get("/avatar/api/avatars").json()["live"]["main"]
    expr = lambda body: av.post("/avatar/api/avatars/main/expression", json=body).json()

    assert expr({"name": "Smile"})["active"] == ["Smile"]
    r = expr({"name": "angry", "state": "toggle"})                           # the tab's button: straight from one to the next
    assert r["states"] == {"angry": "on", "Smile": "off"} and r["active"] == ["angry"] and r["only"] is True
    assert r["name"] == "angry" and r["state"] == "on"                       # (the single-expression answer is as it was)
    r = expr({"name": "angry", "state": "toggle"})                           # switching one off is only that
    assert r["states"] == {"angry": "off"} and r["active"] == []
    expr({"name": "Smile"})
    assert expr({"name": "angry", "only": False})["active"] == ["Smile", "angry"]     # a call can still stack ...
    assert expr({"name": "Smile", "state": "off"})["active"] == ["angry"]             # ... and "off" leaves the rest on
    # an emotion's expressions take over too, unless it says
    assert av.post("/avatar/api/avatars/main/emotion", json={"name": "happy"}).json()["previous"] == ["angry"]
    assert list(live()["expressions"]) == ["Smile"]
    av.post("/avatar/api/avatars/main/emotion", json={"name": "neutral"})
    expr({"name": "angry"})
    av.post("/avatar/api/avatars/main/emotion", json={"name": "happy", "only": False})
    assert sorted(live()["expressions"]) == ["Smile", "angry"]
    # stacking, the way VTube Studio does
    av.post("/avatar/api/avatars/main", json={"replace_expressions": False})
    av.post("/avatar/api/avatars/main/clear_expressions", json={})
    expr({"name": "Smile"})
    assert expr({"name": "angry", "state": "toggle"})["active"] == ["Smile", "angry"]
    assert expr({"name": "Smile", "only": True})["active"] == ["Smile"]


def test_avatars_saved_before_the_setting_keep_stacking(av):
    avatar = av.mod
    path = avatar.CONFIG_PATH
    old = path.read_text(encoding="utf-8") if path.exists() else None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"avatars": [{"name": "old"}, {"name": "set", "replace_expressions": True}]}), encoding="utf-8")
        cfg = avatar.load_config()
        assert [a["replace_expressions"] for a in cfg["avatars"]] == [False, True]
    finally:
        if old is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(old, encoding="utf-8")


def test_lipsync_is_a_command_over_rest_and_the_socket(av):
    av.post("/avatar/api/avatars", json={"name": "main"})
    av.post("/avatar/api/avatars/main", json={"mouth": {"gain": 2}})
    mouth = lambda: av.get("/avatar/api/avatars/main").json()["avatar"]["mouth"]
    lip = lambda body: av.post("/avatar/api/avatars/main/lipsync", json=body)
    r = lip({"state": "off"}).json()
    assert r["state"] == "off" and r["lipsync"] is False                     # the answer says what it is now ...
    assert mouth()["lipsync"] is False and mouth()["gain"] == 2              # ... and it is the tick box itself (saved), nothing else moved
    assert lip({"state": "toggle"}).json()["state"] == "on" and mouth()["lipsync"] is True
    assert lip({}).json()["state"] == "on"                                   # "on" when not said, like expression
    assert lip({"state": "maybe"}).status_code == 400 and mouth()["lipsync"] is True
    with av.websocket_connect("/avatar/ws/control") as ws:
        ws.receive_json()                                                    # the greeting
        ws.send_json({"cmd": "lipsync", "avatar": "main", "state": "toggle", "rid": 7})
        msg = ws.receive_json()
        while msg.get("rid") != 7:
            msg = ws.receive_json()
    assert msg["ok"] and msg["state"] == "off" and mouth()["lipsync"] is False


def test_the_control_socket_does_what_the_rest_api_does(av):
    m = _upload(av)
    with av.websocket_connect("/avatar/ws/control") as ws:
        hello = ws.receive_json()
        rid = itertools.count(1)

        def call(cmd, **fields):
            r = next(rid)
            ws.send_json({"cmd": cmd, "rid": r, **fields})
            msg = ws.receive_json()
            while msg.get("rid") != r:
                msg = ws.receive_json()
            return msg

        assert {"settings", "create_avatar", "delete_avatar", "lipsync", "speak", "params"} <= set(hello["commands"])
        made = call("create_avatar", avatar="main", model=m["id"])             # `avatar` names it, as everywhere else
        assert made["ok"] and made["avatar"]["name"] == "main"
        r = call("settings", avatar="main", replace_expressions=False, mouth={"gain": 2})
        assert r["ok"] and r["avatar"]["replace_expressions"] is False and r["avatar"]["mouth"]["gain"] == 2
        assert r["avatar"]["mouth"]["lipsync"] is True                         # (only what was sent changes)
        g = call("get", avatar="main")
        assert g["ok"] and g["avatar"]["mouth"]["gain"] == 2 and "live" in g
        assert [a["name"] for a in call("avatars")["avatars"]] == ["main"]
        assert call("models")["models"][0]["id"] == m["id"]
        assert call("color_presets", avatar="main")["ok"]                       # the avatar's model
        assert call("create_overlay", name="guest")["overlay"]["id"] == "guest"
        assert call("settings", avatar="main", overlay="guest")["avatar"]["overlay"] == "guest"
        assert call("delete_overlay", overlay="guest")["moved"] == ["main"]
        assert call("rename_avatar", avatar="main", to="host")["avatar"]["name"] == "host"
        assert call("stage", show_fps=True)["stage"]["show_fps"] is True
        # the errors are the REST ones
        bad = call("get", avatar="ghost")
        assert bad["ok"] is False and "no avatar named 'ghost'" in bad["error"]
        assert call("rename_avatar", to="x")["error"] == "`rename_avatar` needs `avatar`"
        assert call("delete_model", model=m["id"])["ok"] is False                # library deletes stay off the socket
        assert call("delete_avatar", avatar="host")["ok"]
    assert av.get("/avatar/api/avatars").json()["avatars"] == []
    assert av.get("/avatar/api/models").json()["models"][0]["id"] == m["id"]


def test_a_motion_takes_over_from_the_one_playing_unless_it_waits_its_turn(av):
    m = _upload(av)
    av.post("/avatar/api/avatars", json={"name": "main", "model": m["id"]})
    assert av.post("/avatar/api/avatars/main/motion", json={"name": "wave"}).json()["priority"] == "force"
    assert av.post("/avatar/api/avatars/main/motion", json={"name": "wave", "priority": "normal"}).json()["priority"] == "normal"
    assert av.post("/avatar/api/avatars/main/motion", json={"name": "wave", "priority": "loud"}).json()["priority"] == "force"


def test_parts(av):
    av.post("/avatar/api/avatars", json={"name": "main"})
    r = av.post("/avatar/api/avatars/main/parts", json={"values": {"PartArmA": 0, "PartArmB": "1"}, "for": 5})
    assert r.status_code == 200 and r.json()["values"] == {"PartArmA": 0.0, "PartArmB": 1.0}
    assert set(av.get("/avatar/api/avatars").json()["live"]["main"]["parts"]) == {"PartArmA", "PartArmB"}
    av.post("/avatar/api/avatars/main/release_parts", json={"ids": ["PartArmA"]})
    assert set(av.get("/avatar/api/avatars").json()["live"]["main"]["parts"]) == {"PartArmB"}
    assert av.post("/avatar/api/avatars/main/parts", json={"values": {}}).status_code == 400


def _colors(av, name="main"):
    return av.get(f"/avatar/api/avatars/{name}").json()["avatar"]["colors"]


def _live(av, kind, name="main"):
    return av.get("/avatar/api/avatars").json()["live"][name][kind]


def _held(av, name="main"):
    return _live(av, "colors", name)


def _with_parts(av):
    """An avatar `main` whose model is known to have a few parts and art meshes (Hexcast learns them once the model is drawn)."""
    m = _upload(av)
    av.post("/avatar/api/avatars", json={"name": "main", "model": m["id"]})
    av.mod.MODEL_INFO[m["id"]] = {"parts": [{"id": "PartHair", "name": "Hair"}, {"id": "PartEyes"}], "drawables": ["ArtHair1", "ArtEye1"],
                                  "drawable_parts": ["PartHair", "PartEyes"]}
    return m["id"]


def test_colors_recolour_parts_art_meshes_and_the_whole_model(av):
    _with_parts(av)
    r = av.post("/avatar/api/avatars/main/colors", json={
        "parts": {"PartHair": "FF8800"}, "meshes": {"ArtEye1": {"alpha": 0, "overlay": "#abc"}}, "all": {"multiply": "#808080"}, "for": 5, "fade": 1})
    assert r.status_code == 200 and r.json()["colors"] == {                     # any way of spelling a colour; a bare colour is a multiply
        "all": {"multiply": "#808080"}, "parts": {"PartHair": {"multiply": "#ff8800"}}, "meshes": {"ArtEye1": {"overlay": "#aabbcc", "alpha": 0.0}}}
    assert set(_held(av)) == {"all", "parts:PartHair", "meshes:ArtEye1"} and _held(av)["parts:PartHair"]["spec"] == {"multiply": "#ff8800"}
    assert _colors(av) == {}                                                    # for now: not saved
    # a field set to null goes; the rest of the target stays
    av.post("/avatar/api/avatars/main/colors", json={"meshes": {"ArtEye1": {"alpha": None}}})
    assert _held(av)["meshes:ArtEye1"]["spec"] == {"overlay": "#aabbcc"}
    av.post("/avatar/api/avatars/main/colors", json={"all": None, "meshes": {"ArtEye1": None}})              # a whole target goes
    assert set(_held(av)) == {"parts:PartHair"}
    assert av.post("/avatar/api/avatars/main/colors", json={"meshes": {"ArtHair1": {"hidden": True}}}).json()["colors"]["meshes"]["ArtHair1"] == {"alpha": 0.0}
    av.post("/avatar/api/avatars/main/release_colors", json={"meshes": ["ArtHair1"]})
    assert set(_held(av)) == {"parts:PartHair"}
    av.post("/avatar/api/avatars/main/release_colors", json={})
    assert _held(av) == {}


def test_colors_mistakes_change_nothing_and_say_what_is_wrong(av):
    _with_parts(av)
    post = lambda body: av.post("/avatar/api/avatars/main/colors", json=body)
    assert post({}).status_code == 400 and post({"parts": {}}).status_code == 400
    bad = post({"parts": {"PartHair": "#00ff00", "PartEyes": {"multiply": "green"}}})
    assert bad.status_code == 400 and "PartEyes" in bad.json()["error"] and "multiply" in bad.json()["error"] and _held(av) == {}
    assert "alpha" in post({"meshes": {"ArtEye1": {"alpha": "clear"}}}).json()["error"]
    assert "'PartTail'" in post({"parts": {"PartTail": "#00ff00"}}).json()["error"]
    assert "'ArtTail'" in post({"meshes": {"ArtTail": {"alpha": 0}}}).json()["error"]
    assert _held(av) == {}


def test_saved_colors_are_merged_field_by_field_and_kept_clean(av):
    _with_parts(av)
    save = lambda body: av.post("/avatar/api/avatars/main/colors", json={**body, "save": True})
    av.post("/avatar/api/avatars/main/colors", json={"parts": {"PartHair": "#ff0000"}})                      # held ...
    assert save({"parts": {"PartHair": {"overlay": "#202020"}, "PartEyes": "#112233"}}).json()["save"] is True
    assert _colors(av) == {"parts": {"PartHair": {"overlay": "#202020"}, "PartEyes": {"multiply": "#112233"}}} and _held(av) == {}      # ... and saved: no longer held
    save({"parts": {"PartHair": {"multiply": "#334455"}}, "all": {"alpha": 0.5}})
    assert _colors(av)["parts"]["PartHair"] == {"overlay": "#202020", "multiply": "#334455"} and _colors(av)["all"] == {"alpha": 0.5}
    save({"parts": {"PartHair": {"overlay": None}, "PartEyes": None}, "all": None})                           # null takes a field, a target, away
    assert _colors(av) == {"parts": {"PartHair": {"multiply": "#334455"}}}
    # the tab saves its set as a whole: junk and empty targets are not kept, other settings leave it alone
    av.post("/avatar/api/avatars/main", json={"colors": {"parts": {"PartHair": {"multiply": "nope", "alpha": 2}, "": "#123456", "PartEyes": {}}, "meshes": {"ArtEye1": "#FFFFFF"}}})
    assert _colors(av) == {"parts": {"PartHair": {"alpha": 1.0}}, "meshes": {"ArtEye1": {"multiply": "#ffffff"}}}     # (white is a real choice: it can undo a preset)
    av.post("/avatar/api/avatars/main", json={"x": 40})
    assert _colors(av)["parts"] == {"PartHair": {"alpha": 1.0}}
    av.post("/avatar/api/avatars/main", json={"colors": {}})
    assert _colors(av) == {}


def test_a_colour_changed_in_the_tab_wins_over_one_a_bot_holds_for_the_same_target(av, renderers):
    _with_parts(av)
    obs = renderers("main")
    av.post("/avatar/api/avatars/main/colors", json={"parts": {"PartHair": "#ff0000", "PartEyes": "#00ff00"}, "all": {"alpha": 0.5}})
    obs.ws.sent.clear()
    av.post("/avatar/api/avatars/main", json={"colors": {"parts": {"PartHair": {"multiply": "#0000ff"}}}})      # the tab recolours the hair only
    assert set(_held(av)) == {"all", "parts:PartEyes"}                                                          # the bot keeps the rest
    told = [m for m in obs.ws.sent if isinstance(m, dict) and m.get("cmd") == "release_colors"]
    assert len(told) == 1 and told[0]["parts"] == ["PartHair"] and told[0]["meshes"] == [] and not told[0]["all"] and not told[0]["everything"]
    obs.ws.sent.clear()
    av.post("/avatar/api/avatars/main", json={"colors": {"parts": {"PartHair": {"multiply": "#0000ff"}}}})      # nothing changed: nothing released
    assert not [m for m in obs.ws.sent if isinstance(m, dict) and m.get("cmd") == "release_colors"]


def test_colour_presets_are_saved_on_the_model_and_switched_like_hotkeys(av, renderers):
    mid = _with_parts(av)
    obs = renderers("main")
    path = f"/avatar/api/models/{mid}/color_presets"
    assert av.post(path, json={"name": "Night", "avatar": "main"}).status_code == 400                          # nothing to record yet
    av.post("/avatar/api/avatars/main/colors", json={"parts": {"PartHair": "#334466"}, "meshes": {"ArtEye1": {"overlay": "#6688ff"}}, "save": True})
    r = av.post(path, json={"name": "Night", "avatar": "main"})
    night = _colors(av)
    assert r.status_code == 200 and r.json()["look"] == night and r.json()["presets"] == ["Night"]
    assert (av.lib.model_dir(mid) / "hexcast.colors.json").is_file()                                           # in the model's own folder: it goes where the model goes
    assert av.get(path).json()["presets"] == {"Night": night}
    assert [m for m in av.get("/avatar/api/models").json()["models"] if m["id"] == mid][0]["color_presets"] == ["Night"]
    assert av.get("/avatar/api/avatars/main/info").json()["color_presets"] == ["Night"]
    av.post("/avatar/api/avatars/main", json={"colors": {"parts": {"PartEyes": {"alpha": 0}}}})
    assert av.post(path, json={"name": "night", "avatar": "main"}).json()["presets"] == ["night"]              # a name is one preset, whatever its case
    av.post(path, json={"name": "Blink", "look": {"parts": {"PartEyes": {"alpha": 1}}}})
    assert av.post(path, json={"name": "Bad", "look": {"parts": {"PartEyes": "pink"}}}).status_code == 400
    assert sorted(av.get(path).json()["presets"], key=str.lower) == ["Blink", "night"]

    # switched on and off like hotkeys: any case, several at once, toggle, only, for
    obs.ws.sent.clear()
    r = av.post("/avatar/api/avatars/main/color_preset", json={"name": "NIGHT"}).json()
    assert r["states"] == {"night": "on"} and r["active"] == ["night"] and r["rules"]["night"]["parts"] == {"PartEyes": {"alpha": 0.0}}
    told = [m for m in obs.ws.sent if isinstance(m, dict) and m.get("cmd") == "color_preset"]
    assert len(told) == 1 and told[0]["states"] == {"night": "on"} and told[0]["rules"] == r["rules"] and told[0]["orders"]["night"] == r["orders"]["night"]
    assert set(_live(av, "color_presets")) == {"night"}
    r = av.post("/avatar/api/avatars/main/color_preset", json={"names": ["night", "blink"], "state": "toggle"}).json()
    assert r["states"] == {"night": "off", "Blink": "on"} and r["active"] == ["Blink"]
    r = av.post("/avatar/api/avatars/main/color_preset", json={"names": ["night", "Blink"]}).json()
    assert r["active"] == ["Blink", "night"] and r["orders"]["Blink"] < r["orders"]["night"]                   # a later one is drawn over an earlier; Blink keeps its place
    r = av.post("/avatar/api/avatars/main/color_preset", json={"name": "night", "only": True}).json()
    assert r["active"] == ["night"] and r["states"] == {"night": "on", "Blink": "off"}
    assert av.post("/avatar/api/avatars/main/color_preset", json={"name": "night", "state": "off"}).json()["active"] == []
    av.post("/avatar/api/avatars/main/color_preset", json={"name": "Blink", "for": 30})
    assert _live(av, "color_presets")["Blink"]["until"] and av.post("/avatar/api/avatars/main/clear_color_presets", json={}).json()["fade"] == 0.4
    assert _live(av, "color_presets") == {}
    bad = av.post("/avatar/api/avatars/main/color_preset", json={"name": "Day"})
    assert bad.status_code == 400 and "'Day'" in bad.json()["error"] and "Blink, night" in bad.json()["error"]
    assert av.post("/avatar/api/avatars/main/color_preset", json={}).status_code == 400
    assert av.post("/avatar/api/avatars/main/color_preset", json={"name": "night", "state": "maybe"}).status_code == 400

    # recording over a preset that is on brings it up to date; deleting it switches it off
    av.post("/avatar/api/avatars/main/color_preset", json={"name": "Blink"})
    obs.ws.sent.clear()
    av.post(path, json={"name": "blink", "look": {"all": {"multiply": "#101010"}}})
    told = [m for m in obs.ws.sent if isinstance(m, dict) and m.get("cmd") == "color_preset"]
    assert told and told[0]["states"] == {"Blink": "off", "blink": "on"} and told[0]["rules"] == {"blink": {"all": {"multiply": "#101010"}}}
    assert set(_live(av, "color_presets")) == {"blink"} and _live(av, "color_presets")["blink"]["rules"] == {"all": {"multiply": "#101010"}}
    obs.ws.sent.clear()
    assert av.post(f"{path}/blink/delete").json()["presets"] == ["night"]
    assert _live(av, "color_presets") == {}
    assert [m for m in obs.ws.sent if isinstance(m, dict) and m.get("cmd") == "color_preset"][0]["states"] == {"blink": "off"}
    assert av.post(f"{path}/blink/delete").status_code == 404


def test_a_model_remembers_a_default_look_for_every_avatar_that_loads_it(av, renderers):
    mid = _with_parts(av)
    other = _upload(av)["id"]
    path = f"/avatar/api/models/{mid}/color_presets"
    night, neon = {"parts": {"PartHair": {"multiply": "#334466"}}}, {"all": {"overlay": "#220044"}}
    assert av.post(path, json={"name": "Night", "look": night}).json()["default"] == ""                       # not the default unless asked
    assert av.post(f"{path}/night/default").json()["default"] == "Night"                                      # (any case)
    assert [m for m in av.get("/avatar/api/models").json()["models"] if m["id"] == mid][0]["color_default"] == "Night"
    assert av.get("/avatar/api/avatars/main/info").json()["color_default"] == "Night"
    assert (av.lib.model_dir(mid) / "hexcast.colors.json").read_text(encoding="utf-8").count('"default": "Night"') == 1

    # an avatar that loads the model starts in it; colours given with it win; one already there is left alone
    assert _avatar(av, "b", model=mid)["colors"] == night
    assert _avatar(av, "c", model=mid, colors={"all": {"alpha": 0.5}})["colors"] == {"all": {"alpha": 0.5}}
    assert _colors(av, "main") == {}
    # the same preset under another spelling is still the default; recording over it keeps it
    av.post(path, json={"name": "NIGHT", "look": {"parts": {"PartHair": {"multiply": "#112233"}}}})
    assert av.get(path).json()["presets"].keys() == {"NIGHT"} and av.post(f"{path}/night/default", json={}).json()["default"] == "NIGHT"
    assert _avatar(av, "d", model=mid)["colors"] == {"parts": {"PartHair": {"multiply": "#112233"}}}

    # switching an avatar to another model: colours are of one model's parts, so the new model's default (or none) takes their place
    obs = renderers("main")
    av.post("/avatar/api/avatars/main/colors", json={"parts": {"PartHair": "#ff0000"}})
    av.post("/avatar/api/avatars/main/color_preset", json={"name": "night"})
    av.post("/avatar/api/avatars/b", json={"model": other})
    assert _colors(av, "b") == {}                                                                              # `other` has no default
    av.post(f"/avatar/api/models/{other}/color_presets", json={"name": "Neon", "look": neon, "default": True})
    obs.ws.sent.clear()
    av.post("/avatar/api/avatars/main", json={"model": other})
    assert _colors(av, "main") == neon and _held(av) == {} and _live(av, "color_presets") == {}               # and what a bot held / switched on is gone
    cmds = [m["cmd"] for m in obs.ws.sent if isinstance(m, dict) and m.get("type") == "cmd"]
    assert "release_colors" in cmds and "clear_color_presets" in cmds
    av.post("/avatar/api/avatars/main", json={"model": mid})
    assert _colors(av, "main") == {"parts": {"PartHair": {"multiply": "#112233"}}}                             # back: the first model's default again
    av.post("/avatar/api/avatars/main", json={"model": mid, "x": 30})                                          # not a change of model: nothing replaced
    av.post("/avatar/api/avatars/main/colors", json={"all": {"alpha": 0.4}, "save": True})
    av.post("/avatar/api/avatars/main", json={"model": mid, "x": 31})
    assert _colors(av, "main")["all"] == {"alpha": 0.4}

    # no longer the default: a new avatar starts bare; deleting the default preset clears the flag too
    assert av.post(f"{path}/night/default", json={"default": False}).json()["default"] == ""
    assert _avatar(av, "e", model=mid)["colors"] == {}
    av.post(f"{path}/night/default")
    assert av.post(f"{path}/night/delete").json()["default"] == "" and av.lib.color_default(mid) == ""
    assert av.post(f"{path}/night/default").status_code == 404


def test_a_preset_saved_with_its_model_is_a_new_model_that_starts_in_it(av):
    mid = _with_parts(av)
    path = f"/avatar/api/models/{mid}/color_presets"
    night = {"parts": {"PartHair": {"multiply": "#334466"}}, "meshes": {"ArtEye1": {"overlay": "#6688ff"}}}
    av.post(path, json={"name": "Night", "look": night, "default": True})
    av.post(path, json={"name": "Neon", "look": {"all": {"overlay": "#220044"}}})
    assert _avatar(av, "plain", model=mid)["colors"] == night                                       # (the original starts in Night for now)

    r = av.post(f"{path}/night/as_model", json={"name": "Test Model - Night"})
    assert r.status_code == 200, r.text
    new = r.json()["model"]
    assert new["id"] == "test-model-night" and new["name"] == "Test Model - Night" and new["ok"] and new["type"] == "live2d"
    # a full copy of its own: the files, the expressions and motions, the settings - and it starts in Night, with Neon still there
    folder = av.lib.model_dir(new["id"])
    assert (folder / "m.moc3").is_file() and (folder / "hexcast.json").is_file() and (folder / "hexcast.colors.json").is_file()
    assert [e["name"] for e in new["expressions"]] == ["Smile", "angry"] and new["color_presets"] == ["Neon", "Night"] and new["color_default"] == "Night"
    assert (av.lib.model_dir(mid) / "m.moc3").is_file()                                             # the original is still there ...
    assert av.lib.color_presets(mid)["Night"] == night and av.lib.color_default(mid) == ""         # ... with its presets, but it no longer starts in Night
    assert _avatar(av, "old", model=mid)["colors"] == {} and _avatar(av, "copy", model=new["id"])["colors"] == night
    assert [m["name"] for m in av.get("/avatar/api/models").json()["models"] if m["id"] in (mid, new["id"])] == ["Test Model", "Test Model - Night"]
    # the copy is independent: changing it leaves the original alone, and deleting the original leaves the copy
    av.post(f"/avatar/api/models/{new['id']}/color_presets/neon/delete")
    assert "Neon" in av.lib.color_presets(mid) and "Neon" not in av.lib.color_presets(new["id"])
    av.post(f"/avatar/api/models/{mid}/delete")
    assert (av.lib.model_dir(new["id"]) / "m.moc3").is_file()

    # a preset that was not the original's default leaves the original's default alone; the same name again gets its own id
    other = _upload(av)["id"]
    av.post(f"/avatar/api/models/{other}/color_presets", json={"name": "A", "look": night, "default": True})
    av.post(f"/avatar/api/models/{other}/color_presets", json={"name": "B", "look": {"all": {"alpha": 0.5}}})
    first = av.post(f"/avatar/api/models/{other}/color_presets/b/as_model", json={"name": "Variant"}).json()["model"]
    second = av.post(f"/avatar/api/models/{other}/color_presets/b/as_model", json={"name": "Variant"}).json()["model"]
    assert (first["id"], second["id"]) == ("variant", "variant-2") and first["name"] == second["name"] == "Variant"
    assert av.lib.color_default(other) == "A" and av.lib.color_default(first["id"]) == "B"
    # mistakes change nothing
    before = sorted(m["id"] for m in av.get("/avatar/api/models").json()["models"])
    assert av.post(f"/avatar/api/models/{other}/color_presets/b/as_model", json={"name": "  "}).status_code == 400
    assert av.post(f"/avatar/api/models/{other}/color_presets/nope/as_model", json={"name": "X"}).status_code == 404
    assert sorted(m["id"] for m in av.get("/avatar/api/models").json()["models"]) == before


def test_a_pngtuber_preset_can_be_saved_as_a_new_pngtuber(av):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in ("idle.png", "talk.png"):
            z.writestr("Tuber/" + n, _png(20, 30))
    m = _upload(av, buf.getvalue(), "tuber.zip")
    look = {"all": {"multiply": "#ff8844", "alpha": 0.9}}
    av.post(f"/avatar/api/models/{m['id']}/color_presets", json={"name": "Warm", "look": look})
    new = av.post(f"/avatar/api/models/{m['id']}/color_presets/warm/as_model", json={"name": "Warm Tuber"}).json()["model"]
    assert new["type"] == "png" and new["ok"] and new["name"] == "Warm Tuber" and new["color_default"] == "Warm"
    assert av.get(f"/avatar/api/models/{new['id']}/engine").json()["states"]["neutral"]["idle"] == "idle.png"
    assert av.lib.color_presets(new["id"])["Warm"] == look and av.lib.color_default(m["id"]) == ""
    assert _avatar(av, "w", model=new["id"])["colors"] == look


# ---------------------------------------------------------------- colours that VTube Studio saved with a model

def _tint(mesh, mul, scr=(0, 0, 0)):
    """An art mesh colour entry as Unity would write it (0-1 floats)."""
    return {"ArtMeshID": mesh, "MultiplyColor": dict(zip("rgba", (*mul, 1.0))), "ScreenColor": dict(zip("rgba", (*scr, 1.0)))}


VTS_COLORS = {
    "ArtMeshDetails": {"ArtMeshMultiplyAndScreenColors": [
        {"ArtMeshID": "ArtHair1", "MultiplyColor": {"r": 1.0, "g": 0.5, "b": 0.0, "a": 0.5}, "ScreenColor": {"r": 0.0, "g": 0.0, "b": 0.2, "a": 1.0}},
        _tint("ArtEye1", (1, 1, 1))]},                                              # this one changes nothing
    "Hotkeys": [
        {"Name": "Angry", "Action": "ToggleExpression", "File": "angry.exp3.json", "ColorScreenMultiplyPreset": {"ArtMeshMultiplyAndScreenColors": []}},
        {"Name": "Night", "Action": "ColorPreset", "ColorScreenMultiplyPreset": {"ArtMeshMultiplyAndScreenColors": [
            _tint("ArtHair1", (0.2, 0.2, 0.4)), _tint("ArtEye1", (1, 1, 1))]}}],
}
VTS_LOOK = {"meshes": {"ArtHair1": {"multiply": "#ff8000", "overlay": "#000033", "alpha": 0.5}}}
VTS_NIGHT = {"meshes": {"ArtHair1": {"multiply": "#333366", "overlay": "#000000", "alpha": 1.0},
                        "ArtEye1": {"multiply": "#ffffff", "overlay": "#000000", "alpha": 1.0}}}   # (white stays: in a preset it undoes what is under it)


def test_vts_colours_are_read_whatever_the_entries_look_like(av):
    def mine(*entries):
        found = av.lib.read_vts_colors({"ArtMeshDetails": {"ArtMeshMultiplyAndScreenColors": list(entries)}})
        return found["current"].get("meshes", {}), found

    assert mine(*VTS_COLORS["ArtMeshDetails"]["ArtMeshMultiplyAndScreenColors"])[0] == VTS_LOOK["meshes"]      # white / black / alpha 1 are left out
    # whole numbers are bytes; arrays and hex strings; one entry for several meshes (the alpha is the multiply colour's A)
    assert mine({"ArtMeshID": "A", "MultiplyColor": {"r": 255, "g": 0, "b": 0, "a": 255}})[0] == {"A": {"multiply": "#ff0000"}}
    both = {"multiply": "#0000ff", "overlay": "#00ff00", "alpha": 0.25}
    assert mine({"ArtMeshIDs": ["B", "C"], "Multiply": [0, 0, 255, 0.25], "Screen": "#00ff00"})[0] == {"B": both, "C": both}
    assert mine({"ID": "B", "ColorMultiply": "00F"})[1]["unread"] == 1                                 # (3-digit hex is nothing VTube Studio writes)
    # separate numbers, a box around both colours, and a table keyed by the mesh
    assert mine({"ID": "D", "MultiplyR": 1, "MultiplyG": 0, "MultiplyB": 0, "MultiplyA": 0})[0] == {"D": {"multiply": "#ff0000", "alpha": 0.0}}
    assert mine({"Name": "E", "Colors": {"Multiply": {"r": 0, "g": 1, "b": 0}, "Screen": {"r": 0, "g": 0, "b": 1}}})[0] == {"E": {"multiply": "#00ff00", "overlay": "#0000ff"}}
    table = av.lib.read_vts_colors({"ArtMeshDetails": {"ArtMeshMultiplyAndScreenColors": {"F": {"Multiply": {"r": 0, "g": 0, "b": 0}}}}})
    assert table["current"] == {"meshes": {"F": {"multiply": "#000000"}}}
    # what cannot be read is counted, not guessed at
    got, found = mine({"ArtMeshNumber": 4, "Multiply": {"r": 0, "g": 0, "b": 0}}, {"ArtMeshID": "G"}, {"ArtMeshID": "H", "Multiply": [0, 0, 0]})
    assert got == {"H": {"multiply": "#000000"}} and found["entries"] == 3 and found["unread"] == 2 and found["sample"] == ["ArtMeshNumber", "Multiply"]
    assert av.lib.read_vts_colors({}) == {"current": {}, "presets": {}, "entries": 0, "unread": 0, "sample": []}
    assert av.lib.read_vts_colors("nope")["presets"] == {}


def test_vtube_studios_own_colour_entries_are_read(av):
    # copied from a real hex_master0.vtube.json: {"ID", "Value": "<multiply RRGGBBAA>|<screen RRGGBBAA>"}
    real = [{"ID": "ArtMesh11", "Value": "04FF00FF|000000FF"}, {"ID": "ArtMesh13", "Value": "F7FF00FF|0000FFFF"},
            {"ID": "ArtMesh27", "Value": "FFED00FF|0000FFFF"}, {"ID": "ArtMesh31", "Value": "FFDD00FF|0000FFFF"}]
    found = av.lib.read_vts_colors({"ArtMeshDetails": {"ArtMeshMultiplyAndScreenColors": real}})
    assert found["entries"] == 4 and found["unread"] == 0
    assert found["current"] == {"meshes": {"ArtMesh11": {"multiply": "#04ff00"},
                                           "ArtMesh13": {"multiply": "#f7ff00", "overlay": "#0000ff"},
                                           "ArtMesh27": {"multiply": "#ffed00", "overlay": "#0000ff"},
                                           "ArtMesh31": {"multiply": "#ffdd00", "overlay": "#0000ff"}}}
    # the multiply colour's last byte is the mesh's alpha (80 = 50 %); a colour hotkey presumably holds the same entries
    half = {"ID": "ArtMesh5", "Value": "FFFFFF80|000000FF"}
    hot = {"Hotkeys": [{"Name": "Ghost", "ColorScreenMultiplyPreset": {"ArtMeshMultiplyAndScreenColors": [half]}}]}
    assert av.lib.read_vts_colors(hot)["presets"] == {"Ghost": {"meshes": {"ArtMesh5": {"multiply": "#ffffff", "overlay": "#000000", "alpha": 0.502}}}}
    assert av.lib.read_vts_colors({"ArtMeshDetails": {"ArtMeshMultiplyAndScreenColors": [half]}})["current"] == {"meshes": {"ArtMesh5": {"alpha": 0.502}}}


def test_vts_colour_hotkeys_become_presets_under_their_own_names(av):
    def hot(name, mesh="A", colors=True):
        return {"Name": name, "ColorScreenMultiplyPreset": {"ArtMeshMultiplyAndScreenColors": [_tint(mesh, (0, 0, 0))] if colors else []}}

    found = av.lib.read_vts_colors({"Hotkeys": [hot("Night"), hot("Plain", colors=False), hot("night"), hot(""), hot("VTube Studio"), "junk"]})
    assert list(found["presets"]) == ["Night", "night 2", "Colours 4", "VTube Studio 2"]            # (the empty one is no preset; names are unique in any case)
    assert found["presets"]["Night"] == {"meshes": {"A": {"multiply": "#000000", "overlay": "#000000", "alpha": 1.0}}}
    assert found["current"] == {}


def test_a_model_that_comes_in_with_vtube_studio_colours_keeps_them(av):
    plain = _upload(av)
    assert plain["color_presets"] == [] and plain["color_default"] == ""                              # nothing is made up
    m = _upload(av, _model_zip(vts_extra=VTS_COLORS))
    assert m["color_presets"] == ["Night", "VTube Studio"] and m["color_default"] == "VTube Studio"
    assert av.lib.color_presets(m["id"]) == {"VTube Studio": VTS_LOOK, "Night": VTS_NIGHT}
    assert _avatar(av, "b", model=m["id"])["colors"] == VTS_LOOK                                       # an avatar that loads it starts the way it was set up in VTube Studio
    # a model already in the library is not touched by new colours showing up in its file: that is the import's job
    folder = av.lib.MODELS_DIR / plain["id"]
    next(folder.rglob("*.vtube.json")).write_text(json.dumps(VTS_COLORS), encoding="utf-8")
    assert av.lib.model_meta(plain["id"])["color_presets"] == []


def test_vtube_studio_colours_are_imported_into_a_model_from_its_file_or_another_one(av, renderers):
    obs = renderers("main")
    m = _upload(av)                                                                                    # its own .vtube.json has no colours
    mid, path = m["id"], f"/avatar/api/models/{m['id']}/color_presets/import"
    bad = av.post(path)
    assert bad.status_code == 400 and "no colours" in bad.json()["error"]
    assert av.post(path, json={"vts": "{not json"}).status_code == 400 and av.post(path, json={"vts": "[1]"}).status_code == 400
    unreadable = {"ArtMeshDetails": {"ArtMeshMultiplyAndScreenColors": [{"Mesh#": 3, "Tint": [1, 0, 0]}]}}
    bad = av.post(path, json={"vts": unreadable})
    assert bad.status_code == 400 and "could not read" in bad.json()["error"] and "Mesh#" in bad.json()["error"]

    # from a file the streamer chose (as text, the way the browser sends it): the model's own tints and each colour hotkey
    r = av.post(path, json={"vts": json.dumps(VTS_COLORS)}).json()
    assert r["added"] == ["VTube Studio", "Night"] and r["replaced"] == [] and r["default"] == "VTube Studio" and r["meshes"] == 1
    assert r["current"] == VTS_LOOK and r["presets"] == ["Night", "VTube Studio"]
    assert av.lib.color_presets(mid) == {"VTube Studio": VTS_LOOK, "Night": VTS_NIGHT} and av.lib.color_default(mid) == "VTube Studio"
    assert [x for x in av.get("/avatar/api/models").json()["models"] if x["id"] == mid][0]["color_presets"] == ["Night", "VTube Studio"]
    # the same again changes nothing; a changed one is replaced - and an avatar that has it switched on is brought up to date
    again = av.post(path, json={"vts": VTS_COLORS}).json()                                             # (parsed JSON works too)
    assert again["added"] == [] and again["replaced"] == [] and again["unchanged"] == ["VTube Studio", "Night"]
    av.post("/avatar/api/avatars", json={"name": "main", "model": mid})
    av.post("/avatar/api/avatars/main/color_preset", json={"name": "Night"})
    changed = json.loads(json.dumps(VTS_COLORS))
    changed["Hotkeys"][1]["ColorScreenMultiplyPreset"]["ArtMeshMultiplyAndScreenColors"][0] = _tint("ArtHair1", (0.0, 0.0, 1.0))
    obs.ws.sent.clear()
    r = av.post(path, json={"vts": changed}).json()
    assert r["replaced"] == ["Night"] and r["added"] == [] and r["unchanged"] == ["VTube Studio"]
    told = [x for x in obs.ws.sent if isinstance(x, dict) and x.get("cmd") == "color_preset"]
    assert told and told[0]["rules"]["Night"]["meshes"]["ArtHair1"]["multiply"] == "#0000ff"
    # the default: left as it is when the model has one, unless asked
    av.post(f"/avatar/api/models/{mid}/color_presets/night/default")
    assert av.post(path, json={"vts": changed}).json()["default"] == "Night"
    assert av.post(path, json={"vts": changed, "default": True}).json()["default"] == "VTube Studio"

    # a model without a file, and a PNGtuber, have nothing to read
    plain = _upload(av, _model_zip(vts=False, nested=""), "plain.zip")
    gone = av.post(f"/avatar/api/models/{plain['id']}/color_presets/import")
    assert gone.status_code == 404 and ".vtube.json" in gone.json()["error"]
    assert av.post(f"/avatar/api/models/{plain['id']}/color_presets/import", json={"vts": changed}).json()["added"] == ["VTube Studio", "Night"]
    assert av.post("/avatar/api/models/nobody/color_presets/import").status_code == 404
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Tuber/idle.png", _png(20, 30))
    tuber = _upload(av, buf.getvalue(), "tuber.zip")
    assert av.post(f"/avatar/api/models/{tuber['id']}/color_presets/import", json={"vts": changed}).status_code == 400


def _capture_world(av, monkeypatch, soundcard_opens, portaudio_opens=True, mme_name_cut=False):
    """The recording libraries replaced by fakes: a mono USB mic that soundcard can(not) open and PortAudio can(not)."""
    import types
    import numpy as np
    from hexcast_plugins.avatar import capture
    name = "Microphone (Mono USB Microphone)"

    class Rec:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def record(self, numframes):
            time.sleep(0.004)
            return np.full((numframes, 1), 0.1, dtype="float32")

    class Mic:
        def __init__(self):
            self.name = name

        def recorder(self, **kw):
            if not soundcard_opens:
                raise AssertionError()                    # what soundcard does for a device whose Windows format it does not know
            return Rec()

    opened = []

    class Stream:
        def __init__(self, **kw):
            if not portaudio_opens:
                raise RuntimeError("Invalid device [PaErrorCode -9996]")
            opened.append(kw)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            time.sleep(0.004)
            return np.full((n, 1), 0.25, dtype="float32"), False

    cut = name[:31] if mme_name_cut else name
    sd = types.SimpleNamespace(
        query_hostapis=lambda: [{"name": "MME"}, {"name": "Windows WASAPI"}, {"name": "Windows DirectSound"}, {"name": "Windows WDM-KS"}],
        query_devices=lambda: [{"name": cut, "max_input_channels": 1, "hostapi": 0}, {"name": name, "max_input_channels": 2, "hostapi": 1},
                               {"name": name, "max_input_channels": 1, "hostapi": 2}, {"name": name, "max_input_channels": 1, "hostapi": 3},
                               {"name": "Speakers", "max_input_channels": 0, "hostapi": 1}],
        InputStream=Stream, WasapiSettings=lambda **kw: ("wasapi", kw), _terminate=lambda: None, _initialize=lambda: None)
    sc = types.SimpleNamespace(all_microphones=lambda include_loopback=False: [Mic()], all_speakers=lambda: [])
    for attr, val in (("_sc", sc), ("_sd", sd), ("_np", np), ("AVAILABLE", True)):
        monkeypatch.setattr(capture, attr, val)
    return capture, "input:" + name, opened


def _record_for(capture, dev, seconds=0.7):
    loop = asyncio.new_event_loop()
    got = []
    cap = capture.Capture(dev, loop, lambda d, pcm: got.append(len(pcm)))
    loop.run_until_complete(asyncio.sleep(seconds))
    cap.stop()
    loop.run_until_complete(asyncio.sleep(0.05))
    loop.close()
    return cap, got


def test_a_mic_the_default_recorder_cannot_open_is_recorded_through_portaudio(av, monkeypatch):
    capture, dev, opened = _capture_world(av, monkeypatch, soundcard_opens=False)
    cap, got = _record_for(capture, dev)
    assert got and all(n == 512 for n in got)                              # 256 samples of 16-bit audio per block, streaming
    assert cap.backend == "sounddevice" and cap.error == "" and "AssertionError" in cap.note
    assert opened[0]["samplerate"] == 16000 and opened[0]["channels"] == 1 and opened[0]["device"] == 1       # the WASAPI entry, not MME / DirectSound / WDM-KS
    assert opened[0]["extra_settings"] == ("wasapi", {"auto_convert": True})                                  # Windows converts whatever the device gives
    assert cap.level > 0.2 and capture.Captures().status() == {}
    st = capture.Captures()
    st.running[dev] = cap
    assert st.status()[dev]["backend"] == "sounddevice" and "PortAudio" in st.status()[dev]["note"]


def test_a_device_the_default_recorder_opens_is_left_to_it(av, monkeypatch):
    capture, dev, opened = _capture_world(av, monkeypatch, soundcard_opens=True)
    cap, got = _record_for(capture, dev)
    assert got and cap.backend == "soundcard" and cap.error == "" and cap.note == "" and not opened


def test_a_device_neither_recorder_opens_says_why_for_both(av, monkeypatch):
    capture, dev, _ = _capture_world(av, monkeypatch, soundcard_opens=False, portaudio_opens=False)
    cap, got = _record_for(capture, dev, 0.4)
    assert not got and cap.level == 0
    assert "soundcard: AssertionError" in cap.error and "sounddevice: RuntimeError: Invalid device" in cap.error
    # what a speaker plays can only be tapped by soundcard: PortAudio is not asked
    capture2, _, opened = _capture_world(av, monkeypatch, soundcard_opens=False)
    cap2, got2 = _record_for(capture2, "loopback:Speakers", 0.4)
    assert not got2 and not opened and cap2.backend == "soundcard" and "is not there" in cap2.error


def test_portaudio_finds_a_mic_by_its_full_name_even_where_mme_cuts_it_short(av, monkeypatch):
    capture, dev, opened = _capture_world(av, monkeypatch, soundcard_opens=False, mme_name_cut=True)
    assert [d["name"] for d in capture._pa_inputs()] == ["Microphone (Mono USB Microphone)"]                  # one entry; the cut MME name is not a device of its own
    assert capture._pa_inputs()[0]["api"] == "Windows WASAPI"
    cap, got = _record_for(capture, dev, 0.4)
    assert got and opened[0]["device"] == 1


def test_a_pngtuber_has_layers_not_art_meshes(av):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in ("idle.png", "talk.png"):
            z.writestr("Tuber/" + n, _png(20, 30))
    m = _upload(av, buf.getvalue(), "tuber.zip")
    av.post("/avatar/api/avatars", json={"name": "t", "model": m["id"]})
    err = av.post("/avatar/api/avatars/t/colors", json={"meshes": {"ArtMesh1": {"alpha": 0}}})
    assert err.status_code == 400 and "PNGtuber" in err.json()["error"] and "parts" in err.json()["error"]
    assert av.post("/avatar/api/avatars/t/colors", json={"parts": {"neutral:idle": "#ff8800"}, "all": {"alpha": 0.8}}).status_code == 200
    assert av.post(f"/avatar/api/models/{m['id']}/color_presets", json={"name": "Warm", "look": {"parts": {"neutral:idle": "#ff8800"}}}).status_code == 200
    assert av.post("/avatar/api/avatars/t/color_preset", json={"name": "warm"}).json()["states"] == {"Warm": "on"}


def test_held_colours_and_presets_are_given_to_a_renderer_that_joins_late(av):
    mid = _with_parts(av)
    av.post(f"/avatar/api/models/{mid}/color_presets", json={"name": "Night", "look": {"all": {"multiply": "#334466"}}})
    av.post("/avatar/api/avatars/main/colors", json={"parts": {"PartHair": "#ff0000"}, "for": 60})
    av.post("/avatar/api/avatars/main/colors", json={"parts": {"PartEyes": "#00ff00"}, "for": 0.0001})
    av.post("/avatar/api/avatars/main/color_preset", json={"name": "night"})
    with av.websocket_connect("/avatar/ws/render?role=obs") as ws:
        live = ws.receive_json()["live"]["main"]
    assert set(live["colors"]) == {"parts:PartHair"} and live["colors"]["parts:PartHair"]["spec"] == {"multiply": "#ff0000"}   # the one that ran out is not sent
    assert live["color_presets"]["Night"]["rules"] == {"all": {"multiply": "#334466"}} and live["color_presets"]["Night"]["order"]


def test_pngtuber_from_pictures(av):
    from hexcast_plugins.avatar import pngtuber
    assert pngtuber.classify("Open Mouth Blink.png") == ("neutral", "talk_blink")
    assert pngtuber.classify("happy_talk.png") == ("happy", "talk")
    assert pngtuber.classify("mouth closed eyes open.png") == ("neutral", "idle")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in ("idle.png", "talk.png", "blink.png", "talk_blink.png", "happy_idle.png", "happy_talk.png"):
            z.writestr("Tuber/" + n, _png(20, 30))
    m = _upload(av, buf.getvalue(), "tuber.zip")
    assert m["type"] == "png" and m["style"] == "simple" and m["ok"] and m["states"] == ["neutral", "happy"]
    rig = av.get(f"/avatar/api/models/{m['id']}/engine").json()
    assert rig["states"]["neutral"] == {"idle": "idle.png", "talk": "talk.png", "blink": "blink.png", "talk_blink": "talk_blink.png"}
    assert rig["base"].endswith(f"/models/{m['id']}/")
    # a PNGtuber's states are its expressions: one at a time
    av.post("/avatar/api/avatars", json={"name": "t", "model": m["id"]})
    assert av.get("/avatar/api/avatars/t").json()["avatar"]["emotions"]["happy"]["expressions"] == ["happy"]
    r = av.post("/avatar/api/avatars/t/expression", json={"names": ["neutral", "happy"]}).json()
    assert r["active"] == ["happy"]
    assert av.post("/avatar/api/avatars/t/expression", json={"name": "sad"}).json()["error"].startswith("t's model has no state")
    assert av.post("/avatar/api/avatars/t/motion", json={"name": "wave"}).status_code == 400
    # the rig editor: pictures added, a role changed, saved
    r = av.post(f"/avatar/api/models/{m['id']}/pictures", files=[("files", ("Extra Mouth.png", _png(), "image/png"))]).json()
    assert r["added"] == ["Extra Mouth.png"]
    rig["states"]["neutral"]["half"] = "Extra Mouth.png"
    rig["states"]["neutral"]["talk"] = "../../evil.png"                       # not a picture of this model: dropped
    saved = av.post(f"/avatar/api/models/{m['id']}/settings", json={"rig": rig}).json()["settings"]["rig"]
    assert saved["states"]["neutral"]["half"] == "Extra Mouth.png" and "talk" not in saved["states"]["neutral"]


def test_pngtuber_expression_pictures_from_a_folder_and_switched_over_the_state(av):
    from hexcast_plugins.avatar import pngtuber
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in ("idle.png", "talk.png", "blink.png", "talk_blink.png", "happy_idle.png", "shrug.png", "double middle finger.png"):
            z.writestr("Tuber/" + n, _png(20, 30))
    m = _upload(av, buf.getvalue(), "tuber.zip")
    # the four faces are the face; the two pictures with names of their own are expression pictures
    assert m["ok"] and m["states"] == ["neutral", "happy"] and m["expression_pictures"] == ["double_middle_finger", "shrug"]
    assert [e["name"] for e in m["expressions"]] == ["neutral", "happy", "double_middle_finger", "shrug"]
    rig = av.get(f"/avatar/api/models/{m['id']}/engine").json()
    assert rig["states"]["neutral"] == {"idle": "idle.png", "talk": "talk.png", "blink": "blink.png", "talk_blink": "talk_blink.png"}
    assert rig["expressions"] == {"double_middle_finger": {"idle": "double middle finger.png"}, "shrug": {"idle": "shrug.png"}}
    av.post("/avatar/api/avatars", json={"name": "t", "model": m["id"]})
    say = lambda body: av.post("/avatar/api/avatars/t/expression", json=body).json()
    r = say({"name": "shrug", "for": 3})
    assert r["states"] == {"shrug": "on"} and r["active"] == ["shrug"] and r["until"]
    r = say({"name": "happy"})                                             # a state leaves the picture on (it shows over the state)
    assert r["states"] == {"happy": "on"} and r["active"] == ["happy", "shrug"]
    r = say({"name": "Double_Middle_Finger"})                              # another picture takes over from the one before (any case)
    assert r["states"] == {"double_middle_finger": "on", "shrug": "off"} and r["active"] == ["double_middle_finger", "happy"]
    r = say({"name": "neutral"})                                           # ... and a state from the state before, the picture stays
    assert r["states"] == {"neutral": "on", "happy": "off"} and r["active"] == ["double_middle_finger", "neutral"]
    r = say({"name": "double_middle_finger", "state": "toggle"})
    assert r["state"] == "off" and r["active"] == ["neutral"]
    r = say({"names": ["happy", "shrug"]})                                 # one of each kind in one call
    assert r["active"] == ["happy", "shrug"]
    r = say({"name": "double_middle_finger", "only": True})                # "only" takes everything else off
    assert r["active"] == ["double_middle_finger"] and r["states"]["happy"] == "off" and r["states"]["shrug"] == "off"
    assert av.post("/avatar/api/avatars/t/clear_expressions").json()["fade"] is not None
    assert av.get("/avatar/api/avatars/t").json()["live"]["expressions"] == {}
    assert "has no state 'wave'" in say({"name": "wave"})["error"]
    # the rig editor: one added, a name a state has is the state's, a picture that isn't in the folder is dropped
    rig["expressions"]["wave"] = {"idle": "happy_idle.png", "talk": "talk.png"}
    rig["expressions"]["happy"] = {"idle": "shrug.png"}
    rig["expressions"]["ghost"] = {"idle": "../../nope.png"}
    saved = av.post(f"/avatar/api/models/{m['id']}/settings", json={"rig": rig}).json()["settings"]["rig"]
    assert saved["expressions"]["wave"] == {"idle": "happy_idle.png", "talk": "talk.png"}
    assert "happy" not in saved["expressions"] and saved["expressions"]["ghost"] == {}       # kept for the editor ...
    assert "ghost" not in pngtuber.expression_names(saved) and "wave" in pngtuber.expression_names(saved)   # ... but nothing to switch on
    assert say({"name": "wave"})["states"] == {"wave": "on"}
    # a layered rig can have them too
    layered = pngtuber.normalize({"style": "layered", "layers": [{"id": "a", "image": "i.png"}], "states": ["default"],
                                  "expressions": {"Shrug!": {"idle": "s.png"}, "default": {"idle": "s.png"}}}, files=["i.png", "s.png"])
    assert layered["expressions"] == {"shrug": {"idle": "s.png"}}


def test_a_numbered_set_of_pictures_still_fills_the_faces_in_order(av):
    from hexcast_plugins.avatar import pngtuber
    jag = pngtuber.simple_rig([f"jagie{i}-removebg-preview.png" for i in range(1, 5)], "j")
    assert jag["states"] == {"jagie1_removebg_preview": {"idle": "jagie1-removebg-preview.png", "talk": "jagie2-removebg-preview.png",
                                                         "blink": "jagie3-removebg-preview.png", "talk_blink": "jagie4-removebg-preview.png"}}
    assert jag["expressions"] == {}
    six = pngtuber.simple_rig([f"{i}.png" for i in range(1, 7)], "six")         # two more than the faces take: expression pictures
    assert six["states"]["neutral"] == {"idle": "1.png", "talk": "2.png", "blink": "3.png", "talk_blink": "4.png"}
    assert six["expressions"] == {"5": {"idle": "5.png"}, "6": {"idle": "6.png"}}
    lone = pngtuber.simple_rig(["bob.png"], "bob")                              # one picture with a name: that is the PNGtuber
    assert lone["states"] == {"bob": {"idle": "bob.png"}} and lone["expressions"] == {}
    smile = pngtuber.simple_rig(["idle.png", "talk.png", "smile.png", "smile_talk.png"], "s")    # the quiet picture of its state
    assert smile["states"]["smile"] == {"idle": "smile.png", "talk": "smile_talk.png"} and smile["expressions"] == {}


def test_visibility_can_be_toggled(av):
    m = _upload(av)
    av.post("/avatar/api/avatars", json={"name": "a", "model": m["id"]})
    vis = lambda path, body=None: av.post(f"/avatar/api/avatars/a/{path}", json=body or {}).json()
    assert vis("visible", {"state": "toggle"})["visible"] is False
    assert av.get("/avatar/api/avatars/a").json()["live"]["visible"] is False
    assert vis("visible", {"state": "toggle"})["visible"] is True
    assert vis("visible", {"state": "off"})["visible"] is False and vis("visible", {"state": "on"})["visible"] is True
    assert vis("hide", {"state": "toggle"})["visible"] is False                 # /show and /hide say it themselves
    assert vis("hide")["visible"] is False and vis("visible", {"state": "toggle"})["visible"] is True
    assert vis("visible", {"state": "toggle", "save": True})["visible"] is False   # saved: the setting itself
    assert av.get("/avatar/api/avatars/a").json()["avatar"]["visible"] is False
    assert vis("visible", {"state": "toggle"})["visible"] is True                # from the saved one
    assert av.post("/avatar/api/avatars/a/visible", json={"state": "flip"}).status_code == 400


def test_pngtuber_plus_save_import(av):
    pic = base64.b64encode(_png(16, 16)).decode()
    save = {"0": {"type": "sprite", "identification": 11, "parentId": None, "imageData": pic, "path": "user://body.png",
                  "pos": "Vector2(0, 0)", "offset": "Vector2(0, 0)", "zindex": -1, "drag": 0, "xFrq": 0.004, "xAmp": 9,
                  "yFrq": 0.008, "yAmp": 11, "rotDrag": 0, "showTalk": 0, "showBlink": 0,
                  "costumeLayers": "[1, 1, 1, 1, 1, 1, 1, 1, 1, 1]"},
            "1": {"type": "sprite", "identification": 22, "parentId": 11, "imageData": pic, "path": "user://mouth.png",
                  "pos": "Vector2(3.5, -12)", "offset": "Vector2(-74, 92)", "zindex": 2, "drag": 4, "xFrq": 0, "xAmp": 0,
                  "yFrq": 0, "yAmp": 0, "rotDrag": -1, "rLimitMin": -14, "rLimitMax": 17, "showTalk": 2, "showBlink": 1,
                  "costumeLayers": "[1, 0, 1, 1, 1, 1, 1, 1, 1, 1]", "stretchAmount": 0.25, "frames": 1, "animSpeed": 0}}
    r = av.post("/avatar/api/models/upload", files={"file": ("bob.save", json.dumps(save).encode(), "application/json")})
    m = r.json()["model"]
    assert m["type"] == "png" and m["style"] == "layered" and m["layers"] == 2 and m["source"] == "PNGTuber Plus"
    rig = av.get(f"/avatar/api/models/{m['id']}/engine").json()
    mouth = [l for l in rig["layers"] if l["id"] == "22"][0]
    assert mouth["parent"] == "11" and (mouth["x"], mouth["y"], mouth["ox"], mouth["oy"]) == (3.5, -12, -74, 92)
    assert mouth["talk"] == 2 and mouth["blink"] == 1 and mouth["rot_min"] == -14 and mouth["drag"] == 4
    assert "costume2" not in mouth["states"] and "costume1" in mouth["states"]          # hidden in costume 2
    assert rig["states"][0] == "costume1"
    assert (av.lib.MODELS_DIR / m["id"] / mouth["image"]).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_a_pngtuber_rig_follows_the_voice_unless_told_to_hold_and_keeps_its_numbers_in_range(av):
    from hexcast_plugins.avatar import pngtuber
    old = {"version": 1, "type": "png", "style": "simple", "states": {"neutral": {"idle": "i.png"}},
           "bounce": 250, "gravity": 1000, "threshold": 0.12, "hold": 0.22, "breathe": True}   # a rig saved before the voice settings
    rig = pngtuber.normalize(old, files=["i.png"])
    assert rig["mouth"] == "follow" and rig["snap"] == 0.6 and rig["beat"] == 120               # it follows the words now, with a small bounce
    assert rig["hold"] == 0.22 and rig["bounce"] == 250                                         # what it had is kept
    odd = pngtuber.normalize({**old, "mouth": "sideways", "snap": 7, "beat": -5, "hold": 99}, files=["i.png"])
    assert odd["mouth"] == "follow" and odd["snap"] == 1 and odd["beat"] == 0 and odd["hold"] == 2
    held = pngtuber.normalize({**old, "mouth": "hold", "snap": 0.2, "beat": 40}, files=["i.png"])
    assert (held["mouth"], held["snap"], held["beat"]) == ("hold", 0.2, 40)
    layered = pngtuber.normalize({"style": "layered", "layers": [{"id": "a", "image": "i.png"}]}, files=["i.png"])
    assert layered["mouth"] == "follow" and layered["beat"] == 120                              # layered rigs too


def test_the_voice_settings_of_a_pngtuber_are_saved_and_served_to_the_overlay(av):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in ("idle.png", "talk.png"):
            z.writestr("Tuber/" + n, _png(20, 30))
    m = _upload(av, buf.getvalue(), "tuber.zip")
    rig = av.get(f"/avatar/api/models/{m['id']}/engine").json()
    assert rig["mouth"] == "follow" and rig["beat"] == 120 and rig["snap"] == 0.6               # a new PNGtuber follows the voice
    saved = av.post(f"/avatar/api/models/{m['id']}/settings", json={"rig": {**rig, "mouth": "hold", "snap": 0.9, "beat": 0}}).json()["settings"]["rig"]
    assert (saved["mouth"], saved["snap"], saved["beat"]) == ("hold", 0.9, 0)
    again = av.get(f"/avatar/api/models/{m['id']}/engine").json()
    assert (again["mouth"], again["snap"], again["beat"]) == ("hold", 0.9, 0)                   # the overlay is served what was saved


def test_star_addresses_every_avatar(av):
    av.post("/avatar/api/avatars", json={"name": "a"})
    av.post("/avatar/api/avatars", json={"name": "b"})
    r = av.post("/avatar/api/avatars/*/gesture", json={"name": "nod"}).json()
    assert r["avatars"] == ["a", "b"]


def test_speak_without_an_overlay_says_nobody_heard_it(av):
    av.post("/avatar/api/avatars", json={"name": "main"})
    wav = b"RIFF" + struct.pack("<I", 36) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16) + b"data" + struct.pack("<I", 0)
    r = av.post("/avatar/api/avatars/main/speak?wait=1", files={"audio": ("hi.wav", wav, "audio/wav")})
    j = r.json()
    assert r.status_code == 200 and j["overlays"] == 0 and "warning" in j and j["mime"] == "audio/wav"
    assert av.get(f"/avatar/speech/{j['id']}").content == wav
    assert av.post("/avatar/api/avatars/main/speak", json={"url": "file:///etc/passwd"}).status_code == 400
    assert av.post("/avatar/api/avatars/*/speak", content=wav).status_code == 400


# ---------------------------------------------------------------- overlays: one OBS source each

def _wav() -> bytes:
    return b"RIFF" + struct.pack("<I", 36) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16) + b"data" + struct.pack("<I", 0)


def _overlay(av, name):
    r = av.post("/avatar/api/overlays", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()["overlay"]


def _avatar(av, name, **kw):
    r = av.post("/avatar/api/avatars", json={"name": name, **kw})
    assert r.status_code == 200, r.text
    return r.json()["avatar"]


class _FakeWS:
    """A renderer's end of the socket: everything the hub sent it."""
    def __init__(self):
        self.sent = []

    async def send_text(self, text):
        self.sent.append(json.loads(text))

    async def send_bytes(self, data):
        self.sent.append(data)


@pytest.fixture
def renderers(av):
    """Renderers as the hub sees them: renderers(overlay="guest", audio=False), or role="preview"."""
    hub = av.mod.HUB

    def add(overlay="main", role="obs", only=None, audio=True):
        c = av.mod.Client(_FakeWS(), "render", role, only, audio, overlay if role == "obs" else None)
        hub.clients.add(c)
        return c

    yield add
    hub.clients.clear()


def _cmds(c):
    return [m["avatar"] for m in c.ws.sent if isinstance(m, dict) and m.get("type") == "cmd"]


def test_device_audio_to_a_renderer_that_stopped_reading_does_not_pile_up(av, renderers):
    """uvicorn 0.52.1+ holds a send to a client that stopped reading. Device audio is 62.5 blocks a second: one
    send each would pile up for as long as the client stays connected. One block in flight per renderer."""
    _avatar(av, "a")
    av.mod.CONFIG["avatars"][0]["mouth"].update(source="device", device="mic")
    hub = av.mod.HUB
    reading, stuck = renderers(), renderers()

    class Stuck(_FakeWS):
        async def send_bytes(self, data):
            await asyncio.Event().wait()                    # never taken

    stuck.ws = Stuck()

    old = hub.loop

    async def main():
        hub.loop = asyncio.get_running_loop()
        try:
            for _ in range(200):
                hub._pcm("mic", b"\0" * 512)
                for _ in range(3):
                    await asyncio.sleep(0)
            assert len(reading.ws.sent) == 200              # the renderer that reads gets every block
            assert stuck.pcm_busy and len(hub.pcm_tasks) == 1     # one send waits on the stuck one, not 200
        finally:
            for t in list(hub.pcm_tasks):
                t.cancel()
            await asyncio.sleep(0)
            hub.loop = old
    asyncio.run(main())


def test_overlays_start_with_main_and_are_made_and_deleted(av):
    assert av.get("/avatar/api/overlays").json()["overlays"] == [{"id": "main", "path": "/avatar/overlay", "avatars": [], "sources": 0}]
    made = _overlay(av, "Guest")                                          # any case, stored lower
    assert made["id"] == "guest" and made["path"] == "/avatar/overlay/guest"
    assert av.post("/avatar/api/overlays", json={"name": "guest"}).status_code == 409
    assert av.post("/avatar/api/overlays", json={"name": "main"}).status_code == 409
    assert av.post("/avatar/api/overlays", json={"name": "No Good!"}).status_code == 400
    assert av.post("/avatar/api/overlays", json={}).status_code == 400
    for i in range(av.mod.MAX_OVERLAYS - 2):
        _overlay(av, f"o{i}")
    assert av.post("/avatar/api/overlays", json={"name": "one-too-many"}).status_code == 400
    assert len(av.get("/avatar/api/overlays").json()["overlays"]) == av.mod.MAX_OVERLAYS
    assert av.post("/avatar/api/overlays/main/delete").status_code == 400            # main is every avatar's home
    assert av.post("/avatar/api/overlays/nope/delete").status_code == 404
    assert av.post("/avatar/api/overlays/guest/delete").json() == {"ok": True, "moved": []}
    assert "guest" not in av.mod.CONFIG["overlays"] and "o0" in av.mod.CONFIG["overlays"]
    saved = json.loads(av.mod.CONFIG_PATH.read_text(encoding="utf-8"))
    assert saved["overlays"] == av.mod.CONFIG["overlays"]                 # kept across a restart


def test_an_avatar_is_on_one_overlay_and_can_be_moved(av):
    _overlay(av, "guest")
    assert _avatar(av, "a")["overlay"] == "main"                          # the default
    assert _avatar(av, "g", overlay="guest")["overlay"] == "guest"
    assert av.post("/avatar/api/avatars", json={"name": "x", "overlay": "nope"}).status_code == 404
    assert av.get("/avatar/api/avatars/x").status_code == 404             # not created
    assert av.post("/avatar/api/avatars/a", json={"overlay": "guest"}).json()["avatar"]["overlay"] == "guest"
    assert av.post("/avatar/api/avatars/a", json={"overlay": "nope"}).status_code == 404
    assert av.get("/avatar/api/avatars/a").json()["avatar"]["overlay"] == "guest"     # the refusal changed nothing
    assert av.post("/avatar/api/avatars/a", json={"visible": False}).json()["avatar"]["overlay"] == "guest"   # other edits keep it
    assert av.post("/avatar/api/avatars/a", json={"overlay": ""}).json()["avatar"]["overlay"] == "main"
    assert [o["avatars"] for o in av.get("/avatar/api/overlays").json()["overlays"]] == [["a"], ["g"]]
    saved = json.loads(av.mod.CONFIG_PATH.read_text(encoding="utf-8"))
    assert {a["name"]: a["overlay"] for a in saved["avatars"]} == {"a": "main", "g": "guest"}


def test_a_new_avatar_is_spread_out_among_those_on_its_own_overlay(av):
    _overlay(av, "guest")
    _avatar(av, "a")
    _avatar(av, "b")
    assert [a["x"] for a in av.mod.CONFIG["avatars"]] == [50, 25]
    assert _avatar(av, "g", overlay="guest")["x"] == 50                   # first on a fresh overlay: the middle
    assert _avatar(av, "h", overlay="guest")["x"] == 25


def test_deleting_an_overlay_moves_its_avatars_to_main(av):
    _overlay(av, "guest")
    _avatar(av, "g", overlay="guest")
    _avatar(av, "h", overlay="guest")
    _avatar(av, "a")
    assert av.post("/avatar/api/overlays/guest/delete").json() == {"ok": True, "moved": ["g", "h"]}
    assert {a["name"]: a["overlay"] for a in av.mod.CONFIG["avatars"]} == {"a": "main", "g": "main", "h": "main"}
    assert av.mod.CONFIG["overlays"] == ["main"]


def test_a_config_from_before_overlays_loads_onto_main(av, monkeypatch, tmp_path):
    p = tmp_path / "avatar.json"
    monkeypatch.setattr(av.mod, "CONFIG_PATH", p)
    p.write_text(json.dumps({"avatars": [{"name": "a"}, {"name": "b", "x": 20}]}), encoding="utf-8")        # an old file
    cfg = av.mod.load_config()
    assert cfg["overlays"] == ["main"] and [a["overlay"] for a in cfg["avatars"]] == ["main", "main"]
    p.write_text(json.dumps({"overlays": ["guest", "Guest", "bad name", "main", None, "-x", "second"],
                             "avatars": [{"name": "a"}, {"name": "b", "overlay": "gone"}, {"name": "c", "overlay": "Guest"}]}), encoding="utf-8")
    cfg = av.mod.load_config()
    assert cfg["overlays"] == ["main", "guest", "second"]                 # main first, junk and repeats dropped
    assert {a["name"]: a["overlay"] for a in cfg["avatars"]} == {"a": "main", "b": "main", "c": "guest"}    # an unknown overlay -> main


def test_the_overlay_page_is_the_same_page_for_every_name(av):
    main, named, typo = (av.get(u) for u in ("/avatar/overlay", "/avatar/overlay/guest", "/avatar/overlay/not-made-yet"))
    assert main.status_code == named.status_code == typo.status_code == 200      # a typo is not an error page: OBS would show its text
    assert main.text == named.text and "role=obs&overlay=" in main.text


def test_commands_go_only_to_the_overlays_that_show_the_avatar(av, renderers):
    _overlay(av, "guest")
    _avatar(av, "a")
    _avatar(av, "g", overlay="guest")
    on_main, on_guest, preview = renderers("main"), renderers("guest"), renderers(role="preview")
    narrowed = renderers("main", only={"g"})                              # ?avatar=g on the main overlay: g is not there
    assert av.post("/avatar/api/avatars/a/gesture", json={"name": "nod"}).status_code == 200
    assert av.post("/avatar/api/avatars/g/gesture", json={"name": "nod"}).status_code == 200
    assert av.post("/avatar/api/avatars/*/gesture", json={"name": "shake"}).status_code == 200
    assert _cmds(on_main) == ["a", "a"] and _cmds(on_guest) == ["g", "g"]
    assert _cmds(preview) == ["a", "g", "a", "g"] and _cmds(narrowed) == []
    av.post("/avatar/api/avatars/g", json={"overlay": "main"})            # moved: the commands follow it
    av.post("/avatar/api/avatars/g/gesture", json={"name": "nod"})
    assert _cmds(on_main)[-1] == "g" and _cmds(on_guest)[-1] == "g" and len(_cmds(on_guest)) == 2   # ... and not one more to guest
    assert _cmds(narrowed) == ["g"]


def test_speech_plays_only_through_a_source_that_shows_the_avatar(av, renderers):
    _overlay(av, "guest")
    _avatar(av, "a")
    _avatar(av, "g", overlay="guest")
    renderers("main"), renderers("guest")

    def say(name):
        return av.post(f"/avatar/api/avatars/{name}/speak", files={"audio": ("hi.wav", _wav(), "audio/wav")}).json()

    assert say("a")["overlays"] == 1 and say("g")["overlays"] == 1       # each heard by the one source that shows it
    for c in list(av.mod.HUB.obs()):
        c.audio = False                                                   # both sources muted (?audio=0)
    quiet = say("g")
    assert quiet["overlays"] == 0 and "warning" in quiet
    av.mod.HUB.clients.clear()
    assert say("a")["overlays"] == 0                                      # no source at all


def test_the_render_socket_takes_its_overlay_from_the_url(av):
    _overlay(av, "guest")
    with av.websocket_connect("/avatar/ws/render?role=obs&overlay=Guest") as ws:
        snap = ws.receive_json()
        assert snap["config"]["overlays"] == ["main", "guest"]
        assert [c.overlay for c in av.mod.HUB.obs()] == ["guest"]
        with av.websocket_connect("/avatar/ws/render?role=obs") as ws2:   # no overlay in the URL: main
            ws2.receive_json()
            assert sorted(c.overlay for c in av.mod.HUB.obs()) == ["guest", "main"]
            with av.websocket_connect("/avatar/ws/render?role=preview&overlay=guest") as ws3:
                ws3.receive_json()                                        # the tab's preview draws any overlay, whatever the URL says
                assert [c.overlay for c in av.mod.HUB.of("render") if c.role == "preview"] == [None]
                st = av.get("/avatar/api/status").json()
                assert st["by_overlay"] == {"main": 1, "guest": 1} and st["overlays"] == 2 and st["previews"] == 1
                assert {o["id"]: o["sources"] for o in av.get("/avatar/api/overlays").json()["overlays"]} == {"main": 1, "guest": 1}


def test_a_config_message_carries_the_live_state_for_an_avatar_that_arrives(av):
    _overlay(av, "guest")
    _avatar(av, "g")
    assert av.post("/avatar/api/avatars/g/emotion", json={"name": "happy", "for": 60}).status_code == 200
    with av.websocket_connect("/avatar/ws/render?role=obs&overlay=guest") as ws:
        ws.receive_json()
        av.post("/avatar/api/avatars/g", json={"overlay": "guest"})       # g appears here, mid-emotion
        msg = ws.receive_json()
        assert msg["type"] == "config" and msg["live"]["g"]["emotion"]["name"] == "happy"
        assert msg["config"]["avatars"][0]["overlay"] == "guest"


def test_items(av):
    r = av.post("/avatar/api/items/upload", files={"file": ("Cat Hat.png", _png(40, 20), "image/png")})
    it = r.json()["item"]
    assert it["kind"] == "image" and (it["w"], it["h"]) == (40, 20)
    av.post("/avatar/api/avatars", json={"name": "main"})
    r = av.post("/avatar/api/avatars/main/item_add", json={"item": it["id"], "id": "hat", "y": 5, "layer": "back"})
    assert r.status_code == 200 and r.json()["items"][0]["layer"] == "back"
    r = av.post("/avatar/api/avatars/main/item_update", json={"id": "hat", "pin": {"mesh": "ArtMesh3", "tri": [1, 2, 3], "bary": [0.2, 0.3, 0.5]}})
    assert r.json()["items"][0]["pin"]["mesh"] == "ArtMesh3"
    assert av.post("/avatar/api/avatars/main/item_update", json={"id": "nope"}).status_code == 404
    av.post(f"/avatar/api/items/{it['id']}/delete")
    assert av.get("/avatar/api/avatars/main").json()["avatar"]["items"] == []    # deleting the item takes it off


def test_runtime_check_refuses_other_files(av):
    from hexcast_plugins.avatar import runtime
    assert runtime.check_core(b"console.log('hi')" * 5000) is not None
    assert av.post("/avatar/api/runtime/install", json={}).status_code == 400  # the license has to be accepted


# ---------------------------------------------------------------- custom inputs (VTube Studio's custom parameters)

def _row(name, inp, out, ilo, ihi, olo, ohi, **kw):
    return {"Name": name, "Input": inp, "OutputLive2D": out, "InputRangeLower": ilo, "InputRangeUpper": ihi,
            "OutputRangeLower": olo, "OutputRangeUpper": ohi, **kw}


# a model whose mappings take inputs of their own (My...), one of them twice, and one that is also a parameter id
CUSTOM_ROWS = [
    _row("Custom head X", "MyHeadX", "ParamAngleX", -30, 30, -30, 30, Smoothing=20),
    _row("Custom eye L", "MyEyeOpenL", "ParamEyeLOpen", 0, 1.3, 0, 1.3, UseBlinking=True),
    _row("Custom head X again", "MyHeadX", "ParamAngleZ", -30, 30, -30, 30),
    _row("Body", "ParamBodyAngleX", "ParamBodyAngleX", -30, 30, -10, 10),
]


def _custom_avatars(av, *names):
    m = _upload(av, _model_zip(extra_rows=CUSTOM_ROWS))
    for name in names or ("main",):
        assert av.post("/avatar/api/avatars", json={"name": name, "model": m["id"]}).status_code == 200
    return m


def test_info_lists_the_models_custom_inputs(av):
    _custom_avatars(av)
    info = av.get("/avatar/api/avatars/main/info").json()
    assert info["custom_inputs"] == ["MyHeadX", "MyEyeOpenL", "ParamBodyAngleX"]      # once each, in the mappings' order
    assert info["inputs"] == av.mod.INPUTS + info["custom_inputs"]                    # VTube Studio's, then the model's
    assert "MouthOpen" not in info["custom_inputs"]                                   # the model's standard row
    assert any(r["input"] == "MyEyeOpenL" and r["blink"] for r in info["mappings"])
    assert av.get("/avatar/api").json()["inputs"] == av.mod.INPUTS                    # the general list stays the standard one


def test_a_model_without_custom_inputs_lists_none(av):
    m = _upload(av)
    av.post("/avatar/api/avatars", json={"name": "main", "model": m["id"]})
    av.post("/avatar/api/avatars", json={"name": "bare"})                             # no model at all
    plain = _upload(av, _model_zip(vts=False, nested=""), "plain.zip")
    av.post("/avatar/api/avatars", json={"name": "plain", "model": plain["id"]})      # the default mappings
    for name in ("main", "bare", "plain"):
        info = av.get(f"/avatar/api/avatars/{name}/info").json()
        assert info["custom_inputs"] == [] and info["inputs"] == av.mod.INPUTS, name


def test_params_for_a_custom_input_are_held_like_any_other(av):
    _custom_avatars(av)
    r = av.post("/avatar/api/avatars/main/params", json={"values": {"MyHeadX": 28, "ParamAngleZ": 10}, "for": 3})
    assert r.status_code == 200 and r.json()["values"] == {"MyHeadX": 28.0, "ParamAngleZ": 10.0}
    live = av.get("/avatar/api/avatars").json()["live"]["main"]
    assert set(live["params"]) == {"MyHeadX", "ParamAngleZ"} and live["params"]["MyHeadX"]["until"]
    av.post("/avatar/api/avatars/main/release", json={"ids": ["MyHeadX"]})
    assert set(av.get("/avatar/api/avatars").json()["live"]["main"]["params"]) == {"ParamAngleZ"}


# ---------------------------------------------------------------- Activity: a stream of params is not a line each

@pytest.fixture
def activity(av, monkeypatch):
    """The Activity lines the panels would be sent (a short window) - and every command the renderers got."""
    class Lines(list):
        rendered: list = []

    mod = av.mod
    lines, rendered = Lines(), []

    async def panels(payload):
        lines.append(payload)

    async def renderers(payload, avatar_name=None):
        rendered.append(payload)

    monkeypatch.setattr(mod.HUB, "panels", panels)
    monkeypatch.setattr(mod.HUB, "renderers", renderers)
    monkeypatch.setattr(mod, "ACTIVITY_WINDOW", 0.4)
    mod.BURSTS.clear()
    _custom_avatars(av, "main", "guest")
    lines.clear()
    rendered.clear()
    lines.rendered = rendered
    yield lines
    mod.BURSTS.clear()


def _commands_in(line):
    m = re.match(r"x(\d+)", line["summary"])
    return int(m.group(1)) if m else 1


def _params(i=0):
    return {"cmd": "params", "values": {"MyHeadX": i % 30, "MyEyeOpenL": 1}, "hold": False}


def test_a_stream_of_params_is_a_line_or_two_not_a_line_each(av, activity):
    async def stream():
        for i in range(300):
            await av.mod.command("main", _params(i), "ws")
        first = list(activity)
        await asyncio.sleep(0.8)                          # the window ends: the rest comes as one line
        return first

    first = asyncio.run(stream())
    assert len(first) == 1 and first[0]["summary"] == "MyHeadX=0, MyEyeOpenL=1"     # a lone (first) command reads as ever
    lines = [ln for ln in activity if ln["cmd"] == "params"]
    assert 2 <= len(lines) <= 4                           # (a very slow machine may cross a window)
    assert sum(_commands_in(ln) for ln in lines) == 300   # none is lost from the count
    assert lines[1]["summary"].startswith("x") and "MyHeadX" in lines[1]["summary"] and "MyEyeOpenL" in lines[1]["summary"]
    assert {ln["avatar"] for ln in lines} == {"main"}
    assert len(activity.rendered) == 300                  # the renderers still get every single one


def test_a_stream_that_runs_for_seconds_reports_a_rate(av, activity, monkeypatch):
    monkeypatch.setattr(av.mod, "ACTIVITY_WINDOW", 1.5)

    async def stream():
        for i in range(60):                               # ~60 a second for ~1.2 s
            await av.mod.command("main", _params(i), "ws")
            await asyncio.sleep(0.02)
        await asyncio.sleep(1.2)

    asyncio.run(stream())
    summaries = [ln["summary"] for ln in activity if ln["cmd"] == "params"]
    assert len(summaries) <= 4 and sum(_commands_in({"summary": s}) for s in summaries) == 60
    # a window's worth of stream (a slow timer may leave a short tail of its own) says how fast it ran
    assert any(re.match(r"x\d+ \(\d+/s\): MyHeadX, MyEyeOpenL$", s) for s in summaries), summaries


def test_other_commands_keep_a_line_each_and_the_panel_has_none(av, activity):
    async def go():
        for name in ("nod", "shake", "tilt"):
            await av.mod.command("main", {"cmd": "gesture", "name": name}, "api")
        await av.mod.command("main", {"cmd": "emotion", "name": "happy"}, "api")
        for i in range(20):                               # what the panel itself sends is not Activity at all
            await av.mod.command("main", _params(i), "panel")
        await av.mod.command("main", {"cmd": "release"}, "panel")

    asyncio.run(go())
    assert [ln["cmd"] for ln in activity] == ["gesture", "gesture", "gesture", "emotion"]
    assert [ln["summary"] for ln in activity][:3] == ["nod", "shake", "tilt"]


def test_release_is_coalesced_too(av, activity):
    async def go():
        for _ in range(100):
            await av.mod.command("main", {"cmd": "release", "ids": ["MyHeadX"]}, "ws")
        await asyncio.sleep(0.8)

    asyncio.run(go())
    lines = [ln for ln in activity if ln["cmd"] == "release"]
    assert 2 <= len(lines) <= 4 and sum(_commands_in(ln) for ln in lines) == 100
    assert "MyHeadX" in lines[1]["summary"]


def test_a_websocket_stream_of_params_does_not_flood_the_panel(av, activity):
    """The same through the real /avatar/ws/control route, the way a bot streams a model's motion."""
    with av.websocket_connect("/avatar/ws/control") as ws:
        for i in range(500):
            ws.send_json({**_params(i), "avatar": "main"})
        time.sleep(1.0)                                       # the window ends, the rest is reported
    lines = [ln for ln in activity if ln["cmd"] == "params"]
    assert 2 <= len(lines) <= 5 and sum(_commands_in(ln) for ln in lines) == 500
    assert len(activity.rendered) == 500


class _DemoSocket:
    """The websockets client the starter script expects, over the test client's socket."""

    def __init__(self, ws):
        self.ws = ws

    def send(self, text):
        self.ws.send_text(text)

    def recv(self, timeout=None):
        return self.ws.receive_text()


def _load_demo(path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("hexcast_demo", path)
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    return demo


def test_the_starter_script_runs_against_the_control_socket(av, monkeypatch, capsys):
    """examples/hexcast_demo.py - the copy-and-run start for a bot - ships with the plugin and works on the real route."""
    import types
    demo = _load_demo(Path(av.mod.__file__).parent / "examples" / "hexcast_demo.py")      # the installed copy
    monkeypatch.setattr(demo, "time", types.SimpleNamespace(sleep=lambda s: None, monotonic=time.monotonic))
    seen = []
    real = av.mod.command

    async def spy(name, cmd, source="api"):
        seen.append(cmd["cmd"])
        return await real(name, cmd, source)

    monkeypatch.setattr(av.mod, "command", spy)
    with av.websocket_connect("/avatar/ws/control") as ws:
        with pytest.raises(RuntimeError, match="no avatar yet"):
            demo.run(_DemoSocket(ws))
    av.post("/avatar/api/avatars", json={"name": "main", "model": _upload(av)["id"]})
    with av.websocket_connect("/avatar/ws/control") as ws:
        with pytest.raises(RuntimeError, match="no avatar named 'ghost' .*avatars: main"):
            demo.run(_DemoSocket(ws), "ghost")
    assert seen == []                                                              # refused before anything moved
    with av.websocket_connect("/avatar/ws/control") as ws:
        demo.run(_DemoSocket(ws))                                                  # no name: the first avatar
    assert seen == (["emotion", "look", "look", "gesture", "expression", "expression", "clear_expressions", "motion",
                     "lipsync", "lipsync"] + ["params"] * 60 + ["release"])        # wave, not the idle motion
    out = capsys.readouterr().out
    assert "Driving 'main' - model 'Test Model'" in out
    assert "no OBS source shows it" in out and "nobody heard it" in out          # nothing to wait for: no hang
    assert "lipsync off" in out and "lipsync on" in out
    assert av.get("/avatar/api/avatars/main").json()["avatar"]["mouth"]["lipsync"] is True     # flipped back


class _ScriptedSocket:
    """Plays back what Hexcast would send; nothing left = the wait runs out."""

    def __init__(self, *msgs):
        self.msgs, self.sent = list(msgs), []

    def send(self, text):
        self.sent.append(json.loads(text))

    def recv(self, timeout=None):
        if not self.msgs:
            raise TimeoutError
        return json.dumps(self.msgs.pop(0))


def test_the_starter_script_keeps_events_for_whoever_waits_for_them():
    demo = _load_demo(Path(__file__).parents[1] / "catalog" / "avatar" / "examples" / "hexcast_demo.py")
    ev = lambda **k: {"type": "event", "event": "motion_end", "avatar": "main", **k}
    ws = _ScriptedSocket(ev(id="a", avatar="guest"), ev(id="b", reason="replaced"), {"ok": True, "id": "c", "rid": 1},
                         {"ok": False, "error": "no motion 'nope'", "rid": 2}, {"ok": False, "error": "bad values"})
    a = demo.Avatar(ws, "main")
    assert a.send("motion", {"name": "wave"})["id"] == "c"                         # the events before the reply are kept
    assert ws.sent == [{"cmd": "motion", "avatar": "main", "rid": 1, "name": "wave"}]
    assert a.wait_for("motion_end", "b")["reason"] == "replaced"
    assert a.wait_for(("speech_end", "motion_end"), "a", timeout=0) is None        # another avatar's
    with pytest.raises(RuntimeError, match="refused motion: no motion 'nope'"):
        a.send("motion", {"name": "nope"})
    with pytest.raises(RuntimeError, match="refused a streamed command: bad values"):
        a.wait_for("motion_end", "c")
    assert a.wait_for("motion_end", "c", timeout=5) is None                        # nothing more comes


def test_every_avatar_has_its_own_window_and_a_quiet_spell_starts_over(av, activity):
    async def go():
        await av.mod.command("main", _params(), "ws")
        await av.mod.command("guest", _params(), "ws")    # its own first line, not folded into main's
        await av.mod.command("main", _params(), "ws")     # folded: main's window is open
        await asyncio.sleep(1.0)                          # ... and reported when it ends (0.4 s); then a whole window of quiet
        mark = len(activity)
        await av.mod.command("main", _params(), "ws")     # after a quiet spell: a line at once again
        return mark

    mark = asyncio.run(go())
    assert [(ln["avatar"], _commands_in(ln)) for ln in activity[:2]] == [("main", 1), ("guest", 1)]
    assert [(ln["avatar"], _commands_in(ln)) for ln in activity[2:mark]] == [("main", 1)]     # the one that was folded
    assert [(ln["avatar"], _commands_in(ln)) for ln in activity[mark:]] == [("main", 1)]
    assert activity[mark]["summary"] == "MyHeadX=0, MyEyeOpenL=1"


def test_unloading_the_plugin_drops_the_pending_activity_line(av, activity):
    async def go():
        for i in range(5):
            await av.mod.command("main", _params(i), "ws")
        assert av.mod.BURSTS[("main", "params")]["timer"] is not None        # the tail is waiting for its window
        await av.mod.detach()
        await asyncio.sleep(0.7)

    asyncio.run(go())
    assert len(activity) == 1 and not av.mod.BURSTS


# ---------------------------------------------------------------- the renderer: what a params key means (needs node)

@pytest.fixture(scope="module")
def engine():
    """The real avatar_engine.js driven frame by frame under node (tests/avatar_engine_*.js): the numbers it produced."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    r = subprocess.run([node, str(HERE / "avatar_engine_scenarios.js"),
                        str(ROOT / "catalog" / "avatar" / "static" / "avatar_engine.js")],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_a_custom_input_goes_through_its_mapping_and_eases(engine):
    assert engine["rest"] == 0
    assert 0 < engine["firstFrame"] < 14                                  # it eases (smoothing 20) ...
    assert engine["after05"] == pytest.approx(28, abs=0.5)                # ... to the value
    assert engine["after27"] == pytest.approx(28, abs=0.01)
    assert 0 < engine["after32"] < 20 and abs(engine["after42"]) < 0.5    # `for` 3 s, then it lets go


def test_mapping_inputs_win_over_parameters_and_other_keys_stay_raw(engine):
    assert engine["eyeL"] == pytest.approx(0.5) and engine["eyeRUntouched"] == 1
    assert engine["bodyAngle"] == pytest.approx(10)                       # the mapping's out [-10, 10], not the raw 30
    assert engine["toe"] == pytest.approx(10)                             # MyTap is mapped to itself: input 1 -> out 10
    assert engine["angleZ"] == pytest.approx(10)                          # not a mapping input: a raw override, as ever
    assert engine["kinds"] == [True, True, False, True]


def test_held_params_that_arrive_before_the_model_still_land_as_inputs(engine):
    assert engine["beforeModel"] == [False, False]                        # nothing is known yet ...
    assert engine["afterModel"] == [True, False]                          # ... the model's mappings decide when they compile
    assert engine["restoredHead"] == pytest.approx(20, abs=0.01) and engine["restoredZ"] == pytest.approx(7, abs=0.01)
    assert engine["afterOtherModel"] == [False, False]                    # another model: plain keys again


def test_blinking_reaches_custom_eye_rows(engine):
    on = engine["blinkOn"]
    assert on["min"] < 0.05 and on["max"] > 0.99 and on["dips"] >= 3      # held open, it dips to shut every few seconds (30 s)
    assert engine["blinkOff"] == {"min": 1, "max": 1, "dips": 0}          # idle.blink off: no blink
    assert engine["notMarked"] == {"min": 1, "max": 1, "dips": 0}         # a row not marked "use blinking": none


def test_release_lets_a_custom_input_go_and_odd_keys_do_no_harm(engine):
    assert engine["held"] == pytest.approx(20, abs=0.01) and abs(engine["released"]) < 0.5 and engine["cleared"]
    assert engine["oddKeysFinite"]


def test_a_stage_draws_the_avatars_of_its_own_overlay(engine):
    assert engine["ovMain"] == ["a", "b"] and engine["ovGuest"] == ["c"]  # `a` has no overlay (an old config): it is on main
    assert engine["ovEvery"] == ["a", "b", "c"]                           # a stage with no overlay (the tab) draws them all
    assert engine["ovNarrow"] == ["a"]                                    # ?avatar= narrows an overlay, it does not reach into another
    assert engine["ovMovedMain"] == ["a"] and engine["ovMovedGuest"] == ["b", "c"]       # moving b: it leaves one stage, joins the other
    assert engine["ovPreviewMain"] == ["a"] and engine["ovPreviewGuest"] == ["b", "c"] and engine["ovPreviewBack"] == ["a"]
    assert engine["ovLeavesTheSelectionOutline"]                          # `stage.overlay` is the selection graphics: switching overlays must not touch it
    assert engine["ovSameOverlayKeepsAvatars"]                            # switching to the overlay it is on redraws nothing
    assert engine["ovArrivedEmotion"] == "happy"                          # an avatar that arrives starts in its live state


def test_standard_inputs_and_raw_parameters_are_unchanged(engine):
    assert engine["stdAngleX"] == pytest.approx(12, abs=0.01) and engine["stdMouth"] == pytest.approx(0.6)
    assert 0 < engine["stdCheekEasing"] < 0.7 and engine["stdCheek"] == pytest.approx(0.7)
    assert engine["stdKinds"] == [True, True, False]
    assert engine["stdBlinkMin"] < 0.5                                    # the standard eye rows still blink (through EyeOpen*)


def test_a_pngtubers_mouth_opens_and_shuts_with_the_words_instead_of_staying_open(engine):
    follow, hold = engine["pngFollow"], engine["pngHold"]
    assert follow["opens"] >= 16                                          # 20 syllables: it opens for (nearly) each one ...
    assert 25 <= follow["openPct"] <= 65                                  # ... and is shut a good part of the time
    assert hold["opens"] <= 3 and hold["openPct"] >= 65                   # the old behaviour: open once, held open through the 4 s of speech
    assert follow["openPct"] + 20 < hold["openPct"]
    assert not follow["stuckOpenAfter"] and not hold["stuckOpenAfter"]    # it shuts when the voice ends, either way


def test_a_steady_voice_keeps_the_mouth_open_and_silence_or_a_whisper_never_opens_it(engine):
    assert engine["pngSteady"]["opens"] == 1                              # one long vowel: one opening, no flicker
    assert engine["pngSilent"]["opens"] == 0 and engine["pngLoudLevel"] == 0
    assert engine["pngGate"] == {"openSteady": True, "shutWithinThirdOfASecond": True}


def test_word_detail_decides_how_deep_a_dip_has_to_be_to_shut_the_mouth(engine):
    assert engine["pngLazy"]["opens"] < engine["pngFollow"]["opens"] <= engine["pngSnappy"]["opens"]
    assert engine["pngLazy"]["opens"] <= 6                                # lazy: only the pauses between words shut it


def test_a_pngtuber_hops_with_the_words_as_the_audio_comes_in(engine):
    assert engine["pngFollowNoBeat"]["kicks"] == 1                        # with no voice bounce: just the hop when speech starts
    assert engine["pngFollow"]["kicks"] >= 10                             # with it: a hop for most words
    assert engine["pngFollow"]["maxBy"] >= -45                            # (the small hops stack on nothing: no floating off)
    assert engine["pngNoBounce"]["kicks"] == 0                            # bounce 0 and beat 0: it stays put


def test_multiply_goes_over_the_models_own_colours_and_a_folders_reaches_what_is_inside(engine):
    assert engine["mulHair"] == [[1, 1, 1], [1, 0.502, 0], [1, 0.502, 0], [0.5, 0.5, 0.5], [1, 1, 1]]     # Hair and the Fringe inside it - nothing else
    assert engine["mulHairFlags"] == [False, True, True, False, False]                                    # only the meshes it colours are taken over
    assert engine["mulWhole"] == [[0.502] * 3, [0.502] * 3, [0.502] * 3, [0.251] * 3, [0.502] * 3]       # `all`: every mesh; the eye's own grey (.5) stays in
    assert engine["mulBoth"] == [0.502, 0, 0]                                                             # a part's multiply x the whole model's
    assert engine["mulFolders"] == [[0, 0, 1], [0, 0, 0], [0, 0, 0]]                                      # Body blue: the hair inside it is blue x red
    assert engine["mulMesh"] == [[1, 1, 1], [1, 0.502, 0], [0, 0.502, 0]]                                 # one mesh: its own, on top of its part's


def test_overlay_lightens_with_a_screen_colour_that_stacks(engine):
    assert engine["overlay"] == [[0, 0, 0], [0.251] * 3, [0.251] * 3, [0.602] * 3, [0, 0, 0]]            # the eye's own screen colour (.2) screens with the new .5
    assert engine["overlayLeavesMultiply"] == [[1, 1, 1], [1, 1, 1], [1, 1, 1], [0.5, 0.5, 0.5], [1, 1, 1]]
    assert engine["overlayStacks"] == [0.752] * 3                                                         # two screens of .5: 1 - .5 x .5


def test_alpha_hides_or_fades_meshes_and_does_not_compound(engine):
    assert engine["alphaMesh"] == [1, 1, 0, 1, 1]                                                         # invisible: one mesh, nothing else
    assert engine["alphaStacks"] == [1, 0.5, 0.25, 1, 1]                                                  # a part's alpha x the mesh's own
    assert engine["alphaDoesNotCompound"] == engine["alphaStacks"]                                        # the model refreshes its opacities every frame
    assert engine["alphaWhole"] == [0.2] * 5
    assert engine["alphaStillModel"] == [1, 0.5, 0.5, 1, 1]                                               # a still model rewrites nothing: the alpha holds, it does not shrink
    assert engine["alphaOverTheModelsValue"] == 0.4                                                       # the model sets a mesh to .8 itself: .8 x .5
    assert engine["alphaHandedBack"] == [1, 0.8, 1, 1, 1]                                                 # and the model's own value is what comes back


def test_the_preview_flashes_what_is_selected_and_a_hidden_mesh_shows_through(engine):
    assert engine["flashIgnoredOnStream"]                                                                 # only the tab's preview flashes - never OBS
    assert engine["flash"] == {"hairLit": True, "ghostShowsThrough": True, "bodyUntouched": True, "ended": True}
    assert engine["flashLeavesNothingBehind"] == [[0, 0, 0], 0, 1]                                        # hidden again, the hair as it was
    assert engine["flashOneMesh"] == [True, True] and engine["flashOneMeshEnded"] == [0.2] * 3            # one mesh: only that one


def test_a_colour_eases_in_and_out_and_hands_the_model_back(engine):
    assert engine["nothingTouchesNothing"]
    assert 0.8 < engine["easeFirst"] < 1 and 0.1 < engine["easeMid"] < 0.5 and engine["easeEnd"] == 0   # fade 0.6 s: white -> black
    assert 0.5 < engine["releaseMid"] < 1 and engine["releaseEnd"] == 1
    assert engine["releaseHandsBack"]                                                                    # no mesh is left taken over
    assert engine["heldAlpha"] == 0 and engine["heldAlphaReleased"] == 1
    assert engine["savedCleared"]                                                                        # the same when a saved colour is cleared in the tab


def test_colours_come_in_layers_a_later_one_winning_field_by_field(engine):
    assert engine["layerBlue"] == [0, 0, 1] and engine["layerRed"] == [1, 0, 0] and engine["layerRedOverlay"] == [0.125] * 3
    assert engine["layerRedOff"] == [[0, 0, 1], [0, 0, 0]] and engine["layerSaved"] == [0, 1, 0]        # a preset off: the layer under it is back
    assert engine["heldWinsOverPreset"] == [[1, 1, 0], [0.125] * 3]                                      # the held multiply, the preset's overlay
    assert engine["nullGoesBack"] == [1, 0, 0] and engine["clearedPresets"] == [[0, 1, 0], [0, 0, 0]]
    assert engine["untilHolds"] == [1, 0, 0] and engine["untilEnds"] == [0, 1, 0]
    assert engine["presetUntilHolds"] == [1, 0, 0] and engine["presetUntilEnds"] == [0, 1, 0]
    assert engine["restoredAtOnce"] == [[1, 0, 0], 0.5]                                                  # a renderer that joins late does not fade it in


def test_colours_survive_a_new_model_and_an_old_runtime_and_reach_pngtuber_layers(engine):
    assert engine["reloadColoursTheNewModel"] == [1, 0, 0] and engine["oldRuntimeIsHarmless"]
    assert engine["pngLayer"] == [0x804000, 0x808080, 0xFFFFFF, 0.25, 0.5, 1]                            # a layer: its own x `all` (tint and alpha; no overlay)


def test_a_pngtuber_expression_picture_stands_in_for_the_avatar_over_its_state(engine):
    o = engine["pngPictures"]
    assert o["ids"] == ["expr:shrug:idle", "expr:wave:idle", "expr:wave:talk"]
    assert o["rest"] == ["n.png", "nt.png"] and o["shrug"] == ["s.png", "s.png"]           # the one picture, talking or not
    assert o["stateUnder"] == ["s.png", "happy"]                                         # a state switched on under it
    assert o["wave"] == ["w.png", "wt.png"]                                              # its own talking picture
    assert o["waveOff"] == ["h.png", "happy"] and o["empty"] == "h.png"                  # the state is back; an empty one changes nothing
    assert o["timedAt1"] == "s.png" and o["timedAt22"] == "h.png" and o["timedState"] == "neutral"   # `for` runs out: the state under it is back (a state's own `for` too)
    assert o["cleared"] == ["n.png", "neutral"]
    assert o["emotionPic"] == ["s.png", "neutral"] and o["nextEmotion"] == ["h.png", "happy"]
    assert o["emotionRanOut"] == "n.png" and o["botPicStays"] == "w.png"                  # an emotion only takes its own picture away
    assert o["lateJoin"] == ["happy", "shrug", True]


# ---------------------------------------------------------------- pin points, items locked / pinned by name, avatars hanging from avatars

PIN = {"mesh": "ArtHead", "tri": [3, 4, 5], "bary": [0.2, 0.3, 0.5], "angle0": 0.1}


def _two(av):
    """A model with a pin point, an avatar `hex` showing it and a free avatar `mini` (no model)."""
    m = _upload(av)
    av.post("/avatar/api/avatars", json={"name": "hex", "model": m["id"]})
    av.post("/avatar/api/avatars", json={"name": "mini"})
    return m["id"]


def test_pin_points_are_saved_on_the_model_and_listed(av):
    mid = _two(av)
    path = f"/avatar/api/models/{mid}/anchors"
    assert av.get(path).json() == {"anchors": {}}
    r = av.post(path, json={"name": "  head   top ", "pin": PIN}).json()
    assert r["name"] == "head top" and r["anchors"] == ["head top"]
    assert av.get(path).json()["anchors"]["head top"] == {**PIN, "follow_angle": True}
    assert [m for m in av.get("/avatar/api/models").json()["models"] if m["id"] == mid][0]["anchors"]["head top"]["mesh"] == "ArtHead"
    assert av.get("/avatar/api/avatars/hex/info").json()["anchors"] == ["head top"]
    assert av.post(path, json={"name": "x"}).status_code == 400                        # no pin
    assert av.post(path, json={"name": "x", "pin": {"mesh": "A", "tri": [1, 2], "bary": [1, 0, 0]}}).status_code == 400
    assert av.post(path, json={"pin": PIN}).status_code == 400                         # no name
    av.post(path, json={"name": "HEAD TOP", "pin": {**PIN, "mesh": "ArtHead2"}})       # a name is one pin point, whatever its case
    assert list(av.lib.anchors(mid)) == ["HEAD TOP"] and av.lib.anchors(mid)["HEAD TOP"]["mesh"] == "ArtHead2"
    assert av.post(path + "/head top/delete").json()["anchors"] == []
    assert av.post(path + "/nope/delete").status_code == 404
    assert not (av.lib.model_dir(mid) / "hexcast.anchors.json").exists()                # nothing left, no file left


def test_pin_points_go_with_a_copy_of_the_model(av):
    mid = _two(av)
    av.post(f"/avatar/api/models/{mid}/anchors", json={"name": "hand", "pin": PIN})
    av.post(f"/avatar/api/models/{mid}/color_presets", json={"name": "Night", "look": {"all": {"multiply": "#334466"}}})
    new = av.post(f"/avatar/api/models/{mid}/color_presets/night/as_model", json={"name": "Night Copy"}).json()["model"]
    assert new["anchors"]["hand"]["mesh"] == "ArtHead"


def test_items_take_a_pin_point_by_name_and_can_be_locked(av):
    mid = _two(av)
    item = av.post("/avatar/api/items/upload", files={"file": ("Cat Hat.png", _png(40, 20), "image/png")}).json()["item"]
    av.post(f"/avatar/api/models/{mid}/anchors", json={"name": "Head Top", "pin": PIN})
    r = av.post("/avatar/api/avatars/hex/item_add", json={"item": item["id"], "id": "hat", "anchor": "head top", "locked": True})
    got = r.json()["items"][0]
    assert got["anchor"] == "Head Top" and got["locked"] is True and got["pin"] is None       # (the model's own spelling)
    bad = av.post("/avatar/api/avatars/hex/item_update", json={"id": "hat", "anchor": "tail"})
    assert bad.status_code == 404 and "Head Top" in bad.json()["error"]                      # an error that lists them
    assert av.post("/avatar/api/avatars/mini/item_add", json={"item": item["id"], "anchor": "x"}).status_code == 404       # no model: no pin points
    r = av.post("/avatar/api/avatars/hex/item_update", json={"id": "hat", "anchor": "", "locked": False, "pin": PIN})
    got = r.json()["items"][0]
    assert got["anchor"] == "" and got["locked"] is False and got["pin"]["mesh"] == "ArtHead"
    assert av.get("/avatar/api/avatars/hex").json()["avatar"]["items"][0]["pin"]["bary"] == [0.2, 0.3, 0.5]


def test_an_avatar_can_hang_from_another(av):
    mid = _two(av)
    av.post(f"/avatar/api/models/{mid}/anchors", json={"name": "Head Top", "pin": PIN})
    r = av.post("/avatar/api/avatars/mini/attach", json={"to": "HEX", "anchor": "head top", "dy": -45, "layer": "back"}).json()
    at = r["attach"]
    assert at["to"] == "hex" and at["anchor"] == "Head Top" and at["dy"] == -45 and at["layer"] == "back" and at["follow_angle"] is True
    assert r["note"] == ""
    assert av.get("/avatar/api/avatars/mini").json()["avatar"]["attach"]["anchor"] == "Head Top"
    assert av.get("/avatar/api/avatars/mini/info").json()["attach"]["to"] == "hex"
    # later calls change what they name and keep the rest
    at = av.post("/avatar/api/avatars/mini/attach", json={"dx": 12, "mirror": True}).json()["attach"]
    assert at["to"] == "hex" and at["anchor"] == "Head Top" and at["dy"] == -45 and at["dx"] == 12 and at["mirror"] is True
    at = av.post("/avatar/api/avatars/mini/attach", json={"anchor": "", "pin": PIN, "x": 40}).json()["attach"]
    assert at["anchor"] == "" and at["pin"]["mesh"] == "ArtHead" and at["x"] == 40
    # another parent starts afresh
    av.post("/avatar/api/avatars", json={"name": "third"})
    at = av.post("/avatar/api/avatars/mini/attach", json={"to": "third"}).json()["attach"]
    assert at["to"] == "third" and at["anchor"] == "" and at["pin"] is None and at["dy"] == 0
    # mistakes are named
    assert av.post("/avatar/api/avatars/mini/attach", json={"to": "hex", "anchor": "tail"}).status_code == 404
    assert av.post("/avatar/api/avatars/mini/attach", json={"to": "ghost"}).status_code == 404
    assert av.post("/avatar/api/avatars/mini/attach", json={"to": "mini"}).status_code == 400
    assert av.post("/avatar/api/avatars/mini/attach", json={"to": "Not A Name!"}).status_code == 400
    assert av.post("/avatar/api/avatars/hex/attach", json={"dx": 5}).status_code == 400                       # nothing to hang from
    assert av.get("/avatar/api/avatars/mini").json()["avatar"]["attach"]["to"] == "third"                     # failed calls changed nothing


def test_avatars_cannot_hang_in_a_loop_or_too_deep(av):
    for n in "abcdef":
        av.post("/avatar/api/avatars", json={"name": n})
    assert av.post("/avatar/api/avatars/b/attach", json={"to": "a"}).status_code == 200
    assert av.post("/avatar/api/avatars/c/attach", json={"to": "b"}).status_code == 200
    r = av.post("/avatar/api/avatars/a/attach", json={"to": "c"})                                             # a on c on b on a
    assert r.status_code == 400 and "loop" in r.json()["error"]
    assert av.post("/avatar/api/avatars/d/attach", json={"to": "c"}).status_code == 200
    assert av.post("/avatar/api/avatars/e/attach", json={"to": "d"}).status_code == 200
    r = av.post("/avatar/api/avatars/f/attach", json={"to": "e"})                                             # five deep
    assert r.status_code == 400 and "deep" in r.json()["error"]
    # the settings call checks the same
    assert av.post("/avatar/api/avatars/a", json={"attach": {"to": "e"}}).status_code == 400
    assert av.post("/avatar/api/avatars/a", json={"attach": {"to": "nobody"}}).status_code == 404


def test_detach_lets_go_and_can_place_the_avatar(av):
    _two(av)
    av.post("/avatar/api/avatars/mini/attach", json={"to": "hex"})
    r = av.post("/avatar/api/avatars/mini/detach", json={}).json()
    assert r["attach"] is None and av.get("/avatar/api/avatars/mini").json()["avatar"]["attach"] is None
    av.post("/avatar/api/avatars/mini/attach", json={"to": "hex"})
    av.post("/avatar/api/avatars/mini/detach", json={"x": 61.5, "y": 70, "scale": 0.4, "rotation": 12, "flip": True})
    a = av.get("/avatar/api/avatars/mini").json()["avatar"]
    assert a["attach"] is None and (a["x"], a["y"], a["scale"], a["rotation"], a["flip"]) == (61.5, 70.0, 0.4, 12.0, True)
    # the avatar's own settings call can hang it too, and let it go with null
    assert av.post("/avatar/api/avatars/mini", json={"attach": {"to": "hex", "dy": -20}}).json()["avatar"]["attach"]["dy"] == -20
    assert av.post("/avatar/api/avatars/mini", json={"x": 30}).json()["avatar"]["attach"]["to"] == "hex"       # other settings leave it
    assert av.post("/avatar/api/avatars/mini", json={"attach": None}).json()["avatar"]["attach"] is None


def test_what_hangs_from_an_avatar_follows_its_rename_and_lets_go_when_it_is_deleted(av):
    _two(av)
    av.post("/avatar/api/avatars/mini/attach", json={"to": "hex", "dy": -30})
    assert av.post("/avatar/api/avatars/hex/rename", json={"to": "boss"}).status_code == 200
    assert av.get("/avatar/api/avatars/mini").json()["avatar"]["attach"]["to"] == "boss"
    av.post("/avatar/api/avatars/boss/delete")
    assert av.get("/avatar/api/avatars/mini").json()["avatar"]["attach"] is None
    # a saved config that names itself (or nothing usable) loads as free-standing
    assert av.mod.norm_attach({"to": "mini"}, "mini") is None and av.mod.norm_attach("hex") is None and av.mod.norm_attach({}) is None


def test_attach_reads_in_the_activity_line_and_warns_about_another_overlay(av):
    _two(av)
    r = av.post("/avatar/api/avatars/mini/attach", json={"to": "hex"}).json()
    assert r["cmd"] == "attach" and av.mod._summary("attach", r) == "to hex"
    assert av.mod._summary("detach", {}) == "let go"
    av.post("/avatar/api/overlays", json={"name": "guest"})
    av.post("/avatar/api/avatars/mini", json={"overlay": "guest"})
    assert "only hangs from it while they share an overlay" in av.post("/avatar/api/avatars/mini/attach", json={"dx": 1}).json()["note"]


# ---------------------------------------------------------------- the renderer: things glued to an avatar (needs node)

@pytest.fixture(scope="module")
def mount():
    """avatar_engine.js with a fake parent model (tests/avatar_engine_mount.js): where an avatar hanging from it, an item and a clip end up."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    r = subprocess.run([node, str(HERE / "avatar_engine_mount.js"), str(ROOT / "catalog" / "avatar" / "static" / "avatar_engine.js")],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_an_avatar_hangs_from_the_pin_point_and_goes_where_the_part_goes(mount):
    # the parent is a triangle at the middle of the stage; its pin is the triangle's middle, (33.3, 33.3) from its centre
    assert mount["onPin"] == {"x": 993.333, "y": 573.333, "rot": 0, "sx": 0.5, "sy": 0.5}
    # the head turns a quarter: the point swings round with it, and the child turns with the part ...
    assert mount["turned"]["x"] == pytest.approx(926.667, abs=0.01) and mount["turned"]["rot"] == pytest.approx(1.571, abs=0.001)
    assert mount["upright"]["rot"] == 0 and mount["upright"]["x"] == mount["turned"]["x"]            # ... unless it should stay upright
    # the whole parent moved, doubled and turned a quarter carries the child along (its size doubles with it)
    assert mount["carried"] == {"x": 33.333, "y": 266.667, "rot": 1.571, "sx": 1, "sy": 1}
    # the nudge is in the child's own size (a quarter of its 600 wide box, half its 1080 height up), scaled with it
    assert mount["nudged"]["x"] == pytest.approx(993.333 + 75, abs=0.01) and mount["nudged"]["y"] == pytest.approx(573.333 - 270, abs=0.01)


def test_a_flipped_parent_mirrors_the_spot_but_not_the_childs_art_unless_asked(mount):
    assert mount["flippedParent"]["x"] == pytest.approx(926.667, abs=0.01) and mount["flippedParent"]["mirrored"] is False
    assert mount["flippedParentMirror"]["mirrored"] is True
    assert mount["ownFlip"]["mirrored"] is True and mount["ownFlip"]["x"] == pytest.approx(993.333, abs=0.01)    # (its own flip mirrors the art, not the spot)


def test_the_child_falls_back_to_a_free_spot_or_to_its_own_place(mount):
    assert mount["freeSpot"]["x"] == pytest.approx(1020) and mount["freeSpot"]["y"] == pytest.approx(324)       # % of the parent's box, around its centre
    assert mount["noParent"] == {"x": 480, "y": 810, "parent": None}


def test_pin_points_are_found_by_name_in_any_case(mount):
    a = mount["anchor"]
    assert a["exact"]["pinned"] is True and a["exact"]["x"] == 0 and a["exact"]["y"] == 0               # the pin point's own pin, not the raw one given
    assert a["anyCase"] == pytest.approx(33.333, abs=0.01)
    assert a["unknown"] == pytest.approx(33.333, abs=0.01) and a["none"] is None                          # a name the model lacks: the raw pin
    assert a["freeBox"] == {"x": 300, "y": -540, "rot": 0, "pinned": False}


def test_parents_update_first_children_draw_beside_them_and_loops_come_apart(mount):
    m = mount["mounts"]
    assert m["update"][:3] == ["a", "b", "c"]                                  # a parent before what hangs from it, whatever the list order
    assert m["parents"] == ["b", "a", None, None, None, None, None]            # c on b on a; a loop (x, y) and a missing parent hang from nothing
    assert m["z"]["b"] < m["z"]["c"] < m["z"]["a"]                              # b behind a; c in front of b but still behind a
    assert m["draw"].index("b") < m["draw"].index("c") < m["draw"].index("a")


def test_letting_go_keeps_the_place_the_avatar_stood_in(mount):
    p = mount["placed"]
    assert (p["x"], p["y"], p["scale"], p["rotation"], p["flip"]) == (1.7, 24.7, 1, 90, False)
    assert mount["placedBesideFlipped"] == {"x": 48.3, "y": 53.1, "scale": 0.5, "rotation": 0, "flip": False}
    assert mount["placedMirrored"]["flip"] is True


def test_an_item_rides_its_pin_point_by_name(mount):
    assert mount["item"]["x"] == pytest.approx(-33.333, abs=0.01) and mount["item"]["y"] == pytest.approx(33.333, abs=0.01)
    assert mount["item"]["rot"] == pytest.approx(3.142, abs=0.001)             # its own 90 degrees plus the quarter turn of the part
    assert mount["itemFree"] == {"x": 60, "y": 0, "rot": 0}                    # no pin point: % of the model's box


def test_a_clip_locked_to_an_avatar_is_put_where_its_pin_point_is_on_the_page(mount):
    c = mount["clip"]
    assert c["matrix"] == [0.5, 0, 0, 0.5, 506.6667, 306.6667] and c["shown"] == "visible"      # (half size, 10 px and 20 px in)
    assert c["rest"] == "rotate(15deg) scale(2) translate(5%,-10%) scaleX(1) translate(-50%,-50%)"
    assert mount["clipHidden"] == "hidden" and mount["clipFlipped"] is True


def test_what_is_glued_to_an_avatar_wants_its_pose_updated_early_and_once(mount):
    assert mount["poseBeforeMounts"] == {"hex": False, "lone": False}
    assert mount["poseHung"] == {"hex": True, "lone": False}                   # something hangs from hex
    assert mount["poseLetGo"] == {"hex": False, "lone": False}
    assert mount["poseFreeItem"] is False and mount["posePinnedItem"] is True and mount["poseAnchoredItem"] is True
    assert mount["poseClip"] is True and mount["poseNothing"] is False        # a clip locked to it; nothing at all: the old way
    assert mount["poseCalls"] == [[16, 500]] and mount["poseDeltaAfter"] == 0   # one update with the time that was waiting; the second finds none


# ---------------------------------------------------------------- expressions and held values on parameters nothing else drives (needs node)

@pytest.fixture(scope="module")
def expr():
    """avatar_engine.js against a fake Cubism model that saves the parameters after the input layer and loads them at the end of
    every update, as the engine's own update does (tests/avatar_engine_expr.js); `unfixed` is the same without the engine's guard."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    r = subprocess.run([node, str(HERE / "avatar_engine_expr.js"), str(ROOT / "catalog" / "avatar" / "static" / "avatar_engine.js")],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_an_expression_that_moves_a_free_parameter_lets_go_when_it_is_switched_off(expr):
    f = expr["fixed"]
    assert (f["on"]["WingFlap"], f["on"]["ToeTap"]) == (1, 8)                    # Overwrite 1, Add 8
    assert (f["off"]["WingFlap"], f["off"]["ToeTap"]) == (0, 0) and f["gone"] is True
    assert (f["later"]["WingFlap"], f["later"]["ToeTap"]) == (0, 0)             # and they stay back
    assert f["addLong"] == 5                                                    # an Add expression does not pile up the longer it is on


def test_the_unguarded_cycle_does_stick_which_is_what_the_guard_is_for(expr):
    u = expr["unfixed"]
    assert u["off"]["WingFlap"] == 1 and u["off"]["ToeTap"] == 30 and u["addLong"] == 30     # (the control: why the bug showed)


def test_an_expression_switched_by_itself_is_no_longer_its_emotions(expr):
    for f in (expr["fixed"], expr["unfixed"]):
        assert f["emoOwns"] == ["hat"]                                          # 'wings' was taken over, 'hat' is still the emotion's
        assert f["emoEndKept"] == 1 and f["emoEndDropped"] == 0                # the emotion running out switches off only 'hat'
        assert f["emoOffOne"] == [0, 1, ["hat"]]                                # one off, the other stays, the emotion keeps just that one
        assert f["emoAllOff"] == [0, []]                                        # "all off": nothing left of the emotion's either


def test_a_value_the_api_holds_comes_back_when_released_and_a_motion_keeps_its_own(expr):
    f = expr["fixed"]
    assert f["held"] == 20 and f["released"] == 0
    assert expr["unfixed"]["released"] == 20
    assert f["finalHeld"] == 12 and f["finalReleased"] == 0                     # the final layer was never affected
    assert f["overMotion"] == 14 and f["motionAlone"] == 10                     # the motion's 10 plus the expression's 4, then the motion alone


# ---------------------------------------------------------------- a playing animation owns the parameters it moves (needs node)

@pytest.fixture(scope="module")
def owned():
    """avatar_engine.js against a fake Cubism model with an idle animation moving a parameter the tracker maps an input onto
    (tests/avatar_engine_owned.js)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    r = subprocess.run([node, str(HERE / "avatar_engine_owned.js"), str(ROOT / "catalog" / "avatar" / "static" / "avatar_engine.js")],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_an_idle_animation_is_drawn_as_it_is_with_no_tracker_leaking_into_it(owned):
    assert owned["weights"] == [1]                                              # once handed over the parameter stays the animation's ...
    assert owned["worstStep"] < 1e-4                                            # ... so every frame is its value (it twitched at half the frame rate)


def test_the_tracker_has_the_parameter_back_when_the_animation_ends(owned):
    assert owned["releasedEntry"] is False and owned["trackerBack"] is True


@pytest.fixture(scope="module")
def motion():
    """avatar_engine.js with a fake motion manager shaped like the Live2D engine's, and a fake line of speech
    (tests/avatar_engine_motion.js)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    r = subprocess.run([node, str(HERE / "avatar_engine_motion.js"), str(ROOT / "catalog" / "avatar" / "static" / "avatar_engine.js")],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_motions_take_over_and_say_when_they_end(motion):
    assert motion["priorities"] == [3, 3, 2, 3, 3]                               # FORCE unless "normal" was asked for
    assert motion["loops"] == [True, False, False, False, False]                 # once unless `loop` (not the file's Loop flag)
    assert motion["started"] == [["motion_start", "w1", ""]] and motion["looping"] == []
    assert motion["replaced"] == [["motion_end", "w1", "replaced"], ["motion_start", "n1", ""]]
    assert motion["waited"] == [] and motion["again"] == []                      # "normal" skipped; the one playing: nothing
    assert motion["finished"] == [["motion_end", "n1", "finished"]] and motion["idle"] == []
    assert motion["stopped"] == [["motion_start", "w3", ""], ["motion_end", "w3", "stopped"]]


def test_lipsync_switched_back_on_mid_line_picks_the_line_up_again(motion):
    assert motion["lipsync"] == [None, "analyser", None]                         # off, on again (not twice), off while loading


# ---------------------------------------------------------------- light, outline, backgrounds, Spout (1.11)

def test_a_light_saved_before_1_10_is_a_list_of_lights(av):
    old = {"name": "x", "light": {"enabled": True, "preset": "police", "color": "#ff0000", "intensity": 0.8, "angle": 20,
                                  "rim": "#00ff00", "rim_amount": 0, "speed": 2, "ambient": "#000000", "ambient_amount": 0.3}}
    lt = av.mod.norm_avatar({}, old)["light"]
    assert lt["enabled"] and lt["ambient"] == "#000000" and lt["ambient_amount"] == 0.3
    assert [(x["name"], x["kind"], x["color"], x["angle"], x["preset"], x["speed"]) for x in lt["lights"]] == [
        ("Key", "key", "#ff0000", 20, "police", 2), ("Rim", "rim", "#00ff00", 20, "police", 2)]       # police lit the rim even at 0
    assert lt["lights"][0]["intensity"] == 0.8 and lt["lights"][1]["width"] == 10 and lt["lights"][1]["blur"] == 0
    fire = av.mod.norm_avatar({}, {"name": "f", "light": {"preset": "fire", "angle": 20, "rim_amount": 0.5}})["light"]["lights"]
    assert [(x["preset"], x["angle"]) for x in fire] == [("fire", 20), ("none", 90)]   # as the old fire looked: the rim its own colour, from below
    plain = av.mod.norm_avatar({}, {"name": "y", "light": {"enabled": False, "color": "#123456", "rim_amount": 0}})["light"]
    assert [x["kind"] for x in plain["lights"]] == ["key"] and plain["lights"][0]["color"] == "#123456"
    assert "preset" not in plain and "rim" not in plain                       # the old keys are not kept
    assert [x["kind"] for x in av.mod.norm_avatar({}, {"name": "z"})["light"]["lights"]] == ["key"]     # a new avatar: one key light


def test_a_bot_that_speaks_the_old_light_steers_the_first_key_and_rim_light(av):
    m = _upload(av)
    _avatar(av, "a", model=m["id"])
    av.post("/avatar/api/avatars/a/light", json={"lights": [{"name": "Front", "kind": "spot"}, {"name": "Top", "kind": "key", "angle": -90},
                                                           {"name": "Side", "kind": "key"}], "save": True})
    r = av.post("/avatar/api/avatars/a/light", json={"enabled": True, "preset": "fire", "color": "#ff0000", "intensity": 0.9, "rim_amount": 0.7, "angle": 10}).json()
    lights = {x["name"]: x for x in r["light"]["lights"]}
    assert r["light"]["enabled"] and list(lights) == ["Front", "Top", "Side", "Rim"]          # no rim light: one is made
    assert lights["Top"]["color"] == "#ff0000" and lights["Top"]["intensity"] == 0.9 and lights["Side"]["color"] != "#ff0000"
    assert lights["Rim"]["intensity"] == 0.7 and lights["Top"]["angle"] == 10
    assert lights["Front"]["angle"] == -90                                    # a spot has no direction to change
    assert {x["preset"] for n, x in lights.items() if n != "Rim"} == {"fire"}
    assert (lights["Rim"]["preset"], lights["Rim"]["angle"]) == ("none", 90)  # the old fire: the rim keeps its colour, lit from below
    assert _live(av, "light", "a") == r["light"]                              # for now ...
    assert av.get("/avatar/api/avatars/a").json()["avatar"]["light"]["enabled"] is False     # ... the saved one is as it was


def test_one_light_by_name(av):
    m = _upload(av)
    _avatar(av, "a", model=m["id"])
    light = lambda body: av.post("/avatar/api/avatars/a/light", json=body)
    r = light({"state": "on", "lights": [{"name": "Key", "kind": "key"}, {"name": "Back", "kind": "rim", "blur": 250}, {"name": "back", "kind": "rim"}]}).json()
    assert [x["name"] for x in r["light"]["lights"]] == ["Key", "Back", "back 2"] and r["light"]["lights"][1]["blur"] == 100
    r = light({"name": "BACK", "state": "toggle"}).json()
    assert r["light"]["enabled"] and [x["on"] for x in r["light"]["lights"]] == [True, False, True]
    r = light({"name": "Back", "intensity": 1.4, "color": "#0f0"}).json()["light"]["lights"][1]
    assert r["intensity"] == 1.4 and r["color"] == "#00ff00" and r["on"] is False        # fields alone don't switch it
    nope = light({"name": "Nope", "intensity": 1})
    assert nope.status_code == 404 and "Key, Back, back 2" in nope.json()["error"] and "kind" in nope.json()["error"]
    assert light({"name": "Laser", "kind": "laser"}).status_code == 400
    r = light({"name": "Fill", "kind": "spot", "color": "#00ff00", "y": 70}).json()["light"]
    assert r["lights"][-1]["name"] == "Fill" and r["lights"][-1]["on"] and r["lights"][-1]["y"] == 70
    assert [x["name"] for x in light({"name": "fill", "remove": True}).json()["light"]["lights"]] == ["Key", "Back", "back 2"]
    off = light({"state": "off"}).json()["light"]
    assert not off["enabled"] and light({"name": "Key", "state": "on"}).json()["light"]["enabled"]   # one light on: the light goes on
    many = light({"lights": [{"name": f"L{i}", "kind": "key"} for i in range(11)]}).json()["light"]["lights"]
    assert len(many) == 8
    assert light({"name": "Ninth", "kind": "spot"}).status_code == 400
    assert light({"state": "flicker"}).status_code == 400
    saved = light({"name": "L0", "color": "#abcdef", "save": True}).json()
    assert saved["save"] and _live(av, "light", "a") is None
    assert av.get("/avatar/api/avatars/a").json()["avatar"]["light"]["lights"][0]["color"] == "#abcdef"
    light({"state": "off"})
    r = light({"reset": True}).json()
    assert r["reset"] and r["light"]["enabled"] and _live(av, "light", "a") is None


def test_outline_on_off_and_its_numbers(av):
    m = _upload(av)
    a = _avatar(av, "a", model=m["id"])
    assert a["outline"] == {"enabled": False, "color": "#ffffff", "width": 6, "blur": 0, "opacity": 1}
    o = lambda body: av.post("/avatar/api/avatars/a/outline", json=body).json()
    r = o({"state": "on", "color": "#f00", "width": 99, "blur": 12})
    assert r["state"] == "on" and r["outline"] == {"enabled": True, "color": "#ff0000", "width": 60, "blur": 12, "opacity": 1}
    assert o({"width": 4})["outline"]["enabled"] is True                      # a change keeps it on (and off stays off)
    assert o({"state": "toggle"})["state"] == "off" and o({"color": "#00f"})["outline"]["enabled"] is False
    assert av.get("/avatar/api/avatars/a").json()["avatar"]["outline"]["enabled"] is False      # all of it for now
    assert o({"state": "on", "save": True})["save"] and av.get("/avatar/api/avatars/a").json()["avatar"]["outline"]["color"] == "#0000ff"
    assert av.post("/avatar/api/avatars/a/outline", json={"state": "maybe"}).status_code == 400
    assert av.post("/avatar/api/avatars/a", json={"outline": {"width": 9}}).json()["avatar"]["outline"]["width"] == 9


def test_backgrounds_are_named_and_switched_like_scenes(av, renderers):
    m = _upload(av)
    _avatar(av, "a", model=m["id"])
    obs = renderers("main")
    bgs = [{"name": "Karaoke", "fill": {"kind": "gradient"}, "echo": {"style": "dots", "scale": 99, "size": 1}},
           {"name": "karaoke", "echo": {"style": "laser"}}, {"name": "Shadow", "fill": {"kind": "wallpaper"}, "image": {"item": "Some Pic", "fit": "tile"}}]
    a = av.post("/avatar/api/avatars/a", json={"backgrounds": bgs, "background": "KARAOKE"}).json()["avatar"]
    assert [b["name"] for b in a["backgrounds"]] == ["Karaoke", "karaoke 2", "Shadow"] and a["background"] == "Karaoke"
    k, k2, sh = a["backgrounds"]
    assert k["echo"]["scale"] == 5 and k["echo"]["size"] == 4 and k["fill"]["kind"] == "gradient" and k["echo"]["weight"] == 0.6
    assert k2["echo"]["style"] == "dots" and sh["fill"]["kind"] == "none" and sh["image"] == {"item": "some-pic", "fit": "cover", "opacity": 1}
    assert len(av.post("/avatar/api/avatars/a", json={"backgrounds": [{"name": f"B{i}"} for i in range(20)]}).json()["avatar"]["backgrounds"]) == 16
    av.post("/avatar/api/avatars/a", json={"backgrounds": bgs[:1] + bgs[2:], "background": "Karaoke"})
    bg = lambda body: av.post("/avatar/api/avatars/a/background", json=body)
    obs.ws.sent.clear()
    r = bg({"name": "shadow"}).json()
    assert r["background"] == "Shadow" and r["state"] == "on" and _live(av, "background", "a") == {"name": "Shadow"}
    sent = [x for x in obs.ws.sent if isinstance(x, dict) and x.get("cmd") == "background"]
    assert sent and sent[-1]["background"] == "Shadow" and not sent[-1]["save"]
    assert bg({"name": "Shadow", "state": "toggle"}).json()["background"] == ""
    assert bg({"name": "Shadow", "state": "toggle"}).json()["background"] == "Shadow"
    assert bg({"name": "Karaoke", "state": "off"}).json()["background"] == "Shadow"   # (Karaoke was not the one on)
    assert bg({"name": "none"}).json()["background"] == "" and bg({"state": "off"}).json()["background"] == ""
    assert bg({}).status_code == 400
    nope = bg({"name": "Disco"})
    assert nope.status_code == 404 and "Karaoke, Shadow" in nope.json()["error"]
    assert av.get("/avatar/api/avatars/a").json()["avatar"]["background"] == "Karaoke"        # the saved one is as it was
    r = bg({"name": "Shadow", "save": True}).json()
    assert r["save"] and av.get("/avatar/api/avatars/a").json()["avatar"]["background"] == "Shadow" and _live(av, "background", "a") is None
    # the tab deletes the background a bot has on: it can't stay on, and the renderers hear so
    bg({"name": "Karaoke"})
    obs.ws.sent.clear()
    av.post("/avatar/api/avatars/a", json={"backgrounds": bgs[2:]})
    assert _live(av, "background", "a") is None
    told = [x for x in obs.ws.sent if isinstance(x, dict) and x.get("cmd") == "background"]
    assert told and told[-1]["reset"] and told[-1]["background"] == "Shadow"


def test_a_change_in_the_tab_takes_over_from_a_light_or_outline_a_bot_holds(av, renderers):
    m = _upload(av)
    _avatar(av, "a", model=m["id"])
    obs = renderers("main")
    av.post("/avatar/api/avatars/a/light", json={"state": "on"})
    av.post("/avatar/api/avatars/a/outline", json={"state": "on"})
    obs.ws.sent.clear()
    av.post("/avatar/api/avatars/a", json={"outline": {"width": 3}})
    assert _live(av, "outline", "a") is None and _live(av, "light", "a") is not None          # only what was changed
    told = [x for x in obs.ws.sent if isinstance(x, dict) and x.get("type") == "cmd"]
    assert [(x["cmd"], x["reset"], x["outline"]["width"]) for x in told] == [("outline", True, 3)]
    obs.ws.sent.clear()
    av.post("/avatar/api/avatars/a", json={"outline": {"width": 4}})                          # nothing held: nothing to tell
    assert not [x for x in obs.ws.sent if isinstance(x, dict) and x.get("type") == "cmd"]


def test_the_look_commands_are_listed(av):
    api = av.get("/avatar/api").json()
    assert api["light_kinds"] == ["key", "rim", "spot"] and api["background_styles"] == ["dots", "lines", "solid", "glow"]
    assert {"light", "outline", "background"} <= set(av.mod.COMMANDS)
    assert any("/outline" in r for r in api["routes"]) and any("/background" in r for r in api["routes"])


def test_the_renderer_packs_lights_for_the_shader(engine):
    lt = engine["lights"]
    assert lt["n"] == 3 and lt["unused"]                                      # a light switched off and an unknown kind take no slot
    assert lt["key"] == [1, 0.4, 0.5, 0] and lt["keyDir"] == [0, -1] and lt["keyCol"] == [1, 0, 0]   # strength x the fade; from above
    assert lt["rim"] == [2, 0.5, 3, 5]                                        # blur and width in page pixels (the stage at half size)
    assert lt["spot"] == [3, 0.25, 0.6, 135] and lt["spotAt"] == [490, 209]  # on the avatar's box, where the page draws it
    assert engine["lightStorms"] == {"flash": 0.35, "policeOpposite": True}  # two strobes flash once; police rims are the other colour


def test_a_background_pattern_and_the_echo_in_the_models_colours(av):
    a = av.mod.norm_avatar({"backgrounds": [{"name": "K", "pattern": {"kind": "dots", "size": 500, "fade": 3, "dir": 400, "color": "#0f0"},
                                             "echo": {"art": 2}},
                                            {"name": "L", "pattern": {"kind": "zigzag"}}]}, {"name": "x"})
    k, l = a["backgrounds"]
    assert k["pattern"]["kind"] == "dots" and k["pattern"]["size"] == 120 and k["pattern"]["fade"] == 1
    assert k["pattern"]["dir"] == 180 and k["pattern"]["color"] == "#00ff00" and k["echo"]["art"] == 1
    assert l["pattern"] == {**l["pattern"], "kind": "none", "opacity": 0.25, "weight": 0.5} and l["echo"]["art"] == 0


def test_spout_frames_are_sent_whole_then_only_what_changed(engine):
    p = engine["spoutPacker"]
    assert p["first"] == {"magic": "HXS1", "rects": [[0, 0, 8, 6]], "bytes": 208}      # the first frame: all of it
    assert p["firstFree"] is None                                                       # (it keeps that frame to compare with)
    assert p["same"] is None and p["sameFree"]                                          # nothing changed: nothing to send, the frame back
    assert p["one"]["rects"] == [[5, 2, 1, 2]] and p["one"]["bytes"] == 24 and p["onePixel"] == [0, 7]
    assert p["oneFree"]                                                                 # the first frame is free again
    assert p["merged"]["rects"] == [[1, 0, 2, 4]]                                      # two bands alike: one rectangle
    assert p["apart"]["rects"] == [[0, 0, 1, 2], [7, 2, 1, 2]]                         # far apart: two
    assert p["forced"]["rects"] == [[0, 0, 8, 6]]


def _spout_msg(rects, extra=0):
    head = b"HXS1" + len(rects).to_bytes(2, "little") + b"\0\0" + b"".join(v.to_bytes(2, "little") for r in rects for v in r)
    return head + bytes(sum(r[2] * r[3] * 4 for r in rects) + extra)


def test_spout_frame_messages_are_read_or_refused_whole(av):
    sp = av.mod.spout
    assert sp.parse_message(_spout_msg([(0, 0, 8, 6)]), 8, 6) == ([(0, 0, 8, 6, 16)], True)
    assert sp.parse_message(_spout_msg([(1, 0, 2, 2), (7, 2, 1, 2)]), 8, 6) == ([(1, 0, 2, 2, 24), (7, 2, 1, 2, 40)], False)
    for bad in (b"nope", b"HXS1\0\0\0\0", _spout_msg([(0, 0, 9, 6)]), _spout_msg([(0, 0, 8, 6)], extra=4), _spout_msg([(0, 0, 0, 6)])):
        with pytest.raises(sp.SpoutError):
            sp.parse_message(bad, 8, 6)


class _FakeSender:
    def __init__(self, name):
        self.name, self.updates, self._fresh = name, [], True

    @property
    def fresh(self):
        return self._fresh

    def update(self, data, w, h, rects):
        self.updates.append([r[:4] for r in rects])
        self._fresh = False

    def close(self):
        pass


def test_a_spout_output_applies_parts_of_frames_in_order_and_asks_for_a_whole_one_when_it_lost_track(av, monkeypatch):
    sp = av.mod.spout
    monkeypatch.setattr(sp, "Sender", _FakeSender)
    o = sp.Output("main", "Hexcast Avatars")
    o.enabled, o._thread = True, object()             # (no thread: the queue is worked here)
    run = lambda: [o._apply(*o._queue.popleft()) for _ in range(len(o._queue))]
    part, whole = _spout_msg([(1, 0, 2, 2)]), _spout_msg([(0, 0, 8, 6)])
    o.push(part, 8, 6); run()                         # a part of a frame the sender never had: no use
    assert o.sender.updates == [] and o.ask_full() and not o.ask_full()       # asked once (and again only after a while)
    o.push(part, 8, 6)
    assert not o._queue                               # parts wait for the whole frame
    o.push(whole, 8, 6); o.push(part, 8, 6); run()
    assert o.sender.updates == [[(0, 0, 8, 6)], [(1, 0, 2, 2)]] and not o.need_full and o.frames_out == 2
    for _ in range(5):                                # the thread far behind: start again from a whole frame
        o.push(part, 8, 6)
    assert o.need_full and len(o._queue) == 0
    o.push(b"junk", 8, 6)
    assert o.error.startswith("the page")


class _FakeOutput:
    made: list = []

    def __init__(self, overlay, name):
        self.overlay, self.name, self.enabled, self.fps, self.audio = overlay, name, False, 30, True
        self.error, self.url, self.pushed, self.stopped, self._full = "", None, [], 0, True
        _FakeOutput.made.append(self)

    def start(self, url, profile, browser, engine_dir="", engine_url=""):
        self.enabled, self.url, self.profile, self.engine_url = True, url, profile, engine_url

    async def stop(self):
        self.enabled = False
        self.stopped += 1

    def push(self, data, w, h):
        self.pushed.append((len(data), w, h))

    def ask_full(self):
        full, self._full = self._full, False
        return full

    def status(self):
        return {"state": "running" if self.enabled else "off", "error": "", "fps": 30, "frames": len(self.pushed), "size": [1920, 1080], "browser": "chrome"}


async def _nobody(host):
    return False


def test_spout_opens_this_hexcast_when_another_program_holds_localhost(av, monkeypatch):
    """VS Code forwarding another PC's Hexcast takes 127.0.0.1:4747: the Spout picture was that PC's avatar."""
    monkeypatch.setattr(av.mod.spout, "AVAILABLE", True)
    monkeypatch.setattr(av.mod.spout, "Output", _FakeOutput)
    _FakeOutput.made = []
    asked = []

    async def ours(host):
        asked.append(host)
        return True
    monkeypatch.setattr(av.mod, "_is_us", ours)
    av.post("/avatar/api/spout/main", json={"state": "on"})
    out = av.mod.SPOUT["main"]
    assert out.url.startswith(f"http://127.0.0.2:{av.mod.PORT}/avatar/overlay?") and out.engine_url.startswith(f"http://127.0.0.2:{av.mod.PORT}/")
    assert asked == ["127.0.0.2"]                                  # the address someone else may hold is never asked
    monkeypatch.setattr(av.mod, "_is_us", _nobody)                 # Hexcast listens on 127.0.0.1 only: as before
    av.post("/avatar/api/spout/main", json={"fps": 60})
    assert av.mod.SPOUT["main"].url.startswith(f"http://127.0.0.1:{av.mod.PORT}/")
    av.post("/avatar/api/spout/main", json={"state": "off"})
    assert av.get("/avatar/api/instance").json() == {"id": av.mod.INSTANCE}


def test_spout_output_per_overlay_is_switched_saved_and_drawn_by_a_hidden_page(av, monkeypatch, renderers):
    sp = av.mod.spout
    monkeypatch.setattr(av.mod, "_is_us", _nobody)
    monkeypatch.setattr(sp, "AVAILABLE", True)
    monkeypatch.setattr(sp, "Output", _FakeOutput)
    _FakeOutput.made = []
    r = av.post("/avatar/api/spout/main", json={"state": "on", "fps": 60, "audio": False}).json()
    assert r["enabled"] and r["fps"] == 60 and r["audio"] is False and r["name"] == "Hexcast Avatars" and r["state"] == "running"
    out = av.mod.SPOUT["main"]
    assert out.url == f"http://127.0.0.1:{av.mod.PORT}/avatar/overlay?spout=1&fps=60" and out.audio is False   # (the port Hexcast was asked on)
    assert av.mod.CONFIG["spout"]["overlays"]["main"] == {"enabled": True, "fps": 60, "audio": False}
    assert av.post("/avatar/api/spout/main", json={"fps": 45}).json()["fps"] == 30        # (30 or 60)
    assert out.stopped == 1 and av.mod.SPOUT["main"].url.endswith("fps=30")                # a new frame rate: the page starts again
    st = av.get("/avatar/api/spout").json()
    assert st["available"] and st["overlays"]["main"]["enabled"] and "senders" in st
    assert st["engine"]["installed"] is False and st["engine"]["size_mb"] == 158          # the fast engine: a download the streamer asks for
    assert av.mod.SPOUT["main"].engine_url == f"http://127.0.0.1:{av.mod.PORT}/avatar/overlay?via=spout&audio=0"   # what it would show
    # the hidden page: frames go to the output; asked once for a whole frame; it is not an OBS source
    with av.websocket_connect("/avatar/ws/spout?overlay=main") as ws:
        ws.send_text(json.dumps({"type": "hello", "w": 1920, "h": 1080}))
        ws.send_bytes(b"HXS1....")
        assert json.loads(ws.receive_text()) == {"type": "full"}
    assert av.mod.SPOUT["main"].pushed == [(8, 1920, 1080)]
    page = renderers("main")
    page.via = "spout"
    assert av.get("/avatar/api/status").json()["by_overlay"]["main"] == 0 and av.get("/avatar/api/overlays").json()["overlays"][0]["sources"] == 0
    # another overlay is its own sender; deleting the overlay ends it
    _overlay(av, "guest")
    av.post("/avatar/api/spout/guest", json={"state": "toggle"})
    g = av.mod.SPOUT["guest"]
    assert g.name == "Hexcast Avatars - guest" and g.url.startswith(f"http://127.0.0.1:{av.mod.PORT}/avatar/overlay/guest?spout=1")
    av.post("/avatar/api/overlays/guest/delete")
    assert "guest" not in av.mod.SPOUT and "guest" not in av.mod.CONFIG["spout"]["overlays"] and g.stopped == 1
    assert av.post("/avatar/api/spout/main", json={"state": "off"}).json()["state"] == "off" and "main" not in av.mod.SPOUT
    with av.websocket_connect("/avatar/ws/spout?overlay=main") as ws:         # switched off: its page is turned away
        with pytest.raises(Exception):
            ws.receive_text()
    assert av.post("/avatar/api/spout", json={"browser": "C:/no/such/browser.exe"}).status_code == 400
    assert av.post("/avatar/api/spout/nowhere", json={"state": "on"}).status_code == 404


# ---------------------------------------------------------------- things thrown at an avatar (1.12)

def test_throw_settings_and_the_command(av):
    rock = av.post("/avatar/api/items/upload", files={"file": ("Rock.png", _png(40, 20), "image/png")}).json()["item"]["id"]
    duck = av.post("/avatar/api/items/upload", files={"file": ("Rubber Duck.png", _png(30, 30), "image/png")}).json()["item"]["id"]
    a = av.post("/avatar/api/avatars", json={"name": "main"}).json()["avatar"]
    assert a["throw"] == {"items": [], "size": 0.4, "force": 1.0, "speed": 1.0, "from": "sides", "at": "", "sound": "", "flinch": True}
    r = av.post("/avatar/api/avatars/main/throw", json={})
    assert r.status_code == 404 and "Throw tab" in r.json()["error"]                    # nothing picked, nothing sent
    assert av.post("/avatar/api/avatars/main/throw", json={"item": "nope"}).status_code == 404
    assert av.post("/avatar/api/avatars/main/throw", json={"item": rock, "from": "below"}).status_code == 400
    assert av.post("/avatar/api/avatars/main/throw", json={"items": rock}).status_code == 400
    assert av.post("/avatar/api/avatars/main/throw", json={"item": rock, "at": "nose"}).status_code == 404   # no model: no pin points

    with av.websocket_connect("/avatar/ws/render") as ws:
        ws.receive_json()
        r = av.post("/avatar/api/avatars/main/throw", json={"item": rock, "count": 500, "at": "Head", "sound": "bonk", "force": 9}).json()
        assert r["ok"] and r["items"] == [rock] and r["count"] == 60 and r["at"] == "head" and r["force"] == 3
        assert (r["size"], r["speed"], r["from"], r["sound"], r["flinch"], r["interval"]) == (0.4, 1.0, "sides", "bonk", True, 0.09)
        msg = ws.receive_json()
        assert msg["type"] == "cmd" and msg["cmd"] == "throw" and msg["id"] == r["id"] and msg["seed"] == r["seed"] > 0

    # the avatar's own settings are what a bare throw uses; a setting sent wins for that throw only
    a = av.post("/avatar/api/avatars/main", json={"throw": {"items": [duck, rock, "gone", duck], "size": 0.8, "from": "top", "sound": "squeak",
                                                            "at": "nose", "force": 2, "speed": 99, "flinch": False}}).json()["avatar"]
    assert a["throw"] == {"items": [duck, rock, "gone"], "size": 0.8, "force": 2.0, "speed": 4.0, "from": "top", "at": "nose",
                          "sound": "squeak", "flinch": False}
    r = av.post("/avatar/api/avatars/main/throw", json={"count": 3}).json()
    assert r["items"] == [duck, rock] and (r["size"], r["from"], r["sound"], r["force"], r["flinch"]) == (0.8, "top", "squeak", 2.0, False)
    assert r["at"] == ""                                                               # the saved pin point is not this model's: the head
    r = av.post("/avatar/api/avatars/main/throw", json={"sound": "", "size": 0.2, "interval": 0}).json()
    assert (r["sound"], r["size"], r["interval"], r["count"]) == ("", 0.2, 0.0, 1)
    assert av.get("/avatar/api/avatars/main").json()["avatar"]["throw"]["size"] == 0.8    # a throw saves nothing
    av.post("/avatar/api/avatars/main", json={"throw": {"size": 0.5}})                  # one setting: the others stay
    assert av.get("/avatar/api/avatars/main").json()["avatar"]["throw"]["items"] == [duck, rock, "gone"]
    av.post(f"/avatar/api/items/{duck}/delete")                                          # deleting an item takes it out of the throw
    assert av.get("/avatar/api/avatars/main").json()["avatar"]["throw"]["items"] == [rock, "gone"]
    assert "throw" in av.mod.COMMANDS and any("/throw" in line for line in av.get("/avatar/api").json()["routes"])


def test_a_throw_takes_pictures_that_are_not_in_the_item_library(av):
    """`things`: pictures by URL (what the Throw plugin sends) - no item of the library is needed."""
    av.post("/avatar/api/avatars", json={"name": "main"})
    with av.websocket_connect("/avatar/ws/render") as ws:
        ws.receive_json()
        r = av.post("/avatar/api/avatars/main/throw", json={"things": [{"url": "/throw/objects/pie.png?v=3"}, {"url": "/x/dance.GIF"}],
                                                            "count": 4}).json()
        assert r["ok"] and r["items"] == ["~0", "~1"] and r["count"] == 4
        assert r["things"] == {"~0": {"id": "~0", "kind": "image", "url": "/throw/objects/pie.png?v=3", "ok": True},
                               "~1": {"id": "~1", "kind": "gif", "url": "/x/dance.GIF", "ok": True}}
        assert ws.receive_json()["things"] == r["things"]
        assert "stay" not in r                                        # nothing of it splats
        r = av.post("/avatar/api/avatars/main/throw", json={"things": [
            {"url": "/a/tomato.png", "splat": True}, {"url": "/a/pie.png", "splat": True, "mark": "/throw/splats/pie.png?v=1"},
            {"url": "/a/brick.png", "mark": "/ignored.png"}], "stay": 40, "splat_sound": "squish"}).json()
        assert r["things"]["~0"] == {"id": "~0", "kind": "image", "url": "/a/tomato.png", "ok": True, "splat": True}
        assert r["things"]["~1"]["mark"] == "/throw/splats/pie.png?v=1" and "mark" not in r["things"]["~2"]
        assert r["stay"] == 40 and r["splat_sound"] == "squish"
        ws.receive_json()
        assert av.post("/avatar/api/avatars/main/throw", json={"clear": "marks"}).json()["clear"] == "marks"
        assert ws.receive_json()["clear"] == "marks"
        assert av.post("/avatar/api/avatars/main/throw", json={"clear": True}).json()["clear"] == "all"
        ws.receive_json()
        r = av.post("/avatar/api/avatars/main/throw", json={"things": [{"url": "/a/feather.png", "fall": 0.25}, {"url": "/a/b.png", "fall": 99}],
                                                            "mode": "drop", "seconds": 5, "count": 9}).json()
        assert (r["mode"], r["seconds"], r["count"]) == ("drop", 5, 9)          # let go over 5 s, each at its own pace
        assert r["things"]["~0"]["fall"] == 0.25 and r["things"]["~1"]["fall"] == 4
        assert "mode" not in av.post("/avatar/api/avatars/main/throw", json={"things": [{"url": "/a/b.png"}], "mode": "hail"}).json()
    assert av.post("/avatar/api/avatars/main/throw", json={"things": [{"url": "/a.png", "splat": True, "mark": "https://x/a.png"}]}).status_code == 400
    for bad in ([{"url": "https://example.com/a.png"}], [{"url": "//example.com/a.png"}], "pie.png", [{}]):
        assert av.post("/avatar/api/avatars/main/throw", json={"things": bad}).status_code == 400
    assert av.post("/avatar/api/avatars/main/throw", json={"things": []}).status_code == 404   # nothing: the Throw tab's own, and it has none


def test_a_hit_plays_the_throws_sound_once(av, monkeypatch):
    played = []

    def fake_task(coro):
        coro.close()
        played.append(1)

        class T:
            def add_done_callback(self, fn):
                pass
        return T()

    monkeypatch.setattr(av.mod.asyncio, "create_task", fake_task)
    av.mod._HITS_HEARD.clear()
    monkeypatch.setattr(av.mod, "_last_hit_sound", 0.0)
    clock = {"t": 5000.0}
    monkeypatch.setattr(av.mod.time, "time", lambda: clock["t"])
    hit = {"event": "throw_hit", "id": "t1", "n": 0, "sound": "bonk"}
    av.mod._hit_sound(hit)
    av.mod._hit_sound(hit)                                         # a second OBS source drawing the same overlay
    assert len(played) == 1
    av.mod._hit_sound({**hit, "n": 1})                              # the next thing, in the same instant: too soon
    assert len(played) == 1
    clock["t"] += 0.1
    av.mod._hit_sound({**hit, "n": 2})
    av.mod._hit_sound({**hit, "n": 3, "sound": ""})                 # a throw with no sound
    assert len(played) == 2


@pytest.fixture(scope="module")
def thrown():
    """avatar_engine.js under node (tests/avatar_engine_throw.js): a knock through a model's mappings, and a throw of three."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    r = subprocess.run([node, str(HERE / "avatar_engine_throw.js"), str(ROOT / "catalog" / "avatar" / "static" / "avatar_engine.js")],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_a_hit_knocks_the_head_and_it_comes_back(thrown):
    k, m = thrown["knock"], thrown["mirrored"]
    assert k["rest"] == {"x": 0, "eye": 1}
    assert 8 < k["far"] < 30 and -k["far"] * 0.7 < k["back"] < 0      # pushed the way the thing went, a smaller swing back
    assert abs(k["end"]) < 0.01 and k["left"] == 0                    # and still again
    assert k["eye"] < 0.2 and k["eyeEnd"] > 0.99                      # the flinch
    assert m["far"] == pytest.approx(-k["far"])                       # a mirrored avatar's parameters turn the other way


def test_a_hit_shows_on_top_of_an_idle_animation_that_moves_the_head(thrown):
    o = thrown["owned"]
    assert o["before"] == pytest.approx(6, abs=0.01)                  # the animation has the parameter
    assert 6 + 8 < o["far"] < 30 and o["low"] < 6                        # the knock on top of it, and the swing back
    assert o["after"] == pytest.approx(6, abs=0.05)                   # then the animation's value again
    assert o["peak"] <= 30 and abs(o["rest"] - 6) < 0.01                  # nothing piles up when the animation stops mid-hit


def test_a_throw_flies_in_hits_once_each_and_is_gone(thrown):
    t = thrown["throw"]
    assert t["made"] == 3 and t["nodes"] == 3 and t["items"] == 0 and t["gone"] is True
    assert [(e["event"], e["n"], e["id"], e["item"], e["sound"]) for e in t["events"]] == [("throw_hit", n, "t1", "rock", "bonk") for n in range(3)]
    assert t["events"][0]["after"] > 0.3 and t["events"][2]["after"] - t["events"][0]["after"] == pytest.approx(0.2, abs=0.06)
    assert t["knocks"] == 3 and all(x > 0.5 and down for x, down in t["dirs"])          # from the left: knocked to the right
    assert all(abs(x - 1000) < 40 and abs(y - 332) < 40 for x, y in t["hitAt"])         # at the head
    assert t["byUrl"] == 2 and t["urls"] == ["/throw/objects/pie.png"] * 2              # `things`: pictures by URL are thrown too
    s = t["splat"]
    assert s["hits"] == [[True, "squish"]] * 3 and s["knocks"] == 3 and s["shots"] == 0     # they hit, knock, and are gone (no bounce)
    assert s["marks"] == 3 and s["drawn"] == [True, True, True] and s["own"] == 1         # one drew its own mark picture
    assert all(abs(x - 1000) < 60 and abs(y - 332) < 80 for x, y in s["at"])              # on the head
    assert all(abs(x - 1300) < 60 and abs(y - 332) < 80 for x, y in s["moved"])           # and they go where the head goes
    assert s["after"] == 0 and s["gone"] is True                                          # `stay` seconds later they are off
    assert s["wiped"] == [2, 0] and s["cleared"] == [1, 0, 0]
    # a drop: feathers and bricks let go above the avatar land on its head and shoulders, each once, slide off and are gone
    d = thrown["drop"]
    assert d["made"] == 10 and d["landed"] >= 8 and d["once"] and d["gone"] and d["seconds"] < 25
    assert all(h == ["throw_hit", h[1], "bonk", False] for h in d["hits"]) and d["knocks"] and not d["flinch"]
    assert d["counts"][0] and d["counts"][1] and d["feather"] > 3 * d["brick"]        # a feather takes far longer to land
    assert d["nudge"]["brick"] > 5 * d["nudge"]["feather"]                            # and nudges far less
    assert d["deepest"] < 1 and d["inside"] == 0 and d["slid"]                        # never into the avatar: round it and off
    assert 320 < d["headTop"] < 400                                                   # (the head's top, near the bounds' top)
    # a thing by URL with a size and a sound of its own: twice as big as the other, and its own clip at the hit
    assert t["own"]["sizes"] == {"~0": 216, "~1": 108} and t["own"]["sounds"] == {"~0": "clonk", "~1": "bonk"}


# ---- macOS: no loopback taps, a microphone that was not allowed, VTube Studio inside its app ----

def _mac_capture(av, monkeypatch, sample):
    import types
    import numpy as np
    from hexcast_plugins.avatar import capture

    class Rec:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def record(self, numframes):
            time.sleep(0.004)
            return np.full((numframes, 1), sample, dtype="float32")

    mic = types.SimpleNamespace(name="MacBook Microphone", recorder=lambda **kw: Rec())
    sc = types.SimpleNamespace(all_microphones=lambda include_loopback=False: [mic],
                               all_speakers=lambda: [types.SimpleNamespace(name="MacBook Speakers")])
    for attr, val in (("_sc", sc), ("_sd", None), ("_np", np), ("AVAILABLE", True), ("MAC", True), ("MAC_SILENT_AFTER", 0.05)):
        monkeypatch.setattr(capture, attr, val)
    return capture


def test_a_mac_offers_recording_devices_only_and_says_why_a_speaker_cannot_be_recorded(av, monkeypatch):
    capture = _mac_capture(av, monkeypatch, 0.1)
    assert capture.devices() == [{"id": "input:MacBook Microphone", "label": "MacBook Microphone", "kind": "input"}]
    cap, got = _record_for(capture, "loopback:MacBook Speakers", 0.3)          # a config brought over from a Windows PC
    assert not got and "BlackHole" in cap.error
    monkeypatch.setattr(capture, "MAC", False)
    assert [d["kind"] for d in capture.devices()] == ["input", "loopback"]      # everywhere else the taps are still offered


def test_a_mac_microphone_that_only_gives_silence_says_where_to_allow_it(av, monkeypatch):
    capture = _mac_capture(av, monkeypatch, 0.0)
    cap, got = _record_for(capture, "input:MacBook Microphone", 0.4)
    assert got and cap.error == "" and cap.level == 0 and "Privacy & Security" in cap.hint
    st = capture.Captures()
    st.running["input:MacBook Microphone"] = cap
    assert "Microphone" in st.status()["input:MacBook Microphone"]["hint"]
    capture = _mac_capture(av, monkeypatch, 0.2)                                # sound is coming in: nothing to say
    cap, got = _record_for(capture, "input:MacBook Microphone", 0.4)
    assert got and cap.hint == "" and cap.level > 0.1


def test_vtube_studio_is_found_inside_its_app_on_a_mac(av, monkeypatch, tmp_path):
    from hexcast_plugins.avatar import library
    monkeypatch.setattr(library, "_steam_libraries", lambda: [tmp_path])
    assert library.vts_assets() is None
    mac = tmp_path / "steamapps" / "common" / "VTube Studio" / "VTube Studio.app" / "Contents" / "Resources" / "Data" / "StreamingAssets"
    (mac / "Live2DModels").mkdir(parents=True)
    assert library.vts_assets() == mac and library.vts_listing()["found"] is True
    win = tmp_path / "steamapps" / "common" / "VTube Studio" / "VTube Studio_Data" / "StreamingAssets"
    win.mkdir(parents=True)
    assert library.vts_assets() == win                                          # the Windows layout is still looked at first


# ---------------------------------------------------------------- hidden avatars let go of their model (1.18)

@pytest.fixture(scope="module")
def parked():
    """avatar_engine.js with a stage of fake avatars whose models load when the test says (tests/avatar_engine_park.js)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    r = subprocess.run([node, str(HERE / "avatar_engine_park.js"), str(ROOT / "catalog" / "avatar" / "static" / "avatar_engine.js")],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_an_overlay_loads_only_what_it_shows_or_keeps_ready(parked):
    # shown, kept ready, and a hidden parent that a shown avatar hangs from load; a plain hidden one does not
    assert parked["opened"]["started"] == ["child:m4", "parent:m2", "ready:m1", "shown:m1"]
    assert parked["opened"]["parked"] == ["hidden", "nowHidden"]          # (nowHidden: shown in its settings, hidden for now)
    assert parked["loaded"] == ["child", "parent", "ready", "shown"]


def test_a_parked_avatar_loads_before_it_fades_in(parked):
    w = parked["whileLoading"]
    assert w["started"] and w["loading"] and not w["parked"]
    assert w["alpha"] == 0 and w["motions"] == []                          # held invisible; the motion waits ...
    assert parked["afterLoad"] == {"loading": False, "motions": ["hidden:Wave"]}   # ... and plays once the model is there
    assert parked["fadedIn"] == 1


def test_hidden_avatars_are_let_go_of_a_minute_later(parked):
    assert parked["after59s"] == {"shown": False, "hidden": False}
    a = parked["after62s"]
    assert a["shown"] and a["hidden"] and a["modelGone"] and a["shownModel"] is None
    assert parked["unloaded1"] == ["tex:m3"]                               # m1 stays: `ready` (kept ready) shows the same model
    assert parked["parentParked"] and parked["unloaded2"] == ["tex:m2", "tex:m3"]   # nothing shown hangs from it any more
    assert parked["unloaded3"] == ["tex:m1", "tex:m2", "tex:m3"]          # keep ready off: the last hold on m1 goes
    assert parked["reloads"] == ["shown:m1"]                                # shown again: loaded again


def test_a_picture_is_unloaded_only_when_nothing_holds_it(parked):
    assert parked["heldOnce"] is False and parked["heldAgainInTime"] is False and parked["finallyGone"] is True


def test_a_parked_pngtuber_keeps_its_state_and_what_it_was_told(parked):
    assert parked["pngQueued"] == {"queue": 2, "exprs": []}                # waits for the pictures ...
    assert parked["pngAfterLoad"] == {"state": "happy", "picture": "shrug", "queue": 0}   # ... and is shown with them
    assert parked["pngParked"] == {"parked": True, "png": None, "keep": ["angry", "shrug"]}
    assert parked["pngBack"] == {"state": "angry", "picture": "shrug"}      # back from parking as it was


def test_keep_ready_is_saved_and_the_overlay_reports_its_memory(av, renderers):
    a = _avatar(av, "main")
    assert a["keep_loaded"] is False
    r = av.post("/avatar/api/avatars/main", json={"keep_loaded": True})
    assert r.status_code == 200 and r.json()["avatar"]["keep_loaded"] is True
    assert av.get("/avatar/api/avatars").json()["avatars"][0]["keep_loaded"] is True
    assert av.mod.norm_avatar({"name": "x"})["keep_loaded"] is False         # (an avatar from before the setting)
    c = renderers()
    per = {"main": {"ms": 1.2, "visible": False, "loaded": False, "parked": True, "mb": 0}}
    asyncio.run(av.mod.on_render_message(c, {"type": "stats", "fps": 60, "frame_ms": 1.5, "avatars": per, "mb": 412.5, "w": 1920, "h": 1080}))
    assert c.stats["mb"] == 412.5 and c.stats["avatars"] == per


def test_the_update_rate_is_the_one_asked_for():
    """An avatar with an update rate of its own, on a 144 Hz screen (tests/avatar_engine_rate.js)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    r = subprocess.run([node, str(HERE / "avatar_engine_rate.js"), str(ROOT / "catalog" / "avatar" / "static" / "avatar_engine.js")],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    rates = json.loads(r.stdout)
    for asked in (20, 30, 60):
        assert abs(rates[str(asked)]["hz"] - asked) <= 1                  # (30 came out as 25)
        assert abs(rates[str(asked)]["time"] - 1) < 0.02                  # the steps still add up to real time


def test_the_stats_say_how_fast_a_procedural_avatar_is_drawn(av):
    av.post("/avatar/api/avatars", json={"name": "main"}).raise_for_status()
    with av.websocket_connect("/avatar/ws/render?role=obs") as ws:
        ws.receive_json()
        ws.send_json({"type": "stats", "fps": 60, "frame_ms": 0.5, "browser": "firefox",
                      "avatars": {"main": {"ms": 0, "visible": True, "drawn": 4, "draw_ms": 287.0, "wanted": 30}}})
        for _ in range(50):
            stats = av.get("/avatar/api/status").json()["stats"]
            if stats:
                break
        assert stats[0]["browser"] == "firefox" and stats[0]["avatars"]["main"]["drawn"] == 4
