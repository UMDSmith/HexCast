# Net Dive

A badge that shows on stream while your AI co-host or bot looks something up: a web search, a page, a video. Viewers see why there is a pause. Your bot says when it starts and when it is done.

Made by [JocTeev](https://www.twitch.tv/jocteev) and shared with Hexcast.

Hexcast does not know your bot. Whatever runs the AI calls the two addresses below. Install **Net Dive** from the **+** tab (or `python hexcast.py plugins install net_dive`).

- **Panel:** `http://<host>:4747/net-dive`
- **OBS browser source:** `http://<host>:4747/net-dive/overlay` (1920×1080, stretched over the whole canvas)

Contents: [Set it up](#set-it-up) · [From your bot](#from-your-bot) · [Where the badge sits](#where-the-badge-sits) · [Look](#look) · [API](#api)

## Set it up

1. Open the **Net Dive** tab and copy the address under **OBS browser source**.
2. In OBS add a **Browser** source with that address, 1920×1080, covering the whole canvas, and put the same source in your other scenes with **Add Existing**.
3. Press **Show it for 4 seconds** to see the badge in OBS.
4. Drag the dashed box to where the badge goes; drag a corner to resize it. The badge scales with its box.

## From your bot

```
/net-dive/api/start?kind=web&query=weather tonight    → {"ok": true, "id": "3f9c..."}
/net-dive/api/stop?id=3f9c...
```

- `kind` picks the second line: `web` (searching the web), `page` (reading a page), `video` (watching a video). Anything else counts as `web`.
- `query` is what is being looked up. For a page or a video, a full address is shortened to the site (`example.com`). Untick **Show what is being looked up** to keep it off screen.
- Several lookups can run at once; the badge stays up until the last one stops. `stop` without an `id` stops all of them.
- The badge never flashes on and off: it stays for at least **Shortest time on screen** (2.5 seconds out of the box).
- A start that is never stopped comes off by itself after 90 seconds, so a crashed bot cannot leave the badge up.

## Where the badge sits

With the **[OBS Link](obs_link.md)** plugin installed and connected there is a tab per OBS scene over a real picture of that scene. Each scene can have its own place, or **Hide the badge in this scene**; scenes you have not placed use **All scenes**. The badge follows OBS when you switch scenes.

Without OBS Link one placement is used everywhere.

## Look

The title (`LOOKING IT UP` out of the box), the second line for each kind, the accent colour and the colour of what is looked up are on the tab under **Look**. **Enabled** switches the badge off without touching your bot.

## API

Every address takes GET (values in the address) or POST (a JSON body).

```
/net-dive/api/start?kind=web&query=...   → the badge goes up; answers an id
/net-dive/api/stop?id=...                → that lookup is done (no id: all of them)
/net-dive/api/test?seconds=4             → show the badge for a few seconds (kind, query)
/net-dive/api/status                     → on or off, lookups running, how many so far, whether OBS is reachable
GET|POST /net-dive/api/config            → the settings
```

`config` takes `enabled`, `title`, `show_query`, `min_seconds`, `kinds` (`{"web": "...", "page": "...", "video": "..."}`; the ones you send are changed), `colors` (`a` the accent, `b` what is looked up, `bg` the panel), and one box at a time:

```json
{"placement": {"scene": "Talk", "box": {"x": 3, "y": 78, "w": 30, "h": 11}}}
```

The numbers are % of the screen. `"hidden": true` hides the badge in that scene, `"box": null` puts the scene back on the shared placement. Settings are kept in `config/net_dive.json`.
