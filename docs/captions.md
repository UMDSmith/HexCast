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

Each part has its own tab under **Where they sit and how they look**, with its settings in three pages like the Twitch chat editor's: **Text**, **Box** and **Motion**. A part with nothing to show is drawn with a sample in the tab only, and every change shows in the picture at once. A setting that makes no difference with the others as they are (the second color of a solid box, say) is not shown.

The options are the Twitch chat's, so the captions, the prompt and the queue can look like the chat:

- **Start from a look** (top of the Text page): the Twitch chat's looks (Clean dark, Frosted glass, Neon arcade, Retro terminal, Storybook, Candy pop, Midnight, Bare text). **Copy the look of your Twitch chat** (shown when the Twitch plugin is running) takes the chat's font, colors, capitals, letter spacing, edge, shadow, background and motion as saved on the Twitch tab, and the username's font, size, weight, capitals and color for the heading that is like it (who is talking, who asked). **Give the other two parts this look** puts this part's look on the other two. None of them changes a part's size, place or wording; each is saved at once. The boxes under it copy the text size and the width, side and alignment too, so the two line up. **Give this look to your Twitch chat** goes the other way, on stream at once (the Twitch tab has **Copy the look of your captions**, which waits for Save).
- **Text** (for the prompt: **The prompt**): font, size, weight (light to black), color, space between letters and between lines, left / centered / right, italic, and **Capitals**: as typed, UPPERCASE, lowercase or Capitalised.
- **The headings**, each with a look of its own:
  - Captions, **Who is talking**: the `speaker` name. It can sit in front of the caption (`Hex: Hello chat`) or on a line of its own above it, with its own font, size, weight, color, letter spacing and capitals.
  - The prompt, **Heading**: the line above it (`NOW ANSWERING`): what it says, font, size, weight, color, space between letters, capitals, and whether the box has the colored edge down its left.
  - The prompt, **Who asked**: the `user` name beside the heading, with its own font, size, weight, color, letter spacing and capitals.
  - The size of a heading is a percentage of the text it sits with, so it grows and shrinks with it.
- **Edge and shadow**: an edge around the letters (any thickness and color) and a drop shadow under them (its color, strength, blur, and how far across and down), for text with little or no box behind it.
- **Box** page: how wide the part may get (the captions box has more: see below) and its **Background**, in the Twitch chat's styles: **Solid**, **Gradient** and **Animated gradient** (a second color and an angle), **Glass / frosted** (a blur), **Outlined frame** and **Neon glow** (a border color, and a width for the frame), **Picture** (fills the box: fit, anchor, opacity, darken) and **Picture frame (9-slice)** (its corners stay sharp, its edges stretch or repeat). Each has a color, how solid it is (0 = no box), round corners and a soft shadow under the box. Pictures come from the library the Twitch chat, the alerts and the countdown use (upload one there or here, `media/overlays`); **Space inside the picture** keeps the words off its edge. The prompt's colored edge is not drawn in a picture frame.
- **Motion** page: how a part comes up (**Fade**, Pop, Zoom in, Rise, Drop, From the right, From the left, Bounce, Blur in, Flip up, or None) and how it goes (**Fade**, Shrink, Float up, Sink, or Vanish), each with its time. A PC set to show less motion (Windows: *Animation effects* off) gets no moving entrances, as in the Twitch chat; a fade stays. Under **Timing**: the reading speed and how the words come up (captions: all lines together, or one by one as they are said), when the prompt comes off by itself.

Out of the box, and for settings saved by an older Captions, every part looks and moves as before: a solid box that fades in and out.

### The captions box

Out of the box the captions box is only as big as the words in it and hangs from its bottom middle, so it grows and shrinks around its spot from one page to the next. Under **Box** on the Captions tab:

- **Always this wide** / **Always as tall as the lines at a time**: the box keeps one size, whatever is in it. **Width** and **Lines at a time** are that size (or the most it may get, with these off).
- **It grows** to the right / both ways / to the left, **and** upwards / both ways / downwards: which side stays put when there are more or fewer words. Changing it does not move the box. Setting **Lines are** (under Text) to left- or right-aligned sets it to that side too; pick another way here afterwards if you want one. The prompt and the queue have the same two settings.
- **The words sit at its** top / middle / bottom: in a box taller than its words.
- **Space inside**: between the edge of the box and the words, at the sides and above and below (px).

While the Captions tab is picked, the picture draws the box as big as it can get, in yellow, with a dot on the point it grows from. Drag the box to move it (it follows from where you grab it), or click beside it to put it there; drag a square on a side to change the width (the other side stays where it is), on the top or bottom for the number of lines.

**Left-aligned words always start at the same place**, because the box then grows to the right from its left side. (Up to Captions 1.5 it grew around its middle. The update changes that for left- and right-aligned captions: the box at its widest stays exactly where it was.)

### Lining things up on the full screen

