# Ticker

A news-style scrolling ticker overlay. You can place it anywhere on the screen,
style it however you like, and feed it from the panel, a bot, a JSON file or a
JSON URL.

Ticker is a plugin: open the **+** tab, find **Ticker** and press **Install** (or
`python hexcast.py plugins install ticker`).

- **Panel:** `http://<host>:4747/ticker`
- **OBS browser source:** `http://<host>:4747/ticker/overlay` (1920×1080; it
  scales to any size). It shows every ticker. Add `?ticker=name` to get one
  ticker as a source of its own.

## Several tickers

You start with one ticker, called `main`. You can add more (up to 12): each
**ticker** is its own scrolling bar with its own spot, **angle**, look and
speed, and each feed says which ticker it scrolls on. So you can have a strip
along the bottom, a second one running down the left edge, and a tilted one a
bot throws across the screen.

In the panel, the **Tickers** card at the top picks the one you're editing;
Placement, Scrolling, Text and Bar all belong to it. **+ New ticker** starts
one with the same look on the other half of the screen. Deleting a ticker keeps
its feeds: they move to the first ticker.

A ticker's spot is its box (`box_x`, `box_y`, `box_w`, `box_h`, in % of the
1920×1080 stage) and its `angle` in degrees, clockwise, turning the bar about
its middle. The box is the bar *before* it's turned, so an upright bar against
the left edge has a box that starts off screen (`box_x` about `-26`); the
**Left edge, upright** and **Right edge, upright** presets work that out for
you.

When a ticker is moved, resized or turned, it **glides** there over `glide`
seconds (default 0.5, 0 = jump). That makes it easy for a bot to animate one:
send a new spot and the bar slides to it while it keeps scrolling.

## How it works

What scrolls is a list of **feeds**. A feed is a named list of lines (say
`news`, `balances` or `announce`). Enabled feeds scroll one after another in
the panel's order, and each one is led by its **label** badge (for example
`💰 HEXBANK`).

The overlay pulls the *next* line from the live list each time a line scrolls
off. So when the bot changes something, the change appears mid-scroll without
the ticker restarting or jumping:

- **New lines** (up to five arriving at once) jump the queue and scroll next.
  Replacing a whole feed doesn't trigger this; its lines simply take their turn.
- **A line already on screen whose text changes** (say a balance going up) is
  updated in place.
- **Each line is on screen at most once.** With only a few short lines, the
  ticker leaves empty space and brings them back in from the edge, rather than
  repeating them to fill the bar.
- **A hidden line being shown again** counts as new: it scrolls next.

### Hiding lines without removing them

A line can be **hidden**: it stays saved in its feed, with its key, value and
color, but it doesn't scroll. Showing it puts it back on air. This is for
lines you want to keep around and bring out when needed, such as a "raid
incoming" line, a sponsor message, or a player who has left for now.

- In the panel, untick the box at the start of a line.
- A bot calls `/feed/{name}/hide` and `/feed/{name}/show` (see the API).
- A line can be added already hidden with `hidden=1`, ready for later.

While a line is hidden:

- **It never expires.** Showing it starts its lifetime again: the `ttl` you
  send with `show`, or else the feed's `ttl`.
- **Writing to it keeps it hidden.** Updating its key, replacing the whole
  feed with `values`, or a URL poll all leave it hidden, unless the write says
  `"hidden": false`.
- **It doesn't count toward the feed's `limit`.** A top-20 list shows the top
  20 lines that aren't hidden.

Removing (`/remove`, `/clear`) still deletes a line for good.

### Lines

Each line has:

| field | meaning |
|---|---|
| `text` | Shown as-is. If blank, the line is built from the feed's `template`. |
| `key` | Optional. Unique within the feed, so writing the same key again **updates** that line instead of adding a new one. |
| `value` | Optional. Numbers keep their number type, so sorting works, and are shown with thousands separators (`1,300`). |
| `color` | Optional text color for this line (for example `#ffd23f`). |
| `ttl` | Optional number of seconds before the line removes itself. Leave it out to use the feed's `ttl`; send `0` to keep this line until it's removed. |
| `hidden` | Optional. `true` keeps the line saved but off air. Leave it out to keep the line as it was. |

### Feed settings

