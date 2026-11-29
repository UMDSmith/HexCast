# Chips

Small labels you put anywhere on the screen, each with an optional countdown:
`RAID 4:12`, `DOUBLE XP 0:45`, `BRB`. You add them in the panel, or a bot sends
them. A chip with a countdown takes itself off at 0:00.

Chips is a plugin: open the **+** tab, find **Chips** and press **Install** (or
`python hexcast.py plugins install chips`).

- **Panel:** `http://<host>:4747/chips`
- **OBS browser source:** `http://<host>:4747/chips/overlay` (1920×1080,
  stretched over the whole canvas; it scales to any size). Uncheck **Shutdown
  source when not visible**.

## How it works

- **Every chip has its own spot.** In the panel, **Place the chips** shows the
  real overlay. Drag a chip to where you want it.
- **A spot is remembered by the chip's name.** When `RAID` shows up again next
  week, from you or from a bot, it lands where you last dragged it. The name is
  the chip's label (upper and lower case count as the same), or its `id` if the
  bot gave it one.
- **Chips nobody has placed stack up.** They appear under the **New chips land
  here** marker, one under another. Drag the marker to move that spot. **Back
  to the stack** in the chip list forgets a chip's spot.
- **Countdowns run by themselves.** The overlay counts down to the chip's end
  time every second. Nothing has to be sent while it runs, and the chip drops
  off at 0:00. Times of an hour or more show as `1:05:00`.
- **A chip is never cut off by the edge of the screen.** One that would hang
  off the right or bottom is nudged back in.
- **Chips survive a restart.** The list is kept in `config/chips_list.json`,
  and an overlay that reloads gets the current list straight away.

### Colors

A chip can be given a color. One that isn't takes the next color from the
panel's **Default colors**, and keeps it while it's on screen, so the other
chips don't change color when one drops off. The list starts as cyan, green
and violet; change, add or remove colors as you like (up to 12).

The label is drawn in the chip's color, and so is the border. The countdown
digits have their own color (white to start with).

## API

```
PUT|POST /chips/api/chips     replace the whole list
GET      /chips/api/chips     the chips on screen now

GET|POST /chips/api/set       add one chip, or change the one with the same name
GET|POST /chips/api/remove    ?label=... or ?id=...
GET|POST /chips/api/clear     take every chip off
GET|POST /chips/api/place     ?label=...&x=80&y=5   move it and remember the spot
                              (no x and y: forget the spot, back to the stack)

GET|POST /chips/api/show · /chips/api/hide
GET      /chips/api/status    overlays connected, visible, chip count
GET|POST /chips/api/config    the look (merge-and-save any subset of keys)
```

`set`, `remove`, `clear`, `place`, `show` and `hide` work as a plain **GET with
query parameters** or a **POST with the same fields as JSON**, for bots that
can only fetch URLs.

### A chip

| field | meaning |
|---|---|
| `label` | Any short text (up to 60 characters). |
| `ends_at` | Optional. Unix seconds to count down to. |
| `seconds` | Optional, instead of `ends_at`: count down this many seconds from now. Use it when the bot's clock may not match the Hexcast PC's. |
| `color` | Optional, for example `#22d3ee`. Without it the chip takes the next default color. |
| `x`, `y` | Optional spot in percent of the screen (the chip's top-left corner; `0, 0` is the top left of the screen). Without them the chip goes to its remembered spot, or to the stack. |
| `id` | Optional name to know the chip by. Give one when the label changes while the chip is up (`BOSS 80%`, `BOSS 60%`), so it stays the same chip in the same spot. |

With neither `ends_at` nor `seconds` the chip is a plain label that stays until
it is removed. A chip whose end time has already passed is not shown.

At most 24 chips are on screen at once.

### Replace the whole list

```bash
curl -X PUT http://localhost:4747/chips/api/chips \
  -H "Content-Type: application/json" \
  -d '{"chips":[{"label":"RAID","ends_at":1764122400.0,"color":"#22d3ee"},
                {"label":"DOUBLE XP","seconds":300},
                {"label":"BRB"}]}'
```

The list replaces the current one, and an empty list clears the screen. Send it
only when the list changes. A chip that is in both the old and the new list
keeps its color and its spot.

`GET /chips/api/chips` returns the same shape back:

```json
{"ok": true, "now": 1764122148.2,
 "chips": [{"id": "raid", "label": "RAID", "ends_at": 1764122400.0,
            "color": "#22d3ee", "x": 80.0, "y": 5.0, "slot": 0}]}
```

`now` is the Hexcast server's clock. The overlay counts down against it rather
than its own, so a streaming PC whose clock is a little off still shows the
right time left. `slot` is which default color the chip takes when it has none
of its own. `x` and `y` are `null` for a chip in the stack.

### One chip at a time

```
GET /chips/api/set?label=BRB&seconds=300        add it, or restart its countdown
GET /chips/api/set?label=BRB&color=%23ff9f1c    change only its color
GET /chips/api/remove?label=BRB
```

When `set` changes a chip that is already up, anything you leave out is kept.
`seconds=0` takes the chip off.

## Look

Everything on the panel applies live, with no Save button:

- **Default colors:** the list a chip with no color picks from.
- **Text:** any Google Font, size, weight, letter spacing, UPPERCASE, the
  countdown's color, outline and shadow.
- **Chip:** no background, solid or glass; background color and opacity;
  border width (in the chip's color); corner radius; padding; the gap between
  stacked chips; and overall opacity.

The panel's preview doesn't count as a connected overlay. Chips can be placed
while they are hidden; the preview shows them dimmed.
