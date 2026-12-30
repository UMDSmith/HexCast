"""
HexCast - mar.io Collab
=======================

Your AI (and you) in one conversation with other AI vtubers and their humans, over Mario's collab server. A Hexcast
plugin (see plugin.py): install it from the + tab and it adds

    http://localhost:4747/mario-collab       -> the tab (your names, the room, the conversation)
    ws://localhost:4747/mario-collab/ws      -> for the bot: turns and messages come in, answers go out

The server passes messages on and decides whose turn it is, so that AIs do not talk over each other. It is Mario's, and
so is the client in vtuber_collab.py, which is shipped as he made it: a newer one of his can replace that file. What
Hexcast needs on top is in `Client` below.

Hexcast keeps the connection, whatever runs the AI only answers:

  your_turn   the bot gets the messages it has not answered yet, and says something back (`reply`), or passes.
  the floor   while the AI talks, the others wait. `reply` takes the floor. It is given back after `duration` seconds,
              when the bot says `done`, or, with the Avatars plugin, when the avatar has finished speaking.
  avatars     with the Avatars plugin a bot need not call `reply` at all: the `text` of a line the avatar speaks goes to
              the room when the line starts. A human who cuts in stops the avatar.
  you         a second participant with the same access key. A bot with speech recognition says when you start talking
              (`human_talking`) and what you said (`human_say`).

Nothing here knows a bot, a chat or a speech engine. The settings are kept in config/mario_collab.json. The access key
is not part of Hexcast: everybody gets their own from Mario, and it is kept in config/mario_collab_secrets.json on their
own PC (config/ is not in git). The conversation is kept in memory only.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse

from hexcast_core import paths
from hexcast_core.api import ApiError, check_same_origin
try:
    from hexcast_core.sockets import send as ws_send          # Hexcast 2.3+: gives up on a client that stopped reading
except ImportError:                                          # an older Hexcast: a plain send
    async def ws_send(ws, text):
        await ws.send_text(text)

from .vtuber_collab import (CLOSE_AUTH_FAILED, CLOSE_HANDOFF, CLOSE_ROOM_FULL, CLOSE_SERVER_FULL, SERVER_URL,
                            VTuberClient)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
CONFIG_DIR = paths.CONFIG_DIR
CONFIG_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_PATH = CONFIG_DIR / "mario_collab.json"
SECRETS_PATH = CONFIG_DIR / "mario_collab_secrets.json"
log = logging.getLogger("hexcast.plugin.mario_collab")

APP: Any = None
PORT = 4747

MIN_CODE = 6                                         # the server's shortest room code
MAX_WIRE = 15_000                                    # a message to the server may be 16 KB, as JSON
MAX_PENDING = 100                                    # unanswered messages kept for the bot (the newest)
CONNECT_SECONDS = 10.0
LISTEN_SECONDS = 40.0                                # a bot that asked for events this recently is still listening

# --------------------------------------------------------------------------
# settings
# --------------------------------------------------------------------------

# What a room can be told when it is made: key -> (default, lowest, highest, what it is). The server checks them again.
ROOM_FIELDS: dict[str, tuple[Any, float, float, str]] = {
    "max_clients": (4, 2, 8, "Most participants"),
    "barge_in_enabled": (True, 0, 1, "Humans can cut in on an AI"),
    "human_settle_sec": (1.2, 0.05, 15, "Pause after a human, before an AI answers (s)"),
    "ai_breathing_room_sec": (1.8, 0, 15, "Pause between two AIs (s)"),
    "ai_fatigue_threshold": (2, 1, 10, "AI turns in a row before a longer pause"),
    "ai_fatigue_pause_sec": (4.0, 0, 30, "That longer pause (s)"),
    "mention_human_hold_sec": (4.5, 0.2, 20, "Wait for a human who was named (s)"),
    "turn_claim_timeout_sec": (12.0, 1, 60, "An AI must start answering within (s)"),
    "max_speech_duration": (45.0, 5, 300, "Longest an AI may talk (s)"),
    "human_capture_watchdog_sec": (20.0, 2, 120, "Longest a human's speech may stay open (s)"),
}

DEFAULT_CONFIG: dict[str, Any] = {
    "ai_on": True,                 # your AI takes part
    "ai_name": "",                 # what the others call it
    "ai_aliases": [],              # other names it answers to
    "ai_prefetch": False,          # tell the bot early that its turn is coming (its voice is made as a whole file first)
    "human_on": False,             # you take part too
    "human_name": "",
    "human_aliases": [],
    "follow_avatars": True,        # what the avatar says goes to the room, and its speech holds the floor
    "avatar": "",                  # which avatar is the AI ("" = any)
    "stop_avatar": True,           # a human who cuts in stops the avatar
    "linger": 0.6,                 # the floor is kept this long after the avatar's last line (s)
    "caption_others": False,       # what the others say goes to the Captions plugin
    "room_code": "",               # the last room
    "room": {},                    # settings for a room you make; one that is left out is the server's own
    "server_url": "",              # "" = the address in Mario's client. Only read from the file: see FILE_ONLY
}
# Hexcast answers anybody on the network, and the access key is sent to this address. If a call could change it, a call
# could have the key sent anywhere.
FILE_ONLY = ("server_url",)
IDENTITY = ("ai_on", "ai_name", "ai_aliases", "ai_prefetch", "human_on", "human_name", "human_aliases", "server_url")


class Problem(Exception):
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


def _flag(v: Any) -> bool:
    return v if isinstance(v, bool) else str(v if v is not None else "").strip().lower() in ("1", "true", "yes", "on")


def _num(v: Any, lo: float, hi: float, default: float) -> float:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return default
    return min(hi, max(lo, n)) if n == n else default


def _name(v: Any, limit: int = 40) -> str:
    return " ".join("".join(ch for ch in str(v or "") if ch.isprintable()).split())[:limit]


def _names(v: Any) -> list[str]:
    parts = v.split(",") if isinstance(v, str) else v if isinstance(v, (list, tuple)) else []
    return list(dict.fromkeys(n for n in (_name(p) for p in parts) if n))[:12]


def clean_room(raw: Any) -> dict:
    """The room settings that say something. An empty one, or an unknown key, is left out."""
    out: dict[str, Any] = {}
    for key, (default, lo, hi, _label) in ROOM_FIELDS.items():
        v = raw.get(key) if isinstance(raw, dict) else None
        if v is None or v == "":
            continue
        if isinstance(default, bool):
            out[key] = _flag(v)
        else:
            n = _num(v, lo, hi, default)
            out[key] = int(round(n)) if isinstance(default, int) else n
    return out


def clean_config(raw: Any) -> dict:
    cfg = {**DEFAULT_CONFIG, **{k: v for k, v in (raw if isinstance(raw, dict) else {}).items() if k in DEFAULT_CONFIG}}
    for k, default in DEFAULT_CONFIG.items():
        if isinstance(default, bool):
            cfg[k] = _flag(cfg[k])
    for k in ("ai_name", "human_name", "avatar", "room_code"):
        cfg[k] = _name(cfg[k])
    for k in ("ai_aliases", "human_aliases"):
        cfg[k] = _names(cfg[k])
    cfg["linger"] = _num(cfg["linger"], 0, 10, DEFAULT_CONFIG["linger"])
    cfg["room"] = clean_room(cfg["room"])
    url = str(cfg["server_url"] or "").strip().rstrip("/")
    cfg["server_url"] = url if url.startswith(("wss://", "ws://")) and url != SERVER_URL.rstrip("/") else ""
    return cfg


def _read(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log.warning("%s could not be read (%s): starting with the defaults", path.name, exc)
        return {}


def _write(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


CONFIG = clean_config(_read(CONFIG_PATH))


def access_key() -> str:
    return str(_read(SECRETS_PATH).get("access_key") or "").strip()


def key_problem(key: str) -> str:
    """A key goes along in a header, where only plain characters arrive as they were: "£" gets there as "Â£", and the
    server fails on it (it answers 500) instead of saying that the key is wrong."""
    for i, ch in enumerate(key, 1):
        if not "!" <= ch <= "~":
            what = "a space" if ch.isspace() else f"“{ch}”"
            return (f"The access key has a character that does not get through to the collab server: {what} (number {i} of "
                    f"{len(key)}). Copy the key again, or ask Mario for one with only plain letters, digits and signs.")
    return ""


def server_url() -> str:
    return CONFIG["server_url"] or SERVER_URL


# --------------------------------------------------------------------------
# Mario's client, with what Hexcast needs on top
# --------------------------------------------------------------------------

class Client(VTuberClient):
    """One participant. The additions are about not giving the server needless work, and saying what is wrong: a key
    that is refused before the connection opens, a name that is in use elsewhere (two programs with one name would keep
    throwing each other out), a full server or room, and a server that cannot be reached."""

    def __init__(self, *args: Any, on_rejected: Callable[[], Any], on_change: Callable[[], Any], **kw: Any) -> None:
        super().__init__(*args, **kw)
        self.on_rejected, self.on_change = on_rejected, on_change
        self.gave_up = False
        self._hold_until = 0.0                       # no new connection before this
        self._failures = 0

    def _give_up(self, msg: str) -> None:
        self._running = False
        self.gave_up = True
        self._dispatch(self.on_error, msg)

    def _join_failed(self) -> None:
        if self._join_future and not self._join_future.done():
            self._join_future.set_result(None)

    async def _open_socket(self) -> Any:
        wait = self._hold_until - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            ws = await super()._open_socket()
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None) or getattr(exc, "status_code", None)
            bad_key = key_problem(self.access_key)
            if (status in (401, 403) or bad_key) and self.ws is None:      # (not while an open connection is being renewed)
                self._give_up(bad_key or "The collab server did not accept the access key.")
                raise OSError("access key refused") from exc
            self._failures += 1
            self._hold_until = time.monotonic() + min(30.0, 2.0 ** min(self._failures, 5))
            if self._failures == 1:
                self._dispatch(self.on_error, f"The collab server has a problem (it answered {status}). Try again later, or "
                               "tell Mario." if status else
                               f"The collab server cannot be reached ({str(exc) or type(exc).__name__}).")
            raise OSError(str(exc) or type(exc).__name__) from exc
        self._failures = 0
        return ws

    async def _listen_socket(self, ws: Any) -> None:
        await super()._listen_socket(ws)
        if self.ws is not None:
            return                                   # an old connection that was renewed
        code = getattr(ws, "close_code", None)
        if self._running and code == CLOSE_HANDOFF:
            self._give_up(f"Another program joined as “{self.client_id}”, so this one was disconnected. "
                          "Every participant needs a name of its own.")
        elif self._running and code == CLOSE_ROOM_FULL:
            self._desired_room = None
            self._dispatch(self.on_error, "That room is full.")
            self._join_failed()
        elif self._running and code == CLOSE_SERVER_FULL:
            self._hold_until = time.monotonic() + 15
            self._dispatch(self.on_error, "The collab server is full.")
        if not self._running:
            self.gave_up = self.gave_up or code == CLOSE_AUTH_FAILED
            self._join_failed()

    def _handle_incoming(self, data: dict[str, Any]) -> None:
        super()._handle_incoming(data)
        if data.get("type") == "speech_rejected":
            self._dispatch(self.on_rejected)
        self._dispatch(self.on_change)


# --------------------------------------------------------------------------
# what is going on
# --------------------------------------------------------------------------

CLIENTS: dict[str, Client] = {}                      # "ai" and / or "human", while in a room (or on the way in)
IN_USE: dict[str, Any] = {}                          # the names and key they were made with
ERRORS: dict[str, str] = {}                          # role -> what went wrong last
NOTE = ""                                            # something the streamer should know (a turn nobody took ...)
ROOM = ""                                            # the room the conversation below belongs to
ENTERING = ""                                        # the room a join is on its way into
MESSAGES: deque[dict] = deque(maxlen=200)            # the conversation, for the tab
PENDING: list[dict] = []                             # what the AI has not answered yet
TURN: dict | None = None                             # {id, state: prepare | yours, reason, at, upto}
FLOOR: dict | None = None                            # the AI is talking: {by, at, until, hold, lines, upto, seen, timer}
LINES: dict[str, str] = {}                           # the avatar's lines that are playing: id -> avatar
HEARD: deque[str] = deque(maxlen=64)                 # lines already dealt with (two OBS sources report one line twice)
CAPTIONS: dict[str, str] = {}                        # participant -> the caption of theirs that is up
AVATARS = {"state": "off"}                           # off | waiting | connected
_FOLLOW: asyncio.Task | None = None
_TASKS: set[asyncio.Task] = set()
_LOCK: asyncio.Lock | None = None
_SEQ = 0


def _next_id() -> int:
    """Numbers that go up, also from one start of Hexcast to the next (a bot asks for "events after N")."""
    global _SEQ
    _SEQ = max(_SEQ + 1, int(time.time() * 1000))
    return _SEQ


def _bg(coro: Awaitable) -> None:
    async def run() -> None:
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except Exception as exc:                     # the connection went away under a call: the client says so itself
            log.info("collab: %s: %s", type(exc).__name__, exc)
    task = asyncio.get_running_loop().create_task(run())
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


def _ai() -> Client | None:
    return CLIENTS.get("ai")


def _primary() -> Client | None:
    """The one whose view of the room counts (both see the same)."""
    return CLIENTS.get("ai") or CLIENTS.get("human")


def _mine(name: str) -> str:
    """'ai' or 'human' when that is one of yours, else ''. (Only while it is in the room: whoever joins with its name
    takes its place, and is not you.)"""
    return next((role for role, c in CLIENTS.items() if c.client_id == name and c.in_room), "")


def _wanted() -> dict:
    return {**{k: CONFIG[k] for k in IDENTITY}, "key": access_key()}


def people() -> list[dict]:
    c = _primary()
    if c is None or not c.in_room:
        return []
    info = c.peer_info
    names = [c.client_id] + [p for p in c.peers if p != c.client_id]
    return [{"name": n, "role": c.role if n == c.client_id else (info.get(n) or {}).get("role") or _mine(n) or "ai",
             "mine": bool(_mine(n)), "talking": n == c.current_active_speaker or n in c.active_humans,
             "next": n == c.next_speaker and n != c.current_active_speaker} for n in names]


def _participant(role: str) -> dict:
    c = CLIENTS.get(role)
    state = ("off" if c is None else "in_room" if c.in_room else
             "connecting" if (ENTERING or c._desired_room) and not c.gave_up else "stopped")
    return {"on": CONFIG[f"{role}_on"], "name": c.client_id if c else CONFIG[f"{role}_name"], "state": state,
            "error": ERRORS.get(role, "")}


def status() -> dict:
    c = _primary()
    in_room = bool(c and c.in_room)
    return {"ok": True, "in_room": in_room, "room": c.room_code if in_room else None,
            "connecting": (ENTERING or c._desired_room) if c and not in_room and not c.gave_up else None,
            "ai": _participant("ai"), "human": _participant("human"), "people": people(),
            "speaker": c.current_active_speaker if in_room else None,
            "humans_talking": c.active_humans if in_room else [], "next": c.next_speaker if in_room else None,
            "turn": {k: TURN[k] for k in ("id", "state", "reason")} if TURN else None,
            "talking": bool(FLOOR), "waiting": len(PENDING), "room_config": c.room_config if in_room else {},
            "bots": sum(1 for s in SOCKETS if not s.panel), "listening": listening(), "avatars": AVATARS["state"],
            "key_set": bool(access_key()), "rejoin": bool(CLIENTS) and IN_USE != _wanted(), "note": NOTE}


# --------------------------------------------------------------------------
# telling the bot and the tab
# --------------------------------------------------------------------------

class Socket:
    """A bot or an open tab. Its messages go out one after the other, whatever the other ones are doing."""

    def __init__(self, ws: WebSocket, panel: bool) -> None:
        self.ws, self.panel, self.queue = ws, panel, asyncio.Queue()

    async def write(self) -> None:
        while True:
            await ws_send(self.ws, json.dumps(await self.queue.get()))


SOCKETS: set[Socket] = set()
EVENTS: deque[dict] = deque(maxlen=200)
_POLLS: set[asyncio.Future] = set()                  # bots waiting on GET /events
_LAST_POLL = 0.0
_TOLD = False


def listening() -> bool:
    """Is there a bot that would hear of its turn?"""
    return any(not s.panel for s in SOCKETS) or bool(_POLLS) or time.time() - _LAST_POLL < LISTEN_SECONDS


def emit(kind: str, *, tab_only: bool = False, **fields: Any) -> None:
    ev = {"type": kind, "id": _next_id(), **fields}
    if not tab_only:
        EVENTS.append(ev)
        for f in list(_POLLS):
            if not f.done():
                f.set_result(None)
    for s in list(SOCKETS):
        if s.panel or not tab_only:
            s.queue.put_nowait(ev)
    changed()


def changed() -> None:
    """The tab gets the new state, once for everything that happens in one go."""
    global _TOLD
    if _TOLD or not any(s.panel for s in SOCKETS):
        return
    _TOLD = True

    def tell() -> None:
        global _TOLD
        _TOLD = False
        msg = {"type": "state", "status": status(), "config": CONFIG}
        for s in list(SOCKETS):
            if s.panel:
                s.queue.put_nowait(msg)
    asyncio.get_running_loop().call_later(0.03, tell)


def _error(role: str, msg: str) -> None:
    ERRORS[role] = msg
    emit("error", who=role, error=msg)


def _note(msg: str) -> None:
    global NOTE
    if msg != NOTE:
        NOTE = msg
        changed()


# --------------------------------------------------------------------------
# the conversation
# --------------------------------------------------------------------------

def _heard(sender: str, text: str) -> None:
    """Somebody else in the room said something (your own words as the human reach your AI this way too)."""
    c = _primary()
    mine = _mine(sender)
    role = mine or ((c.peer_info.get(sender) or {}).get("role") if c else None) or "ai"
    m = {"id": _next_id(), "from": sender, "role": role, "text": text, "at": time.time(), "mine": bool(mine)}
    MESSAGES.append(m)
    if "ai" in CLIENTS:
        PENDING.append(m)
        del PENDING[:-MAX_PENDING]
    emit("message", message=m)
    if not mine and CONFIG["caption_others"]:
        _bg(_caption(sender, text, m["id"]))


def _said(name: str, role: str, text: str) -> None:
    m = {"id": _next_id(), "from": name, "role": role, "text": text, "at": time.time(), "mine": True}
    MESSAGES.append(m)
    emit("said", tab_only=True, message=m)


def _unanswered() -> dict:
    """What a turn hands to the bot: the messages one by one, and as one text to put in a prompt. There every message is
    one line, so that nobody can put words in somebody else's mouth with a line break and a name."""
    return {"messages": [{k: m[k] for k in ("id", "from", "role", "text", "at", "mine")} for m in PENDING],
            "text": "\n".join(f"{m['from']}: {' '.join(m['text'].split())}" for m in PENDING)}