| field | meaning |
|---|---|
| `ticker` | The ticker this feed scrolls on (default: the first one). |
| `label` | Badge drawn before the feed's lines (blank means no badge). |
| `template` | Builds lines that have no text. `{key}`, `{value}`, `{text}` and `{label}` are filled in. Default `{key}: {value}`. |
| `sort` | `none` (as added), `value_desc`, `value_asc`, `key` or `newest`. |
| `limit` | Show at most N lines (0 means all), for example the top 20 balances. |
| `ttl` | How long each **new** line in this feed lasts, in seconds (0 means forever). For example `600` makes every line scroll for 10 minutes and then drop off. Writing to a key again restarts its timer. Lines already in the feed when you set it keep their current expiry. In the panel it's set in minutes. |
| `color` | Default color for this feed's lines. |
| `enabled` | Whether the feed is on air. Turning it off keeps its lines. |
| `source` | Optional JSON URL to pull the lines from. See [Pulling from a URL](#pulling-from-a-url). |

## A place per OBS scene

With the [OBS Link](obs_link.md) plugin connected, a row of scene tabs appears above the preview under **Placement & live preview**. Pick a scene: the spot, size and angle you set are then that scene's own, for the ticker you are editing. **Hide this ticker in this scene** keeps it off screen there, and **Same as all scenes** drops the scene's own placement. The look and the lines are the same in every scene.

The overlay follows OBS: when you switch scenes, the bar moves within a second. Over the API, send `scene` with the placement keys (`box_x`, `box_y`, `box_w`, `box_h`, `angle`, `visible`):

```
POST /ticker/api/config  {"scene": "Gaming", "ticker": "main", "box_y": 0}
POST /ticker/api/config  {"scene": "Gaming", "ticker": "main", "visible": false}
POST /ticker/api/config  {"scene": "Gaming", "ticker": "main", "reset": true}
```

## API

Every call works as a plain **GET with query parameters** or a **POST with the
same fields as JSON**. This is handy for bots that can only fetch URLs. A feed
is created the first time something writes to it.

```
GET|POST /ticker/api/say?text=...&ttl=60&color=#ffd23f
         One-off announcement in the "announce" feed. It scrolls next and is
         removed after ttl seconds (default: the announce feed's ttl if it
         has one, else 60; ttl=0 keeps it). ticker=top sends it to another
         ticker (its announcements live in the feed "announce-top").

GET|POST /ticker/api/feed/{name}/add?text=...           add a line
GET|POST /ticker/api/feed/{name}/add?key=alice&value=1300
GET|POST /ticker/api/feed/{name}/set?key=alice&value=1300
         Same as add. With a key it's an upsert: the same key updates in place.
         Other params: color, ttl, first=1 (put at the front), hidden=1 (save
         it without scrolling it), ticker=name (which ticker a NEW feed
         scrolls on).

POST|PUT /ticker/api/feed/{name}
         Create or update a feed. Settings you send are changed; the rest are
         kept. "items": [...] replaces the lines (strings or objects).
         "values": {"alice": 1300, ...} replaces them with keyed lines.

GET|POST /ticker/api/feed/{name}/hide?id=...|key=...|text=...|all=1
GET|POST /ticker/api/feed/{name}/show?id=...|key=...|text=...|all=1
         Hide lines without removing them, or bring them back (they scroll
         next). ids=a,b and keys=alice,bob take several (lists in JSON).
         show takes ttl: seconds the line then lasts (default the feed's
         ttl, 0 = forever). The answer says how many matched and changed.

GET|POST /ticker/api/feed/{name}/remove?id=...|key=...|text=...
GET|POST /ticker/api/feed/{name}/clear
GET|POST /ticker/api/feed/{name}/enable?on=0|1
GET|POST /ticker/api/feed/{name}/refresh    poll its URL source now
GET|POST|DELETE /ticker/api/feed/{name}/delete

GET  /ticker/api/feed/{name}     one feed, plus its rendered lines
GET  /ticker/api/feeds           every feed
POST /ticker/api/feeds           replace every feed: {"feeds": [...]}
POST /ticker/api/feeds/order     {"order": ["announce", "balances", "news"]}
GET  /ticker/api/items           exactly what is scrolling right now, each
                                 feed with its ticker (?ticker=top: one ticker)
GET  /ticker/api/status          overlays connected, visible, feed, line and
                                 hidden-line counts, and each ticker's
GET|POST /ticker/api/show · /ticker/api/hide
         Show or hide every ticker, or one with ?ticker=top.

GET  /ticker/api/tickers         every ticker with all its settings
GET  /ticker/api/ticker/{name}   one ticker
POST|PUT /ticker/api/ticker/{name}
GET|POST /ticker/api/ticker/{name}/set?box_y=40&angle=-8
         Create a ticker, or change one. Send any settings: the spot (box_x,
         box_y, box_w, box_h, angle, glide), speed, direction, colors, font...
         The rest are kept. "copy": "main" starts a NEW ticker with that
         one's look.
GET|POST /ticker/api/ticker/{name}/show · /hide
GET|POST|DELETE /ticker/api/ticker/{name}/delete   its feeds move to the first ticker

GET|POST /ticker/api/config      the first ticker's settings (?ticker=top for
                                 another); POST merges and saves any subset
```

Ticker names follow the same rule as feed names.

Feed names are 1–40 characters of `a-z`, `0-9`, `_` or `-`. Uppercase is
lowercased. A feed holds at most 500 lines (adding more drops the oldest), and
a line is at most 300 characters.

### Example: everyone's hexcoin balance

Replace everything in one call, sorted richest first and showing the top 20:

```bash
curl -X POST http://localhost:4747/ticker/api/feed/balances \
  -H "Content-Type: application/json" \
  -d '{"label":"💰 HEXBANK","template":"{key} {value}","sort":"value_desc","limit":20,
       "values":{"alice":1300,"bob":250,"carol":9001}}'
```

Then update one balance as it changes; the line updates in place:

```
GET /ticker/api/feed/balances/set?key=alice&value=1450
```

When someone leaves the bank:

```
GET /ticker/api/feed/balances/remove?key=bob
```

### Example: a second ticker a bot moves around

```
GET /ticker/api/ticker/top/set?copy=main&box_x=0&box_y=0&box_w=100&box_h=6
POST /ticker/api/feed/scores   {"ticker": "top", "items": ["Red 3", "Blue 1"]}
GET /ticker/api/ticker/top/set?box_x=20&box_y=40&box_w=60&angle=10&glide=1
```

The last call slides the bar to the middle of the screen and tilts it 10°,
taking one second.

### Example: lines kept for later

```
GET /ticker/api/feed/news/add?key=raid&text=Raid%20incoming!&hidden=1
GET /ticker/api/feed/news/show?key=raid&ttl=120     on air for two minutes...
GET /ticker/api/feed/news/hide?key=raid             ...or until you hide it
```

## Writing the JSON file directly

Feeds live in `config/ticker_feeds.json`. The server checks it every second,
and if something else changed it, reloads it and pushes the change to the
overlay. The shape is `{"feeds": [{"name": "...", "label": "...", "items":
[...]}]}`, and items can be plain strings. A feed can carry `"ticker":
"top"`, and an item `"hidden": true`. If the file isn't valid JSON, the
current feeds are kept and a warning is logged.

The tickers themselves are in `config/ticker.json` (`{"tickers": [...]}`).
That file is read at startup only; change tickers through the panel or the
API. A file from before Ticker 1.1 (one flat set of settings) is read as the
single ticker `main`.

## Pulling from a URL

Give a feed a `source` and Hexcast polls it every `interval` seconds (minimum
5), replacing the feed's lines with the result:

```json
{"source": {"url": "https://example.com/balances.json", "interval": 30,
            "path": "data.users", "key_field": "name", "value_field": "coins"}}
```

The response can be:

- **A list of strings.** Each string is a line.
- **A list of objects.** `key_field` and `value_field` pick the fields. If you
  leave them blank, Hexcast looks for `key`/`name`/`user`/`username`/`login`
  and `value`/`balance`/`amount`/`coins`/`score`. `text_field` uses one field
  as the whole line.
- **A `{"key": value}` object.** For example `{"alice": 1300, "bob": 250}`.
- **Plain text.** Each non-empty line is a line.

`path` walks into the JSON with dots (for example `data.users`, or `list.0`).
A URL that starts with `/` is called on this Hexcast server directly. The
panel shows the last poll's result or error.

## Style

Everything on the panel applies live, with no Save button for the look. Each
ticker has its own set of all of these:

- **Scrolling:** speed (px/sec on the 1920×1080 stage), direction, the gap
  between lines, the separator and its color, feed label badges and their
  colors, a pinned **title** at the left edge (for example `HEXBANK`), and
  hiding when there's nothing to show.
- **Text:** any Google Font, size, weight, letter spacing, UPPERCASE, color,
  outline and shadow.
- **Bar:** none, solid, gradient or glass background; bar color and **bar
  opacity** (how see-through the background is); border; corner radius;
  padding; soft **fade edges**; and **ticker opacity** (the whole ticker,
  text included).
- **Placement:** drag or resize the box over the live preview, type exact
  numbers (left, top and width in %, **bar height** in 1080p pixels, **angle**
  in degrees, **glide** in seconds), or use the presets (bottom strip, top
  strip, lower third, corner box, left or right edge upright). A bar sitting
  on the bottom edge grows upward when you raise its height. A turned bar is
  resized along its own length and thickness.

The panel's preview doesn't count as a connected overlay.
