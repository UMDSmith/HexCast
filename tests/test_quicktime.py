"""QuickTime files on the soundboard: .mov/.qt and .aiff/.aif/.caf are converted in place."""

import importlib
import json
import shutil
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from conftest import _SESSION
from hexcast_core import quicktime

FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg is not installed")


def unique(dir_, name):
    p = dir_ / name
    assert not p.exists()
    return p


def make(path, *args):
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args, str(path)], capture_output=True, timeout=120)
    assert r.returncode == 0, r.stderr.decode(errors="replace")
    return path


PICTURE = ["-f", "lavfi", "-i", "testsrc=d=1:s=64x48:r=10"]
TONE = ["-f", "lavfi", "-i", "sine=d=1"]


def streams(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name:stream_tags=alpha_mode",
                        "-of", "json", str(path)], capture_output=True, text=True, timeout=30)
    return json.loads(r.stdout)["streams"]


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(quicktime, "SETTLE_SECONDS", 0.05)
    monkeypatch.setattr(quicktime, "UNLINK_TRIES", 2)
    monkeypatch.setattr(quicktime, "UNLINK_WAIT", 0.05)


# ---- the plan: what each kind of file becomes (no ffmpeg needed) -------------------------

def info(vcodec=None, pix="yuv420p", acodec=None, **more):
    return {"duration": 1.0,
            "video": {"index": 0, "codec_name": vcodec, "pix_fmt": pix, **more} if vcodec else None,
            "audio": {"index": 1, "codec_name": acodec} if acodec else None}


def test_h264_is_only_rewrapped():
    suffix, args, _ = quicktime.plan(info("h264", acodec="aac"), ".mov")
    assert suffix == ".mp4"
    assert args[args.index("-c:v") + 1] == "copy" and args[args.index("-c:a") + 1] == "copy"


def test_h264_with_uncompressed_sound_keeps_the_picture_and_encodes_the_sound():
    _, args, _ = quicktime.plan(info("h264", acodec="pcm_s16le"), ".mov")
    assert args[args.index("-c:v") + 1] == "copy" and args[args.index("-c:a") + 1] == "aac"


def test_other_codecs_and_10_bit_h264_are_reencoded():
    for i in (info("hevc"), info("prores", pix="yuv422p10le"), info("h264", pix="yuv422p10le")):
        suffix, args, _ = quicktime.plan(i, ".mov")
        assert suffix == ".mp4" and args[args.index("-c:v") + 1] == "libx264" and "-c:a" not in args


def test_transparency_goes_to_webm():
    for pix in ("yuva444p10le", "argb", "rgba", "gbrap"):
        suffix, args, _ = quicktime.plan(info("prores", pix=pix, acodec="pcm_s16le"), ".mov")
        assert suffix == ".webm" and "yuva420p" in args and "libopus" in args
    assert not quicktime.has_alpha("yuv444p10le") and not quicktime.has_alpha(None)


def test_sound_files_become_flac_and_a_soundless_or_pictureless_file_is_left_alone():
    assert quicktime.plan(info(acodec="pcm_s16be"), ".aiff")[0] == ".flac"
    assert quicktime.plan(info(), ".caf") is None
    assert quicktime.plan(info(acodec="aac"), ".mov") is None


# ---- real conversions --------------------------------------------------------------------

@needs_ffmpeg
def test_h264_mov_becomes_mp4_with_its_settings(tmp_path):
    src = make(tmp_path / "clip.mov", *PICTURE, *TONE, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le")
    (tmp_path / "clip.json").write_text('{"x": 10}', encoding="utf-8")
    out = quicktime.convert(src, unique)
    assert out == tmp_path / "clip.mp4" and out.exists() and not src.exists()
    assert sorted(s["codec_name"] for s in streams(out)) == ["aac", "h264"]
    assert json.loads((tmp_path / "clip.json").read_text(encoding="utf-8")) == {"x": 10}


@needs_ffmpeg
def test_prores_mov_is_reencoded_to_h264(tmp_path):
    src = make(tmp_path / "pro.mov", *PICTURE, "-c:v", "prores_ks", "-profile:v", "2")
    out = quicktime.convert(src, unique)
    assert out.suffix == ".mp4" and [s["codec_name"] for s in streams(out)] == ["h264"]


def test_a_transparent_clip_is_kept_light_to_play():
    def vf(**more):
        args = quicktime.plan(info("prores", pix="yuva444p10le", **more), ".mov")[1]
        return args[args.index("-vf") + 1]

    assert vf(avg_frame_rate="60/1").startswith("fps=30,")                  # 60 a second: every other frame
    assert vf(avg_frame_rate="47123/1000").startswith("fps=30,")            # an uneven rate: 30, evenly spaced
    assert vf(avg_frame_rate="24000/1001").startswith("fps=24000/1001,")    # a slower clip keeps its own rate
    assert vf(avg_frame_rate="30000/1001").startswith("fps=30000/1001,")
    assert vf().startswith("fps=30,") and vf(avg_frame_rate="0/0").startswith("fps=30,")     # the file does not say
    assert "min(iw,1920)" in vf() and "min(ih,1080)" in vf() and "force_original_aspect_ratio=decrease" in vf()
    # a clip that is not see-through is decoded by the graphics chip: left at its own rate and size
    args = quicktime.plan(info("prores", pix="yuv422p10le", avg_frame_rate="60/1"), ".mov")[1]
    assert "fps=" not in args[args.index("-vf") + 1]


def shape(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                        "stream=width,height,avg_frame_rate,r_frame_rate,nb_read_frames", "-of", "json", str(path)],
                       capture_output=True, text=True, timeout=120)
    s = json.loads(r.stdout)["streams"][0]
    return s["width"], s["height"], s["avg_frame_rate"], s["r_frame_rate"], int(s["nb_read_frames"])