def _forget_turn() -> None:
    global TURN, FLOOR
    TURN = None
    if FLOOR and FLOOR["timer"]:
        FLOOR["timer"].cancel()
    FLOOR = None


def _on_room(code: str | None) -> None:
    global ROOM
    _forget_turn()
    if code and code != ROOM:                        # (the same room again: a connection that came back)
        ROOM = code
        MESSAGES.clear()
        PENDING.clear()
    if code:
        ERRORS.clear()
    emit("room", room=code)


def _on_connection(role: str, up: bool) -> None:
    if not up and role == "ai":
        _forget_turn()
    if up:
        ERRORS.pop(role, None)
    emit("connection", who=role, connected=up)


def _on_speech(speaker: str, on: bool, _active: str | None) -> None:
    you = _mine(speaker) == "ai"
    if you and FLOOR:
        if on:
            FLOOR["seen"] = True
        elif FLOOR["seen"]:                          # the server took the floor back (its time limit)
            _forget_turn()
    emit("talking", who=speaker, on=on, you=you)
    if not on and speaker in CAPTIONS:
        _bg(_caption_end(speaker))


def _on_prepare(turn_id: int, reason: str) -> None:
    global TURN
    TURN = {"id": turn_id, "state": "prepare", "reason": reason, "at": time.time(), "upto": 0}
    emit("prepare_turn", turn_id=turn_id, reason=reason, **_unanswered())


