# Chips

Small labels you put anywhere on the screen. A chip can carry:

- a **countdown**: `RAID 4:12`. It takes itself off at 0:00.
- a **timer that counts up**: `LIVE 1:02:10`.
- a **number**: a counter (`DEATHS 7`), a total (`TIPS $120.00`), or either with
  a goal (`SUBS 12 / 50`). It counts up or down when you or a bot say so.
- nothing but its text: `BRB`.

You add and change them in the panel, or a bot does it over the API. A
**permanent** chip stays until it is removed by name.

Chips is a plugin: open the **+** tab, find **Chips** and press **Install** (or
`python hexcast.py plugins install chips`).

- **Panel:** `http://<host>:4747/chips`
- **OBS browser source:** `http://<host>:4747/chips/overlay` (1920×1080,
  stretched over the whole canvas; it scales to any size). Uncheck **Shutdown
  source when not visible**.

## How it works

- **Every chip has its own spot.** In the panel, **Place the chips** shows the
  real overlay. Drag a chip to where you want it.
- **Or send it straight to a key spot.** Click a chip in the preview (or pick it
  under **Chip to place**) and press one of the nine squares under **Send it
  to**: a corner, the middle of a side, or the middle of the screen. **Center
  left ↔ right** and **Center top ↕ bottom** center it along one line only and
  leave the other as it is. **Gap from the edge** is how far a chip in a corner
  or on a side stays from the edge of the screen, in pixels of a 1920x1080
  screen. **X %**, **Y %** and **Held by its** are for typing an exact spot.
- **A chip is held by one point.** The yellow dot in the preview marks it. A
  chip sent to the center is held by its center, so it stays centered when its
  text gets longer (a countdown passing an hour, a total growing). A chip in a
  right-hand corner is held by that corner and grows to the left. A chip you
  only ever dragged is held by its top-left corner, as before. Dragging a chip
  does not change which point holds it.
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
- **Chips survive a restart.** The list, with every number and every spot, is
  kept in `config/chips_list.json`, and an overlay that reloads gets the
  current list straight away.

### Permanent chips

Tick **Permanent** when you add a chip (or send `permanent=1`) and it stays
until it is removed by name. It stays through:

- a restart, like every chip;
- a bot sending a new list (`PUT /chips/api/chips`);
- **Remove all but permanent** and `/chips/api/clear`;
- its own countdown ending. It then sits at `0:00` until it is given a new time.

Use it for anything that should always be there: a sub goal, a tip total, a
death counter. **Hide** takes a chip off screen without losing it: it keeps its
number and its spot, a bot can keep counting it, and **Show** brings it back.

### Numbers and goals

Pick **A number** in the panel, or send `value`. `prefix`, `suffix` and
`decimals` say how it is written:

| what you send | what the chip shows |
|---|---|
| `label=DEATHS&value=7` | `DEATHS 7` |
| `label=TIPS&value=120&prefix=$&decimals=2` | `TIPS $120.00` |
| `label=SUBS&value=12&goal=50` | `SUBS 12 / 50` |
| `label=RAISED&value=1250&goal=2000&prefix=$` | `RAISED $1,250 / $2,000` |

With a goal, the chip fills with its color from the left as the number gets
closer (switch that off with **Fill up toward the goal** on the panel). The
number is allowed to pass the goal, and to go below zero.

In the panel, **−** and **+** on a chip's row count it down or up by the amount
in the box between them. **Edit** loads the chip into the form so you can
change its label, goal, color or anything else while it is on screen.

### Colors

A chip can be given a color. One that isn't takes the next color from the
panel's **Default colors**, and keeps it while it's on screen, so the other
chips don't change color when one drops off. The list starts as cyan, green
and violet; change, add or remove colors as you like (up to 12).

The label is drawn in the chip's color, and so is the border. The time and the
number have their own color (white to start with).

### A font, size and alignment of its own

Press **Edit** on a chip to give it its own **Font** (any Google Font), **Text
size**, **Chip width** and **Align text**. Left blank, the font and size are the
shared ones under **Text**. A chip is normally exactly as wide as its text, so
alignment shows once you give it a width; the width is a minimum, and a longer
text still makes the chip grow. All four are remembered by the chip's name, like
its spot, so a chip a bot sends again comes back looking the same.

## A place per OBS scene

With the [OBS Link](obs_link.md) plugin connected, a row of scene tabs appears above the preview under **Place the chips**. Pick a scene and drag a chip (or use the **Send it to** buttons): that spot is for that scene only. A chip you do not place there sits where it is in every scene. **Hide this chip in this scene** keeps it off screen in that scene, and **Same as all scenes** drops the scene's own spot.

The overlay follows OBS: when you switch scenes, chips move within a second. Over the API, add `scene` to `/place`:

```
/chips/api/place?label=RAID&scene=Gaming&at=top-right     its spot in Gaming
/chips/api/place?label=RAID&scene=Gaming&hide=1           not shown in Gaming
/chips/api/place?label=RAID&scene=Gaming                  the same as every scene again
```

## API

```
PUT|POST /chips/api/chips     replace the whole list
GET      /chips/api/chips     the chips on screen now

GET|POST /chips/api/set       add one chip, or change the one with the same name
GET|POST /chips/api/add       ?label=...&by=1   count its number up
GET|POST /chips/api/sub       ?label=...&by=1   count its number down
GET|POST /chips/api/remove    ?label=... or ?id=...
GET|POST /chips/api/clear     take every chip off but the permanent ones
                              (?all=1 takes those too)
GET|POST /chips/api/place     move it and remember the spot:
                              ?label=...&at=center          a key spot: top-left, top, top-right,
                                                            left, center, right, bottom-left,
                                                            bottom, bottom-right
                              ?label=...&at=top-right&margin=40   with your own gap from the edge (px)
                              ?label=...&x=80&y=5           percent of the screen (top-left corner)
                              ?label=...&x=50&y=92&anchor=bottom   ... of the point named in anchor
                              ?label=...&x=50&anchor=top    one of x / y alone: only that line moves
                              ?label=...                    forget the spot, back to the stack

GET|POST /chips/api/show · /chips/api/hide
GET      /chips/api/status    overlays connected, visible, chip count
GET|POST /chips/api/config    the look (merge-and-save any subset of keys)
```

