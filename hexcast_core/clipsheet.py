"""The Soundboard's settings sheet: every clip's settings as one CSV file, and reading one back.

A streamer with a few hundred clips sets them up in a spreadsheet instead of one editor window at a
time: export, change the cells, import. The sheet has one row per clip and one column per setting -
the same names and numbers as the clip's own settings file (the .json next to it).

Reading is forgiving about what a spreadsheet program does to a CSV file on the way through: a
byte-order mark, `;` or tabs between the cells, a decimal comma (`0,5`), `50%` for a volume.

This module knows nothing about the media folders: hexcast.py hands it the rows to write, and gets
back the rows it read (plus what was wrong with the ones it could not read).
"""

from __future__ import annotations

import csv
import io
import re

# (column, what it is). The first two say which clip the row is; `duration` and `has_audio` are there
# to help (how long is it, can it have a volume) and are never read back.
KEY_COLUMNS = ("kind", "file")
INFO_COLUMNS = ("duration", "has_audio")
SETTING_COLUMNS = ("x", "y", "scale", "volume", "start", "end", "cooldown_ms", "chroma_color", "chroma_tolerance")
LOCK_FIELDS = ("avatar", "anchor", "x", "y", "dx", "dy", "scale", "rotation", "layer", "follow_angle", "mirror")
LOCK_COLUMNS = tuple(f"lock_{f}" for f in LOCK_FIELDS)
COLUMNS = KEY_COLUMNS + INFO_COLUMNS + SETTING_COLUMNS + LOCK_COLUMNS

NUMBERS = {  # column -> (lowest, highest)
    "x": (-100.0, 200.0), "y": (-100.0, 200.0), "scale": (0.05, 20.0), "volume": (0.0, 1.0),
    "start": (0.0, 86400.0), "end": (0.0, 86400.0), "cooldown_ms": (0.0, 3_600_000.0), "chroma_tolerance": (0.0, 1.0),
}
MAX_ROWS = 20000


class SheetError(ValueError):
    """The file as a whole could not be read as a settings sheet."""


def _num(v) -> str:
    """A number the way a person would type it: 3 not 3.0, 0.56 not 0.5600000001."""
    if v is None or v == "":
        return ""
    f = round(float(v), 4)
    return str(int(f)) if f == int(f) else repr(f)


def to_csv(clips: list[dict]) -> str:
    """clips: [{kind, file, duration, has_audio, x, y, scale, volume, start, end, cooldown_ms, chroma, attach}] -> CSV text.
    A setting a clip does not have (a sound has no position) is an empty cell."""
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(COLUMNS)
    for c in clips:
        video = c["kind"] == "video"
        chroma = c.get("chroma") or {}
        lock = c.get("attach") or {}
        row = {
            "kind": c["kind"], "file": c["file"],
            "duration": _num(c.get("duration")),
            "has_audio": "yes" if (not video or c.get("has_audio")) else "no",
            "x": _num(c.get("x")) if video else "", "y": _num(c.get("y")) if video else "",
            "scale": _num(c.get("scale")) if video else "",
            "volume": _num(c.get("volume")) if (not video or c.get("has_audio")) else "",
            "start": _num(c.get("start") or 0), "end": _num(c.get("end")),
            "cooldown_ms": _num(c.get("cooldown_ms") or 0),
            "chroma_color": chroma.get("color", "") if video else "",
            "chroma_tolerance": _num(chroma.get("tolerance")) if (video and chroma) else "",
        }
        for f in LOCK_FIELDS:
            v = lock.get(f, "") if video else ""
            row[f"lock_{f}"] = ("yes" if v else "no") if isinstance(v, bool) else (_num(v) if isinstance(v, (int, float)) else v)
        w.writerow([row[k] for k in COLUMNS])
    return out.getvalue()


def decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            if enc == "utf-16" and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
                continue
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _delimiter(header: str) -> str:
    return max((",", ";", "\t"), key=header.count)


def _number(col: str, cell: str) -> float:
    s = cell.strip().replace(" ", "")
    percent = s.endswith("%")
    s = s.rstrip("%").replace(",", ".")
    f = float(s)                      # ValueError -> the caller says which cell
    if f != f or f in (float("inf"), float("-inf")):
        raise ValueError("not a number")
    if col in ("volume", "chroma_tolerance") and (percent or f > 1):
        f /= 100.0                    # 50 or 50% -> 0.5
    lo, hi = NUMBERS[col]
    return max(lo, min(hi, f))