def _on_turn(turn_id: int, reason: str) -> None:
    global TURN
    ai = _ai()
    if ai is None:
        return
    name = ai.client_id
    if not PENDING or not listening():               # nothing to answer, or nobody to answer it: the next one, please
        TURN = None
        if PENDING:
            _note(f"It was {name}'s turn, but no bot is connected, so the turn was passed on.")
        _bg(ai.pass_turn(turn_id))
        return
    _note("")
    TURN = {"id": turn_id, "state": "yours", "reason": reason, "at": time.time(), "upto": PENDING[-1]["id"]}
    emit("your_turn", turn_id=turn_id, reason=reason, **_unanswered())


def _on_cancel(turn_id: int, reason: str) -> None:
    global TURN
    if TURN and TURN["id"] == turn_id:
        TURN = None
    emit("cancel_turn", turn_id=turn_id, reason=reason)


def _on_interrupt(by: str, who: str) -> None:
    you = _mine(who) == "ai"
    if you:
        _forget_turn()
        _stop_avatar()
    emit("interrupt", by=by, who=who, you=you, reason="human")


def _on_rejected() -> None:
    """The floor was not free after all (somebody was a moment earlier)."""
    ai = _ai()
    if ai is None or FLOOR is None:
        return
    _forget_turn()
    _stop_avatar()
    by = ai.current_active_speaker or next(iter(ai.active_humans), "")
    emit("interrupt", by=by, who=ai.client_id, you=True, reason="not_free")


