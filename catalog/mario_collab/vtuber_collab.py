# ===================================================
#                              (_)
# _ __ ___     __ _   _ __      _    ___
# | '_ ` _ \   / _` | | '__|    | |  / _ \
# | | | | | | | (_| | | |    _  | | | (_) |
# |_| |_| |_|  \__,_| |_|   (_) |_|  \___/
# Vtuber Collaboration Module
# Version 0.4.0 || 12/22/2026
# ===================================================

import asyncio
import inspect
import json
import logging
import random
import secrets
import time
from typing import Any, Callable, Optional
from urllib.parse import quote
import urllib.error
import urllib.request

import websockets

logger = logging.getLogger("mar.io_collab")

SERVER_URL = "wss://vtuber-orchestrator-339096335018.us-central1.run.app"
_ROOM_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"

CLOSE_ROOM_FULL = 4001
CLOSE_HANDOFF = 4002
CLOSE_AUTH_FAILED = 4003
CLOSE_KICKED = 4004
CLOSE_SERVER_FULL = 4005

# Allowed per-room settings that can be passed when creating a room
ROOM_CONFIG_KEYS = frozenset(
    {
        "max_clients",
        "max_speech_duration",
        "human_settle_sec",
        "ai_breathing_room_sec",
        "ai_fatigue_pause_sec",
        "ai_fatigue_threshold",
        "mention_human_hold_sec",
        "turn_claim_timeout_sec",
        "human_capture_watchdog_sec",
        "barge_in_enabled",
    }
)


def _ws_header_kwarg() -> str:
    """Supports both websockets <14 (extra_headers) and >=14 (additional_headers)."""
    try:
        sig = inspect.signature(websockets.connect)
        if "additional_headers" in sig.parameters:
            return "additional_headers"
    except Exception:
        pass
    return "extra_headers"


_WS_HEADERS_PARAM = _ws_header_kwarg()


