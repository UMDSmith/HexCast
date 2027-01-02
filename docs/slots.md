# Slot Machine — your own pictures on the reels

Three reels, three rows, five win lines. Chat bets, the lever goes down
**once for everybody** who is in, and three alike in a row or diagonal pay each
bet × the picture's payout. The pictures are yours: images, PNGtuber folders,
your avatars. The one that wins talks — a speech bubble, a voice clip of its
own, or the voice your bot makes for it on the spot.

It is an add-on of the [Games](games.md) plugin: install it from the **+** in
the Games tab. The panel is `/games#slots`, the overlay `/games/overlay` (or
`/games/overlay?game=slots`), the API `/games/api/slots/*`.

- [At a glance](#at-a-glance)
- [The pictures](#the-pictures)
- [Odds and payouts](#odds-and-payouts)
- [What the winner says](#what-the-winner-says)
- [Look](#look)
- [Settings](#settings)
- [For your bot](#for-your-bot)
- [API](#api)
- [Ledger reasons](#ledger-reasons)
- [STATE](#state)

---

## At a glance

| | |
| --- | --- |
| Win lines | 5: three rows, two diagonals |
| Bets | one amount per player per roll (`min_bet` 1, `max_bet` 250); betting again adds to it |
| Start | the first bet opens a window (`bet_seconds`, 15 s); whoever bets in it is in. `0` = the lever goes down with the bet |
| While the reels turn | a bet is for the **next** roll, which follows by itself |
| Payout | bet × the picture's payout **for each line it fills**, rounded down to whole coins |
| Out of the box | 8 drawn pictures, cherries to skull: 33% of rolls win, 94.82% comes back |
| Timings | reels 6.5 s · a win stays 8 s (longer while its voice plays) · no win 4 s |

---

## The pictures

The **Pictures** card in the tab:

- **＋ Add pictures**, **＋ Add a folder**, or drop files and folders onto the
  card. PNG, JPG, WebP, GIF (a still of it) and SVG.
- **PNGtuber frames become one picture that talks.** Files that say
  `mouth_open` / `mouth_closed` (or `talk` / `idle`) in one folder are paired, eyes
  open preferred, and the folder's name is the picture's name. A folder full
  of such folders adds them all in one go.
- **＋ From my avatars** (with the [Avatars](avatar.md) plugin installed) lists your
  PNGtubers and your other models; click the ones you want. PNGtubers give their own
  pictures, the others are photographed, mouth closed and open, head and shoulders.
  Your avatars on stream are not touched. PNGtubers that are not in the Avatars tab:
  press **＋ From a folder…** in there and choose the folder that holds them (one folder
  each). All of them are shown, and only the ones you pick are added.
- **The order is the rarity**: the top one comes up most and pays least, the
  bottom one is the jackpot. Drag a picture by its grip.
- Click a picture to edit it: name, zoom and position on the reel, lines, voice
  clips, a soundboard clip, and a test roll that it wins.
- ✕ takes one off the reels; it stays in the library below, a click puts it back.
  3 to 20 pictures can be on the reels, 200 in the library.

The first time you add three or more pictures of your own, they take the place
of the drawn set (up to 10 go on the reels; the drawn ones stay in the library).
**Start over** brings the machine back as it came.

**Everything is made small.** A place on the reels is about 170 pixels, so the
tab cuts off the empty border and stores each picture at 384 pixels at most, as
WebP. (Pictures a bot uploads are shrunk by the server with ffmpeg.) The overlay
draws every picture once into a tile and moves only the tiles while the reels
turn.

---

## Odds and payouts

Every picture has two numbers: **1 in N** rolls it wins, and what it **pays**
(× the bet, per line). They *are* the odds. For each roll the server

1. draws which picture wins, or none, from exactly those chances
   (`secrets.SystemRandom`);
2. draws how many lines it fills: 1 (84%), 2 (13%), 3 (2%) or the whole board
   (1%), 1.21 on average;
3. lays out the nine pictures so that those lines, and no others, are complete.

So the return is a plain sum, chance × payout × 1.21 over all pictures, and the
tab, the overlay and `/bets` show it. There is no hidden setting, and nothing in
the panel or the API can pick the result of a real roll. (Test rolls can: that is
what they are for. They never touch the ledger.)

**Work out odds and payouts for me** is on by default. Whenever a picture is
added, removed or dragged, the numbers are computed again from the order, for
the share of **winning rolls** (33%) and the **return** (95%) you set with the two
sliders. Untick it to type your own numbers. The pill at the top of the card
turns amber above 100% return: then the house loses over time.

---

## What the winner says

Each picture can have up to 12 **lines** (one is picked for the speech bubble;
`{user}` is the biggest bettor, `{win}` what they get, `{name}` the picture) and up to
12 **voice clips** (one is played). With a mouth-open picture, its mouth follows
the sound.

**Your bot can voice it.** The STATE says who wins and what the bubble says from
the moment the lever goes down, in `game.roll.say`, so a bot with
text-to-speech has the whole spin (6.5 s) to make the audio:

```
curl -X POST http://localhost:4747/games/api/slots/voice -F audio=@elmo.mp3
curl -X POST http://localhost:4747/games/api/slots/voice -H "Content-Type: application/json" ^
     -d "{\"url\":\"http://localhost:9000/line.wav\",\"text\":\"Elmo loves your money!\"}"
```

It plays when the reels stop, or right away if they already have. `text` replaces
the bubble. The result stays up until the voice is done.

**Voice comes from** an avatar instead (in the picture's editor): the clip, or the
bot's audio, is spoken by that avatar of the Avatars plugin, lip-synced. If the
avatar cannot, the machine plays it itself.

---

## Look

Under the live preview in the tab: click a theme to wear it, at once. **✎ Position,
size & colors** opens the editor (so does **Edit Mode** and a click on the card): drag
the machine where you want it, scale, colors, title, and what is shown around it (pay
table, last rolls, players, rules, speech bubble).

| Theme | |
| --- | --- |
| `infernal` | black iron, gold, horns, embers, a skull on the lever |
| `vegas` | red and chrome, a star, a red ball |
| `neon` | dark violet with glowing tubes |
| `cyberpunk` | black and hazard yellow, cyan and magenta lights, a glitching sign |
| `royal` | midnight blue and gold, a crown |
| `frost` | ice and silver |

**Colors** paints any theme your way: the machine, its trim and its lights. The
**theme** button next to a color goes back to the theme's own.

---

## Settings

| Setting | Default | |
| --- | --- | --- |
| `bet_seconds` | 15 | from the first bet to the roll (0–300; 0 = at once) |
| `spin_seconds` | 6.5 | the reels turn (4–15) |
| `result_seconds` | 8 | a win stays up (3–40); its voice can make it longer, up to 45 s |
| `lose_seconds` | 4 | no win stays up (2–40) |
| `min_bet`, `max_bet` | 1, 250 | per player per roll; `max_bet` 0 = no maximum |
| `big_win` | 15 | from this many times the bet it is a BIG WIN |
| `currency` | coins | your coin's name |
| `commands_text` | | your bot's commands, shown on the overlay |
| `sfx`, `sfx_volume` | on, 0.6 | the machine's sounds |
| `voice_volume` | 1 | the winner's voice |
| `hide_when_idle` | on | no machine on screen between rolls |
| `spin_clip`, `win_clip`, `big_clip`, `lose_clip` | | soundboard clips |
| `auto_odds`, `auto_hit`, `auto_return` | on, 33, 95 | see [Odds and payouts](#odds-and-payouts) |

`POST /games/api/config` with `{"slots": {...}}` changes them, like every game's.

---

## For your bot

Hexcast never reads chat. A `!slots 100` command is one call:

```
curl "http://localhost:4747/games/api/slots/bet?user=alice&amount=100"
```

→ `amount`, `total` (their whole bet), `roll` (the roll's id), `next` (`true`: it is for
the roll after this one), `rolls_in_ms`, `debits` and the `state`. Then either tail
[the ledger](games.md#the-shared-ledger) (`/games/api/slots/ledger?since=<seq>`) and
move the coins it says, or listen on the games websocket. Errors are `400` with a
readable `error` (too much, too little, not enough pictures).

---

## API

Everything under `/games/api/slots`. Actions take GET or POST.

| Endpoint | |
| --- | --- |
| `/bet` `{user, amount}` | bet; starts the machine when it is idle |
| `/remove` `{user}` | take the bet back before its roll (`refund`) |
| `/pull` (or `/next`) | end the current phase now: roll without waiting |
| `/start` `{seconds}` | open the bets without one (409 while a roll is on) |
| `/stop` | reels already turning count and are paid; open bets are refunded |
| `/test` `{symbol, lines}` | a roll for show, made-up players, no ledger. `symbol`: a picture's id wins, `none` loses, empty rolls the real odds; `lines` 1, 2, 3 or 5 |
| `POST /voice` | the winner's voice: a file field `audio`, the raw audio as the body, or JSON `{url}` / `{audio_b64}`; plus `text`, `seconds`, `roll` (409 when that roll is over). 409 when nothing won |
| `GET /table` | the STATE |
| `GET /user/{name}` | their bet, their bet on the next roll, session totals |
| `GET /ledger?since=0` | this game's coin movements |
| `GET /bets` | every picture's payout, chance and share of the return, the line odds, the rules |
| `/validate` `{amount}` | dry-run a bet: what each picture would pay |
| `GET /history`, `POST /history/clear` | the last rolls and stats |
| `/preview` `{overrides, seconds}` | Edit Mode's Test in OBS; `/preview/clear` |

**Pictures**

| Endpoint | |
| --- | --- |
| `GET /symbols` | the library in order, with each picture's chance and share of the return |
| `POST /symbols` `{symbols, auto_odds, auto_hit, auto_return}` | the whole list. With `auto_odds` (the default) the order decides odds and payouts and the ones sent are ignored |
| `POST /symbols/{id}` | change some fields of one: `{"on": false}`, `{"lines": [...]}`. `odds` or `pays` switch `auto_odds` off |
| `POST /symbols/{id}/delete` | |
| `POST /symbols/spread` `{hit, return}` | work the numbers out once |
| `POST /symbols/reset` | the drawn set again |
| `POST /upload` | multipart `file`, a picture or a sound → `{kind, url, seconds}`; put the `url` into a picture |
| `GET /avatars` | the Avatars plugin's models (`available: false` without it) |

A picture:

```json
{"id": "elmo", "name": "Elmo", "on": true,
 "image": "/media/slots/Elmo-1a2b3c.webp", "talk": "/media/slots/Elmo-talk-4d5e6f.webp",
 "odds": 7.5, "pays": 1.2, "zoom": 1, "dx": 0, "dy": 0,
 "lines": ["Elmo loves your money, {user}!"],
 "sounds": [{"url": "/media/slots/hi-7a8b9c.mp3", "seconds": 1.8, "name": "hi"}],
 "clip": "", "avatar": ""}
```

`image` and `talk` may also be `http(s)` addresses. `dx` / `dy` move the picture by
that share of its place, `zoom` is 0.3–5. Files nothing uses any more are deleted
from `media/slots/`.

---

## Ledger reasons

| `type` | `reason` | When |
| --- | --- | --- |
| debit | `bet` | a bet for this roll, or the next |
| debit | `add` | more added to it |
| credit | `payout` | the roll won: bet × payout × lines |
| credit | `refund` | taken back, or the machine was stopped |

`bet` is a label like `Elmo ×1.2 on 2 lines`, `roll_id` the roll's id. A roll that is
turning when Hexcast stops is settled when it starts again: what was rolled counts.

---

## STATE

`GET /table`, and what the websockets send. `state` is `idle`, `betting`, `spinning` or `over`
(the result); `game` is the running roll:

```json
{"id": "sl-3f1c9a02", "test": false, "phase": "spinning", "ends_in_ms": 5200, "phase_ms": 6500, "elapsed_ms": 1300,
 "puller": "alice", "symbols": [{"id": "elmo", "name": "Elmo", "odds": 7.5, "pays": 1.2, "pct": 13.33, "image": "..."}],
 "rtp_pct": 94.89, "house_edge_pct": 5.11, "hit_pct": 32.95,
 "roll": {"grid": [["bert", "jo-c", "elmo"], ["elmo", "elmo", "elmo"], ["yoda", "bert", "jo-c"]],
          "win": "elmo", "lines": [0], "pays": 1.2, "mult": 1.2, "ms": 6500, "seed": 1234,
          "say": {"symbol": "elmo", "name": "Elmo", "text": "Elmo loves your money, @alice!", "url": "",
                  "seconds": 0, "by": "overlay", "avatar": "", "needs_voice": true, "at_ms": 0}},
 "players": [{"user": "alice", "bet": 100, "max_win": 27500}], "on_the_line": 100,
 "next": {"players": [{"user": "bob", "bet": 25, "max_win": 6875}], "total": 25},
 "last": null, "recent": [], "currency": "coins", "min_bet": 1, "max_bet": 250}
```

- `roll.grid` is three rows of three picture ids; `lines`: 0 middle row, 1 top, 2 bottom, 3
  diagonal down, 4 diagonal up.
- `roll` is known when the lever goes down, after its bets are closed. A bot that wants
  the suspense keeps quiet until `over`.
- In `over`, `last` has `win`, `mult`, `big` and `results`: `[{user, bet, paid, net}]`.