# --------------------------------------------------------------------------
# in and out of a room
# --------------------------------------------------------------------------

def _make(role: str, key: str) -> Client:
    kw: dict[str, Any] = {"on_error": lambda msg: _error(role, msg),
                          "on_connection_change": lambda up: _on_connection(role, up),
                          "on_rejected": lambda: None, "on_change": changed}
    if role == "ai":
        kw.update(on_prepare_turn=_on_prepare, on_your_turn=_on_turn, on_cancel_turn=_on_cancel,
                  on_rejected=_on_rejected)
    if role == "ai" or not CONFIG["ai_on"]:          # both hear the same: one of them reports it
        kw.update(on_message=_heard, on_speech_change=_on_speech, on_room_change=_on_room, on_interrupt=_on_interrupt,
                  on_peer_join=lambda n: emit("joined", who=n), on_peer_leave=lambda n: emit("left", who=n),
                  on_capturing_change=lambda who, on, humans: emit("human_talking", who=who, on=on, humans=humans))
    return Client(server_url=server_url(), client_id=CONFIG[f"{role}_name"], access_key=key, role=role,
                  prefetch=CONFIG["ai_prefetch"], aliases=CONFIG[f"{role}_aliases"], **kw)


def _check_identity() -> str:
    """What is missing before anybody can join, said plainly. Answers the key."""
    key = access_key()
    roles = [r for r in ("ai", "human") if CONFIG[f"{r}_on"]]
    if not key:
        raise Problem("There is no access key yet. Everybody gets their own from Mario: put yours in on the mar.io Collab tab.", 409)
    if not roles:
        raise Problem("Nobody takes part: switch on your AI, yourself, or both.", 409)
    for r in roles:
        if not CONFIG[f"{r}_name"]:
            raise Problem("Give your AI a name first." if r == "ai" else "Give yourself a name first.", 409)
    if len(roles) == 2 and CONFIG["ai_name"].lower() == CONFIG["human_name"].lower():
        raise Problem("Your AI and you need two different names.", 409)
    return key