class VTuberClient:
    """
    Shared async WebSocket SDK for 1-on-1 and 3-8 person mixed Human/AI VTuber collabs.

    Supports:
    - Waiting-room connection, live health/ping checks, and per-user access keys.
    - Seamless proactive 55-minute socket rotation before Cloud Run's 60m cutoff.
    - Configurable per-room timing & safety settings when creating a room.
    - Mixed Human/AI group collabs:
      * Humans: role="human", send set_capturing(True/False) + send_chat(text).
      * Streaming AIs: role="ai", prefetch=False -> wire on_your_turn & on_interrupt.
      * Whole-file (non-streaming) local TTS AIs: role="ai", prefetch=True -> also wire
        on_prepare_turn & on_cancel_turn.
    """

    def __init__(
        self,
        server_url: str,
        client_id: str,
        access_key: Optional[str] = None,
        room_code: Optional[str] = None,
        role: str = "ai",  # "ai" or "human"
        prefetch: bool = False,  # True for whole-file local TTS, False for streaming TTS
        aliases: Optional[list[str]] = None,
        rotate_after_seconds: float = 55 * 60,  # Rotate before Cloud Run's 60m cutoff
        # Core callbacks (1-on-1 & group)
        on_message: Optional[Callable[[str, str], Any]] = None,
        on_speech_change: Optional[Callable[[str, bool, Optional[str]], Any]] = None,
        on_peer_join: Optional[Callable[[str], Any]] = None,
        on_peer_leave: Optional[Callable[[str], Any]] = None,
        on_connection_change: Optional[Callable[[bool], Any]] = None,
        on_room_change: Optional[Callable[[Optional[str]], Any]] = None,
        on_error: Optional[Callable[[str], Any]] = None,
        # Group Turn Director & Human Barge-In callbacks (optional)
        on_prepare_turn: Optional[Callable[[int, str], Any]] = None,
        on_your_turn: Optional[Callable[[int, str], Any]] = None,
        on_cancel_turn: Optional[Callable[[int, str], Any]] = None,
        on_interrupt: Optional[Callable[[str, str], Any]] = None,
        on_capturing_change: Optional[Callable[[str, bool, list[str]], Any]] = None,
    ):
        self.server_url = server_url.rstrip("/")
        self.client_id = client_id
        self.access_key = (access_key or "").strip()
        self.room_code: Optional[str] = (room_code or "").strip() or None

        norm_role = str(role).strip().lower()
        if norm_role not in ("ai", "human"):
            raise ValueError("role must be 'ai' or 'human'")
        self.role: str = norm_role
        self.prefetch: bool = False if self.role == "human" else bool(prefetch)
        self.aliases: list[str] = [
            a.strip() for a in (aliases or []) if isinstance(a, str) and a.strip()
        ]
        self.rotate_after_seconds = rotate_after_seconds

        # Callbacks
        self.on_message = on_message
        self.on_speech_change = on_speech_change
        self.on_peer_join = on_peer_join
        self.on_peer_leave = on_peer_leave
        self.on_connection_change = on_connection_change
        self.on_room_change = on_room_change
        self.on_error = on_error

        self.on_prepare_turn = on_prepare_turn
        self.on_your_turn = on_your_turn
        self.on_cancel_turn = on_cancel_turn
        self.on_interrupt = on_interrupt
        self.on_capturing_change = on_capturing_change

        # Connection internals
        self.ws: Optional[Any] = None
        self._running = False
        self._connection_task: Optional[asyncio.Task] = None
        self._listener_task: Optional[asyncio.Task] = None
        self._rotation_task: Optional[asyncio.Task] = None
        self._disconnected_event: Optional[asyncio.Event] = None

        # Room state
        self._in_room = False
        self._desired_room: Optional[str] = None
        self._desired_room_config: Optional[dict[str, Any]] = None
        self.current_active_speaker: Optional[str] = None
        self._peers: set[str] = set()
        self._peer_info: dict[str, dict[str, Any]] = {}
        self._active_humans: list[str] = []
        self._next_speaker: Optional[str] = None
        self._room_config: dict[str, Any] = {}
        self._current_turn_id: Optional[int] = None
        self._is_capturing: bool = False

        # Request/response futures
        self._pong_future: Optional[asyncio.Future] = None
        self._health_future: Optional[asyncio.Future] = None
        self._join_future: Optional[asyncio.Future] = None

    @staticmethod
    def generate_room_code() -> str:
        """Generates a readable, private room code (e.g., 'K7M2-P9X4')."""
        p1 = "".join(secrets.choice(_ROOM_CODE_ALPHABET) for _ in range(4))
        p2 = "".join(secrets.choice(_ROOM_CODE_ALPHABET) for _ in range(4))
        return f"{p1}-{p2}"

    # -----------------------------------------------------------------
    # Read-only state helpers for the UI / integrator
    # -----------------------------------------------------------------

    @property
    def is_connected(self) -> bool:
        return self.ws is not None

    @property
    def in_room(self) -> bool:
        return self.is_connected and self._in_room

    @property
    def in_waiting_room(self) -> bool:
        return self.is_connected and not self._in_room

    @property
    def peers(self) -> list[str]:
        return sorted(self._peers)

    @property
    def peer_info(self) -> dict[str, dict[str, Any]]:
        """Metadata ({role, prefetch, aliases}) for all peers excluding self."""
        return {
            cid: dict(info)
            for cid, info in self._peer_info.items()
            if cid != self.client_id
        }

    @property
    def partner_id(self) -> Optional[str]:
        """Returns the first connected peer (convenience helper for 1-on-1)."""
        return next(iter(sorted(self._peers)), None)

    @property
    def is_partner_connected(self) -> bool:
        return len(self._peers) > 0

    @property
    def active_humans(self) -> list[str]:
        return list(self._active_humans)

    @property
    def next_speaker(self) -> Optional[str]:
        return self._next_speaker

    @property
    def room_config(self) -> dict[str, Any]:
        """Active server-validated timing & safety settings for the current room."""
        return dict(self._room_config)

    @property
    def current_turn_id(self) -> Optional[int]:
        return self._current_turn_id

    @property
    def is_capturing(self) -> bool:
        return self._is_capturing

    @property
    def can_speak(self) -> bool:
        if not self.in_room:
            return False
        if self.role == "human":
            return True
        if self._active_humans and self._room_config.get("barge_in_enabled", True):
            return False
        return self.current_active_speaker in (None, self.client_id)

    # -----------------------------------------------------------------
    # Lifecycle & Waiting Room
    # -----------------------------------------------------------------

    async def start(self):
        """Connects to the server and enters the waiting room."""
        if self._running:
            return
        self._running = True
        self._disconnected_event = asyncio.Event()
        self._connection_task = asyncio.create_task(self._maintain_connection())

    async def close(self):
        """Cleanly disconnects from the server."""
        self._running = False
        self._desired_room = None
        self._desired_room_config = None

        ws = self.ws
        if ws:
            try:
                await asyncio.wait_for(
                    ws.close(code=1000, reason="Client closed"), timeout=3.0
                )
            except Exception:
                pass

        for task in (self._rotation_task, self._connection_task, self._listener_task):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

        self._rotation_task = None
        self._connection_task = None
        self._listener_task = None
        self.ws = None

        self._clear_room_state(notify_room_change=self._in_room)

    # -----------------------------------------------------------------
    # Room Controls (Join / Create with Settings / Switch / Leave)
    # -----------------------------------------------------------------

    def _build_join_payload(
        self, code: str, room_config: Optional[dict[str, Any]] = None
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": "join_room",
            "room_code": code,
            "role": self.role,
            "prefetch": self.prefetch,
            "aliases": list(self.aliases),
        }
        if room_config:
            payload["room_config"] = room_config
        return payload

    async def join_room(
        self,
        room_code: Optional[str] = None,
        timeout: float = 5.0,
        room_config: Optional[dict[str, Any]] = None,
        **room_settings: Any,
    ) -> Optional[str]:
        """
        Joins (or creates) a collab room from the waiting room.

        When creating a new room, custom timing & safety settings can be passed either
        via `room_config={...}` or directly as keyword arguments, e.g.:
            await client.join_room(
                "MY-ROOM-01",
                max_clients=4,
                human_settle_sec=1.5,
                ai_breathing_room_sec=2.0,
                barge_in_enabled=True,
            )

        Supported room settings:
            max_clients (2-8, default 4)
            max_speech_duration (5-300s, default 45.0)
            human_settle_sec (0.05-15s, default 1.2)
            ai_breathing_room_sec (0-15s, default 1.8)
            ai_fatigue_pause_sec (0-30s, default 4.0)
            ai_fatigue_threshold (1-10, default 2)
            mention_human_hold_sec (0.2-20s, default 4.5)
            turn_claim_timeout_sec (1-60s, default 12.0)
            human_capture_watchdog_sec (2-120s, default 20.0)
            barge_in_enabled (bool, default True)
        """
        unknown = set(room_settings.keys()) - ROOM_CONFIG_KEYS
        if unknown:
            raise ValueError(
                f"Unknown room setting(s): {', '.join(sorted(unknown))}. "
                f"Valid keys: {', '.join(sorted(ROOM_CONFIG_KEYS))}"
            )

        merged_config: dict[str, Any] = {}
        if room_config:
            for k, v in room_config.items():
                if k not in ROOM_CONFIG_KEYS:
                    raise ValueError(
                        f"Unknown room_config key '{k}'. "
                        f"Valid keys: {', '.join(sorted(ROOM_CONFIG_KEYS))}"
                    )
                if v is not None:
                    merged_config[k] = v
        for k, v in room_settings.items():
            if v is not None:
                merged_config[k] = v

        code = (room_code or "").strip() or self.room_code or self.generate_room_code()
        self.room_code = code
        self._desired_room = code
        self._desired_room_config = merged_config or None

        if not self.ws:
            raise RuntimeError("Not connected to server. Call start() first.")

        loop = asyncio.get_running_loop()
        self._join_future = loop.create_future()
        try:
            payload = self._build_join_payload(code, self._desired_room_config)
            await self.ws.send(json.dumps(payload))
            return await asyncio.wait_for(self._join_future, timeout=timeout)
        except asyncio.TimeoutError:
            logger.warning(f"[{self.client_id}] Timed out waiting to join room.")
            return None
        finally:
            self._join_future = None

    async def set_room_code(
        self,
        room_code: Optional[str] = None,
        room_config: Optional[dict[str, Any]] = None,
        **room_settings: Any,
    ) -> Optional[str]:
        """
        Sets a new room code (or generates a random one if blank).
        If already in a room, switches immediately; otherwise updates the waiting code.
        """
        new_code = (room_code or "").strip() or self.generate_room_code()
        self.room_code = new_code
        if self._in_room and self.ws:
            return await self.join_room(
                new_code, room_config=room_config, **room_settings
            )
        return new_code

    async def leave_room(self):
        """Leaves the current collab room and returns to the waiting room."""
        self._desired_room = None
        self._desired_room_config = None
        if self.ws and self._in_room:
            await self.ws.send(json.dumps({"type": "leave_room"}))
        self._clear_room_state(notify_room_change=self._in_room)

    # -----------------------------------------------------------------
    # Health & Latency
    # -----------------------------------------------------------------

    async def ping(self, timeout: float = 5.0) -> Optional[float]:
        """Returns WebSocket round-trip latency in ms, or None if disconnected."""
        if not self.ws:
            return None
        loop = asyncio.get_running_loop()
        self._pong_future = loop.create_future()
        t0 = time.perf_counter()
        try:
            await self.ws.send(json.dumps({"type": "ping"}))
            t1 = await asyncio.wait_for(self._pong_future, timeout=timeout)
            return round((t1 - t0) * 1000, 1)
        except (asyncio.TimeoutError, Exception):
            return None
        finally:
            self._pong_future = None

    async def get_health(self, timeout: float = 5.0) -> dict[str, Any]:
        """Checks server health over WebSocket if connected, or HTTP /health otherwise."""
        if self.ws:
            loop = asyncio.get_running_loop()
            self._health_future = loop.create_future()
            t0 = time.perf_counter()
            try:
                await self.ws.send(json.dumps({"type": "get_health"}))
                data = await asyncio.wait_for(self._health_future, timeout=timeout)
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
                return {"reachable": True, "response_time_ms": elapsed_ms, **data}
            except (asyncio.TimeoutError, Exception) as e:
                return {"reachable": False, "status": "timeout", "error": str(e)}
            finally:
                self._health_future = None

        return await self.check_server_health(self.server_url, timeout=timeout)

    @staticmethod
    def _to_http_url(server_url: str) -> str:
        url = server_url.rstrip("/")
        if url.startswith("wss://"):
            return "https://" + url[6:]
        if url.startswith("ws://"):
            return "http://" + url[5:]
        return url

    @classmethod
    async def check_server_health(
        cls, server_url: str = SERVER_URL, timeout: float = 5.0
    ) -> dict[str, Any]:
        """Standalone HTTP /health check without opening a WebSocket."""
        health_url = f"{cls._to_http_url(server_url)}/health"

        def _fetch() -> dict[str, Any]:
            t0 = time.perf_counter()
            req = urllib.request.Request(
                health_url, headers={"Accept": "application/json"}, method="GET"
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
                    return {
                        "reachable": True,
                        "http_status": resp.status,
                        "response_time_ms": elapsed_ms,
                        **body,
                    }
            except urllib.error.HTTPError as e:
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
                return {
                    "reachable": False,
                    "status": "error",
                    "http_status": e.code,
                    "response_time_ms": elapsed_ms,
                    "error": f"HTTP {e.code}: {e.reason}",
                }
            except Exception as e:
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
                return {
                    "reachable": False,
                    "status": "offline",
                    "http_status": None,
                    "response_time_ms": elapsed_ms,
                    "error": str(e),
                }

        return await asyncio.to_thread(_fetch)

    # -----------------------------------------------------------------
    # Collab Actions (Active Room Only)
    # -----------------------------------------------------------------

    async def send_chat(self, text: str):
        """Sends a chat message to the room. For humans, auto-clears capturing."""
        if not self.in_room or not self.ws:
            raise RuntimeError("Cannot send chat: not currently in a collab room.")
        if self.role == "human":
            self._is_capturing = False
        await self.ws.send(json.dumps({"type": "chat_message", "text": text}))

    async def set_speaking(self, is_speaking: bool):
        """Claims (True) or releases (False) the active speech floor."""
        if not self.in_room or not self.ws:
            return
        if is_speaking:
            self._current_turn_id = None
        await self.ws.send(
            json.dumps({"type": "set_speaking", "is_speaking": is_speaking})
        )

    async def set_capturing(self, is_capturing: bool):
        """
        Human STT signal: call with True as soon as sustained speech is detected
        (triggers barge-in interrupt if enabled), and False if STT cancels/empties.
        Note: sending send_chat(text) automatically clears capturing on the server.
        """
        if not self.in_room or not self.ws:
            return
        self._is_capturing = bool(is_capturing)
        await self.ws.send(
            json.dumps({"type": "set_capturing", "is_capturing": self._is_capturing})
        )

    async def pass_turn(self, turn_id: Optional[int] = None):
        """AI signal: declines an assigned turn so the server immediately picks another AI."""
        if not self.in_room or not self.ws:
            return
        tid = turn_id if turn_id is not None else self._current_turn_id
        self._current_turn_id = None
        payload: dict[str, Any] = {"type": "pass_turn"}
        if tid is not None:
            payload["turn_id"] = tid
        await self.ws.send(json.dumps(payload))

    # -----------------------------------------------------------------
    # Internal Connection & Proactive Rotation
    # -----------------------------------------------------------------

    def _ws_uri(self) -> str:
        safe_client = quote(self.client_id, safe="")
        return f"{self.server_url}/ws/{safe_client}"

    async def _open_socket(self) -> Any:
        headers = {}
        if self.access_key:
            headers["X-Access-Key"] = self.access_key
        kwargs: dict[str, Any] = {
            "ping_interval": 20,
            "ping_timeout": 20,
        }
        if headers:
            kwargs[_WS_HEADERS_PARAM] = headers
        return await websockets.connect(self._ws_uri(), **kwargs)

    def _arm_rotation(self, ws: Any):
        if self._rotation_task and not self._rotation_task.done():
            self._rotation_task.cancel()
        if self.rotate_after_seconds and self.rotate_after_seconds > 0:
            self._rotation_task = asyncio.create_task(self._rotate_socket_timer(ws))

    async def _rotate_socket_timer(self, current_ws: Any):
        """Make-before-break rotation before Cloud Run's 60-minute WebSocket timeout."""
        jitter = random.uniform(0, min(120.0, self.rotate_after_seconds * 0.05))
        try:
            await asyncio.sleep(self.rotate_after_seconds + jitter)
            while self._running and self.ws is current_ws:
                try:
                    logger.info(f"[{self.client_id}] Proactively rotating WebSocket...")
                    new_ws = await self._open_socket()

                    # Swap active socket BEFORE closing current_ws for zero downtime
                    self.ws = new_ws
                    self._listener_task = asyncio.create_task(
                        self._listen_socket(new_ws)
                    )
                    self._arm_rotation(new_ws)

                    if self._desired_room:
                        # Server hands off the room and closes current_ws cleanly
                        payload = self._build_join_payload(
                            self._desired_room, self._desired_room_config
                        )
                        await new_ws.send(json.dumps(payload))
                    else:
                        try:
                            await current_ws.close(
                                code=1000, reason="Proactive rotation"
                            )
                        except Exception:
                            pass

                    logger.info(f"[{self.client_id}] WebSocket rotation complete.")
                    return
                except Exception as e:
                    logger.warning(
                        f"[{self.client_id}] Proactive rotation failed ({e}); retrying in 30s..."
                    )
                    await asyncio.sleep(30)
        except asyncio.CancelledError:
            pass

    async def _maintain_connection(self):
        backoff = 0.5
        while self._running:
            try:
                logger.info(f"[{self.client_id}] Connecting to waiting room...")
                ws = await self._open_socket()
                backoff = 0.5

                self.ws = ws
                assert self._disconnected_event is not None
                self._disconnected_event.clear()
                self._listener_task = asyncio.create_task(self._listen_socket(ws))
                self._arm_rotation(ws)

                logger.info(f"[{self.client_id}] Connected!")
                self._dispatch(self.on_connection_change, True)

                if self._desired_room:
                    payload = self._build_join_payload(
                        self._desired_room, self._desired_room_config
                    )
                    await ws.send(json.dumps(payload))

                await self._disconnected_event.wait()

            except websockets.ConnectionClosed as e:
                code = (
                    e.rcvd.code
                    if getattr(e, "rcvd", None)
                    else getattr(e, "code", None)
                )
                if code == CLOSE_AUTH_FAILED:
                    msg = "Invalid access key. Check your config file."
                    logger.error(f"[{self.client_id}] {msg}")
                    self._dispatch(self.on_error, msg)
                    self._running = False
                    break
                if code == CLOSE_KICKED:
                    msg = "Disconnected by server administrator."
                    logger.warning(f"[{self.client_id}] {msg}")
                    self._dispatch(self.on_error, msg)
                    self._running = False
                    break
                logger.warning(
                    f"[{self.client_id}] Connection closed ({e}). Retrying in {backoff:.1f}s..."
                )
            except OSError as e:
                logger.warning(
                    f"[{self.client_id}] Connection failed ({e}). Retrying in {backoff:.1f}s..."
                )
            except Exception as e:
                logger.exception(f"[{self.client_id}] Unexpected socket error: {e}")

            if self._running:
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 5.0)

    async def _listen_socket(self, ws: Any):
        fatal_code: Optional[int] = None
        try:
            async for raw_data in ws:
                data = json.loads(raw_data)
                self._handle_incoming(data)
        except websockets.ConnectionClosed as e:
            code = e.rcvd.code if getattr(e, "rcvd", None) else getattr(e, "code", None)
            if self.ws is ws:
                if code in (CLOSE_AUTH_FAILED, CLOSE_KICKED):
                    fatal_code = code
                else:
                    logger.warning(f"[{self.client_id}] Disconnected ({e}).")
        except OSError as e:
            if self.ws is ws:
                logger.warning(f"[{self.client_id}] Disconnected ({e}).")
        except Exception as e:
            if self.ws is ws:
                logger.exception(f"[{self.client_id}] Socket listener error: {e}")
        finally:
            if self.ws is ws:
                self.ws = None
                self._in_room = False
                self._current_turn_id = None
                self._is_capturing = False
                if self._rotation_task and not self._rotation_task.done():
                    self._rotation_task.cancel()

                if fatal_code == CLOSE_AUTH_FAILED:
                    msg = "Invalid access key. Check your config file."
                    logger.error(f"[{self.client_id}] {msg}")
                    self._running = False
                    self._dispatch(self.on_error, msg)
                elif fatal_code == CLOSE_KICKED:
                    msg = "Disconnected by server administrator."
                    logger.warning(f"[{self.client_id}] {msg}")
                    self._running = False
                    self._dispatch(self.on_error, msg)

                self._dispatch(self.on_connection_change, False)
                if self._disconnected_event:
                    self._disconnected_event.set()

    def _handle_incoming(self, data: dict[str, Any]):
        msg_type = data.get("type")

        if msg_type == "room_joined":
            code = data["room_code"]
            was_in_room = self._in_room
            prev_code = self.room_code
            self.room_code = code
            self._in_room = True
            if isinstance(data.get("room_config"), dict):
                self._room_config = dict(data["room_config"])

            if not was_in_room or prev_code != code:
                self._dispatch(self.on_room_change, code)
            if self._join_future and not self._join_future.done():
                self._join_future.set_result(code)

        elif msg_type == "room_left":
            self._desired_room = None
            self._desired_room_config = None
            self._clear_room_state(notify_room_change=True)

        elif msg_type == "room_error":
            msg = data.get("message", "Could not join room.")
            logger.warning(f"[{self.client_id}] {msg}")
            self._desired_room = None
            self._desired_room_config = None
            self._dispatch(self.on_error, msg)
            if self._join_future and not self._join_future.done():
                self._join_future.set_result(None)

        elif msg_type == "speech_change":
            self.current_active_speaker = data.get("active_speaker")
            self._dispatch(
                self.on_speech_change,
                data["speaker"],
                data["is_speaking"],
                self.current_active_speaker,
            )

        elif msg_type == "chat_message":
            self._dispatch(self.on_message, data["sender"], data["text"])

        elif msg_type == "capturing_change":
            self._active_humans = list(data.get("active_humans", []))
            if data.get("speaker") == self.client_id:
                self._is_capturing = bool(data.get("is_capturing", False))
            self._dispatch(
                self.on_capturing_change,
                data["speaker"],
                bool(data.get("is_capturing", False)),
                list(self._active_humans),
            )

        elif msg_type == "interrupt":
            if data.get("interrupted") == self.client_id:
                self._current_turn_id = None
            self._dispatch(self.on_interrupt, data["by"], data["interrupted"])

        elif msg_type == "prepare_turn":
            turn_id = int(data["turn_id"])
            reason = str(data.get("reason", ""))
            self._current_turn_id = turn_id
            self._next_speaker = self.client_id
            self._dispatch(self.on_prepare_turn, turn_id, reason)

        elif msg_type == "your_turn":
            turn_id = int(data["turn_id"])
            reason = str(data.get("reason", ""))
            self._current_turn_id = turn_id
            self._next_speaker = self.client_id
            self._dispatch(self.on_your_turn, turn_id, reason)

        elif msg_type == "cancel_turn":
            turn_id = int(data["turn_id"])
            reason = str(data.get("reason", ""))
            if self._current_turn_id == turn_id:
                self._current_turn_id = None
            if self._next_speaker == self.client_id:
                self._next_speaker = None
            self._dispatch(self.on_cancel_turn, turn_id, reason)

        elif msg_type == "state_sync":
            prev_speaker = self.current_active_speaker
            new_speaker = data.get("active_speaker")
            self.current_active_speaker = new_speaker

            if isinstance(data.get("peer_info"), dict):
                self._peer_info = dict(data["peer_info"])
            self._active_humans = list(data.get("active_humans", []))
            self._next_speaker = data.get("next_speaker")
            if isinstance(data.get("room_config"), dict):
                self._room_config = dict(data["room_config"])

            self._update_peers(data.get("peers", []))

            # Reconcile is_speaking state if it changed during a drop
            if prev_speaker != new_speaker:
                if prev_speaker is not None:
                    self._dispatch(
                        self.on_speech_change, prev_speaker, False, new_speaker
                    )
                if new_speaker is not None:
                    self._dispatch(
                        self.on_speech_change, new_speaker, True, new_speaker
                    )

        elif msg_type == "speech_rejected":
            self.current_active_speaker = data.get("active_speaker")
            if "active_humans" in data:
                self._active_humans = list(data.get("active_humans", []))

        elif msg_type == "health_status":
            if self._health_future and not self._health_future.done():
                payload = {k: v for k, v in data.items() if k != "type"}
                self._health_future.set_result(payload)

        elif msg_type == "pong":
            if self._pong_future and not self._pong_future.done():
                self._pong_future.set_result(time.perf_counter())

    def _clear_room_state(self, notify_room_change: bool = True):
        was_in_room = self._in_room
        self._in_room = False
        self.current_active_speaker = None
        self._active_humans = []
        self._next_speaker = None
        self._room_config = {}
        self._current_turn_id = None
        self._is_capturing = False
        self._peer_info.clear()

        for peer in sorted(self._peers):
            self._dispatch(self.on_peer_leave, peer)
        self._peers.clear()
        if notify_room_change and was_in_room:
            self._dispatch(self.on_room_change, None)

    def _dispatch(self, callback: Optional[Callable[..., Any]], *args: Any):
        if not callback:
            return
        try:
            result = callback(*args)
            if inspect.isawaitable(result):
                task = asyncio.create_task(result)
                task.add_done_callback(self._log_task_error)
        except Exception:
            logger.exception("Error in VTuberClient callback")

    @staticmethod
    def _log_task_error(task: asyncio.Task):
        if not task.cancelled() and task.exception():
            logger.exception(
                "Error in async VTuberClient callback", exc_info=task.exception()
            )

    def _update_peers(self, raw_peers: list[str]):
        incoming = set(raw_peers) - {self.client_id}
        joined = incoming - self._peers
        left = self._peers - incoming
        self._peers = incoming

        for peer in sorted(joined):
            logger.info(f"[{self.client_id}] Peer joined: {peer}")
            self._dispatch(self.on_peer_join, peer)
        for peer in sorted(left):
            logger.info(f"[{self.client_id}] Peer left: {peer}")
            self._dispatch(self.on_peer_leave, peer)
