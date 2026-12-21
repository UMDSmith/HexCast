# Countdown — customisable countdown timer overlay

A single countdown timer you position on a scaled 1920×1080 stage exactly like
the chat window — count down a fixed duration, or count down to a wall-clock
time. The server owns the authoritative remaining time and streams it to the
overlay, which anchors to it and ticks locally, so clock skew between machines
never matters. Resolution is to the second.

Everything lives under `/countdown/*`.

---

## Two ways to run it

- **Duration** — count down a fixed span (H:M:S) from the moment you press
  Start.
- **Target** — count down to a wall-clock time, server-local (e.g. `22:00`).
  If that time has already passed today it rolls to tomorrow.

**Autostart** begins the countdown the moment an overlay connects — useful for
a "Starting soon" scene that should just run when OBS loads it.

---

## Install

Open the **+** tab in the top bar, find **Countdown** and press **Install**. The tab appears straight away, and the
Python packages it needs are installed for you - no restart. From a terminal:
`python hexcast.py plugins install countdown`. (More in [Plugins](plugins.md).)

---

## Browser source

| Source | URL |
| --- | --- |
| Countdown | `http://localhost:4747/countdown/overlay` |

Add it as a 1920×1080 Browser source — it scales to whatever size you give it,
so everything keeps its proportions. Uncheck **Shutdown source when not
visible**.

---

## Styling & placement

All from the panel at `/countdown`:

- **Text & format** — optional caption above/below the digits, text shown at
  zero, hours shown always/never/auto, font family/size/weight/spacing,
  colors, outline, drop shadow.
- **Background** — the same styles as the chat overlay: solid, gradient,
  glass blur, border frame, glow, image (cover), or a 9-slice image frame.
  The image library is shared with the Twitch chat/alert overlays, so a
  background uploaded in any of them shows up in all three.
- **Placement** — drag boxes on a 1920×1080 stage: a blue box for the
  digits/caption, a red box (or full-screen) for the background panel.

Settings persist in `config/countdown.json`.

---

## A place per OBS scene

With the [OBS Link](obs_link.md) plugin connected, a row of scene tabs appears on the **Placement** card. Pick a
scene: the boxes then set where the timer sits while that scene is live, over a picture of that scene, and **Hide the
timer in this scene** keeps it off screen there. Fonts, colours and the timer itself are the same in every scene. A
scene you have not touched uses **All scenes**; **Same as all scenes** drops a scene's own place. Press **Save
settings** to keep it. The overlay follows OBS within a second of a scene switch. Without OBS Link there are no tabs
and there is one place.

```
POST /countdown/api/config  {"scene": "Starting", "box_x": 10, "box_y": 70, "box_w": 30, "box_h": 20}
POST /countdown/api/config  {"scene": "Gaming", "hidden": true}
POST /countdown/api/config  {"scene": "Gaming", "reset": true}
GET  /countdown/api/config?scene=Gaming
```

A source opened with `?scene=Gaming` always shows that scene's place. The places are kept in
`config/countdown_scenes.json`.

## Media cues

Auto-fire soundboard clips against the master timer — add **as many as you
like** (or none) with the **+ Add clip** button, each anchored to its own
countdown threshold. Every cue names a library (audio or video), a clip, an
anchor, and a number of seconds remaining:

- **End at … s left** — the clip *finishes* at that threshold. On **Start**
  (or autostart) the server reads the clip's playable length — honouring any
  start/end trim saved in the clip's editor — and counts backwards to trigger
  the start at the right moment. `0` seconds left = the clip ends exactly at
  0:00 (e.g. intro music finishing as the timer hits zero).
- **Start at … s left** — the clip *starts* the instant the countdown reaches
  that threshold. No length maths — it just fires when the master timer hits
  the given number of seconds remaining.

The **On** switch on each row arms or disarms that cue without deleting it;
the **✕** removes the row. All cues share the one master timer.