async def _close_clients() -> None:
    clients = list(CLIENTS.values())
    was_in = any(c.in_room for c in clients)
    for c in clients:                                # nothing they still say on the way out counts
        for cb in [k for k in vars(c) if k.startswith("on_")]:
            setattr(c, cb, None)
    CLIENTS.clear()
    IN_USE.clear()
    _forget_turn()

    async def close(c: Client) -> None:
        try:
            await asyncio.wait_for(c.leave_room(), 1.0)
        except Exception:
            pass
        await c.close()
    await asyncio.gather(*(close(c) for c in clients), return_exceptions=True)
    if was_in:
        emit("room", room=None)
    sync_follow()
    changed()


def _lock() -> asyncio.Lock:
    global _LOCK
    _LOCK = _LOCK or asyncio.Lock()
    return _LOCK


async def _enter(code: str, settings: dict) -> dict:
    global ENTERING
    async with _lock():
        ENTERING = code
        try:
            return await _bring_in(code, settings)
        finally:
            ENTERING = ""
            changed()


async def _bring_in(code: str, settings: dict) -> dict:
    """Everybody of yours into the room `code`. The first one in makes it, with `settings`."""
    key = _check_identity()
    if CLIENTS and (IN_USE != _wanted() or any(c.gave_up for c in CLIENTS.values())):
        await _close_clients()
    ERRORS.clear()
    _note("")
    if not CLIENTS:
        IN_USE.update(_wanted())
        for role in ("ai", "human"):
            if CONFIG[f"{role}_on"]:
                CLIENTS[role] = _make(role, key)
        for c in CLIENTS.values():
            await c.start()
    changed()
    sync_follow()
    end = time.monotonic() + CONNECT_SECONDS
    while time.monotonic() < end and not all(c.is_connected or c.gave_up for c in CLIENTS.values()):
        await asyncio.sleep(0.03)
    failed: dict[str, str] = {}
    for role, c in list(CLIENTS.items()):
        if c.in_room and c.room_code == code:
            continue
        try:
            ok = c.is_connected and await c.join_room(code, room_config=settings or None)
        except Exception as exc:                 # the connection dropped in between
            ok = None
            ERRORS.setdefault(role, str(exc))
        if not ok:
            failed[role] = ERRORS.get(role) or ("The collab server did not answer in time." if c.is_connected else
                                                "The collab server cannot be reached (no answer).")
    if len(failed) == len(CLIENTS):
        msg = next(iter(failed.values()))
        await _close_clients()
        ERRORS.update(failed)
        changed()
        raise Problem(msg, 502)
    for role in failed:                          # one is in, the other is not: that one stops trying
        CLIENTS[role]._desired_room = None
    CONFIG["room_code"] = code
    _write(CONFIG_PATH, CONFIG)
    changed()
    return {"ok": True, "room": code, "people": people(),
            **({"warning": "; ".join(f"{CONFIG[r + '_name']} is not in the room: {m}" for r, m in failed.items())}
               if failed else {})}


async def join(p: dict) -> dict:
    code = _name(p.get("room") or p.get("code") or CONFIG["room_code"])
    if not code:
        raise Problem("Say which room: room=... (or make one with create)")
    if len(code) < MIN_CODE:
        raise Problem(f"A room code has at least {MIN_CODE} characters.")
    return await _enter(code, {**CONFIG["room"], **clean_room(p)})


async def create(p: dict) -> dict:
    return await join({**p, "room": p.get("room") or p.get("code") or VTuberClient.generate_room_code()})


async def leave(_p: dict) -> dict:
    async with _lock():
        was = _primary()
        room = was.room_code if was and was.in_room else None
        await _close_clients()
        ERRORS.clear()
        _note("")
        changed()
        return {"ok": True, "left": room}


async def check(_p: dict) -> dict:
    """Is the server up, and does it take the key? (Under another name, so that nobody in a room is thrown out.)"""
    health = await VTuberClient.check_server_health(server_url())
    out = {"ok": True, "server": bool(health.get("reachable")), "ms": health.get("response_time_ms"),
           "rooms": health.get("active_rooms"), "key": None}
    if not health.get("reachable"):
        return {**out, "error": f"The collab server cannot be reached: {health.get('error') or 'no answer'}"}
    key = access_key()
    if not key:
        return {**out, "error": "There is no access key yet."}
    said: list[str] = []
    c = Client(server_url=server_url(), client_id=f"hexcast-check-{_next_id()}", access_key=key, role="human",
               on_error=said.append, on_rejected=lambda: None, on_change=lambda: None)
    await c.start()
    try:
        end = time.monotonic() + CONNECT_SECONDS
        ms = None
        while ms is None and not c.gave_up and time.monotonic() < end:
            ms = await c.ping(timeout=1.0) if c.is_connected else await asyncio.sleep(0.05)
    finally:
        await c.close()
    return {**out, "key": ms is not None, **({} if ms is not None else
            {"error": said[-1] if said else "The collab server did not answer in time."})}


# --------------------------------------------------------------------------
# the AI talks
# --------------------------------------------------------------------------

def _in_room(role: str) -> Client:
    c = CLIENTS.get(role)
    if c is None or not c.in_room:
        raise Problem(f"{'Your AI' if role == 'ai' else 'You (the human)'} "
                      f"{'is' if role == 'ai' else 'are'} not in a room.", 409)
    return c


def _words(p: dict) -> str:
    text = str(p.get("text") or "").strip()
    if not text:
        raise Problem("send the words: text=...")
    if len(json.dumps(text)) > MAX_WIRE:
        raise Problem("That is too long for one message (15 KB). Send it in parts.", 413)
    return text


