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

Everything under **Look** is saved as you change it and shows in the picture of the badge above it. **Enabled** switches the badge off without touching your bot.

- **Words**: the title (`LOOKING IT UP` out of the box) and the second line for each kind.
- **Font and colours**: the font, the weight and colour of the title, the accent colour and the colour of what is looked up. Leave the font empty for the system font, pick one from the list, type any [Google Fonts](https://fonts.google.com) name, or press **Upload** for a font file (ttf, otf, woff, woff2). A Google font is fetched from the internet by OBS; an uploaded one works with no internet. Fonts uploaded on the Twitch tab are in the list too, and the other way round.
- **Background**: solid, gradient, animated gradient, glass, outlined frame, neon glow, a picture, or none (words only, with a shadow). Each has its own settings: colour and see-through, second colour and angle, line thickness, how much the picture is darkened, rounded corners. **Upload** adds a picture (png, jpg, gif, webp, apng).
- **Animation**: what moves **while it is looking** (spinning ring, bouncing dots, sound bars, radar sweep, sonar pulse, orbit, magnifying glass, nothing), the **line along the bottom** (scanning, filling up, pulsing, none), **how it comes in** (rise, drop, from the left or right, pop, zoom, unfold, flip, blur, glitch, fade, none), **how it leaves** (fade, the way it came, shrink, float up, sink, vanish), how long coming and going take, and the dots that count after the title. **Play it coming and going** shows the entrance and exit in the picture.

## API

Every address takes GET (values in the address) or POST (a JSON body).

```
/net-dive/api/start?kind=web&query=...   → the badge goes up; answers an id
/net-dive/api/stop?id=...                → that lookup is done (no id: all of them)
/net-dive/api/test?seconds=4             → show the badge for a few seconds (kind, query)
/net-dive/api/status                     → on or off, lookups running, how many so far, whether OBS is reachable
GET|POST /net-dive/api/config            → the settings
GET|POST /net-dive/api/fonts             → the uploaded fonts; POST a `file` to add one
GET|POST /net-dive/api/pictures          → the uploaded background pictures; POST a `file` to add one
```

`config` takes `enabled`, `title`, `show_query`, `min_seconds`, `kinds` (`{"web": "...", "page": "...", "video": "..."}`; the ones you send are changed), `colors` (`a` the accent, `b` what is looked up, `bg` the panel, any CSS colour), `style` (below; the ones you send are changed), and one box at a time:

```json
{"placement": {"scene": "Talk", "box": {"x": 3, "y": 78, "w": 30, "h": 11}}}
```

The numbers are % of the screen. `"hidden": true` hides the badge in that scene, `"box": null` puts the scene back on the shared placement. Settings are kept in `config/net_dive.json`.

`style`:

| Key | What it is |
| --- | --- |
| `font` | a font name; empty is the system font |
| `weight` | the title, 100 to 900 |
| `title_color` | the title's colour |
| `bg` | `solid`, `gradient`, `animated`, `glass`, `frame`, `glow`, `image`, `none` |
| `bg2`, `angle` | the second colour and the angle of `gradient` and `animated` |
| `blur` | px, for `glass` |
| `border` | the line of `frame` and `glow`, in % of the badge's height (0 to 12) |
| `image`, `dim` | the picture of `image` (an address, such as `/media/overlays/panel.png`) and how much it is darkened (0 to 1) |
| `radius` | rounded corners, in % of the badge's height (0 to 50) |
| `working` | `ring`, `dots`, `bars`, `radar`, `pulse`, `orbit`, `search`, `none` |
| `bar` | the line along the bottom: `scan`, `fill`, `pulse`, `none` |
| `dots` | `true` or `false`: the dots that count after the title |
| `enter` | `rise`, `drop`, `left`, `right`, `pop`, `zoom`, `unfold`, `flip`, `blur`, `glitch`, `fade`, `none` |
| `exit` | `fade`, `same` (the entrance backwards), `zoom`, `up`, `down`, `none` |
| `anim_seconds` | how long coming and going take (0.05 to 3) |

```json
{"style": {"font": "Orbitron", "bg": "glow", "working": "radar", "enter": "glitch"}}
```