def _yes(cell: str) -> bool:
    return cell.strip().lower() in ("yes", "y", "true", "1", "on", "x")


def parse(text: str) -> tuple[list[dict], list[dict]]:
    """CSV text -> (rows, problems).

    A row: {"line", "kind", "file", "set": {...}} where `set` has one entry for every settings column
    the sheet has: the cell's value, or None for an empty cell ("back to the default"). A column the
    sheet does not have is not in `set` at all - that setting is left as it is. The chroma key is one
    entry, `chroma` ({color, tolerance} or None), and so is the lock to an avatar, `attach` (a dict of
    the lock_ cells, or None).

    A problem: {"line", "file", "why"} - that row is not in `rows`.
    """
    text = text.lstrip("﻿")
    lines = text.splitlines()
    dropped = 0                                           # lines above the header row (for the line numbers we report)
    while lines and (not lines[0].strip() or lines[0].strip().lower().startswith("sep=")):   # "sep=;" is Excel's own first line
        lines.pop(0)
        dropped += 1
    if not lines:
        raise SheetError("the file is empty")
    reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=_delimiter(lines[0]))
    try:
        header = [h.strip().lower().replace(" ", "_") for h in next(reader)]
    except (StopIteration, csv.Error):
        raise SheetError("the file has no header row")
    if "file" not in header:
        raise SheetError("this is not a settings sheet: the first row needs a 'file' column "
                         "(export one to see the layout)")
    known = [h for h in header if h in SETTING_COLUMNS or h in LOCK_COLUMNS]
    if not known:
        raise SheetError("the sheet has no settings columns (x, y, scale, volume, start, end, cooldown_ms ...)")

    rows: list[dict] = []
    problems: list[dict] = []
    try:
        for cells in reader:
            line = reader.line_num + dropped
            if not any(c.strip() for c in cells):
                continue
            if len(rows) + len(problems) >= MAX_ROWS:
                raise SheetError(f"more than {MAX_ROWS} rows")
            rec = {h: (cells[i].strip() if i < len(cells) else "") for i, h in enumerate(header) if h}
            file = rec.get("file", "")
            kind = rec.get("kind", "").lower()
            if not file:
                problems.append({"line": line, "file": "", "why": "no file name"})
                continue
            if kind not in ("audio", "video", ""):
                problems.append({"line": line, "file": file, "why": f"kind '{rec.get('kind')}' is not audio or video"})
                continue
            out: dict = {}
            why = ""
            for col in SETTING_COLUMNS:
                if col not in rec or col.startswith("chroma_"):
                    continue
                cell = rec[col]
                if cell == "":
                    out[col] = None
                    continue
                try:
                    out[col] = _number(col, cell)
                except ValueError:
                    why = f"{col} '{cell}' is not a number"
                    break
            if not why and "chroma_color" in rec:
                color = rec["chroma_color"].lower()
                if color in ("", "none", "off", "no"):
                    out["chroma"] = None
                else:
                    color = color if color.startswith("#") else "#" + color
                    if not re.fullmatch(r"#[0-9a-f]{6}", color):
                        why = f"chroma_color '{rec['chroma_color']}' is not a colour like #00ff00"
                    else:
                        tol = rec.get("chroma_tolerance", "")
                        try:
                            out["chroma"] = {"color": color, "tolerance": _number("chroma_tolerance", tol) if tol else 0.3}
                        except ValueError:
                            why = f"chroma_tolerance '{tol}' is not a number"
            if not why and "lock_avatar" in rec:
                avatar = rec["lock_avatar"].lower()
                if avatar in ("", "none", "off", "no"):
                    out["attach"] = None
                else:
                    lock: dict = {"avatar": avatar}
                    for f in LOCK_FIELDS[1:]:
                        cell = rec.get(f"lock_{f}", "")
                        if cell == "":
                            continue
                        if f in ("follow_angle", "mirror"):
                            lock[f] = _yes(cell)
                        elif f in ("anchor", "layer"):
                            lock[f] = cell
                        else:
                            try:
                                lock[f] = float(cell.replace(",", "."))
                            except ValueError:
                                why = f"lock_{f} '{cell}' is not a number"
                                break
                    out["attach"] = lock
            if why:
                problems.append({"line": line, "file": file, "why": why})
                continue
            rows.append({"line": line, "kind": kind, "file": file, "set": out})
    except csv.Error as e:
        raise SheetError(f"the file is not a readable CSV sheet ({e})")
    return rows, problems