def _give_back_in(seconds: float) -> None:
    if FLOOR is None:
        return
    if FLOOR["timer"]:
        FLOOR["timer"].cancel()
    FLOOR["timer"] = asyncio.get_running_loop().call_later(max(0.0, seconds), lambda: _bg(give_back()))


def _limit(ai: Client) -> float:
    return _num(ai.room_config.get("max_speech_duration"), 5, 300, 45)


async def give_back() -> bool:
    """The AI is done talking."""
    global FLOOR
    floor, FLOOR = FLOOR, None
    if floor is None:
        return False
    if floor["timer"]:
        floor["timer"].cancel()
    ai = _ai()
    if ai is not None:
        await ai.set_speaking(False)
    changed()
    return True


async def _talk(by: str, text: str = "") -> None:
    """Take the floor (unless the AI has it), and say `text` to the room."""
    global FLOOR, TURN
    ai = _in_room("ai")
    try:
        if FLOOR is None:
            upto = TURN["upto"] if TURN and TURN["state"] == "yours" else (PENDING[-1]["id"] if PENDING else 0)
            FLOOR = {"by": by, "at": time.time(), "until": 0.0, "hold": False, "lines": set(), "upto": upto,
                     "seen": False, "timer": None}
            TURN = None
            _give_back_in(_limit(ai))                # (never stuck: the server's own limit)
            await ai.set_speaking(True)
        if text:
            upto = FLOOR["upto"] if FLOOR else 0
            await ai.send_chat(text)
            PENDING[:] = [m for m in PENDING if m["id"] > upto]
            _said(ai.client_id, "ai", text)
    except Problem:
        raise
    except Exception as exc:
        _forget_turn()
        raise Problem(f"The connection to the collab server dropped ({exc}).", 502) from exc
    changed()


def _may_talk(p: dict) -> Client:
    """409 when the AI should keep quiet now: a turn that is over, or somebody else is talking."""
    ai = _in_room("ai")
    if FLOOR is not None:
        return ai
    turn_id = p.get("turn_id")
    if turn_id not in (None, ""):
        if TURN is None or str(TURN["id"]) != str(turn_id):
            raise Problem(f"Turn {turn_id} is over.", 409)
        if TURN["state"] != "yours":
            raise Problem(f"Turn {turn_id} has not started: wait for your_turn.", 409)
    if not ai.can_speak:
        who = ", ".join(ai.active_humans) or ai.current_active_speaker or "somebody"
        raise Problem(f"{who} is talking.", 409)
    return ai


async def reply(p: dict) -> dict:
    text = _words(p)
    _may_talk(p)
    await _talk("reply", text)
    if FLOOR is None:                                # cut off while it went out
        return {"ok": True, "interrupted": True}
    if FLOOR["by"] == "claim":
        FLOOR["by"] = "reply"
    FLOOR["hold"] = FLOOR["hold"] or _flag(p.get("hold"))
    seconds = _num(p.get("duration"), 0, 3600, 0)
    if seconds and not FLOOR["hold"]:
        FLOOR["until"] = max(time.time(), FLOOR["until"]) + seconds
        if not FLOOR["lines"]:
            _give_back_in(FLOOR["until"] - time.time())
    ends = "done" if FLOOR["hold"] else "duration" if seconds else "avatar" if AVATARS["state"] == "connected" else "done"
    return {"ok": True, "ends_with": ends, "limit": _limit(_in_room("ai"))}


async def claim(p: dict) -> dict:
    _may_talk(p)
    await _talk("claim")
    if FLOOR is not None:
        FLOOR["hold"] = True
    return {"ok": True}


async def done(_p: dict) -> dict:
    return {"ok": True, "was_talking": await give_back()}


async def pass_turn(p: dict) -> dict:
    global TURN
    ai = _in_room("ai")
    turn_id = p.get("turn_id")
    if TURN is None or (turn_id not in (None, "") and str(TURN["id"]) != str(turn_id)):
        return {"ok": True, "passed": False}
    tid, TURN = TURN["id"], None
    await ai.pass_turn(tid)
    changed()
    return {"ok": True, "passed": True}


# --------------------------------------------------------------------------
# you talk
# --------------------------------------------------------------------------

async def human_talking(p: dict) -> dict:
    c = _in_room("human")
    on = _flag(p.get("on", True))
    await c.set_capturing(on)
    return {"ok": True, "on": on}


async def human_say(p: dict) -> dict:
    c = _in_room("human")
    text = str(p.get("text") or "").strip()
    if not text:                                     # the speech recognition heard nothing after all
        await c.set_capturing(False)
        return {"ok": True, "said": False}
    text = _words(p)
    try:
        await c.send_chat(text)
    except Exception as exc:
        raise Problem(f"The connection to the collab server dropped ({exc}).", 502) from exc
    if _primary() is c:                              # (with your AI in the room too, it comes back through the AI)
        _said(c.client_id, "human", text)
    return {"ok": True, "said": True}


# --------------------------------------------------------------------------
# the Avatars and Captions plugins
# --------------------------------------------------------------------------

def _friend(pid: str) -> Any:
    try:
        from hexcast_core import running_plugin
        return running_plugin(pid)
    except Exception:
        return None


async def _avatar_event(ev: dict) -> None:
    kind, line, avatar = ev.get("event"), str(ev.get("id") or ""), str(ev.get("avatar") or "")
    ai = _ai()
    if ai is None or not ai.in_room or (CONFIG["avatar"] and avatar.lower() != CONFIG["avatar"].lower()):
        return
    if kind == "speech_start":
        if line in HEARD:
            return
        HEARD.append(line)
        LINES[line] = avatar
        text = str(ev.get("text") or "").strip()
        if FLOOR is None:
            if not ai.can_speak:
                _note(f"{ai.client_id} spoke while somebody else was talking. The room was not told what it said.")
                return
            await _talk("avatar", text)
        elif FLOOR["by"] == "avatar" and text:       # (after a `reply` the room has the words already)
            await _talk("avatar", text)
        if FLOOR is not None:
            FLOOR["lines"].add(line)
            _give_back_in(FLOOR["at"] + _limit(ai) - time.time())
    elif kind in ("speech_end", "speech_error"):
        LINES.pop(line, None)
        if FLOOR is not None and line in FLOOR["lines"]:
            FLOOR["lines"].discard(line)
            if not FLOOR["lines"] and not FLOOR["hold"]:
                _give_back_in(max(CONFIG["linger"], FLOOR["until"] - time.time()))


