# Captions

Three things viewers of an AI's stream ask for, on one OBS source:

- **Captions**: what the AI is saying, as text, in step with the speech.
- **The prompt**: the message that is being answered right now. It stays on screen for as long as the answer runs.
- **The queue**: how many messages are waiting.

Hexcast does not know your bot, your chat or your text-to-speech. Whatever runs the AI tells Hexcast what to show, with the plain addresses below. Install **Captions** from the **+** tab.

Contents: [Set it up](#set-it-up) · [Captions](#captions-1) · [The prompt that is playing](#the-prompt-that-is-playing) · [The queue](#the-queue) · [A bot's whole turn](#a-bots-whole-turn) · [Avatars](#avatars) · [How it looks](#how-it-looks) · [API](#api) · [Troubleshooting](#troubleshooting)

## Set it up

1. Open the **Captions** tab and copy the address under **OBS browser source** (`http://localhost:4747/captions/overlay`).
2. In OBS add a **Browser** source with that address, 1920×1080, stretched over the whole canvas, above your avatar. Uncheck **Shutdown source when not visible**.
3. Press the buttons at the top of the tab (**Show it**, **Put it up**, **+**) to see each part in OBS. The small box beside the caption is **who is talking**: put your AI's name there (or leave it empty). **Show it** sends that name, and the sample caption in the tab's picture shows it too.
4. Under **Where they sit and how they look**, pick a part and drag in the picture to move it. The captions are a box: drag the yellow squares on its edges to size it (see [The captions box](#the-captions-box)).

Only the settings are kept. After a restart of Hexcast the screen is empty and the queue is 0 until the bot sends them again.

## Captions

```
/captions/api/say?text=Hello chat, how is everybody doing?
```

- A long text is shown a few lines at a time (**Lines at a time**, 2 out of the box), never as a wall of text.
- Send `duration` (the length of the audio in seconds) and the lines keep step with the speech. Without it they go by at the tab's **Reading speed**.
- A new caption takes the place of the one that is up. Send `add=1` to show it after the current one instead (a bot that sends an answer sentence by sentence, ahead of the audio).
- `speaker=Hex` puts a name in front (`Hex: Hello chat`).
- `color=#ffd166` colors the words of that caption only. The speaker's name keeps its own color. Use it for a bot with several voices: one color per character. A color that is not `#` and six hex digits is ignored.
- **The words come up** (under **Timing** on the Captions tab): **all lines together** (out of the box) puts a page up whole. **one by one, as they are said** shows each word when it is spoken, the way a karaoke line fills in. Every word of the page holds its place from the start, so the lines do not jump. A word's moment comes from how far into the page it is, by letters, spread over the page's time. **Send `duration`** with `/say` (or let the avatar do it), or the words go by at the **Reading speed** and drift from the voice.
- The last lines stay a moment after the speech (**The last lines stay for**). `/captions/api/clear` takes the caption off early; `cut=1` does it at once.

## The prompt that is playing

```
/captions/api/now?text=Tell me a bedtime story about a dragon&user=SomeViewer
/captions/api/done
```

The prompt goes up with the line **NOW ANSWERING** and the name above it, and stays until the bot calls `/done`. A new `/now` takes the place of the old one, so a bot that answers one message after the other can leave out `/done` between them.

- If the bot never says it is done (it crashed, the call got lost), the prompt comes off by itself after **Take it off by itself after** (3 minutes out of the box; 0 = never). A call can send its own: `for=60`.
- `label=UP NOW` changes the line above it for that prompt; the tab's **The line above it** is used otherwise.
- A long prompt is cut off after **At most this many lines**.

## The queue

```
/captions/api/queue?count=4      4 are waiting
/captions/api/queue?add=1        one more
/captions/api/queue?sub=1        one fewer
```

What it says is yours: **What it says** (`{count} in queue`), **With exactly 1** and **With none**. Leave **With none** empty and the counter is not shown at all while nothing waits.

The number is whatever the bot last sent: Hexcast does not count anything itself.

## A bot's whole turn

Both the prompt calls take the queue in the same call, so a turn is two calls plus the caption:

```
/captions/api/now?text=<the prompt>&user=<who>&queue=<how many are still waiting>
/captions/api/say?text=<the answer>&duration=<seconds of the audio>
/captions/api/done
```

## Avatars

With the **Avatars** plugin, a bot that already sends the words along with the audio (`text` on the avatar's `speak`) does not call `/say` at all: the caption goes up when the audio starts in OBS, keeps step with it, and goes when it ends or is stopped. The **Avatars** box in the tab says whether Hexcast is listening; untick **Caption what an avatar says** if your bot sends its captions itself (otherwise each line would be captioned twice).

Only the avatar's OBS source counts, so nothing is captioned while no avatar source is open.

## How it looks

Each part has its own tab under **Where they sit and how they look**, with its settings in groups. A part with nothing to show is drawn with a sample in the tab only, and every change shows in the picture at once.

- **Text** (for the prompt: **The prompt**): font, size, weight (light to black), color, space between letters and between lines, left / centered / right, italic, all capitals.
- **The headings**, each with a look of its own:
  - Captions, **Who is talking**: the `speaker` name. It can sit in front of the caption (`Hex: Hello chat`) or on a line of its own above it, with its own font, size, weight, color and capitals.
  - The prompt, **Heading**: the line above it (`NOW ANSWERING`): what it says, font, size, weight, color, space between letters, capitals, and whether the box has the colored edge down its left.
  - The prompt, **Who asked**: the `user` name beside the heading, with its own font, size, weight and color.
  - The size of a heading is a percentage of the text it sits with, so it grows and shrinks with it.
- **Edge and shadow**: an edge around the letters (any thickness and color) and a soft shadow under them, for text with little or no box behind it.
- **Box**: color, how solid it is (0 = no box), round corners, and how wide the part may get. The captions box has more: see below.
- **Timing**: reading speed and how the words come up (captions: all lines together, or one by one as they are said), when the prompt comes off by itself.

### The captions box

Out of the box the captions box is only as big as the words in it and hangs from its bottom middle, so it grows and shrinks around its spot from one page to the next. Under **Box** on the Captions tab:

- **Always this wide** / **Always as tall as the lines at a time**: the box keeps one size, whatever is in it. **Width** and **Lines at a time** are that size (or the most it may get, with these off).
- **Its spot (dot) is at its** left edge / middle / right edge, **and at its** bottom / middle / top: which point of the box sits where you click in the picture. Bottom: more lines grow upwards; top: downwards.
- **The words sit at its** top / middle / bottom: in a box taller than its words.
- **Space inside**: between the edge of the box and the words, at the sides and above and below (px).

While the Captions tab is picked, the picture draws the box as big as it can get, in yellow, with a dot on its spot. Click or drag anywhere to move the spot; drag a square on a side to change the width (the other side stays where it is), on the top or bottom for the number of lines.

**Left-aligned words that always start at the same place**, for example when they come up one by one: set **Lines are** (under Text) to left-aligned and tick **Always this wide**, or put the spot on the box's **left edge**. With neither, each page's box is only as wide as its words and centered on the spot, so where its first word starts moves from page to page.

### Fonts

Click a **Font** to open the list: every font is shown in its own letters, in groups (sans-serif, display, gaming, handwriting, serif, pixel, themed), with a search box.

- Most fonts in the list are Google Fonts. OBS fetches them when the overlay opens, which needs the internet.
- **Any Google font** by its name: type it at the bottom of the list and press **Use**. A name Google does not have is refused there, not found out on stream.
- **Upload a font file** (ttf, otf, woff, woff2, 10 MB at most) for a font that is not on Google Fonts or that must work without the internet. It is kept in Hexcast (`media/overlays/fonts`, the folder the Twitch overlays use, so a font uploaded in either tab can be picked in both). **delete** beside an uploaded font removes the file.
- **On this PC**: the fonts Windows comes with. Any other installed font works too if a setting is given its exact name over the API.

**Custom CSS** at the bottom covers the rest, and has the last word over the settings above. The parts are `#cap` (`.spk`: who is talking, `.t`: the words of a caption sent with its own `color`, `.w`: each word when they come up one by one), `#now` (`.what`: the heading, `.usr`: who asked, `.txt`: the prompt) and `#queue`.

Settings made with an older version look the same after the update.

## A place per OBS scene

With the [OBS Link](obs_link.md) plugin connected, a row of scene tabs appears above the picture under **Where they sit and how they look**. Pick a scene: where each part sits, its width, text size, number of lines and whether it is shown (for the captions also which point of the box is on its spot, and whether it keeps one size) are then set for that scene only (a gameplay scene with the captions at the top, a chat scene with no queue counter). Colors, fonts and wording are the same in every scene. **Same as all scenes** drops a scene's own layout.

The overlay follows OBS: when you switch scenes it moves within a second. Over the API, send `"scene"` with the settings:

```
POST /captions/api/config  {"scene": "Gaming", "cap_y": 12, "q_on": false}
POST /captions/api/config  {"scene": "Gaming", "reset": true}
GET  /captions/api/config?scene=Gaming
```

## API

Every call works as a GET with the values in the address or as a POST with JSON.

```
GET|POST /captions/api/say       a caption (alias: /caption)
GET|POST /captions/api/clear     take the caption off (cut=1: at once)
GET|POST /captions/api/now       the prompt that is playing goes up
GET|POST /captions/api/done      it comes off (alias: /now/done)
GET|POST /captions/api/queue     how many are waiting
GET|POST /captions/api/reset     everything off, a queue of 0
GET      /captions/api/status    overlays connected, the prompt, the queue, the caption, the Avatars link
GET|POST /captions/api/config    the settings (POST any of them; {"reset": true} puts all back)
GET      /captions/api/fonts     the font files uploaded; POST a file to add one, POST /fonts/delete {"file": ...} removes it
```

| Call | Values |
| --- | --- |
| `say` | `text` (up to 4000 characters), `duration` (seconds), `speaker`, `color` (`#rrggbb`: these words only, not the speaker's name), `add` |
| `now` | `text` (or `prompt`), `user`, `label`, `for` (seconds, 0 = until done), `queue` |
| `done` | `queue`, `add`, `sub` (move the counter in the same call) |
| `queue` | `count`, `add`, `sub`; with none of them it answers the number |

```bash
curl "http://localhost:4747/captions/api/now?text=Tell%20me%20a%20joke&user=SomeViewer&queue=4"
curl -X POST http://localhost:4747/captions/api/say -H "Content-Type: application/json" \
  -d '{"text": "Why did the chicken cross the road?", "duration": 3.1, "speaker": "Hex"}'
curl "http://localhost:4747/captions/api/say?text=To%20get%20to%20the%20other%20side&duration=2&speaker=Chicken&color=%23ffd166"
curl "http://localhost:4747/captions/api/done?sub=1"
```

The settings are kept in `config/captions.json`: `cap_*` (captions), `now_*` (the prompt), `q_*` (the queue), `follow_avatars`, `css`. `GET /captions/api/config` lists them with what they came as.

The type of a part `P` (`cap`, `now`, `q`): `P_font`, `P_size` (px), `P_weight` (100 to 900), `P_italic`, `P_upper`, `P_spacing` (em), `P_color`, `P_outline` / `P_outline_width` / `P_outline_color`, `P_shadow`, `P_bg` / `P_bg_opacity` / `P_radius`; `cap_line`, `now_line` (line height), `cap_align`, `now_align` (`left`, `center`, `right`). The headings: `cap_spk_*` (who is talking; `cap_spk_above` puts it on its own line), `now_label_*` (the heading; `now_edge` is the colored edge), `now_user_*` (who asked), each with `_font`, `_size` (percent of the part's text), `_weight`, `_upper`; `cap_spk_color` and `now_user_color` are a color or empty (the color of the text they sit with). `cap_reveal` is `page` (all lines together) or `word` (one by one, as they are said); anything else counts as `page`. The captions box: `cap_fixed_w` (always `cap_width` wide), `cap_fixed_h` (always `cap_lines` lines tall), `cap_anchor_x` (`left`, `center`, `right`) and `cap_anchor_y` (`bottom`, `top`, `middle`): the point of the box on its spot; `cap_valign` (`top`, `middle`, `bottom`), `cap_pad_x` / `cap_pad_y` (px). `cap_sample_speaker` is the name in the tab's try-it box and on the preview's sample. A `_font` is the name of an uploaded font, of a Google font, or of a font installed on the PC; empty is the usual one.

```bash
curl -X POST http://localhost:4747/captions/api/config -H "Content-Type: application/json" \
  -d '{"cap_font": "Fredoka", "cap_weight": 500, "now_label_font": "Bebas Neue", "now_label_size": 80}'
```

## Troubleshooting

- **Nothing shows in OBS.** The top of the tab says how many overlays are connected. With 0, check the source's address and that the source is visible.
- **A call answers with a note that a part is switched off.** Tick **Show ...** on that part's tab.
- **Every line is captioned twice.** The bot calls `/say` and also sends `text` with the avatar's `speak`. Untick **Caption what an avatar says**, or stop calling `/say`.
- **The caption runs ahead of or behind the voice.** Send `duration` with `/say`, or let the avatar do it (see [Avatars](#avatars)). With the words coming up one by one this matters most: without `duration` they go by at the reading speed.
- **The prompt disappears in the middle of a long answer.** Raise **Take it off by itself after**, or set it to 0.
- **The counter is never shown.** It is hidden at 0 unless **With none** has text.
- **The font is right in the tab but not in OBS.** A Google font needs the internet on the PC that runs OBS; upload the font file instead. After uploading, refresh the browser source once if it still shows the old letters.
- **Left-aligned captions do not start at the same place.** The box is only as wide as each page of words and centered on its spot. Tick **Always this wide** under **Box**, or put its spot on its left edge ([The captions box](#the-captions-box)).
- **A weight does nothing.** The font does not come in that weight (many display fonts have one). It uses its nearest.