**Hide countdown timer while it plays.** Tick it on a row and the countdown's
numbers and words (the digits, the caption and the text at zero) fade off the
overlay when that cue's clip starts, and come back when the clip has played its
length, so a video runs without the timer over it. The length is the one the
soundboard plays (its trimmed length). The background panel stays. Details:

- Two hiding cues that overlap keep the timer hidden until the later one is over.
- Pausing the countdown leaves it hidden (the clip plays on); **Reset**, or
  **Start** again, shows it at once.
- A clip that does not play (not in the library any more, or still in its
  cooldown) hides nothing. A clip whose length cannot be read keeps the timer
  hidden until Reset or the next Start.
- The countdown cannot tell when a clip is stopped early from the soundboard: it
  shows again after the clip's full length.
- The Timer card says **hidden while a clip plays** meanwhile.

Details worth knowing:

- Cues fire through the soundboard's own play path, so each clip's saved
  position, scale, volume, trim and cooldown all apply. Clips play on the
  **soundboard overlay** (`/overlay`), not the countdown overlay — both
  browser sources need to be in the scene.
- Cues are armed when you press Start. Saved while the countdown runs (a tick
  box changed, a cue added, removed or moved), they count for that run: a cue
  that already played does not play again, and a new one whose moment has gone
  by is not played the moment you press Save.
- Pause cancels the pending cues; Resume re-arms them against the new end
  time (a clip that already fired won't fire twice in the same run).
- For an **End at** cue whose clip is longer than the time remaining, it
  fires immediately as a best effort.
- After Countdown is updated, an open countdown overlay loads itself again (it
  notices when it reconnects), so OBS does not keep running the page from before.
  An open Countdown tab shows **Countdown was updated** instead: reload it before
  you press Save or Start. (A page from before Countdown 1.2.1 cannot notice:
  refresh its browser source once.) Cues saved from an older page keep their
  **Hide** tick as it was.

---

## HTTP API

| Endpoint | What it does |
| --- | --- |
| `GET /countdown/api/status` | connected overlay count + timer snapshot |
| `GET /countdown/api/config` | full config as JSON |
| `POST /countdown/api/config` | merge-and-save any subset of config keys |
| `POST /countdown/api/timer` | `{"action": "start" \| "pause" \| "resume" \| "reset"}` — start also accepts `"seconds"` for an ad-hoc duration that ignores the configured mode |

Examples:

```
curl -X POST http://localhost:4747/countdown/api/timer -H "Content-Type: application/json" -d "{\"action\":\"start\"}"
curl -X POST http://localhost:4747/countdown/api/timer -H "Content-Type: application/json" -d "{\"action\":\"start\",\"seconds\":90}"
curl -X POST http://localhost:4747/countdown/api/config -H "Content-Type: application/json" -d "{\"label\":\"Starting soon\"}"
```

Media cues are settable over `POST /countdown/api/config` like everything
else, as a `media_cues` array. Each entry is an object:

```json
{
  "media_cues": [
    {"enabled": true, "kind": "audio", "name": "intro", "anchor": "end",   "offset": 0},
    {"enabled": true, "kind": "video", "name": "sting",  "anchor": "start", "offset": 30, "hide": true}
  ]
}
```

`anchor` is `"end"` (clip finishes at `offset` seconds remaining) or
`"start"` (clip fires when the countdown reaches `offset` seconds remaining).
`hide` (default `false`) hides the countdown's numbers and words while that
clip plays. The timer snapshot (`/countdown/api/status`, the `timer` messages)
has `"cue_hidden": true` while they are hidden.
Posting `media_cues` replaces the whole list. The legacy single-cue keys
(`media_enabled` / `media_kind` / `media_name` / `media_end_offset`) are still
read once and migrated into a one-element `media_cues` list automatically.

---

## Storage

Everything persists in `config/countdown.json`. Timer state itself is
in-memory and resets on restart. No tokens, no secrets — same security
posture as the rest of Hexcast: no auth, keep it on the LAN.