def _stop_avatar() -> None:
    if not (CONFIG["stop_avatar"] and CONFIG["follow_avatars"]) or APP is None:
        return
    names = {n for n in LINES.values() if n}
    LINES.clear()

    async def stop() -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=APP), base_url="http://hexcast.internal") as c:
            for n in names:
                await c.post(f"/avatar/api/avatars/{quote(n, safe='')}/stop_speaking")
    if names:
        _bg(stop())


async def _follow_avatars() -> None:
    """Listen on the Avatars plugin's bot socket for its speech events (no Avatars plugin: look again now and then)."""
    import websockets
    while True:
        if _friend("avatar") is not None:
            try:
                async with websockets.connect(f"ws://127.0.0.1:{PORT}/avatar/ws/control", open_timeout=4,
                                              max_size=2 ** 22) as ws:
                    AVATARS["state"] = "connected"
                    changed()
                    async for raw in ws:
                        try:
                            msg = json.loads(raw)
                            if isinstance(msg, dict) and msg.get("type") == "event":
                                await _avatar_event(msg)
                        except (ValueError, TypeError):
                            continue
                        except Problem as exc:
                            _note(str(exc))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.debug("avatars link: %s", exc)
        AVATARS["state"] = "waiting"
        changed()
        await asyncio.sleep(5)


def sync_follow() -> None:
    """The link runs while the AI is in a room and `follow_avatars` is on."""
    global _FOLLOW
    want = CONFIG["follow_avatars"] and "ai" in CLIENTS
    running = _FOLLOW is not None and not _FOLLOW.done()
    if want and not running:
        AVATARS["state"] = "waiting"
        _FOLLOW = asyncio.get_running_loop().create_task(_follow_avatars())
    elif not want:
        if running:
            _FOLLOW.cancel()
        _FOLLOW = None
        AVATARS["state"] = "off"
        LINES.clear()


def _note_port(server: Any) -> None:
    """The port Hexcast really answers on, read off a request (it can differ from the configured one)."""
    global PORT, _FOLLOW
    try:
        port = int(server[1])
    except (TypeError, ValueError, IndexError):
        return
    if port <= 0 or port == PORT:
        return
    PORT = port
    if _FOLLOW is not None and not _FOLLOW.done():
        _FOLLOW.cancel()
        _FOLLOW = None
        sync_follow()


async def _caption(who: str, text: str, mid: int) -> None:
    captions = getattr(_friend("captions"), "captions", None)
    if captions is None:
        return
    CAPTIONS[who] = f"mc-{mid}"
    await captions.say({"text": text, "speaker": who, "id": CAPTIONS[who]})


async def _caption_end(who: str) -> None:
    cid = CAPTIONS.pop(who, "")
    captions = getattr(_friend("captions"), "captions", None)
    if captions is not None and cid and (captions.CAPTION or {}).get("id") == cid:
        await captions.caption_end(cid)


# --------------------------------------------------------------------------
# the API: every command over HTTP and over the socket
# --------------------------------------------------------------------------

async def config(p: dict) -> dict:
    """The settings; with any of them in the call: changed and saved. The access key goes in but never comes out."""
    global CONFIG
    if any(k in p for k in FILE_ONLY):
        raise Problem("The server's address can only be changed in config/mario_collab.json (then restart Hexcast).", 403)
    if "access_key" in p:
        key = str(p["access_key"] or "").strip()
        if key:
            _write(SECRETS_PATH, {"access_key": key})
        else:
            SECRETS_PATH.unlink(missing_ok=True)
    changes = {k: v for k, v in p.items() if k in DEFAULT_CONFIG and (k != "room" or isinstance(v, dict))}
    if changes:
        CONFIG = clean_config({**CONFIG, **changes})
        _write(CONFIG_PATH, CONFIG)
        sync_follow()
    changed()
    warning = key_problem(access_key()) if "access_key" in p else ""
    return {"ok": True, "config": CONFIG, "key_set": bool(access_key()), "server": server_url(),
            **({"warning": warning} if warning else {}),
            "room_fields": {k: {"default": d, "min": lo, "max": hi, "label": label}
                            for k, (d, lo, hi, label) in ROOM_FIELDS.items()},
            "rejoin": bool(CLIENTS) and IN_USE != _wanted()}


async def get_status(_p: dict) -> dict:
    return status()


async def messages(p: dict) -> dict:
    after = _num(p.get("after"), 0, 2 ** 53, 0)
    return {"ok": True, "messages": [m for m in MESSAGES if m["id"] > after], "waiting": _unanswered()["messages"]}


COMMANDS: dict[str, Callable[[dict], Awaitable[dict]]] = {
    "status": get_status, "config": config, "create": create, "join": join, "leave": leave, "check": check,
    "reply": reply, "claim": claim, "done": done, "pass": pass_turn, "human_talking": human_talking,
    "human_say": human_say, "messages": messages,
}