@needs_ffmpeg
def test_a_big_fast_transparent_mov_comes_out_at_30_a_second_and_fits_the_stage(tmp_path):
    src = make(tmp_path / "emote.mov", "-f", "lavfi", "-i", "color=c=red@0.3:s=2560x1440:d=1:r=60,format=yuva444p10le",
               "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le")
    out = quicktime.convert(src, unique)
    assert out == tmp_path / "emote.webm"
    assert shape(out) == (1920, 1080, "30/1", "30/1", 30)
    assert (streams(out)[0].get("tags") or {}).get("alpha_mode") == "1"      # still see-through
    # a wide strip keeps its shape; a small slow one is left as it is
    src = make(tmp_path / "strip.mov", "-f", "lavfi", "-i", "color=c=red@0.3:s=3840x480:d=1:r=24,format=yuva444p10le",
               "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le")
    assert shape(quicktime.convert(src, unique)) == (1920, 240, "24/1", "24/1", 24)
    src = make(tmp_path / "small.mov", "-f", "lavfi", "-i", "color=c=red@0.3:s=301x201:d=1:r=12,format=yuva444p10le",
               "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le")
    assert shape(quicktime.convert(src, unique)) == (300, 200, "12/1", "12/1", 12)


@needs_ffmpeg
def test_transparent_mov_becomes_webm_that_is_still_transparent(tmp_path):
    src = make(tmp_path / "ghost.mov", "-f", "lavfi", "-i", "color=c=red@0.3:s=64x48:d=1:r=10,format=yuva444p10le",
               "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le")
    out = quicktime.convert(src, unique)
    assert out == tmp_path / "ghost.webm" and not src.exists()
    video = streams(out)[0]
    assert video["codec_name"] == "vp9" and (video.get("tags") or {}).get("alpha_mode") == "1"


@needs_ffmpeg
def test_aiff_becomes_flac(tmp_path):
    src = make(tmp_path / "horn.aiff", *TONE)
    out = quicktime.convert(src, unique)
    assert out == tmp_path / "horn.flac" and streams(out)[0]["codec_name"] == "flac" and not src.exists()


@needs_ffmpeg
def test_a_broken_file_is_kept_and_not_tried_again_until_it_changes(tmp_path):
    bad = tmp_path / "broken.mov"
    bad.write_bytes(b"not a movie at all" * 50)
    done = []
    conv = quicktime.Converter(unique, on_done=lambda: done.append(1))
    assert conv.offer(bad) and conv.wait(30)
    assert bad.exists() and not done and not list(tmp_path.glob("*.mp4"))
    assert not conv.offer(bad)                    # unchanged: no second attempt
    bad.write_bytes(b"still not a movie" * 80)
    assert conv.offer(bad) and conv.wait(30)      # changed: tried again
    assert not conv.offer(tmp_path / "song.mp3")  # not a QuickTime file


@needs_ffmpeg
def test_a_half_written_copy_never_replaces_the_original(tmp_path, monkeypatch):
    src = make(tmp_path / "long.mov", *PICTURE, "-c:v", "libx264", "-pix_fmt", "yuv420p")
    real = quicktime.probe
    monkeypatch.setattr(quicktime, "probe", lambda p: {**real(p), "duration": 0.2} if p.suffix == ".mp4" else real(p))
    assert quicktime.convert(src, unique) is None
    assert src.exists() and not (tmp_path / "long.mp4").exists()


# ---- through the soundboard --------------------------------------------------------------

@pytest.fixture(scope="module")
def hexcast():
    for d in ("plugins", "config", "media"):
        (_SESSION / d).mkdir(exist_ok=True)
    sys.modules.pop("hexcast", None)
    mod = importlib.import_module("hexcast")
    yield mod
    for name in [n for n in sys.modules if n == "hexcast" or n == "hexcast_plugins" or n.startswith("hexcast_plugins.")]:
        del sys.modules[name]


def test_quicktime_types_are_accepted(hexcast):
    for ext in (".mov", ".qt"):
        assert hexcast.kind_for_ext(ext) == "video"
    for ext in (".aiff", ".aif", ".caf", ".AIFF"):
        assert hexcast.kind_for_ext(ext) == "audio"


@needs_ffmpeg
def test_an_uploaded_mov_is_listed_at_once_and_ends_up_as_mp4_under_the_same_name(hexcast):
    with TestClient(hexcast.app) as client:
        src = make(_SESSION / "upload_me.mov", *PICTURE, *TONE, "-c:v", "mpeg4", "-c:a", "pcm_s16le")
        up = client.post("/upload", files={"file": ("party.mov", src.read_bytes(), "video/quicktime")})
        assert up.status_code == 200 and up.json()["kind"] == "video"
        hexcast.reindex()
        assert hexcast.qt_converter.wait(60)
        hexcast.reindex()
        video = client.get("/api/list").json()["video"]
        assert "party" in video
        assert (hexcast.VIDEO_DIR / "party.mp4").exists() and not (hexcast.VIDEO_DIR / "party.mov").exists()
        assert client.get("/api/play/party").json()["ok"]


@needs_ffmpeg
def test_a_dropped_aiff_becomes_a_playable_flac(hexcast):
    with TestClient(hexcast.app) as client:
        make(hexcast.AUDIO_DIR / "drop.aiff", *TONE)
        hexcast.reindex()
        assert hexcast.qt_converter.wait(60)
        hexcast.reindex()
        assert (hexcast.AUDIO_DIR / "drop.flac").exists() and not (hexcast.AUDIO_DIR / "drop.aiff").exists()
        assert "drop" in client.get("/api/list").json()["audio"]
