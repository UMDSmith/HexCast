# Throw

Viewers throw things at you. Each thing flies in from off screen, hits you and drops away; a hit can knock your model's head and play a sound.

- **Tab:** `http://localhost:4747/throw`
- **OBS browser source:** `http://localhost:4747/throw/overlay` (1920×1080, above whatever shows you)
- **API:** `http://localhost:4747/throw/api/…`

Contents: [Who gets hit](#who-gets-hit) · [VTube Studio](#vtube-studio) · [Objects](#objects) · [Splats](#splats) · [Make it rain](#make-it-rain) · [Stream and giant](#stream-and-giant) · [Bullseye](#bullseye) · [How many](#how-many) · [Redeems, commands and bits](#redeems-commands-and-bits) · [API](#api) · [Troubleshooting](#troubleshooting)

## Who gets hit

Pick one in the tab (`target` in the settings):

| | What it is for | Where the objects are drawn | Does a hit move you? |
| --- | --- | --- | --- |
| **A VTube Studio model** (`vts`) | You stream with VTube Studio | The Throw source in OBS | Yes: the head is knocked through VTube Studio |
| **A Hexcast avatar** (`avatar`) | You use the Avatars plugin | The avatar's own OBS source | Yes: the avatar's own knock |
| **A spot on the screen** (`spot`) | A webcam, a PNGtuber or 3D program, anything else | The Throw source in OBS | No: things hit the spot and bounce off |

For a spot, click or drag in the tab's preview to put the crosshair on yourself. **Show the crosshair in OBS too** draws it on stream while you line it up; switch it off afterwards.

For a Hexcast avatar you do not need the Throw source: the Avatars plugin (1.13 or newer) draws the objects on the avatar's overlay, where it knows exactly where the head is. What is thrown and how (objects, size, speed, knock, sound) comes from the Throw tab; the avatar's own **Throw** tab in Avatars is only for a bot that calls the avatar directly, and just its **Aimed at** setting applies to these throws.

## VTube Studio

1. In VTube Studio open the settings and switch on **Start API (allow plugins)**. The port is 8001 unless you changed it.
2. In the Throw tab pick **A VTube Studio model**. VTube Studio shows a popup asking whether to allow **Hexcast Throw**: press **Allow**. This is asked once; the permission is kept in `config/throw_vts.json`.
3. In OBS, put the Throw source above your VTube Studio source.

**Finding the head.** VTube Studio reports the model's outline 15 times a second. Hexcast aims at a point of that outline's box: half-way across and a fifth of the way down, which is the head of most models. If things land beside your head, click or drag in the tab's preview (the dashed box is your model, the crosshair is the target). The point is remembered as a place *on the model*, so it stays on the head when you move, resize or zoom the model.

This assumes the VTube Studio picture fills the OBS canvas the way it comes out of VTube Studio. If you cropped or shrank that source in OBS, drag the crosshair onto your head once; it is then right for where the model is now, and will drift if you move the model a long way in VTube Studio.

**The knock.** `vts_knock` in the settings (**When something lands** in the tab):

- `params` (default): for about three quarters of a second Hexcast adds to the face-angle inputs (`FaceAngleX`, `FaceAngleY`, `FaceAngleZ`) and, with **The eyes shut at a hit** on, shuts the eyes (`EyeOpenLeft`, `EyeOpenRight`). It is sent in `add` mode, so your own face tracking keeps running under it.
- `move`: the whole model is pushed a little the way the thing was flying and goes back. Use it for a model whose head does not follow the face-angle inputs.

Hexcast is connected to VTube Studio only while VTube Studio is the target.

## Objects

Pictures and GIFs (`.png`, `.jpg`, `.webp`, `.gif`, up to 12 MB). A few come with the plugin; drop your own on the tab. A picture with a see-through background looks best. Yours are kept in `config/throw_objects/`.

Each object has a name (its file name: `My Shoe.png` is `my-shoe`) and a tick, **in the mix**. A throw that names no objects picks from the ticked ones at random, one for each thing thrown. A throw can name objects, ticked or not.

The objects that came with the plugin cannot be deleted, only unticked. A picture of yours with the same name stands in for one.

Under each object are two settings of its own (Throw 1.3 and newer):

- **Size** (`scale`, 0.2-4): how big this object is next to the others. It multiplies the throw's size, so ×2 is twice as big as the rest whatever **Size** in *How they fly* says (and a giant of it is twice the giant size). ×1 is the same as the others.
- **Sound when it hits** (`sound`): a Soundboard clip played when this object hits, instead of **Sound at each hit** and **Sound of a splat**. **the usual one** goes back to those. An object's own sound is kept even when a call sends `sound`.

Both work on a Hexcast avatar too, with Avatars 1.16 or newer; an older Avatars throws every object at the same size with the usual sound.

## Splats

An object with **splats** ticked bursts where it hits and leaves a mark that runs down and fades after about three seconds, instead of bouncing off. The mark is drawn in the object's own color (the commonest color of the picture: red for a tomato, white for a snowball), so it works for your own pictures too. On a VTube Studio model the mark stays on the head while the model moves. The tomato, the snowball and the pie splat out of the box.

- **Its own mark picture**: under an object's ticks, **its own mark picture...** takes a picture of yours for the mark (a cream-covered face, an egg yolk) instead of the drawn one. **remove its mark picture** goes back to the drawn mark.
- **A mark stays for** (`splat_stay`, seconds): raise it and a barrage piles up on you. **Wipe the marks** (`/throw/api/wipe`) cleans you off; **Clear the screen** does too. At most 90 marks are kept, the oldest go first.
- **Sound of a splat** (`splat_sound`): a Soundboard clip for a hit that splats; a hit that bounces keeps the hit sound.

On a Hexcast avatar the splats are drawn by the avatar's own source (Avatars 1.14 or newer; an older one lets everything bounce off). The mark stays on the avatar's head as it moves, and the mark picture, **A mark stays for**, **Sound of a splat** and **Wipe the marks** work there too.

## Make it rain

**Make it rain** (`/throw/api/rain`) drops objects from above all over the screen for a while. Only the ones that land on you hit: they knock the head, splat or bounce, and play the sound like any thrown object. The rest fall past.

- **How many fall** (`rain_count`, up to 150) and **For how long** (`rain_seconds`) are in the tab; a call can send `count` and `seconds`.
- **Size**, **Speed** (how fast they fall), **How hard a hit knocks** and the sound are the same settings a throw uses.
- What counts as "you": on a VTube Studio model, a circle around the head a fifth of the model's width, worked out by itself. For a spot on the screen, **How big you are** (`spot_radius`, in pixels of the 1920×1080 stage); the dashed circle in the preview shows it.

On a Hexcast avatar rain is an ordinary throw from above (at most 60, and every one hits).

## Stream and giant

- **Stream** (`/throw/api/stream`) is a jet of objects from one side for a few seconds: **how many** (`stream_count`, up to 150) over **how long** (`stream_seconds`). The side is picked at random unless the call says `from=left` or `from=right`.
- **Giant** (`/throw/api/giant`) is one big, slow object that knocks hard and shakes the screen. Its size is **Giant: size** (`giant_size`); it flies at under half the usual speed and knocks 2.5 times as hard. Name it with `item=brick`.

On a Hexcast avatar a stream is at most 60 and the screen does not shake.

## Bullseye

**Start bullseye** (`/throw/api/bullseye`) starts a round: rings are drawn on you, and a score with a countdown at the top of the screen. While it runs, objects thrown at you are aimed loosely (**How wild the aim is**, `bullseye_spread`: how far off one can land, in pixels) and only the ones that land on you count as hits; the rest fly past. Rain is not part of it.

- A round lasts `bullseye_seconds` (or `seconds` in the call); `/throw/api/bullseye/stop` ends it early. The final score stays on screen a few seconds.
- How big "you" are is the same as for rain: the model's head, or **How big you are** for a spot.
- A throw sent with `user=SomeViewer` is scored under that name, and the best shot is shown. Bot-Free Redeems sends the name of the viewer by itself.
- The score is in `/throw/api/status` under `bullseye`: `on`, `hits`, `thrown`, `best`, `scores`.

Bullseye needs the Throw source, so it does not work with a Hexcast avatar as the target.

## How many

- A call says so: `count` (1-60).
- A call that doesn't: **How many at once** in the tab.
- A redeem or command row in Bot-Free Redeems has its own number; a bits row can throw one for every N bits.
- Rain has its own number (**How many fall**), up to 150.

## Redeems, commands and bits

With **Bot-Free Redeems** installed, every row of its tab gets a **Throw at me** number and a **How**: a channel point redeem, a `!command` or a cheer then throws that many **at you**, as **rain from above** or as **a stream from one side**, throws **one giant one**, or **starts a bullseye round**. On a bits row, **One for every (bits)** makes the number follow the cheer (100: 500 bits throw 5), up to the row's number. Tick objects on the row to throw only those (a tomato redeem); none ticked uses the mix. See [bot_free_redeems.md](bot_free_redeems.md#throwing-things).

A bot of your own calls the API instead.

## API

```
GET|POST /throw/api/throw      throw now
GET|POST /throw/api/rain       make it rain (count, seconds; the same as /throw with mode=rain)
GET|POST /throw/api/stream     a jet from one side (count, seconds, from=left|right; /throw with mode=stream)
GET|POST /throw/api/giant      one big slow one with a hard knock (item, size, speed, force; /throw with mode=giant)
GET|POST /throw/api/bullseye   start a bullseye round (seconds, spread)   ·   /throw/api/bullseye/stop ends it
GET|POST /throw/api/wipe       wipe the splat marks off
GET|POST /throw/api/stop       take everything in flight off the screen
GET      /throw/api/objects    the objects
POST     /throw/api/objects?name=pie.png     add a picture (the file is the request body)
POST     /throw/api/objects/<id>             {"on": false}: out of the mix · {"splat": true}: it splats
                                             {"scale": 2}: its own size, times the throw's (0.2-4; 1 = as the others)
                                             {"sound": "boing"}: its own Soundboard clip when it hits ("" = the usual one)
DELETE   /throw/api/objects/<id>             delete one of your own
POST     /throw/api/objects/<id>/splat?name=mark.png   its own mark picture (the file is the body) · DELETE: the drawn mark again
GET|POST /throw/api/target     x, y (percent of the screen): put the target there
GET|POST /throw/api/aim        on=1|0: draw the target on the OBS source too
GET|POST /throw/api/config     read · change the settings
POST     /throw/api/vts/connect  try VTube Studio again now
GET      /throw/api/status     overlays connected, who gets hit, VTube Studio's state
GET      /throw/api            this list, as JSON
```

`/throw/api/throw` takes its parameters in the query string or as a JSON body. All are optional:

| | |
| --- | --- |
| `count` | 1-60 (rain and stream: 1-150) |
| `mode` | `throw` (default), `rain`, `stream` or `giant` |
| `seconds` | rain and stream: how long it lasts (0.2-60) |
| `user` | who threw: a bullseye round keeps score by this name |
| `splat_sound`, `stay` | the clip for a hit that splats · seconds a mark stays |
| `item`, `items` | object names: `tomato`, `pie,tomato`, or a JSON list. Default: the ticked ones |
| `size` | 1 = a quarter of the screen's height (default 0.4) |
| `speed` | 0.2-4 |
| `force` | 0-3: how hard a hit knocks the head (0 = not at all) |
| `interval` | seconds between two things (0.09) |
| `from` | `sides`, `left`, `right`, `top`, `random` |
| `sound` | a Soundboard clip played at each hit (`""` for none); an object with a sound of its own plays that instead |
| `flinch` | the eyes shut at a hit |
| `target` | `spot`, `vts`, `avatar`: for this throw only |
| `avatar` | which Hexcast avatar, for the `avatar` target |

```bash
curl "http://localhost:4747/throw/api/throw?count=10"
curl "http://localhost:4747/throw/api/throw?count=3&items=tomato,pie&from=top"
curl "http://localhost:4747/throw/api/rain?count=80&seconds=8&items=snowball"
curl -X POST http://localhost:4747/throw/api/throw -H "Content-Type: application/json" -d '{"count": 20, "sound": "bonk", "force": 2}'
curl -X POST "http://localhost:4747/throw/api/objects?name=shoe.png" --data-binary @shoe.png
```

The answer: `{"ok": true, "id": "…", "target": "vts", "count": 10, "objects": ["pie", "tomato"], "overlays": 1}`. With no Throw source open in OBS it also carries a `note` saying so.

The settings (`/throw/api/config`): `target`, `spot_x`, `spot_y`, `avatar`, `vts_host`, `vts_port`, `vts_u`, `vts_v`, `vts_knock`, `count`, `interval`, `size`, `speed`, `force`, `from`, `sound`, `flinch`, `rain_count`, `rain_seconds`, `spot_radius`, `splat_sound`, `splat_stay`, `stream_count`, `stream_seconds`, `giant_size`, `bullseye_seconds`, `bullseye_spread`, `off` (the unticked objects), `splat` (the ones that splat), `scales` and `sounds` (each object's own size and sound, by object name). Kept in `config/throw.json`.

The hit sound plays through the Soundboard (`/api/play/<clip>`), so it is heard where your other clips are, and the clip's own cooldown applies.

## Troubleshooting

- **Nothing appears.** The Throw source is not in OBS (the tab says "no overlay in OBS"), or it is below your camera or model in the source list.
- **"VTube Studio is not answering".** VTube Studio is not running, or **Start API (allow plugins)** is off, or its port is not 8001 (set the same port in the tab).
- **"You pressed Deny".** Press **Connect again** in the tab and then **Allow** in VTube Studio.
- **Connected, but "no model is loaded".** Load a model in VTube Studio.
- **Things hit beside the head.** Drag the crosshair onto your head in the tab's preview. Switch on **Show the crosshair in OBS too** to see it over the real picture.
- **The head does not react.** Raise **How hard a hit knocks**; or the model does not use the face-angle inputs: switch **When something lands** to **the whole model is pushed**.
- **A Hexcast avatar: "the Avatars plugin is too old".** Update Avatars to 1.13 or newer.
- **Nothing splats on a Hexcast avatar.** Update Avatars to 1.14 or newer (the **+** tab), then refresh the avatar's OBS source.
- **An object's own size or sound does nothing on a Hexcast avatar.** Update Avatars to 1.16 or newer (the **+** tab), then refresh the avatar's OBS source.
- **No sound.** The sound is a Soundboard clip: the Soundboard's OBS source (`/overlay`) must be open, and a clip with a cooldown is not played again until it is over.