API_DOC = {
    "GET|POST /mario-collab/api/create": "make a room and join it (room=CODE for a code of your own, 6 characters or more; "
                                         "any of the room settings for this room only)",
    "GET|POST /mario-collab/api/join": "join a room: room=CODE (without it: the last one)",
    "GET|POST /mario-collab/api/leave": "leave the room and disconnect",
    "WS /mario-collab/ws": "for a bot: your_turn, prepare_turn, cancel_turn, interrupt, message, talking, human_talking, "
                           "joined, left, room, connection and error come in; {\"cmd\": \"reply\", \"text\": \"...\"} and "
                           "every other command below goes out (add \"rid\" to get an answer)",
    "GET /mario-collab/api/events": "the same events for a bot without a websocket: after=<last>, wait=25 (seconds)",
    "GET|POST /mario-collab/api/reply": "the AI says text. It talks until duration seconds are over, the avatar has "
                                        "finished, or done (hold=1: only done). turn_id: refused when that turn is over",
    "GET|POST /mario-collab/api/claim": "take the floor before the words are known (then reply, then done)",
    "GET|POST /mario-collab/api/done": "the AI has finished talking",
    "GET|POST /mario-collab/api/pass": "nothing to say: the turn goes to the next AI",
    "GET|POST /mario-collab/api/human_talking": "you started talking (on=0: false alarm)",
    "GET|POST /mario-collab/api/human_say": "what you said: text (empty: nothing after all)",
    "GET /mario-collab/api/messages": "the conversation so far, and what the AI has not answered yet",
    "GET /mario-collab/api/status": "the room, who is in it, who is talking, whose turn it is",
    "GET|POST /mario-collab/api/check": "is the server up, and does it take the access key?",
    "GET|POST /mario-collab/api/config": "the settings (send any of them): access_key, "
                                         + ", ".join(k for k in DEFAULT_CONFIG if k not in FILE_ONLY),
}

router = APIRouter(prefix="/mario-collab")
_NOCACHE = {"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"}


async def _params(request: Request) -> dict:
    """Query string merged with a JSON body; the body wins. A bot may use plain GETs or POST JSON."""
    out: dict[str, Any] = dict(request.query_params)
    if request.method == "POST":
        try:
            raw = (await request.body()).decode("utf-8", "replace").strip()
            body = json.loads(raw) if raw else {}
            if isinstance(body, dict):
                out.update(body)
        except ValueError:
            pass
    return out


def _refused(exc: ApiError) -> JSONResponse:
    return JSONResponse({"ok": False, "error": exc.message}, status_code=exc.status)


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def panel():
    return HTMLResponse((STATIC_DIR / "collab_panel.html").read_text(encoding="utf-8"), headers=_NOCACHE)


@router.get("/api")
async def api_index():
    return API_DOC


@router.get("/api/events")
async def api_events(request: Request):
    """The events after `after` (without it: from now on), waiting up to `wait` seconds for one."""
    global _LAST_POLL
    try:
        check_same_origin(request)
    except ApiError as exc:
        return _refused(exc)
    q = request.query_params
    last = EVENTS[-1]["id"] if EVENTS else 0
    after = _num(q.get("after"), 0, 2 ** 53, last) if q.get("after") else last
    wait = _num(q.get("wait"), 0, 55, 25)
    if not any(e["id"] > after for e in EVENTS) and wait:
        fut = asyncio.get_running_loop().create_future()
        _POLLS.add(fut)
        try:
            await asyncio.wait_for(fut, wait)
        except asyncio.TimeoutError:
            pass
        finally:
            _POLLS.discard(fut)
    _LAST_POLL = time.time()
    found = [e for e in EVENTS if e["id"] > after]
    return {"ok": True, "events": found, "last": found[-1]["id"] if found else int(after)}


@router.api_route("/api/{command}", methods=["GET", "POST"])
async def api_command(command: str, request: Request):
    fn = COMMANDS.get(command)
    if fn is None:
        return JSONResponse({"ok": False, "error": f"no command '{command}' (see /mario-collab/api)"}, status_code=404)
    _note_port(request.scope.get("server"))
    try:
        check_same_origin(request)                   # not for a web page that happens to be open: it could talk as the AI
        return JSONResponse(await fn(await _params(request)), headers=_NOCACHE)
    except Problem as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=exc.status)
    except ApiError as exc:
        return _refused(exc)


@router.websocket("/ws")
async def ws_bot(ws: WebSocket):
    """For a bot (and, with ?role=panel, the tab). A message {"cmd": ..., "rid": ...} is one of COMMANDS: it is answered
    with the same `rid`; without one only a failure is answered."""
    try:
        check_same_origin(ws)                        # (a browser lets any page open a socket here; a bot sends no Origin)
    except ApiError:
        await ws.close(code=1008)
        return
    await ws.accept()
    _note_port(ws.scope.get("server"))
    s = Socket(ws, ws.query_params.get("role") == "panel")
    s.queue.put_nowait({"type": "hello", "status": status(), "commands": list(COMMANDS),
                        **({"config": CONFIG, "messages": list(MESSAGES)} if s.panel else {})})
    SOCKETS.add(s)
    if not s.panel:
        _note("")
    writer = asyncio.get_running_loop().create_task(s.write())
    changed()
    try:
        while not writer.done():
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except ValueError:
                s.queue.put_nowait({"ok": False, "error": "not JSON"})
                continue
            if not isinstance(msg, dict):
                continue
            rid, cmd = msg.pop("rid", None), str(msg.pop("cmd", ""))
            try:
                fn = COMMANDS.get(cmd)
                if fn is None:
                    raise Problem(f"no command '{cmd}' (there are: {', '.join(COMMANDS)})")
                res = await fn(msg)
            except Problem as exc:
                res = {"ok": False, "error": str(exc), "cmd": cmd}
            if rid is not None or not res.get("ok"):
                s.queue.put_nowait({**res, **({"rid": rid} if rid is not None else {})})
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        SOCKETS.discard(s)
        writer.cancel()
        changed()


# --------------------------------------------------------------------------
# attach
# --------------------------------------------------------------------------

def attach(ctx) -> None:
    global APP, PORT
    APP, PORT = ctx.app, ctx.port
    ctx.app.include_router(router)
    print(f"  mar.io Collab panel: http://localhost:{ctx.port}/mario-collab", flush=True)


async def detach() -> None:
    global _FOLLOW, _LOCK
    await _close_clients()
    for task in [_FOLLOW, *_TASKS]:
        if task and not task.done():
            task.cancel()
    _FOLLOW = _LOCK = None
