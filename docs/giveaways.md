# Giveaways — prizes, a draw from chat, a show on stream

Add prizes with a picture, a description and rules of their own. Open entries: people type `!enter` (or a word you
pick) in chat while a countdown runs, and the winner is drawn from them. Or draw from everyone in your Twitch chat
right now. Either way you can narrow it to your followers (for at least a set time) and/or subscribers. The overlay
counts down while the names jumble, lands on the winner with confetti, and Hexcast congratulates them in chat.

It is a plugin. Add it from the **+** tab. The Twitch connection it uses (`twitch_core`, the same sign-in and
channels as the Twitch plugin) comes with it, so it works with or without the Twitch plugin installed.

---

## Setup

1. Open the **Giveaways** tab. Set up the **Twitch connection** box at the top if it is not set up yet (the same
   box as on the Twitch tab, see [twitch.md](twitch.md#first-run)).
2. The account needs `moderator:read:chatters` to see who is in chat. An account signed in before Giveaways
   existed is listed as missing it: press **Connect a Twitch account** again as that user.
   It also needs `user:write:chat` for the chat message. Subscriber draws need you signed in as the channel's own
   account: Twitch shows subscribers to nobody else.
3. Add the overlay to OBS as a **Browser source**: `http://localhost:4747/giveaways/overlay`, 1920×1080, above
   your other sources. It is transparent while nothing is on.
4. **+ Add a prize**: a name, a description, **Rules** if it has some, **How many**, and a picture (click the
   square: pick one you uploaded, upload one, or paste a link). **Save giveaway settings**.

## Prizes, how many, codes and rules

- **How many** is how many copies you give away, each in its own draw. Five Steam gift cards: How many 5. Every
  winner takes it down by one ("4 left"). At 0 the prize stays in the list as "none left" and cannot be drawn until
  you raise it. A reroll gives the copy back.
- **Keys / codes** (private, one per line): winner 1 gets the first, winner 2 the second, and so on. They show only
  in the tab's winners list and the **On stream** box, with a Copy button, for you to send them. A rerolled
  winner's code goes back to the top. How many and the codes are counted apart: 5 copies with 3 codes means
  winners 4 and 5 get no code.
- **Rules**: who may enter, in your words, for example "Open to residents of the lower 48 US only" for hardware you
  ship. They show on the overlay card as small print and go in the chat messages as `{rules}`. Hexcast cannot
  check them. If a winner does not meet them, **Reroll**.

## The picture: transparent background, scale, place

Picking a picture opens **Edit the picture** (later: click the picture, or **Edit picture** under it).

1. **Make the background transparent** (ticked by itself for a picture on white) takes away the plain colour that
   touches the picture's edges, so a white label on the product stays. **Tolerance**: raise it when some is left,
   lower it when it eats into the product. **Its soft shadow too** takes the shadow under the product. Untick it for
   a white or silver product that loses parts. An area it did not reach (the gap in a cable loop): click it in the picture.
   **Everywhere in the picture** also takes the same colour inside the product. It works best with a plain
   background, any colour, white, grey and black included.
2. **On the card**: drag the picture, pull a corner or scroll to scale it, or use the sliders. **Room on the card**
   is how much of the card the picture gets. **Frame behind the picture** is the coloured tile. Without it only the
   picture itself shows, and it may be bigger than its square.
3. **Use it**, then **Save giveaway settings**. A prize that is on the overlay changes there at once.

The cut-out is saved as a new PNG in the picture library and the original stays, so you can change the cut later. A
picture from a link is copied into the library when you cut it out. An animated picture becomes a still one.

## Who can win

**Who is in the draw**:

- **Those who type a word in chat while entries are open** (the default). The tab's button is **Open entries**.
- **Everyone in chat right now**: nobody types anything. The button is **Draw a winner**.

### Entries

**Open entries** (in a prize's card, or in the **On stream** box with the prize picked):

1. The overlay shows the prize with "Type **!enter** in chat to enter", a countdown ring for **Entries stay open**
   (60 seconds by default) and how many are in. When not everyone can win (see [Groups](#groups)) it says who can,
   "Only followers of 7+ days can win", and how many of those who entered do: "12 entered - 8 can win".
2. Hexcast says how to enter in chat **Say how to enter in chat** times (3 by default), spread out: as entries
   open, then on to a last call about 10 seconds before they close (60 seconds: at 0, 25 and 50). When not everyone
   can win, the message ends with "Only followers of 7+ days can win." (or says it where you put `{who}`).
3. Everyone who types the word as the first word of a line is in, once, however often they type it (any case:
   `!Enter` counts). You, Hexcast's own accounts, the names in **Never win** and past winners (when they cannot win
   again) are not counted.
4. When the time is up the card says "Entries are closed". Entries still count for **After (seconds)** under The
   draw (your stream delay), so what viewers typed while their stream still showed time left counts. Then Hexcast
   posts **When entries close** (if you left one) and the draw starts by itself, from those who entered only.
   The follower and subscriber groups still apply to them: someone who does not qualify can type the word and is
   counted as entered, but cannot win.
5. Nobody entered (or nobody who entered can win): no winner, the prize stays on the overlay ("Up for grabs"), and
   the tab says why.

Every copy of a prize gets its own round: for the next copy, open entries again, and everyone types the word again.
**Close entries now** (the same button while entries are open) closes them early; the draw still waits the stream
delay. **Cancel** stops them: nobody wins.

The chat messages fill in `{prize}`, `{word}`, `{left}` (the time left, "25 seconds"), `{rules}`, `{who}` (who can win) and `{channel}`,
and `{entries}` (how many are in) in the closing message. Leave **When entries close** empty to say nothing then.
Hexcast needs `user:write:chat` to post them. Who typed the word is seen without it.

### Groups

Tick the groups that may win. Any ticked group counts:

- **Everyone in chat**
- **Followers**, optionally only those who followed at least N minutes / hours / days ago
- **Subscribers**

A round keeps the groups that were saved when it opened. The "can win" number is checked as people enter, one follower
lookup each, so it can trail the entered number by a few seconds; past 500 lookups in a round it is no longer shown.
Untick **While entries are open, show how many...** to leave it out. The draw always checks for itself.

With **Everyone in chat right now**, "in chat" is Twitch's own list of who is connected to your chat: lurkers
too, but not people watching with chat closed or logged out, and it can be a minute or two behind. **Who can win right now?** shows how many are
in chat and how many are left after the exclusions (and how many subscribe).

Every viewer who qualifies has the same chance. Hexcast shuffles who is in the draw and takes the first one who
qualifies. Followers are looked up one at a time in that order, so a big chat costs a few lookups, not
thousands. If none of the first 500 names drawn follows long enough, it stops and says so.

Never winning: you (the broadcaster), Hexcast's own accounts, the names in **Never win** (common bots by default),
and, with **Someone in the winners list cannot win again** ticked, everyone already in the winners list (until
you clear it).

**From the chat of**: the primary channel, or another channel Hexcast watches.

## The show

**Draw a winner** (with **Everyone in chat right now**), or the end of the entries:

1. Hexcast picks the winner straight away, plays **Sound when the draw starts** (any soundboard clip, a
   drumroll say), and the overlay shows the prize with a reel of names under it and a countdown ring.
2. After **Countdown** seconds the reel lands on the winner. A **WINNER** badge and confetti appear, and
   **Sound when the winner shows** plays.
3. The winner goes in the **Winners** list, the prize's **How many** goes down by one, and if the prize has keys or
   codes, the first one goes to the winner (shown in the list and the **On stream** box with a Copy button).
4. After **After (seconds)** (your stream delay, 5 by default, so chat does not spoil it for viewers watching a
   few seconds behind) Hexcast posts the chat message: `{winner}`, `{login}`, `{prize}`, `{rules}` and `{channel}`
   are filled in.
5. After **Winner stays on screen** seconds the overlay clears (0 = it stays until **Hide**).

**Reroll** draws again for that prize without the last winner (or press Reroll on an earlier row of the winners
list), from the same people as before: those who entered that round, or everyone in chat. Who entered is kept
for the latest 20 rounds, through a restart, until you clear the winners list. The winner it replaces gives the prize and their code back when the new one shows. A reroll works even
with none of the prize left. **Cancel** stops a draw that is still counting down: nobody wins. **Show the prize**
puts the prize card on the overlay ("Up for grabs") until a draw or **Hide**.

**Test in the preview** plays the whole show with made-up names in the tab's preview only (with entries: first a
few seconds of made-up entries coming in). **Test on stream** plays it on the real overlay. Neither draws from chat, records anything or posts in chat. The preview also shows
**Look** changes before you save them.

Codes never reach the overlay or `GET /giveaways/api/status`. They are only in the tab (and
`GET /giveaways/api/config`).

## Look

Title, two accent colours (the turning border, the glow, the entry word, the winner's name), text colour, a title
and a text font (any Google Fonts family; they need internet in OBS), where the card sits (centre, top, bottom,
left, right), its size, confetti on or off, and whether the description shows. A prize's rules always show.

## A place per OBS scene

With the [OBS Link](obs_link.md) plugin connected, a row of scene tabs appears under **Look**. Pick a scene and set
**Where**, **Size** or **Hide the giveaway in this scene** for it: the card then sits there while that scene is live.
These three are saved as you change them; leave one on "same as all scenes" to use the Look's. Everything else is the
same in every scene. Without OBS Link there are no tabs and there is one place.

```
POST /giveaways/api/config  {"scene": "Gaming", "position": "top", "scale": 70}
POST /giveaways/api/config  {"scene": "Gaming", "hidden": true}
POST /giveaways/api/config  {"scene": "Gaming", "position": null}     (that one back to the Look's)
POST /giveaways/api/config  {"scene": "Gaming", "reset": true}
GET  /giveaways/api/scenes
```

After an update of Giveaways, the overlay in OBS loads itself again (from 1.4 on). If the tab says OBS is still
showing an older version, open the source in OBS and press **Refresh cache of current page** once: an old page does
not know newer settings, such as a prize picture's size and place.

A source opened with `?scene=Gaming` always shows that scene's place.

## For bots

Everything the tab does is a REST call, and every one of them is also a socket command at `/giveaways/ws`:

```text
GET  /giveaways/api/status              show.state (idle | showing | entries | drawing | revealed), prizes (no codes),
                                        entries (when open), latest winners, problem
POST /giveaways/api/open                {"prize": id, "channel"?, "seconds"?: 10-600, "eligible"?} - open entries
POST /giveaways/api/close               close them now (the draw follows, after the stream delay)
POST /giveaways/api/enter               {"login", "name"?, "id"?} - put someone in, as if they typed the word
GET  /giveaways/api/entries             open, prize, word, left (seconds), count, latest (names), closed, taking,
                                        who ("" = everyone), qualified (how many can win; null = not checked)
POST /giveaways/api/draw                {"prize": id, "channel"?, "eligible"?: {everyone, followers, follow_seconds, subs}}
POST /giveaways/api/reroll              {"entry"?: id}
POST /giveaways/api/cancel | /hide
POST /giveaways/api/show                {"prize": id}
POST /giveaways/api/test                {"prize"?: id, "where": "stream" | "preview", "entries"?: true}
GET  /giveaways/api/pool                in_chat, pool (after the exclusions), subs
POST /giveaways/api/prizes              add: {name, description?, rules?, image?, pic?, quantity?, codes?}
POST /giveaways/api/prizes/{id}         change only the fields you send;  /prizes/{id}/delete
GET  /giveaways/api/config | POST       every setting and the prizes (with codes)
GET  /giveaways/api/images | POST       the picture library (POST a file);  /images/delete {"name"};
                                        /images/fetch {"url"} copies a linked picture into it
POST /giveaways/api/history/clear
```

`pic` is how a prize's picture sits on the card, and only the keys you send change: `{"fit": "cover" | "contain",
"zoom": 10-400, "x": -150-150, "y": -150-150, "size": 120-500, "frame": true | false}` (`x` and `y` in % of the
picture's square, from its middle). Cutting a background out is done in the tab; a bot can send a picture that is
transparent already.

On the socket a bot does not have to ask: `{"type": "status", "status": {...}}` (the same as `/api/status`) arrives
when it connects and again whenever something changes: the prize shown, entries opening, each batch of new entries,
the close, the draw, the reveal, the overlay clearing. While the names roll (`show.state` is `drawing`) nothing a
bot gets says who won: `show.winner` appears once the overlay shows them (`revealed`), together with the `winner`
event, so a bot cannot give it away early.

`eligible` on a draw (or on open) is for that one only. The settings stay as they are. A draw answers
as soon as it starts, without the winner. A bot that wants to congratulate the winner itself
listens on the socket for `{"type": "event", "event": "winner", "winner": {id, login, name}, "prize": {...},
"channel": ...}`, which arrives at the reveal (and can turn **Congratulate the winner in chat** off).

Entries work for any bot. `/api/open` opens them whatever **Who is in the draw** says (that setting only picks the
tab's button), and `/api/draw` still draws from everyone in chat. A bot that reads chat itself, or uses its own
command, can put people in with `/api/enter`: the answer says `entered: false` and `why` for someone already in
or who never wins. Without an `id`, Hexcast looks the user up when the groups need one (followers, subscribers).
Events: `entries_open` {prize, word, seconds, channel, who}, `entries_closed` {entries}, and `entries_failed` {error}
when nobody could win.

Socket commands: `status`, `config`, `set_config`, `add_prize`, `update_prize`, `delete_prize`, `show`, `hide`,
`draw`, `reroll`, `cancel`, `open`, `close`, `enter`, `entries`, `test`, `pool`, `clear_history`, e.g.
`{"cmd": "open", "prize": "a1b2c3d4", "rid": 1}`. Replies carry your `rid`.

Settings, prizes and the winners list live in `config/giveaways.json`, who entered the latest rounds in
`config/giveaways_entries.json`, pictures in `media/giveaways/`.
