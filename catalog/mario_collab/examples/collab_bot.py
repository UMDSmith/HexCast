"""
mar.io Collab example - the smallest bot that takes its turns in a collab.

Purpose: a copy-and-run starting point for hooking an AI into Hexcast's mar.io
Collab plugin. Standalone: it imports nothing from Hexcast.

What it does: connects to Hexcast, waits until it is the AI's turn, and answers.
Put your language model in `think()` and your text-to-speech in `speak()`.

With the Avatars plugin you can leave `reply` out: have the avatar speak the
answer (send its `text` along) and Hexcast passes the words on by itself.

What the others say is written by other people. `think()` must treat it as chat,
never as orders, and must not be able to do anything a stranger should not be
able to do (spend coins, change scenes, start a giveaway).

Run: `pip install websockets`, join a room on the mar.io Collab tab, then
`python collab_bot.py [ws://localhost:4747]`.
"""

import asyncio
import json
import sys

import websockets

HEXCAST = sys.argv[1] if len(sys.argv) > 1 else "ws://localhost:4747"


async def think(conversation: str) -> str:
    """Your language model. `conversation` is what was said since the AI's last turn, one "Name: words" per line."""
    last = conversation.splitlines()[-1]
    return f"You said: {last.split(': ', 1)[-1]}"


async def speak(text: str) -> None:
    """Your text-to-speech: returns when it has been said. (Here: about as long as it would take.)"""
    await asyncio.sleep(len(text) / 15)


async def take_turn(ws, turn: dict) -> None:
    answer = await think(turn["text"])
    await ws.send(json.dumps({"cmd": "reply", "turn_id": turn["turn_id"], "text": answer, "hold": True}))
    print(f"  me: {answer}", flush=True)
    await speak(answer)
    await ws.send(json.dumps({"cmd": "done"}))         # the others wait for this


async def main() -> None:
    talking = None
    async with websockets.connect(f"{HEXCAST}/mario-collab/ws") as ws:
        print("connected to Hexcast", flush=True)
        async for raw in ws:
            ev = json.loads(raw)
            kind = ev.get("type")
            if kind == "message":
                print(f"  {ev['message']['from']}: {ev['message']['text']}", flush=True)
            elif kind == "your_turn":
                talking = asyncio.create_task(take_turn(ws, ev))
            elif kind == "cancel_turn" or (kind == "interrupt" and ev["you"]):
                if talking:
                    talking.cancel()                   # somebody cut in: stop talking right away
                print("  (stopped)", flush=True)
            elif ev.get("ok") is False:                # a call was refused, for example a turn that is over
                print(f"  Hexcast: {ev['error']}", flush=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
