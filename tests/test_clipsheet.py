"""The Soundboard's settings sheet: writing the CSV, and reading back what a spreadsheet program made of it."""

import pytest

from hexcast_core import clipsheet


def test_the_sheet_has_a_row_per_clip_and_only_the_cells_that_apply():
    text = clipsheet.to_csv([
        {"kind": "audio", "file": "air, horn.mp3", "duration": 1.25, "volume": 0.5, "start": 0.0, "end": None, "cooldown_ms": 0,
         "x": 50.0, "y": 50.0, "scale": 3.0},
        {"kind": "video", "file": "wow.mp4", "duration": 4, "has_audio": True, "x": 12.5, "y": 80.0, "scale": 0.56, "volume": 1.0,
         "start": 1.0, "end": 3.5, "cooldown_ms": 2000, "chroma": {"color": "#00ff00", "tolerance": 0.3},
         "attach": {"avatar": "hex", "anchor": "head top", "x": 50.0, "y": 20.0, "dx": 0.0, "dy": -40.0, "scale": 1.0,
                    "rotation": 0.0, "layer": "front", "follow_angle": True, "mirror": False}},
    ])
    lines = text.split("\r\n")
    assert lines[0].split(",") == list(clipsheet.COLUMNS)
    assert lines[1] == 'audio,"air, horn.mp3",1.25,yes,,,,0.5,0,,0,,,,,,,,,,,,,'
    assert lines[2] == "video,wow.mp4,4,yes,12.5,80,0.56,1,1,3.5,2000,#00ff00,0.3,hex,head top,50,20,0,-40,1,0,front,yes,no"


def test_what_was_written_reads_back_the_same():
    clip = {"kind": "video", "file": "wow.mp4", "has_audio": True, "x": 12.5, "y": 80.0, "scale": 0.56, "volume": 0.7,
            "start": 1.0, "end": 3.5, "cooldown_ms": 2000, "chroma": {"color": "#00ff00", "tolerance": 0.3},
            "attach": {"avatar": "hex", "anchor": "head top", "x": 50.0, "y": 20.0, "dx": 0.0, "dy": -40.0, "scale": 1.0,
                       "rotation": 0.0, "layer": "front", "follow_angle": True, "mirror": False}}
    rows, problems = clipsheet.parse(clipsheet.to_csv([clip]))
    assert problems == [] and len(rows) == 1
    got = rows[0]
    assert (got["line"], got["kind"], got["file"]) == (2, "video", "wow.mp4")
    assert got["set"] == {k: clip[k] for k in ("x", "y", "scale", "volume", "start", "end", "cooldown_ms", "chroma", "attach")}


def test_reading_forgives_what_spreadsheet_programs_do():
    text = ("﻿sep=;\r\n"
            "Kind;File;Volume;Chroma Color;chroma_tolerance;notes\r\n"
            "audio;a.mp3;0,25;;;mine\r\n"
            "\r\n"
            "video;b.mp4;80%;00FF00;40;\r\n"
            "audio;c.mp3;150;;;\r\n")
    rows, problems = clipsheet.parse(text)
    assert problems == []
    assert [(r["line"], r["file"]) for r in rows] == [(3, "a.mp3"), (5, "b.mp4"), (6, "c.mp3")]
    assert rows[0]["set"] == {"volume": 0.25, "chroma": None}
    assert rows[1]["set"] == {"volume": 0.8, "chroma": {"color": "#00ff00", "tolerance": 0.4}}
    assert rows[2]["set"]["volume"] == 1.0                      # 150% is as loud as it goes
    tabs, _ = clipsheet.parse("file\tx\ty\nb.mp4\t-500\t\n")
    assert tabs[0]["set"] == {"x": -100.0, "y": None} and tabs[0]["kind"] == ""


def test_a_bad_row_is_reported_and_the_others_are_kept():
    rows, problems = clipsheet.parse("kind,file,volume,chroma_color,lock_avatar,lock_dx\n"
                                     "audio,ok.mp3,0.5,,,\n"
                                     "audio,,0.5,,,\n"
                                     "music,x.mp3,0.5,,,\n"
                                     "audio,y.mp3,loud,,,\n"
                                     "video,z.mp4,,green,,\n"
                                     "video,w.mp4,,,hex,left\n"
                                     "video,v.mp4,,OFF,None,\n")
    assert [r["file"] for r in rows] == ["ok.mp3", "v.mp4"]
    assert rows[1]["set"] == {"volume": None, "chroma": None, "attach": None}
    assert [(p["line"], p["file"]) for p in problems] == [(3, ""), (4, "x.mp3"), (5, "y.mp3"), (6, "z.mp4"), (7, "w.mp4")]
    assert "not a number" in problems[2]["why"] and "colour" in problems[3]["why"] and "lock_dx" in problems[4]["why"]


@pytest.mark.parametrize("text", ["", "\n\n", "hello\nworld\n", "file,colour\na,b\n", "kind,volume\naudio,1\n"])
def test_a_file_that_is_not_a_sheet_is_refused(text):
    with pytest.raises(clipsheet.SheetError):
        clipsheet.parse(text)


def test_bytes_from_excel_are_decoded():
    assert clipsheet.decode("file,x\ncafé.mp4,1\n".encode("utf-8-sig")).startswith("file,x\ncafé")
    assert "café" in clipsheet.decode("file,x\ncafé.mp4,1\n".encode("cp1252"))
    assert "café" in clipsheet.decode("file,x\ncafé.mp4,1\n".encode("utf-16"))