`set`, `add`, `sub`, `remove`, `clear`, `place`, `show` and `hide` work as a plain **GET with
query parameters** or a **POST with the same fields as JSON**, for bots that
can only fetch URLs.

### A chip

| field | meaning |
|---|---|
| `label` | Any short text (up to 60 characters). |
| `ends_at` | Optional. Unix seconds to count down to. |
| `seconds` | Optional, instead of `ends_at`: count down this many seconds from now. Use it when the bot's clock may not match the Hexcast PC's. |
| `elapsed` | Optional. Makes a timer that counts **up**, starting this many seconds in (`0` starts it now). |
| `started_at` | Optional, instead of `elapsed`: Unix seconds the count-up timer runs from. |
| `value` | Optional. A number to show after the label. |
| `goal` | Optional. What the number is heading for; the chip then shows `12 / 50`. |
| `prefix`, `suffix` | Optional. Text written straight before and after the number (and the goal), up to 12 characters each: `$`, ` subs`. In a URL a leading space is `%20`. |
| `decimals` | Optional, 0 to 4. How many decimal places the number is written with (0 to start with). |
| `permanent` | Optional. `1` / `true`: the chip stays until it is removed by name. See [Permanent chips](#permanent-chips). |
| `hidden` | Optional. `1` / `true`: the chip is kept but not shown. `0` shows it again. |
| `color` | Optional, for example `#22d3ee`. Without it the chip takes the next default color. |
| `font`, `size` | Optional, for this chip only: a Google Font name, and the text size in px (8 to 300). |
| `width` | Optional. The chip is at least this wide, in px of 1920x1080. |
| `align` | Optional: `left`, `center` or `right`, where the text sits in a chip wider than it. `font`, `size`, `width` and `align` are remembered by the chip's name; send one empty to drop it. |
| `x`, `y` | Optional spot in percent of the screen (the chip's top-left corner; `0, 0` is the top left of the screen). Without them the chip goes to its remembered spot, or to the stack. |
| `anchor` | Optional, with `x` and `y`: which point of the chip sits on that spot. One of `top-left` (the default), `top`, `top-right`, `left`, `center`, `right`, `bottom-left`, `bottom`, `bottom-right`. `x=50, y=50, anchor=center` is dead center whatever the chip says. Every chip in a list reads back with its `anchor`. |
| `id` | Optional name to know the chip by. Give one when the label changes while the chip is up (`BOSS 80%`, `BOSS 60%`), so it stays the same chip in the same spot. |

With no time and no value the chip is a plain label that stays until it is
removed. A chip has one clock: a countdown or a count-up timer, not both (a
countdown wins). It can have a number as well as a clock. A chip whose end
time has already passed is not shown, unless it is permanent.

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

Permanent chips are the exception: one that is not in the new list stays where
it is, and one that the list names is changed rather than replaced, so what the
list leaves out (its number, its goal) is kept.

`GET /chips/api/chips` returns the same shape back:

```json
{"ok": true, "now": 1764122148.2,
 "chips": [{"id": "raid", "label": "RAID", "ends_at": 1764122400.0,
            "started_at": null, "value": null, "goal": null,
            "prefix": "", "suffix": "", "decimals": 0,
            "permanent": false, "hidden": false,
            "color": "#22d3ee", "font": null, "size": null,
            "align": null, "width": null, "x": 80.0, "y": 5.0, "slot": 0}]}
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
`seconds=0` takes the chip off (a permanent one stays, at `0:00`). To clear
something, send it empty: `goal=` drops the goal, `value=` drops the number,
`ends_at=` stops either kind of timer.

### Counting up and down

```
GET /chips/api/add?label=DEATHS            one more
GET /chips/api/add?id=tips&by=5.50         5.50 more
GET /chips/api/sub?label=LIVES             one fewer
GET /chips/api/set?id=tips&value=0         back to zero
```

`by` is 1 unless you say otherwise. `add` and `sub` answer with the chip, so the
new number is in `chip.value`.

A chip that isn't there yet is made, starting from 0, so a death counter needs
no setting up: the first `add?label=DEATHS` shows `DEATHS 1`. `add` and `sub`
take the same fields as `set`, so one call can make the chip the way you want
it, and later calls leave those fields alone:

```
GET /chips/api/add?id=tips&label=TIPS&by=5.50&goal=500&prefix=$&decimals=2&permanent=1
```

## Look

Everything on the panel applies live, with no Save button:

- **Default colors:** the list a chip with no color picks from.
- **Text** (for chips with no font or size of their own): any Google Font, size, weight, letter spacing, UPPERCASE, the
  color of the time and the number, outline and shadow.
- **Chip:** no background, solid or glass; background color and opacity;
  border width (in the chip's color); corner radius; padding; the gap between
  stacked chips; overall opacity; and whether a chip with a goal fills up.

The panel's preview doesn't count as a connected overlay. Chips can be placed
while they are all hidden (the **Hide** button at the top); the preview shows
them dimmed. A single chip you have hidden shows faded in the preview once it
has a spot of its own, so it can still be moved.