**Line things up on the full screen** (above the picture; also on the Twitch tab's Layout page and on the OBS Link tab) opens every piece on one big 1920×1080 picture: the captions, the prompt, the queue, the Twitch chat and the alerts, drawn by the real overlays with samples in them. Tick other plugins in the list at the right to add their pieces.

- **Drag** a piece. It catches on the edges and middles of the other pieces and of the screen (a pink line shows on what), words catch on words, and otherwise it goes by the **grid** (5 to 120 px, or off). Hold **Alt** to move freely, **Shift** to go straight across or down.
- **Click one piece, Shift+click others**, and use the align buttons: left, middle, right, top, middle, bottom, same width, same height, even gaps. They line up with the one picked first (white). One piece on its own lines up with the screen.
- **Arrow keys** move by 1 pixel, with Shift by 10. The exact numbers can be typed at the right, and **Grows** is there too.
- **Zoom** up to 300% (or Ctrl + mouse wheel), **Whole monitor** for the browser's full screen, **Ctrl+Z** takes back.
- **Behind it**: dark, light or the scene from OBS (with OBS Link).
- **Backgrounds go along**: moving the chat or the alerts takes their background box with them.

Everything is saved as you let go, and moves on stream too. With a scene picked it is for that scene only.

### Fonts

Click a **Font** to open the list: every font is shown in its own letters, in groups (sans-serif, display, gaming, handwriting, serif, pixel, themed), with a search box.

- Most fonts in the list are Google Fonts. OBS fetches them when the overlay opens, which needs the internet.
- **Any Google font** by its name: type it at the bottom of the list and press **Use**. A name Google does not have is refused there, not found out on stream.
- **Upload a font file** (ttf, otf, woff, woff2, 10 MB at most) for a font that is not on Google Fonts or that must work without the internet. It is kept in Hexcast (`media/overlays/fonts`, the folder the Twitch overlays use, so a font uploaded in either tab can be picked in both). **delete** beside an uploaded font removes the file.
- **On this PC**: the fonts Windows comes with. Any other installed font works too if a setting is given its exact name over the API.

**Custom CSS** at the bottom covers the rest, and has the last word over the settings above. The parts are `#cap` (`.spk`: who is talking, `.t`: the words of a caption sent with its own `color`, `.w`: each word when they come up one by one), `#now` (`.what`: the heading, `.usr`: who asked, `.txt`: the prompt) and `#queue`.

Settings made with an older version look the same after the update, but for one thing: left- and right-aligned captions grow from that side ([The captions box](#the-captions-box)).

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

The type of a part `P` (`cap`, `now`, `q`): `P_font`, `P_size` (px), `P_weight` (100 to 900), `P_italic`, `P_transform` (`none`, `uppercase`, `lowercase`, `capitalize`; `P_upper` true/false is still understood), `P_spacing` (em), `P_color`, `P_outline` / `P_outline_width` / `P_outline_color`, `P_shadow` with `P_shadow_color` / `P_shadow_opacity` (0 to 1) / `P_shadow_blur` / `P_shadow_x` / `P_shadow_y` (px), `P_bg` / `P_bg_opacity` / `P_radius`; the background: `P_bg_style` (`solid`, `gradient`, `animated`, `glass`, `frame`, `glow`, `image`, `slice`), `P_bg_color2`, `P_bg_angle`, `P_bg_blur`, `P_bg_border_color`, `P_bg_border_width`, `P_bg_image` (a link, e.g. `/media/overlays/frame.png`), `P_bg_fit` (`cover`, `contain`, `stretch`, `tile`, `center`), `P_bg_position`, `P_bg_image_opacity`, `P_bg_image_dim`, `P_bg_slice` / `P_bg_slice_width` / `P_bg_slice_repeat` (`stretch`, `round`, `repeat`), `P_bg_pad`, `P_bg_shadow` (px); the motion: `P_anim` (`fade`, `pop`, `zoom`, `rise`, `drop`, `right`, `slide`, `bounce`, `blur`, `flip`, `none`), `P_anim_time`, `P_out` (`fade`, `zoom`, `up`, `down`, `none`), `P_out_time` (s). The names are the Twitch chat's (`bubble_color` there is `P_bg` here, `animation` is `P_anim`); `cap_line`, `now_line` (line height), `cap_align`, `now_align` (`left`, `center`, `right`). The headings: `cap_spk_*` (who is talking; `cap_spk_above` puts it on its own line), `now_label_*` (the heading; `now_edge` is the colored edge), `now_user_*` (who asked), each with `_font`, `_size` (percent of the part's text), `_weight`, `_transform`, `_spacing` (em); `cap_spk_color` and `now_user_color` are a color or empty (the color of the text they sit with). `cap_reveal` is `page` (all lines together) or `word` (one by one, as they are said); anything else counts as `page`. The captions box: `cap_fixed_w` (always `cap_width` wide), `cap_fixed_h` (always `cap_lines` lines tall), `cap_anchor_x` (`left`, `center`, `right`) and `cap_anchor_y` (`bottom`, `top`, `middle`): the point of the box on its spot, which it grows away from (the prompt and the queue: `now_anchor_x` / `now_anchor_y`, `q_anchor_x` / `q_anchor_y`; `now_fixed_w`: the prompt always `now_width` wide); `cap_valign` (`top`, `middle`, `bottom`), `cap_pad_x` / `cap_pad_y` (px). `cap_sample_speaker` is the name in the tab's try-it box and on the preview's sample. A `_font` is the name of an uploaded font, of a Google font, or of a font installed on the PC; empty is the usual one.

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
- **Left-aligned captions do not start at the same place.** Under **Box**, set **It grows** to **to the right** ([The captions box](#the-captions-box)).
- **There is no button to line things up on the full screen.** It needs Hexcast 2.7.5: update Hexcast itself, then reload the tab.
- **A weight does nothing.** The font does not come in that weight (many display fonts have one). It uses its nearest.
- **A new setting does nothing in OBS after an update.** From Captions 1.5 on, the overlay loads itself again when it reconnects to a newer Captions. An overlay page from before 1.5 cannot: refresh the browser source once.
- **An entrance does not move.** Windows is set to show less motion (*Animation effects* off): the moving entrances are left out, as in the Twitch chat. A fade still shows.
