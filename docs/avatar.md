# Avatars

Hexcast lets your bot drive Live2D models, procedural avatars and PNGtubers. The bot can send speech, gaze, expressions and gestures through the API. Between commands, the tracker handles blinking, breathing and head motion.

- [Set up](#set-up)
- [The Avatars tab](#the-avatars-tab)
- [Overlays: one OBS source per avatar, or several together](#overlays-one-obs-source-per-avatar-or-several-together)
- [Models and items](#models-and-items)
- [What keeps a model alive](#what-keeps-a-model-alive)
- [Mouth and lipsync](#mouth-and-lipsync)
- [Face, emotions, expressions, motions](#face-emotions-expressions-motions)
- [Procedural avatars](#procedural-avatars)
- [PNGtubers](#pngtubers)
- [Items](#items)
- [Colors](#colors)
- [Light](#light)
- [Outline](#outline)
- [Backgrounds](#backgrounds)
- [Spout output (Shoost and other apps, no OBS)](#spout-output-shoost-and-other-apps-no-obs)
- [API](#api)
- [Performance](#performance)
- [Files](#files)
- [Live2D licensing](#live2d-licensing)
- [Troubleshooting](#troubleshooting)

## Set up

1. **Install** Avatars from the **+** tab.
2. For a **procedural avatar**, follow the [local installation steps](#procedural-avatars). For **Live2D**, complete the one-time setup. The tab asks you to read Live2D's license agreements; tick the box and press **Download and set up**. Hexcast fetches Live2D's Cubism Core and the renderer (about 1.3 MB) into `config/avatar_runtime/`. Offline: upload `live2dcubismcore.min.js` from [Live2D's download page](https://www.live2d.com/en/sdk/download/web/) instead.
3. **Add a model** to the library and press **+ Avatar**. Live2D supports a zip, a folder or an import from VTube Studio on this PC.
4. **OBS**: add a Browser source with `http://localhost:4747/avatar/overlay`, 1920×1080, and tick **Control audio via OBS** — speech the bot sends plays through this source.

That source shows the avatars on the **main overlay** — all of them, until you make another overlay. To size and place avatars in OBS one by one, give each its own overlay ([below](#overlays-one-obs-source-per-avatar-or-several-together)). `?audio=0` keeps a source silent when another one already plays the speech.

## The Avatars tab

- **The live preview** is the same renderer as OBS, so what you see is what is on stream. **Drag** an avatar to move it, **scroll** to zoom around the cursor, drag the **dot** above it to rotate, **double-click** to reset; hold **Shift** to snap. Items drag and scroll the same way. The bar above it shows the OBS source's frame rate and what each avatar costs.
- **Avatars** are named slots — `main`, `guest`, `cat` … — each showing a model. The name is what your bot uses. There is no limit on how many; the same model can be on two avatars. Chips above the preview select one (the ones on the overlay you are looking at); **Bring forward** / **Send back** change which is in front of the others on its overlay.
- **Overlays** are the row above the chips: one tab per OBS source, a green dot when that source is connected, **+ Overlay** to add one. The preview shows the selected overlay only.
- **The inspector** (right) for the selected avatar: Placement · Face & Mood (emotion, expression, motion and gesture buttons, a look-at pad, the emotion table) · Throw (what viewers can throw at it, and how hard it hits) · Mouth (lipsync source, meters, tuning, "learn this voice") · Idle · Parameters (every parameter of the model, live; drag one to take it over) · Items (props, and the model's **pin points**) · Clips (Soundboard GIFs locked to this avatar) · Colors · Light (lights and the outline) · Background · API (ready-made calls for this avatar). **Placement** also holds **Hang from another avatar**.
- **Lock** an avatar so it can't be dragged by accident; untick **Visible** to take it off stream.
- **Activity** at the bottom lists what bots asked for and what happened on stream (speech started / ended, motion finished, errors). A bot that streams `params` (or `release`) many times a second gets one line per avatar every few seconds — `x104 (26/s): MyHeadX, MyMouthOpen` — instead of one per message.

## Overlays: one OBS source per avatar, or several together

An **overlay** is one OBS Browser source: a 1920×1080 stage with the avatars you put on it. Every avatar is on exactly one overlay (the **main** overlay unless you say otherwise).

Why more than one: OBS scales, crops and moves a *source* as a whole. Two avatars on one overlay always move and scale together, and cropping the source to fit one cuts off the other. Give an avatar its own overlay and it is its own source — size it, move it, crop it, put it in another scene or under a filter, and nothing else on stream changes.

- **+ Overlay** (above the preview) makes one and asks for a name — `guest`, say. Its OBS source URL is `http://localhost:4747/avatar/overlay/guest`; main's stays `http://localhost:4747/avatar/overlay`. The URL under the preview is always the overlay you are looking at.
- **+ Avatar** adds the new avatar to the overlay you are looking at. To move an existing one: select it and use **Overlay** at the top of its **Placement** tab (or `POST /avatar/api/avatars/<name>` with `{"overlay": "guest"}`). It leaves one source and appears on the other at once, in the state it is in (held parameters, expression, emotion …); its position (X, Y, zoom) is kept, so check it in the preview.
- **Position and zoom are inside the overlay.** Dragging an avatar in the preview places it on its own overlay's stage; where that stage sits on the stream is OBS's business, and the tab does not show how overlays stack against each other.
- Each source only plays the speech of its own avatars, and only the commands for them reach it. An avatar a bot addresses by name works the same wherever it is — the API never mentions overlays.
- **Delete overlay** (not for main) removes it; its avatars are not deleted but move to main. Remove the OBS source too — the URL then draws nothing.
- At most 12 overlays. A name is 1–32 lowercase letters, digits, `_` or `-`.
- `?avatar=a,b` on any overlay URL narrows that source to some of *its* avatars (an avatar on another overlay is not drawn there). Sources made this way before overlays existed keep working: everything was on main, and `?avatar=` still picks from it — move the avatar to its own overlay instead if you want to scale it on its own.
- A typo in the URL (`/overlay/gust`) draws nothing and shows no error on stream; add `?note=1` to see what is wrong. `GET /avatar/api/overlays` lists the overlays, what is on them and how many OBS sources are connected to each.

## Models and items

**Live2D models** made with Cubism 3, 4 or 5 have a `.model3.json`, a `.moc3` and textures in one folder. You can import them three ways.

- **Import a zip** — the folder holding the `.model3.json` is kept (a whole export zip is fine).
- **Import a folder** — pick the model's folder in the browser.
- **From VTube Studio** — if VTube Studio is installed (Steam) the library lists its models; tick and import. Its `.vtube.json` is read: the parameter setup (the rigger's input ranges and smoothing), the expressions and animations its hotkeys use, its idle animation, the physics switch and the **art mesh colours** you saved (see [Colours from VTube Studio](#colours-from-vtube-studio)). Expression and motion files that are only in the folder (VTube Studio lists them in hotkeys, not in the model) are found too.

Models saved by **Cubism Editor 5.3** (moc3 version 6) can't be drawn by the web renderer yet; the library says so — export again in the 5.0 – 5.2 format. Cubism 2 models (`.model.json` + `.moc`) are not supported.

**Items** (props) are a `.png`, `.jpg`, `.webp` or animated `.gif`, a folder of numbered frames (`name_1.png`, `name_2.png` …, played at a frame rate you choose), or a Live2D item (a model folder). VTube Studio's own Items folder can be imported in one go.

Everything is kept in `media/avatars/models/` and `media/avatars/items/` — copy a folder in by hand and it shows up after a reload of the tab.

## What keeps a model alive

Without a camera something has to move the face. Each avatar runs a **virtual tracker** that produces VTube Studio's tracking inputs (`FaceAngleX/Y/Z`, `EyeOpenLeft/Right`, `EyeRightX/Y`, `Brows`, `MouthSmile`, `MouthOpen`, `VoiceA` … `VoiceO` and the rest):

| | |
| --- | --- |
| Blink | every few seconds, sometimes twice |
| Breath | `ParamBreath` (or whatever the model maps breath to) |
| Sway | slow drift of the head and body — **Sway** 0 – 100 |
| Eyes wander | short glances around the camera, now and then further away — **Eyes wander** 0 – 100 |
| Talking motion | small nods and head movement on the emphasis of the voice — **Talking motion** 0 – 100 |
| Idle animation | the model's own idle animation (its `Idle` motion group, or the one its VTube Studio setup names), if you leave it on |
| Physics | the model's hair and cloth physics |

The inputs go through the model's **mappings** — its VTube Studio parameter setup, or VTube Studio's defaults for a model without one — so a model looks the way its rigger set it up. The tracker works **relative to each model's neutral pose** (worked out from the parameters' defaults), so the same "smile" or "eyes 80 % open" looks right on any rig. Mappings can be edited in **Parameters → Mappings**.

Idle motion is seeded by the avatar's name and the clock, so the preview and OBS move in step. Everything here is only the default: the API overrides any of it at any moment.

An idle animation keeps the body; the face (mouth, eye opening, gaze) stays with the tracker so lipsync and blinking still work. A motion you trigger owns every parameter it animates — except the mouth while the avatar is talking.

## Mouth and lipsync

Pick, per avatar, where the voice comes from (**Mouth → Voice from**):

- **Speech sent to Hexcast** — the bot hands over the audio (`speak`, below) and the OBS overlay plays it. The lipsync reads the very samples being played, so it is never out of step. `Lead` delays what you hear a few tens of milliseconds so the mouth is never late.
- **An audio device** — a microphone, a virtual cable, or a loopback of what a playback device plays (Windows, Linux; a Mac has none - use a virtual device such as BlackHole and pick it as a recording device). Hexcast records it (16 kHz mono) and streams it to the overlays, which run the same analysis. For a bot that plays its voice somewhere itself. Needs `numpy`, `soundcard` and `sounddevice` (installed with the plugin; `sounddevice` records the microphones `soundcard` can't open). The line under the device says if it is recording, through what, and how loud the input is.
- **Nothing** — the bot moves the mouth itself with `params` / `face` (any parameter, any rate — see the API).

The analysis (advanced lipsync) finds the voice's formants every frame and turns them into VTube Studio's inputs: `VoiceVolume`, `VoiceSilence`, `VoiceFrequency` and the vowels `VoiceA` / `VoiceI` / `VoiceU` / `VoiceE` / `VoiceO` (they add up to at most 1). A model with vowel shapes mapped to them (VTube Studio's advanced-lipsync setup) uses them; every model also gets `MouthOpen` and a mouth form (wide for I/E, round for U/O). Formants differ from voice to voice: by default the analysis tunes itself to the speaker while it talks; **Learn from a file** tunes it to a recording at once (30 s or more of the voice — your TTS reading anything). Gain, cutoff, mouth size and smoothing are on the Mouth tab, with live meters.

A bot's own mouth values win over the lipsync for as long as it holds them (with their weight), so mixing both works.

**Lipsync on / off from a bot.** The `lipsync` command switches the **Lipsync** tick box: `{"state": "off"}`, `"on"` or `"toggle"`, over REST (`POST /avatar/api/avatars/<name>/lipsync`) or the WebSocket (`{"cmd": "lipsync", "avatar": "main", "state": "toggle"}`). It is the saved setting (`mouth.lipsync`, the tick box follows), it takes effect at once — also in the middle of a line — and the answer says what it is now (`"state": "on"`). The other Mouth tab settings change through the avatar's settings: `{"cmd": "settings", "avatar": "main", "mouth": {"gain": 2}}` on the WebSocket, `POST /avatar/api/avatars/<name>` over REST (see [Avatars and the library](#avatars-and-the-library)).

## Face, emotions, expressions, motions

- **Face** controls work on any model, relative to its neutral pose: `smile` (-1 frown … 1 smile), `brows` (-1 … 1), `eyes` (0 shut … 1 normal … 1.6 wide), `mouth_open`, `cheek` (blush / puff, if the model maps it), `mouth_x`, `tilt`, `wink_left`, `wink_right`.
- **Emotions** are named face shapes plus, optionally, any number of the model's own expressions and a motion: `neutral`, `happy`, `sad`, `angry`, `surprised`, `smug`, `sleepy`, `thinking`, `embarrassed`, and any you add. When an avatar is made, expressions whose names suggest an emotion (`Smile`, `Mad`, `Shock`, `Cry` …) are filled in; change the table on **Face & Mood → Emotion → expression table**. `intensity` scales the face, `for` reverts after so many seconds.
- **Expressions** are the model's `.exp3.json` files. **A new expression replaces the others** (Face & Mood, on for a new avatar): switching one on fades out the ones that were on while it fades in, so you go from one to the next without switching the first off. Untick it and they stack instead, the way VTube Studio does — several on at once, each with its own fade. Avatars made before the setting existed keep stacking until you tick it. The setting is what a bot's `expression` and `emotion` calls do unless they say: `"only": true` replaces, `"only": false` stacks, either way. Switching one *off* never touches the others. One call can switch several (`"names": ["Smile", "Blush"]`). Names match in any case. In the tab, tick **Pick several**, click the expressions and press **Fire together** (they stack, whatever the setting) or **Only these**. The expressions an emotion switches on are on like any other: they are lit in the tab, listed in `active`, and each can be switched off by itself (`"state": "off"` or `"toggle"`); one you switch by hand is yours from then on - the emotion changing or running out leaves it alone, and a reloaded OBS source does not bring it back.
- **Motions** are the model's `.motion3.json` animations, by name (or group + index). A motion plays once, even one whose file was exported with Cubism's Loop setting on; `loop` repeats it until another motion takes over or it is stopped. A motion started while another plays takes over from it straight away — no need to stop the first, and no jump: the new one fades in from the pose the model is in. `"priority": "normal"` waits its turn instead: it is skipped while another motion plays. Starting the motion that is already playing does nothing. **Stop** ends the motion at once.
- **Gestures** are built-in head movements for any model: `nod`, `double_nod`, `shake`, `tilt`, `bounce`, `lean_left`, `lean_right`, `look_away`.
- **Parts** are whole pieces of the model (a second set of arms, glasses, a prop): `parts` shows or hides them (opacity 0 – 1), `release_parts` gives them back to the model. Many models switch parts in their animations (two arm poses, for instance) without a Live2D pose file; Hexcast applies those switches the way VTube Studio does, and at rest shows the parts as the idle animation (or the first animation that sets them) begins — so such a model never shows every variant at once.
- **Look**: a direction (`x`, `y` in -1 … 1, from the viewer: +x right, +y up), a named spot (`camera`, `left`, `up_right` …), or a point on the stage (`stage_x`, `stage_y` in %, e.g. where the chat box is) — the eyes go there and the head follows (`head` 0 … 2). `release` lets the eyes wander again.

## Procedural avatars

Avatars 1.17.1 reads up to 512 input entries per procedural character. It reads up to 128 motions and 128 expressions separately. A bot can send up to 512 values in one `params` command. Use the avatar's `info` endpoint to check the available names before sending control values.

Avatars 1.15 adds a local renderer for characters drawn by code. The plugin still owns the overlay, positioning, idle tracker, audio analysis and bot commands. The character supplies the artwork, animation logic and a transparent canvas.

### Install a character

From Avatars 1.17.6, any author can distribute a version 1 procedural avatar as a ZIP or folder. New characters and art revisions require no changes to the plugin.

1. Update **Avatars** in the **+** tab. Procedural avatars use PixiJS. An existing Live2D runtime includes it. For a procedural-only setup, place PixiJS in `config/avatar_runtime/pixi.min.js` using the download location in `catalog/avatar/runtime.py`. Cubism Core is optional.
2. Open **Library → Models** and choose **Import a zip** or **Import a folder**. Include one `procedural.json` and a self-contained `renderer.html` in the same directory. Embed assets in the renderer. The importer ignores extra files.
3. Use **+ Avatar** or select the character on an existing slot. Check its controls and the output at `/avatar/overlay?audio=0`.

The optional `id` sets the preferred Library ID. Otherwise the importer derives it from the display name or import filename. IDs use up to 40 lowercase letters, digits, hyphens and underscores. Importing the same pair again reuses its installed ID, including on older installations. A different package with the same ID gets a numeric suffix. Use the ID returned by the Library when binding a bot to a specific model.

The Library stores the manifest under `media/avatars/models/<id>/` and the renderer at `config/avatar_renderers/<id>.html`. Removing a model leaves its renderer in config. The HTML runs in an isolated frame and can use inline scripts and local blob workers. External assets and same-origin access are disabled. Anyone with access to the renderer endpoint can download embedded artwork.

The `#preview` fragment lets a renderer draw a lighter preview. **Pause preview** freezes only the local display. Output overlays run independently. The stage refresh rate can differ from the rate at which the avatar returns new frames.

### Character format

```json
{
  "version": 1,
  "id": "example",
  "name": "Example",
  "inputs": ["Lift"],
  "ranges": {"Lift": [-1, 1, 0]},
  "expressions": ["Happy"],
  "motions": ["Clap"]
}
```

Ranges use minimum, maximum and default in that order. Custom inputs with a valid range get sliders. Others default to zero. The bot can discover the names at `GET /avatar/api/avatars/<name>/info`. Send ordinary `params`, `release`, `expression`, `motion` and `stop_motion` calls. Mesh pins, per-part colors, native mappings and Cubism physics are specific to other model types.

### Renderer protocol v1

Listen for a message from the parent window with type `hexcast-renderer`, version `1` and a transferred MessagePort. Check the source and accept one port. After loading textures, send `{type:'ready',width,height}` on that port. Each dimension must be an integer from 1 through 4096. Center the artwork on a transparent canvas. Its height sets the initial avatar scale.

The parent sends one `draw` at a time. Each packet includes `values` (face angles, eye openness and gaze, brows, mouth, vowel weights, body angles, breath and custom inputs), `expressions` keyed by name and weight, `emotion`, `intensity` and an optional `motion` with name, serial, seconds, loop and id. Motion time is cumulative, so render the requested instant even when a frame is skipped.

Avatars 1.15.1 adds two fields to each draw packet. The cumulative animation clock `time` is in seconds. The `overrides` object contains the active input names with `value`, `weight` and `mode`. To blend a moving joint, use the raw override against the current keyed pose. A held zero is an explicit value. An absent input follows the pose. The existing `values` already include the overrides against their tracker or manifest defaults, so avoid applying them twice.

Transfer the resulting ImageBitmap with `port.postMessage({type:'frame', bitmap, finished}, [bitmap])`. Set `finished` to the serial of a completed one-shot motion. Send null otherwise. Send `{type:'error'}` on rendering failure. The parent gives the initial load 90 seconds and each draw 30 seconds. A new model selection closes the previous channel.

#### Moving pin points

Starting with Avatars 1.17.7 a procedural character can publish its own moving pin points. They appear in Items, the attachment menus and the avatar's `info.anchors` list. Declare optional `"anchors": ["beak", "wing_tip"]` in `procedural.json`. Use up to 60 unique names of 1–40 characters starting with a letter, followed by letters, digits, underscores or hyphens. Keep the same spelling in each frame.

Send the points with the bitmap for that pose. For example, the renderer can send the following message.

```js
port.postMessage({
  type: 'frame', bitmap, finished,
  anchors: {
    beak: {x: 0.42, y: 0.3, angle: 0.1, radius: 0.04},
    wing_tip: {x: 0.8, y: 0.5}
  }
}, [bitmap])
```

Measure x and y as fractions of the bitmap width and height from the upper left. Use clockwise radians for angle (default 0). The pick radius is a fraction of bitmap height (default 0.05). Place an item by name for exact alignment. A click inside a radius stores the offset relative to the point's axes and radius, preserving placement across preview sizes. Where circles overlap the smallest relative distance wins. A missing point falls back to free placement for that frame. A user can save a custom offset with its own name. Built-in points belong to the model. Older packages without points keep free placement.

#### Gaps between layers

A Library item draws in front of or behind the whole avatar, unless the character offers *gaps* (Avatars 1.20): named spots in its drawing order where an item fits. Each gap is one line in the renderer. It costs nothing while no item uses it.

1. List the gaps in `procedural.json`, bottom to top: `"gaps": ["in_right_hand", "under_outfit", "behind_bangs"]`. Up to 60 names, with the same spelling rules as pin points. Name each one after where the item ends up; the tab shows `behind_bangs` as "behind bangs".
2. A draw packet has `gaps` when items are in some of them: `gaps: ["behind_bangs"]`. Without it, draw as always.
3. When the drawing reaches one of those gaps, set aside what is on the canvas so far, and go on with an empty canvas.
4. Send the pieces as `under`, in the order they were drawn. `bitmap` is what was drawn after the last gap.

```js
let asked = [], under = [];

// Call this where an item may go, on the canvas the finished frame comes from.
function gap(name) {
  if (asked.includes(name)) under.push({gap: name, bitmap: canvas.transferToImageBitmap()});
}

function draw(data) {
  // clear the canvas, then from back to front:
  drawBody();
  drawFace();
  gap('behind_bangs');
  drawBangs();
}

port.onmessage = ({data}) => {
  if (data.type !== 'draw') return;
  asked = data.gaps || [];
  under = [];
  const finished = draw(data);
  const bitmap = canvas.transferToImageBitmap();
  port.postMessage({type: 'frame', bitmap, under, finished}, [bitmap, ...under.map(u => u.bitmap)]);
};
```

`transferToImageBitmap` belongs to an `OffscreenCanvas`; it takes the picture and leaves the canvas empty, with its transform and clip as they were. With WebGL, clear the canvas after it. With a canvas that is an element of the page, use `createImageBitmap(canvas)` followed by clearing the canvas, and await the bitmap before sending.

Things to know:

- **Both sides have to be drawn separately.** When two parts are one painting (an outfit painted onto the body), there is nothing to cut. Draw the whole painting, call `gap()`, then draw the part that belongs in front once more on its own. Do that second drawing only when the gap is asked for.
- **Cut where edges are hard.** A part that fades softly into what is below it (a sleeve into a shoulder) shows that fade over the item. Put the gap below both parts instead.
- **Effects stop at the gap.** `source-atop`, `multiply` and the like only see what was drawn since the last gap.
- **Keep every piece the size of the frame**, and put it all in the same `frame` message, so the pieces are of one pose.
- **A gap can be missing from a pose** (no hand in view). Leave it out of `under`; its items are then in front of the piece it would have cut. The order may also change from pose to pose.
- **Add a pin point near the gap** ([above](#moving-pin-points)), so an item in it has something to follow.
- Each gap in use is one more full picture per frame. Offer as many as make sense, but expect a large canvas to feel two or three at once.

A prop that has to be shaped by the character, such as fingers curling around it one by one or a hat bending around horns, is still better drawn by the renderer itself.

Test a new rig in the preview and overlay, including a held input during load, speech returning to silence, a looping motion interrupted by a second motion, and a model switch. Keep artwork and character code separate from catalog source.

## PNGtubers

An avatar can show a **PNGtuber** instead of a Live2D model — everything else (the name the bot uses, placement, speech and lipsync, emotions, gestures, items, colors, light, the OBS source) works the same.

**Simple** — a few pictures per state: **quiet**, **talking**, **blinking** and **talking + blinking** (any can be left out), and if you like a **half-open** mouth for quiet talking and a **mouth per vowel** (A / I / U / E / O — the same vowel detection Live2D models use). States are sets of those pictures (`neutral`, `happy` …).

- **Library → New PNGtuber from pictures…** (or import a folder / zip of them). File names place the pictures by themselves: `idle` / `quiet` / `closed mouth` → quiet, `talk` / `open mouth` / `loud` → talking, `blink` / `eyes closed` → blinking, both → talking + blinking, a word in front makes a state (`happy_talk.png`). Nameless and numbered pictures (`1.png` … `4.png`, `frame1.png` …) fill the slots in order. A picture with a name of its own that no state uses (`shrug.png`, `middle finger.png`) becomes an **expression picture** once the main face has its picture. Everything can be fixed on the **PNGtuber** tab.
- **The PNGtuber tab** has three parts. Changes show in the preview at once (the preview card stays in view while you scroll the settings); **Save** puts them on stream, **Undo** goes back to what is saved.
  - **Faces** — each state is a small grid, eyes across (open / shut) and mouth down (closed / open), of big picture slots. Click a slot to pick from this PNGtuber's pictures (or **Upload** one), or **drop a picture file straight on it**; × takes it away. Only the top-left one (mouth closed, eyes open) is needed; the mouth-open ones make it talk and the eyes-shut ones make it blink. *More mouths* adds a half-open mouth (for quiet talking) and one per vowel A / I / U / E / O. **Add pictures…** puts more pictures in the PNGtuber's folder; **Make it layered** turns it into layers.
  - **Voice** — a live meter of the voice with a white line where the mouth opens, and whether it is open right now. **Mouth** is *Follows each word* (the default: the mouth opens as the voice rises and shuts in the dips between words and sounds, so it opens and closes with the speech, and blinking carries on as usual) or *Opens and stays open while talking* (the old behaviour: open at any sound and for **Stays open (s)** after it). **Opens above** is how loud the voice has to be; **Word detail** is how deep a dip has to be to shut the mouth. **▶ Test voice** plays a made-up voice (words of vowel-shaped syllables with pauses between) through the preview, so you can tune all of this without an audio file; it is silent unless **Hear speech** under the preview is ticked, and it never reaches OBS.
  - **Expression pictures** — see below. **+ Expression picture** adds one: give it a name, then click or drop a picture on its tile. **Try** shows it in the preview for 3 seconds (OBS doesn't see it).
  - **Movement** — **Hop at the start** (how high it jumps when it starts talking), **Bounce with the voice** (a small hop on each word as the audio comes in, bigger for a louder voice; 0 = none), **Fall speed** and **Breathe**. The **Idle** tab's *Talking motion* scales both hops.

  The mouth follows the voice for layered PNGtubers too (a layer that shows *only talking* is the open mouth), and for a bot that drives `MouthOpen` itself.

**Layered** — pieces stacked and attached to each other, like **PNGTuber Plus**: import its `.save` file as it is (**Import a zip / .save…**). Each layer has a picture, a parent, a position and pivot offset, a depth, when it shows (always / only quiet / only talking / only talking softly, and always / eyes open / blinking), the states (costumes) it belongs to, wobble, follow-lag, swing, squash & stretch, sprite-sheet frames, and clipping of its attached layers. **Make it layered** turns a simple PNGtuber into layers to build on.

**Expression pictures** (simple or layered) are extra poses a bot shows for a moment: a shrug, a wave, a double middle finger. One stands in for the whole avatar while it is on. It still hops and bounces with the voice, and it shows over whichever state is on. When it goes off, that state's face is back. One picture is all it needs. Give it a *talking* picture too and its mouth moves with the speech. They are switched like expressions, by name:

```json
{"cmd": "expression", "avatar": "main", "name": "shrug", "for": 3}
```

That shows the shrug for 3 seconds. `state` `on` / `off` / `toggle` works as for any expression, and `clear_expressions` takes it off. One is shown at a time: a new one replaces the one before. Switching a state doesn't take a picture off, and a picture doesn't change the state, unless the call says `"only": true`. An emotion whose table names one shows it until the next emotion or until its `for` runs out (in the **Emotion → expression table**, pick it like an expression). `GET …/info` lists them under `expression_pictures` (and with the states in `expressions`).

What the API does with a PNGtuber:

| | |
| --- | --- |
| `speak`, a device, `MouthOpen` (`params`), `face` `mouth_open` | talking (the mouth pictures) |
| blinking (built in), `EyeOpenLeft` / `EyeOpenRight`, `face` `eyes`, `wink_*` | blinking |
| `expression` / `emotion` | switch the **state** — one at a time (an emotion uses the state of the same name, or the one its table names) — and show an **expression picture** over it (one at a time, `for` a while or until switched off) |
| `gesture`, `look`, idle sway | move, bob and tilt the whole picture (`bounce` hops) |
| `parts` | show / hide **layers** by id |
| `motion` | not for PNGtubers (an error says so) |

Items pin to a PNGtuber's layers (they follow its bounce and wobble).

## Items

On the **Items** tab add items from the library to the avatar. Their position is in % of the model's box (0,0 its top left), their size 1 = a quarter of the model's height, and they sit **in front of** or **behind** the model. They move, scale and turn with the avatar.

**Between its layers.** A procedural avatar can offer *gaps*: spots between its layers, such as behind the hair or in the hand, where an item goes behind one part and in front of another. They are listed in the item's **Layer** menu under *Between its layers*, and in `gaps` of `GET /avatar/api/avatars/<name>/info`; a bot uses `"gap": "behind_bangs"` in `item_add` / `item_update`. Pin the item as well and it follows the avatar's movement. On a model without that gap the item is in front. Gaps take items; an avatar hanging from another one and a locked Soundboard clip still go in front or behind. Whoever makes the character decides which gaps there are ([how](#gaps-between-layers)).

**Pin** an item and it is glued to the part of the model under it — a hat to the head, a drink to a hand — following that art mesh as it moves, tilts and turns (the item keeps its angle relative to it). Drag a pinned item in the preview and it re-pins wherever you drop it; drop it off the model and it is unpinned. Items take the avatar's light.

**Lock** an item (in its editor) and it can't be dragged or resized in the preview by accident; clicks go through it to the model underneath. A locked item still follows the model and its pin, and the bot can still change it with `item_update`.

### Pin points

A **pin point** is a *named* spot on a model's art — `head_top`, `left_hand`, `shoulder` — saved on the model (so every avatar showing it has them, and a copy of the model keeps them). Make one on the **Items** tab: type a name, press **Pick on the model** and click the spot in the preview. **📌 name** flashes it on the model; × deletes it.

Anything can then be glued to a pin point by name: an item (its **Pin point** menu, or `"anchor": "head_top"` in `item_add` / `item_update`), another avatar ([below](#hanging-one-avatar-from-another)) and a Soundboard clip ([below](#soundboard-clips-on-a-model)). A bot never needs the art mesh ids or triangles — only the name, which `GET /avatar/api/avatars/<name>/info` lists as `anchors`. A name the model lacks is an error that lists the ones it has, and a pin point that disappears (the avatar now shows another model) lets what hangs from it fall back to the spot given as `x` / `y`. Names match without regard to case.

A PNGtuber has pin points too: they are glued to the layer under the click and follow its bounce and wobble.

## Throwing things at an avatar

Viewers love to throw things at a streamer. The **Throw** tab sets it up for an avatar, and a bot (or a redeem, a cheer,
a chat command - whatever calls the API) does the throwing: each thing flies in from off screen, hits the avatar, **knocks
its head** the way the thing was going, and drops away.

1. Put the pictures to throw in the item library (the **Items** box under the avatar list): a tomato, a pillow, a
   rubber duck. Pictures, GIFs and frame animations can be thrown; a Live2D item cannot.
2. On the avatar's **Throw** tab tick the ones that may be thrown. One is picked at random for each thing in a throw.
3. Press **Throw one**, **Throw 10** or **Throw 40** to try it in the preview.

The tab's settings are what a throw uses when the call doesn't say otherwise:

| Setting | |
| --- | --- |
| **Size** | 1 = a quarter of the screen's height, like an item |
| **Knock** | how hard a hit pushes the head; 0 leaves it still |
| **Speed** | how fast things fly |
| **Comes from** | left or right (picked for each thing), the left, the right, above, or anywhere |
| **Aimed at** | the head, the middle of the model, or one of the model's [pin points](#pin-points) - the aim follows the spot while the model moves |
| **Flinch** | the eyes shut for a moment at each hit |
| **Hit sound** | a Soundboard sound played at each hit |

The knock is head movement like a gesture's, so it works on a Live2D model (its head and body angle parameters, through
the model's own mappings) and on a PNGtuber (the whole picture is shoved and tilts). Hits add up: forty tomatoes shake
the head a lot more than one.

The **hit sound** plays on the Soundboard overlay when the OBS source showing the avatar reports the hit, so both
browser sources have to be in the scene, and the tab's preview alone makes no sound. A sound with a cooldown set on the
Soundboard plays once per cooldown, not once per hit.

From a bot:

```bash
# ten things, with the avatar's own Throw settings
curl -X POST http://localhost:4747/avatar/api/avatars/main/throw -H "Content-Type: application/json" -d '{"count": 10}'

# one big pillow from the left at the pin point "nose", no sound
curl -X POST http://localhost:4747/avatar/api/avatars/main/throw -H "Content-Type: application/json" \
  -d '{"item": "pillow", "size": 1.2, "force": 2, "from": "left", "at": "nose", "sound": ""}'
```

Nothing is saved by a throw, and it needs no bot at all to try: the tab's buttons send the same call.

**The Throw plugin.** The separate [Throw](throw.md) plugin has its own objects and can throw them at a VTube Studio
model, a spot on the screen, or one of these avatars. For an avatar it calls this same command with `"things"`:
pictures by address instead of items of the library (Avatars 1.13+).

```bash
curl -X POST http://localhost:4747/avatar/api/avatars/main/throw -H "Content-Type: application/json" \
  -d '{"things": [{"url": "/throw/objects/shoe.png"}], "count": 5}'
```

A thing's `url` is a path on this Hexcast (a picture or a GIF); `things` wins over `item` / `items`.

A thing with `"splat": true` bursts where it hits and leaves a mark on the avatar instead of bouncing off (Avatars 1.14+):
a blob in the picture's commonest color with drips, or the picture at `"mark"` (a path on this Hexcast). The throw's
A thing can also carry `"scale"` (0.2-4: its own size, as so many times the throw's `size`) and `"sound"` (its own Soundboard clip for when it hits, instead of the throw's `sound` and `splat_sound`) (Avatars 1.16+).

`"mode": "drop"` (Avatars 1.17+) lets the things go above the avatar over `"seconds"` (3) instead of throwing them. Each falls at its own pace - a thing's `"fall"` (0.1-4, 1 = 420 px a second times the throw's `speed`; a slow one sways) - lands on the avatar's head and shoulders (a convex shape made from its bounds), slides round them and falls past. The landing says `throw_hit` and nudges the head by `force` × 0.4 × `fall`, without the flinch; nothing splats.

`"stay"` is how many seconds a mark stays (3), `"splat_sound"` a Soundboard clip for those hits. `{"clear": "marks"}`
wipes the marks off, `{"clear": "all"}` takes everything thrown off.

## Hanging one avatar from another

A mini model on a big model's head, a pet on a shoulder: on the small avatar's **Placement** tab pick **Hang from** → the other avatar (it has to be on the **same overlay**), then a **Pin point** of the other avatar's model. From then on it goes wherever that part goes — the head turns and nods, it turns and nods with it; the parent moves, grows, tilts or is flipped, and it comes along. It does not just float where the head used to be.

- **Pin point** is the spot it hangs from. *A free spot* means a place in the parent's box (**Across %** / **Down %**, as items) that does not follow a part. **Drag it in the preview** to glue it somewhere else: dropped on a part, it sticks to that part; dropped off the parent, it is a free spot.
- **Nudge across / down** move its centre from that spot, in % of its own size - `-45` down puts a model's feet on the spot instead of its middle. Its own **Zoom** and **Rotation** (Placement) apply on top of the parent's: a child of a parent at 1.5× is 1.5× its own size.
- **Layer** draws it in front of or behind its parent (and just that far: an avatar between them in the order is not in the way).
- **Turns with the part** keeps its angle to the part (off: always upright on the moving spot). **Mirrors with it**: when the parent is flipped left-right the child's position mirrors with it either way; with this on its art is mirrored too, off it keeps facing the way it does.
- It is placed from the parent's pose *of the same frame* - the model is updated at the start of the frame whenever something is glued to it - so it stays on the spot through the parent's own animations, motions and physics instead of trailing a frame behind. (Items pinned to a model and locked clips get the same.)
- **Let go** frees it *where it stands now* (`detach` with no body goes back to its own X / Y instead).
- Its own **Position X / Y** are only used when it hangs from nothing - or when the parent is not on its overlay (a different overlay, or deleted; the tab says so). Several avatars can hang from one, and one from another up to four deep; loops are refused. Renaming the parent keeps them hanging; deleting it lets them go.

For a bot: `POST /avatar/api/avatars/mini/attach` `{"to": "hex", "anchor": "head_top", "dy": -45}` and `POST …/detach`. It is saved with the avatar (like items), so it stays until detached.

## Soundboard clips on a model

A GIF or video from the **Soundboard** can be locked to an avatar, so it plays glued to a spot on the model instead of at a fixed place on the Soundboard overlay — a heart over the head, a sparkle on the hand, following when the model moves and the part under it moves. On the avatar's **Clips** tab every Soundboard GIF / video is listed: **Lock to <avatar>**, then choose its **Pin point** (or a free spot), nudge, size, rotation and layer; **▶ Test** plays it (in the preview, and on stream). **Unlock** puts it back.

- It is a setting **of the clip**: anything that plays it - a bot (`GET /api/play/<name>`), a hotkey, a redeem - gets it locked. For one play: `?avatar=hex&anchor=head_top&dy=-40&ascale=0.8` locks that play (tuning the clip's saved lock if it names the same avatar); `?avatar=` (empty) plays it on the Soundboard overlay whatever the clip says.
- It plays **on the overlay that shows that avatar**, so **its sound comes out of that overlay's OBS source** — tick *Control audio via OBS* on it. (Keyed clips keep their chroma key and trim; the preview is silent.)
- Size: `scale` is a factor of the clip's own size, on top of the avatar's own; the clip's Soundboard position and scale are used only when it is not locked.
- If no open overlay draws the avatar (OBS is closed, or the avatar is on an overlay whose source is not open), the clip plays where the Soundboard puts it, as if it were not locked, and the play call answers `"attached": false`. `"attached": true` means an overlay drew it. (A *hidden* avatar still counts: the clip plays where it stands — if the avatar had been let go of, it is loaded for the clip first, so the clip appears a moment later.)
- Locking and reading it: `GET /index` lists `attach` for each video; `POST /attach` `{"file": "heart.mp4", "kind": "video", "attach": {"avatar": "hex", "anchor": "head_top", "x": 50, "y": 20, "dx": 0, "dy": -40, "scale": 1, "rotation": 0, "layer": "front", "follow_angle": true, "mirror": false}}` (`"attach": null` lets it go). The Soundboard page does not know what an avatar is — only the name travels — and Edit Mode keeps the lock when it saves a clip's position.

## Colors

The **Colors** tab does what VTube Studio's *customize multiply / screen colour for art meshes* does — and presets and hotkeys, which here are API calls your bot makes.

Pick what to colour in the list: the **whole model**, a **part** (a folder of art meshes and sub-parts — hair, eyes, clothes) or a single **art mesh**. A part says how many art meshes are inside it ("Horns · 8 art meshes"); **click it and they open under it**, each one colourable on its own — just like picking its meshes one by one in VTube Studio. **Show → All art meshes** is the flat list of every art mesh of the model, each with the part it is in; **Open all / Close all** do the same for the tree. The **filter** matches ids and names, and an art mesh also answers to its part's name, so *horn* finds every mesh of the horns.

Art mesh names are only what the model's artist gave them (`ArtMesh11`), so what you select **flashes on the preview** — a part, a single mesh, even one that is hidden (it shows through for the flash); **Where?** flashes it again. Or press **Pick on the model** and click the thing you want in the preview: its row opens and lights up. The flash is the preview only; it never reaches OBS. Then set, for the selected one:

- **Multiply** — a colour the art is multiplied by. It tints and darkens (white = no change) and keeps the shading, outlines and highlights.
- **Overlay** — a colour added on top, VTube Studio's *screen* colour. It lightens (black = no change), so a dark part can be made light, which multiply alone can't.
- **Alpha** — 100 % to 0 %: fades the thing out. **Hide** is alpha 0 — a prop, a hat, a second set of arms.

They stack: a mesh's multiply is its own × its part's (and the parts around that) × the whole model's; overlays combine as screens; alphas multiply. They go over a mesh's own multiply / screen colour and opacity, so a model that animates its own colours still does. Every change fades. **×** takes a field off, **Clear this** takes everything off the selected one, **Reset all** takes everything off the avatar. A PNGtuber's layers are its parts (a layer's parent only moves it, it doesn't group it) and have multiply and alpha — there is no overlay colour for them.

What is set here belongs to the **avatar**.

### Presets

**Save the colours below as a preset…** records what is set on the avatar as a named preset of its **model**: kept in the model's folder (`hexcast.colors.json`), so it goes wherever the model goes and every avatar showing that model can use it. Click a preset's name to switch it on or off; **✎** makes its colours the avatar's own (to change them, then save again under the same name), **×** deletes it.

Presets are VTube Studio's *ArtMesh Color Preset* hotkeys, and the bot switches them through the API (`color_preset`): **on**, **off** or **toggle**, any number at once (each over the ones before it, field by field), `"only": true` to switch every other off, `for` to switch one off by itself, `fade` to blend. A preset that is on is drawn over the avatar's own colours; what a bot holds with `colors` goes over both. A preset that sets a colour back (white, alpha 1) can undo what the avatar's own colours do.

### Colours from VTube Studio

The colours you set up in VTube Studio come with the model — they are saved in its `.vtube.json`, in two places: the **model's own tints** (what the model wears when VTube Studio loads it) and, on each **colour-preset hotkey**, that preset. Hexcast reads both:

- The model's own tints become the preset **VTube Studio**, and — as the model's default — the colours an avatar starts in when it loads the model. A model that comes into the library with such a file does this by itself, so a new avatar looks the way it did in VTube Studio.
- Each colour-preset hotkey becomes a preset **under the hotkey's name**, that your bot switches on and off like the rest (`color_preset`).
- **Import from VTube Studio…** (Colors tab) does the same for a model that is already in the library, or from another `.vtube.json` you choose (the one in your VTube Studio install, say, if you have tinted the model again since). A preset with the same name is replaced, so importing again brings it back to how VTube Studio has it; the others are left alone. *Make "VTube Studio" the model's default* is ticked when the model has none; *Put the colours on this avatar now* is ticked when the avatar has none of its own (it replaces them otherwise).
- VTube Studio colours **art meshes**, so what comes in are art mesh colours: **multiply**, **screen** (this tab's *Overlay*) and the multiply colour's **A** as **alpha**. In the model's own tints a mesh set to white / black / opaque is left out (it changes nothing); in a preset it is kept, because there it undoes what is under it.
- Not brought in: the *colour overlay* hotkeys (a screen or window colour that follows what is on the PC), and the scene-lighting multipliers.

A copy of a model in the library is a snapshot: tints you set in VTube Studio *after* the model was added are not in it until you import them (pick the model's `.vtube.json` in your VTube Studio install, in `…/VTube Studio_Data/StreamingAssets/Live2DModels/<model>/`).

VTube Studio's own entry is `{"ID": "ArtMesh11", "Value": "04FF00FF|000000FF"}` — the multiply colour, then the screen colour, each as `RRGGBBAA` — and that is read exactly. Colour-preset hotkeys are read the same way, and failing that loosely (colours as `{r,g,b,a}`, `[r,g,b,a]` or `#rrggbbaa`, 0-1 or 0-255). An entry it cannot make sense of is counted and named in the answer ("could not read N colour entries … fields: …") instead of being guessed at.

### The model's default, and loading a preset

A preset is also a **saved config of the model**, to bring back whenever you load it again:

- **Load** on a preset makes its colours the avatar's own for good (it asks first only if that would replace different colours — save those as a preset first to keep them). That is the quick way to put a config on an avatar.
- **☆ / ★** makes a preset the model's **default**: an avatar that loads the model starts in it — a new avatar with that model, or an avatar you switch to it (an avatar always starts bare in a model with no default; colours are of one model's parts, so they don't carry over to another). Colours given when an avatar is created (API `colors`) win over the default. **Save the colours below as a preset…** has a *Default* box for it; the first preset of a model is the default unless you untick it.
- Avatars that are already set up are not touched when you change the default; press **Load** on them.
- **As model** saves a preset **together with its model as a new model**: a full copy of the model's files in the library (so it takes the model's size again), named as you like, that starts in the preset's colours — and the original is left alone, so it still loads without them (if that preset was the original's default, it stops being it). It is an ordinary model: the colours are kept as settings, not painted into the pictures, so you can change them, add presets, or delete either one without touching the other. The dialog can switch the avatar over to the new model at once.

### Layers

From bottom to top: the **avatar's own** colours (the tab), the **presets switched on** (the order they went on), then what a bot **holds** with `colors`. A later one wins, field by field — a preset that sets only an overlay leaves the multiply below it alone. The tab says when a bot is holding colours, with a **Let go** button; a colour you change in the tab wins over one a bot holds for the same thing.

## Light

Per avatar, up to 8 lights, each with a name, a colour, a strength and a **blur** that softens it:

- **Key light** — from a direction over the whole model (**From**: 0 = from the right, -90 = above, 180 = the left). Blur 0 is a hard line between the lit and the shaded side (cel shading); higher is softer (50 is how the single light of earlier versions looked).
- **Rim light** — a line of light on the edges that face it. **Width** is how far in it reaches (pixels of the 1920×1080 overlay); blur softens the line.
- **Spot** — a round pool of light at **X / Y** (% of the avatar's box: 50 / 30 is about the face) with a **Size** (its radius, % of the avatar's height); blur softens its edge. It moves with the avatar.

Plus an **ambient tint** over all of it. **Presets** animate a light: pulse, flicker, fire (flickering orange from below), police (red / blue; a rim light takes the other colour), rainbow, strobe, lightning, neon — each at its own **speed**. Items on the avatar are lit too. The tab's **+ Key light / + Rim light / + Spot** add one, **Copy** duplicates it, the tick box switches it off without losing it.

The API changes the light for the moment (`light`) or for good (`"save": true`); `fade` blends; `{"reset": true}` goes back to the saved one. A bot can switch one light by name (`{"name": "Rim", "state": "toggle"}`), change one (`{"name": "Rim", "color": "#ff0000"}`), add one (a new name with a `kind`) or remove one (`"remove": true`). Switching a light on switches the whole light on. The keys of the single light of earlier versions (`preset`, `color`, `intensity`, `angle`, `rim`, `rim_amount`, `speed`) still work: they steer the first key light and the first rim light (a rim light is added if there is none), `preset` and `speed` every light. A light saved by an earlier version becomes a key light (and a rim light if it had one).

## Outline

A line around the avatar's art and its items: a **colour**, an **opacity**, a **width** and a **blur** in pixels of the 1920×1080 overlay. Blur softens the line's edge — a wide blur on a thin (or no) line is a glow. It hugs the art as it moves. On the Light tab, or `outline` in the API (for the moment, or `"save": true`).

## Backgrounds

Named backgrounds an avatar can switch on and off like scenes — one at a time. A background is drawn on the avatar's overlay **behind every avatar on it**, and has up to four layers, bottom to top:

- **Fill** — nothing (see-through), one colour, or a gradient (two colours and an angle) over the whole overlay.
- **Picture** — a picture from the item library (Library → Items), covering the overlay, whole, or stretched.
- **Pattern** — dots or lines over the whole overlay: two colours that run one way (**Running**: 90 = top to bottom), dots that get smaller (lines thinner) that way (**Fade**), the grid size, weight and angle, opacity, and a **drift**.
- **Echo** — the avatar itself again, bigger and behind it, moving as it moves: the karaoke-stream backdrop. **Style**: dots (halftone), lines, a solid shape, or a soft glow; two **colours** (top → bottom), or the avatar's own colours (**Model's colours**: 1 = every dot in the colour of the art under it, 0 = the two colours, between = a mix); **Size** (against the avatar), **Move X / Y** (% of the overlay), the **grid** (pixels between dots / lines; the glow's reach) and its angle, the **weight** (how big a dot or how thick a line gets where the art is solid), **shading** (the art's dark parts make bigger dots), **fade down** (thinner towards the bottom), **drift** (the grid slides along) and **mirror**. A slightly bigger, offset solid shape is a drop shadow.

On the Background tab: pick a kind (Karaoke dots, Comic lines, Shadow, Glow, Colour only, Picture) and press **+ Background** — it starts switched on. ● / ○ on a background switches it on or off (saved); its name opens it for editing. A bot switches them with `background`: `{"name": "Karaoke", "state": "on"|"off"|"toggle"}`, `{"name": "none"}` for none; for the moment, or `"save": true`; `{"reset": true}` goes back to the saved one. A background deleted in the tab can't stay on. Hiding the avatar hides its background too.

## Spout output (Shoost and other apps, no OBS)

An overlay can go straight into any Windows app that takes **Spout** — Shoost, VTube Studio's background, Resolume, TouchDesigner — with its transparency, without OBS. Tick **Spout output** under the overlay's address in the Avatars tab: the overlay becomes a Spout sender called **Hexcast Avatars** (`Hexcast Avatars - <overlay>` for the others). In **Shoost**: Settings → **Spout Capture** on, then add a **Spout Capture** layer and pick the sender.

- Hexcast draws the overlay itself, in a hidden Chrome, Edge or Brave on the PC (the first it finds; `POST /avatar/api/spout {"browser": "C:/path/to/chrome.exe"}` picks another, or the `HEXCAST_BROWSER` environment variable). Nothing else to install: the Spout sender is part of the plugin. Windows only.
- **30 or 60 fps**. Out of a browser every frame has to be copied (after a first whole frame only what changed is sent), and a browser passes on about 200 MB a second: an avatar on a see-through overlay keeps up, a full background with lights and an outline holds about 30 fps, not 60.
- **The fast engine** takes that limit away: press **Get the fast engine** under the Spout row (a one-time download of Electron, about 158 MB, into `config/avatar_electron/`). It draws the overlay the same way but hands each frame to Spout as a texture on the graphics card - nothing is copied through memory - so it holds 60 fps whatever is on the overlay and uses a fraction of the processor. Spout outputs use it as soon as it is there; **Remove** goes back to the browser. One difference: its frames have premultiplied alpha (the browser's are straight), so in an app that expects straight alpha a soft edge - a blurred outline, a glow - can look a little darker.
- **Play speech**: the speech the bot sends plays from that hidden browser, through the PC's default sound output (Spout carries no sound). Untick it when OBS (or another source) plays it already. Lipsync works either way.
- **The Spout picture is another PC's avatar?** A program on this PC (VS Code connected to the other one, for example) is forwarding port 4747 and answers on `localhost`. From 1.19.0 the Spout output finds its own Hexcast anyway; an OBS source or a browser tab on `localhost:4747` still shows the other PC until that forward is stopped, or use this PC's own address.
- It starts again by itself after a restart of Hexcast, and if the browser stops. The browser goes away with Hexcast, even if Hexcast is closed hard.
- The tab shows what it is doing: *sending · 30 fps*, *starting the browser...*, or what went wrong (no browser found, a name another program uses ...).
- An OBS browser source of the same overlay keeps working alongside.

## API

Every call takes the avatar's name; `*` addresses every avatar at once. Bodies are JSON; numbers can be sent as numbers or strings. Times (`for`, `duration`, `fade`) are seconds. Errors answer `{"ok": false, "error": "..."}` with a 4xx status. `GET /avatar/api` lists everything.

### Parameters — full control

```
POST /avatar/api/avatars/<name>/params
{"values": {"ParamMouthOpenY": 0.8, "ParamAngleX": 15, "MouthSmile": 1},
 "mode": "set",        set | add (offset from what it would be)
 "weight": 1,          0..1 blend over the model's own value
 "duration": 0.3,      ease to the value over this long
 "ease": "smooth",     linear | in | out | inout | smooth | back | bounce
 "for": 2,             let go after 2 s (leave out: held until released)
 "hold": true,         false = a pulse that lets go right after `duration`
 "fade": 0.3,          how long letting go takes
 "layer": "input"}     input (before expressions and physics - hair follows a turned head)
                       | final (over everything, physics included)
POST /avatar/api/avatars/<name>/release   {"ids": ["ParamMouthOpenY"], "fade": 0.3}   ({} = all)
```

A key is a **Live2D parameter id** (`GET .../info` lists the model's, with ranges and display names) or a **tracker input** — VTube Studio's input names (`FaceAngleX`, `MouthOpen`, `MouthSmile`, `EyeOpenLeft`, `VoiceA` …, in VTube Studio's ranges), which then go through the model's mappings like the built-in tracker's.

A model's own mappings can name **custom inputs** too — VTube Studio's *custom parameters* (`MyHeadX`, `MyMouthOpen` … whatever the model's `.vtube.json` maps; `GET .../info` lists them as `custom_inputs`, and in `inputs` after the standard ones). Send them like any other input: the row's input range, output range and smoothing apply. Nothing in the tracker moves a custom input, so hold the value and keep it updated; until you send one it rests where the output parameter's default puts it. A name that is both a mapping's input and a Live2D parameter id is the **input** — the mapping wins, as in VTube Studio. A row marked *use blinking* (a custom eye input, say) blinks — toward the low end of its output range — on top of the value you hold, whenever **Blink by itself** is on in the avatar's Idle settings.

For values every frame (your own lipsync, head motion from a tracker of your own) use the WebSocket with `"hold": false` — or hold and keep updating ([Streaming frames](#streaming-frames)).

### Everything else

| Call | Body |
| --- | --- |
| `POST …/expression` | `{"name": "Smile", "state": "on"\|"off"\|"toggle", "for": 5, "fade": 0.4}`; several at once: `{"names": ["Smile", "Blush"]}`, plus `"only": true` to switch every other one off (`false` keeps them on; left out, the avatar's `replace_expressions` setting decides when something is switched on). The answer lists `states` (what each became, the ones switched off by `only` too) and `active` (all that are on). An unknown name is a 400 listing the model's expressions |
| `POST …/parts` | `{"values": {"PartArmA": 0, "PartArmB": 1}, "fade": 0.3, "for": 5}` — part opacity 0 – 1, held until released |
| `POST …/release_parts` | `{"ids": ["PartArmA"]}` (`{}` = all) |
| `POST …/colors` | `{"parts": {"PartHair": {"multiply": "#ff8800", "overlay": "#202040", "alpha": 0.9}}, "meshes": {"ArtMesh12": {"alpha": 0}}, "all": {"multiply": "#aabbcc"}, "fade": 0.3, "for": 10, "save": false}` — recolour parts (`…/info` lists `parts`, `art_meshes` and which part each art mesh is in), art meshes and the whole model (`all`). A spec has any of `multiply` (darkens / tints), `overlay` (lightens) — `#rrggbb`, `#rgb` or `rrggbb` — and `alpha` (0 invisible … 1); a bare colour (`"PartHair": "#ff8800"`) is a multiply, `"hidden": true` is `alpha: 0`. Held until released or `for` runs out; `null` for a field (or a whole target) lets it go back; `"save": true` keeps it in the avatar's settings instead (merged field by field). A PNGtuber's layers are its `parts` (no `overlay`, no `meshes`) |
| `POST …/release_colors` | `{"parts": ["PartHair"], "meshes": ["ArtMesh12"], "all": true, "fade": 0.3}` — what a bot holds goes; `{}` = everything it holds |
| `POST …/color_preset` | `{"name": "Night", "state": "on"\|"off"\|"toggle", "for": 20, "fade": 0.4}`; several at once: `{"names": ["Night", "Neon"]}`, plus `"only": true` to switch every other off. Any case. A preset saved on the avatar's model (`color_presets` in `…/info`); an unknown name is a 400 listing them. The answer lists `states` and `active` |
| `POST …/clear_color_presets` | `{"fade": 0.4}` — every preset off |
| `POST …/clear_expressions` | `{"fade": 0.4}` |
| `POST …/lipsync` | `{"state": "on"\|"off"\|"toggle"}` — the Mouth tab's **Lipsync** tick box (saved, like ticking it); the answer has `state` (what it is now). Takes effect at once, also mid-line |
| `POST …/motion` | `{"name": "wave"}` or `{"group": "TapBody", "index": 0}`; `"loop": true` repeats it (without it, it plays once, whatever the file's Loop flag says). It takes over from the motion playing; `"priority": "normal"` skips it while another motion plays instead (`"force"`, the default, takes over). Events `motion_start` / `motion_end` (with the answer's `id`) |
| `POST …/stop_motion` | |
| `POST …/emotion` | `{"name": "happy", "intensity": 1, "for": 6, "fade": 0.5}`; `"only"` as for `expression`: whether its expressions replace the ones that are on (left out: the avatar's `replace_expressions`) |
| `POST …/face` | `{"smile": 0.6, "brows": 0.3, "eyes": 0.9, "for": 3}` or `{"release": true}` |
| `POST …/look` | `{"x": 0.7, "y": 0.2}`, `{"at": "camera"}`, `{"stage_x": 85, "stage_y": 30}`, `"head": 1`, `"for": 4`, `"speed": 1`, or `{"release": true}` |
| `POST …/gesture` | `{"name": "nod", "amount": 1, "duration": 0.7}` |
| `POST …/throw` | `{"count": 10}` throws with the avatar's own [Throw settings](#throwing-things-at-an-avatar). Any of them can be sent instead: `"item"` or `"items": [...]` (ids of the item library; one is picked per thing), `"things": [{"url": "/..."}]` (pictures by address instead, 1.13+), `"count"` (1-60), `"interval"` (seconds between things, 0.09), `"size"`, `"force"` (0-3; the knock), `"speed"`, `"from"` (`sides`, `left`, `right`, `top`, `random`), `"at"` (`head`, `body` or a pin point), `"sound"` (a Soundboard sound per hit, `""` for none), `"flinch"`. The answer has the throw's `id`. |
| `POST …/transform` | `{"x": 70, "y": 55, "scale": 1.2, "rotation": 0, "flip": false, "duration": 1, "ease": "out"}`; `by_x` / `by_y` / `by_scale` / `by_rotation` move relative; `"save": true` keeps it; `{"reset": true}` goes back to the saved placement |
| `POST …/show` · `POST …/hide` | `{"fade": 0.4, "save": false}`; `POST …/visible` `{"state": "on"\|"off"\|"toggle"}` (or `{"visible": false}`) does the same, and `toggle` flips whatever it is now. The answer has `visible`. Without `save` it's for now: the saved **Visible** setting comes back when Hexcast restarts. Over the WebSocket: `{"cmd": "visible", "avatar": "main", "state": "toggle"}` |
| `POST …/speak` | the audio: a multipart file field `audio`, the raw bytes as the body, or JSON `{"url": "https://…"}` / `{"audio_b64": "…"}`; options `volume` (0–2), `text` (for the log), `interrupt` (stop what is playing; otherwise lines queue), `wait=1` (answer when the line has finished) |
| `POST …/stop_speaking` | |
| `POST …/item_add` | `{"item": "halo", "id": "halo1", "x": 50, "y": 5, "scale": 1, "rotation": 0, "layer": "front"\|"back", "opacity": 1, "flip": false, "fps": 12, "anchor": "head_top", "locked": false}` — `anchor` glues it to one of the model's pin points; `"gap": "behind_bangs"` instead of `layer` puts it between the model's layers, for a model that offers gaps (`…/info` lists both). An unknown name is an error that lists the ones there are |
| `POST …/item_update` | `{"id": "halo1", …any of the above…, "visible": false, "pin": null, "anchor": ""}` |
| `POST …/attach` | `{"to": "hex", "anchor": "head_top", "x": 50, "y": 20, "dx": 0, "dy": -45, "layer": "front"\|"back", "follow_angle": true, "mirror": false}` — hang this avatar from another on the same overlay (a mini model on a head); `anchor` is a pin point of the *parent's* model, else `x` / `y` are a spot in its box (% of it) and `dx` / `dy` nudge this avatar's centre (% of its own size). Later calls change only what they name; a new `to` starts afresh. Saved with the avatar. An unknown parent or pin point, itself, a loop or more than 4 deep is an error |
| `POST …/detach` | `{}` lets go (back to its own `x` / `y`), or `{"x": 61, "y": 70, "scale": 0.4, "rotation": 0, "flip": false}` to put it somewhere |
| `POST …/item_remove` · `…/items_clear` | `{"id": "halo1"}` |
| `POST …/light` | The whole light: `{"state": "on"\|"off"\|"toggle", "ambient": "#ffffff", "ambient_amount": 0.2, "lights": [{"name": "Key", "kind": "key", "color": "#ffd9a8", "intensity": 0.8, "angle": -35, "blur": 50}, {"name": "Rim", "kind": "rim", "color": "#7fb6ff", "intensity": 1, "angle": 180, "width": 12, "blur": 20}, {"name": "Glow", "kind": "spot", "color": "#ff5fa2", "intensity": 0.5, "x": 50, "y": 30, "size": 25, "blur": 60, "preset": "pulse", "speed": 1}], "fade": 0.6, "save": false}` (`lights` replaces the list; `enabled` works too). One light: `{"name": "Rim", "state": "toggle"}`, `{"name": "Rim", "color": "#ff0000", "intensity": 1.4}`, `{"name": "Flash", "kind": "spot", …}` adds one, `{"name": "Flash", "remove": true}`. `kind` is `key`, `rim` or `spot`; `intensity` 0–3, `blur` 0–100, `width` 1–80 px, `x` / `y` % of the avatar's box, `size` % of its height. The old `{"preset", "color", "intensity", "angle", "rim", "rim_amount", "speed"}` steer the first key / rim light. `{"reset": true}` goes back to the saved light |
| `POST …/outline` | `{"state": "on"\|"off"\|"toggle", "color": "#ffffff", "width": 6, "blur": 0, "opacity": 1, "fade": 0.4, "save": false}` — width and blur in pixels (0–60); a call without `state` keeps it on or off as it is; `{"reset": true}` |
| `GET /avatar/api/spout` | Spout output: `available` (Windows), the browser it uses (`found`), the Spout senders on the PC, each overlay's output (`enabled`, `fps`, `audio`, `name`, `state`, `fps_now`, `error`) |
| `POST /avatar/api/spout/engine` | `{"install": true}` downloads the fast engine (Electron, ~158 MB; `GET /avatar/api/spout` has `engine`: `installed`, `busy`, `progress`, `error`), `{"remove": true}` deletes it. Only from the Avatars tab's own page |
| `POST /avatar/api/spout/<overlay>` | `{"state": "on"\|"off"\|"toggle", "fps": 30\|60, "audio": true}` — send that overlay out as a Spout sender (saved); `POST /avatar/api/spout {"browser": "…"}` picks the browser that draws it (`""` = the one found) |
| `POST …/background` | `{"name": "Karaoke", "state": "on"\|"off"\|"toggle", "fade": 0.4, "save": false}` — one of the avatar's backgrounds (made on the Background tab, or with `backgrounds` in the settings); `{"name": "none"}` for none; `{"reset": true}`. The answer has `background` (what is on now, `""` for none) |
| `POST …/reload` | load the model again |
| `POST …/command` | `{"cmd": "<any of the above>", …}` |

`speak` answers `{"ok": true, "id": "…", "overlays": 1}` — `overlays` is how many OBS sources play it (0 = nobody heard it; the answer says so). With `wait=1`: `"finished": true, "duration": 3.42` once it has played, or `"result": "speech_error"` if the overlay went away.

### Reading

| Call | Answer |
| --- | --- |
| `GET /avatar/api/status` | OBS sources connected (`overlays`, and `by_overlay`: how many for each overlay), avatars, frame rate and cost per avatar |
| `GET /avatar/api/overlays` | each overlay: `id`, the OBS `path`, its `avatars`, the number of OBS `sources` connected |
| `GET /avatar/api/avatars` | every avatar's settings and its live state (held parameters, expressions, emotion, gaze …) |
| `GET /avatar/api/avatars/<name>/info` | the model's parameters (`id`, `name`, `group`, `min`, `max`, `default`), parts, art meshes, hit areas, expressions, motions, emotions, gestures, tracker inputs (`inputs`: VTube Studio's, then the model's custom ones, also listed alone as `custom_inputs`), face controls, mappings |
| `GET /avatar/api/avatars/<name>/params/live` | every parameter's value right now (from the OBS overlay) |
| `GET /avatar/api/models` · `GET /avatar/api/items` | the library |

Parameters and art meshes appear once the model has been drawn (by an overlay or the tab) — Hexcast learns them from the model itself.

### Avatars and the library

| Call | Body |
| --- | --- |
| `POST /avatar/api/avatars` | `{"name": "guest", "model": "akari", "overlay": "guest"}` — create (`overlay` is optional: main; an overlay that doesn't exist is a 404) |
| `POST /avatar/api/avatars/<name>` | any settings: `model`, `overlay`, `visible`, `locked`, `keep_loaded` (true: kept loaded while hidden, so it appears at once; false - the default: let go of a minute after it is hidden, loaded again when shown), `x`, `y`, `scale`, `rotation`, `flip`, `replace_expressions` (true: a new expression replaces the others; false: they stack), `idle {…}`, `mouth {…}` (`lipsync` true / false, `source` `speech` / `device` / `none`, `device`, `gain`, `cutoff`, `vowels`, `smoothing`, `delay_ms`, `open`; send only the keys you change: `{"mouth": {"lipsync": false}}`), `emotions {…}`, `colors {…}` (`{"all", "parts", "meshes"}` as above; replaces the saved set), `attach {…}` (as the `attach` call; `null` lets go; replaces the saved one), `light {…}` (`lights` replaces the list), `outline {…}`, `backgrounds [{name, fill: {kind: none\|color\|gradient, color, color2, angle, opacity}, image: {item, fit: cover\|contain\|stretch, opacity}, pattern: {kind: none\|dots\|lines, color, color2, dir, fade, size, weight, angle, opacity, speed}, echo: {enabled, style: dots\|lines\|solid\|glow, color, color2, art, scale, x, y, size, weight, angle, shade, fade, opacity, speed, mirror}}, …]` (up to 16; replaces the list), `background` (the name of the one that is on, `""` for none) |
| `POST /avatar/api/avatars/<name>/rename` | `{"to": "host"}` |
| `POST /avatar/api/avatars/<name>/delete` | |
| `POST /avatar/api/overlays` | `{"name": "guest"}` — a new overlay, an OBS source at `/avatar/overlay/guest` |
| `POST /avatar/api/overlays/<name>/delete` | its avatars move to main; main itself can't be deleted |
| `GET /avatar/api/models/<id>/color_presets` | the model's colour presets: `{"presets": {"Night": {"parts": {…}, "meshes": {…}, "all": {…}}}}` |
| `POST /avatar/api/models/<id>/color_presets` | `{"name": "Night", "avatar": "main", "default": false}` records what that avatar's colours are now as a preset (or `{"name": "Night", "look": {…}}`); the same name in any case replaces it; `"default": true` makes it the model's default. `POST …/color_presets/<name>/default` (`{"default": false}` for none) sets or clears the default - what an avatar starts in when it loads the model (`color_default` in the model's entry and in `…/info`); `POST …/color_presets/<name>/as_model` (`{"name": "Hiyori Night"}`) saves that preset together with the model as a new model of the library - a full copy that starts in it; the answer is its model entry; `POST …/color_presets/<name>/delete` removes one |
| `POST /avatar/api/models/<id>/color_presets/import` | takes the art mesh colours VTube Studio saved into the model's presets: its own tints as **VTube Studio**, each colour hotkey under its name. Reads the model's own `.vtube.json`, or `{"vts": "<another .vtube.json's text>"}` (parsed JSON works too); `"default": true` makes **VTube Studio** the model's default (left out: only when it has none). The answer: `added`, `replaced`, `unchanged` (preset names), `default`, `current` (the VTube Studio look), `meshes`, `unread`; a file with no colours, or none it can read, is a 400 that says so |
| `GET /avatar/api/models/<id>/anchors` | the model's pin points: `{"anchors": {"head_top": {"mesh": …, "tri": […], "bary": […], "angle0": …}}}` |
| `POST /avatar/api/models/<id>/anchors` | `{"name": "head_top", "pin": {…}}` saves one (the pin is what **Pick on the model** records: an art mesh, a triangle and a point in it); the same name in any case replaces it. `POST …/anchors/<name>/delete` removes one |
| `POST /avatar/api/order` | `{"names": ["back", "middle", "front"]}` — draw order (among the avatars of one overlay, the later is in front) |
| `POST /avatar/api/models/upload` | multipart `file` (zip) or `files` + `paths` (a folder) |
| `POST /avatar/api/models/import` | `{"path": "C:/…/my model"}` — a folder on the Hexcast PC |
| `POST /avatar/api/models/<id>/settings` | `{"name": …, "mappings": […], "physics": true, "idle_motion": "…"}` or `{"reset_mappings": true}` |
| `POST /avatar/api/items/upload` · `/items/import` | like models (`{"paths": [...]}` imports several) |

Uploads, imports and deletes only accept requests from Hexcast's own pages or from scripts (no `Origin`), like the plugin store.

### WebSocket

`ws://localhost:4747/avatar/ws/control` (from another PC, the Hexcast PC's address) is everything a bot needs on one connection: every command above, speech, the rest of the API by name, and events that say what happened on stream. Send as often as you like. A bot that uses it never needs the REST API as well.

#### Connecting

A new connection is greeted first:

```json
← {"type": "hello", "avatars": ["main", "guest"], "inputs": ["FaceAngleX", "FaceAngleY", …], "gestures": ["nod", "shake", …], "commands": ["params", "release", …, "speak", "list", "info", "status", "avatars", "get", …]}
```

`avatars` are the names commands go to, `inputs` the tracker inputs `params` takes (VTube Studio's), `gestures` the built-in head movements and `commands` every `cmd` the socket takes. Any number of bots can be connected at once (`status` counts them: `controls`). When Hexcast restarts or the plugin is updated the socket closes: connect again (wait a few seconds between tries). Nothing has to be set up again, because the avatars are saved in Hexcast.

#### Messages and replies

A message is one JSON object: `cmd`, `avatar` (`*` for every avatar) and the call's fields, the same as the REST body. `rid` (any number or string you choose) asks for a reply, which is what the REST call answers plus `"ok": true` and your `rid`:

```json
→ {"cmd": "expression", "avatar": "main", "name": "EyesLove", "rid": 1}
← {"ok": true, "avatar": "main", "cmd": "expression", "states": {"EyesLove": "on"}, "active": ["EyesLove"], …, "rid": 1}
→ {"cmd": "expression", "avatar": "main", "name": "Nope", "rid": 2}
← {"ok": false, "error": "main's model has no expression 'Nope' (it has: EyesCry, EyesLove, SignAngry, SignShock)", "rid": 2}
→ {"cmd": "look", "avatar": "ghost", "at": "left"}
← {"ok": false, "error": "no avatar named 'ghost' (avatars: main, guest)"}
```

- **Without a `rid`, nothing comes back unless the message failed.** The error then arrives without a `rid`, so a stream of frames costs no replies but a mistake still shows. A bot that always sends a `rid` can tell any reply without one is about a message it streamed.
- **One connection runs its messages one at a time, in the order sent**, and the replies come back in that order. A `speak` with a `url` holds up the messages after it until Hexcast has fetched the audio, so give a bot that streams frames a second connection for speech. Separate connections run side by side.
- Text that isn't JSON gets `{"ok": false, "error": "not JSON"}`. JSON that isn't an object is ignored.
- As over REST, numbers may be strings and times are seconds.

#### Streaming frames

For values every frame (your own head tracking, your own lipsync), leave out the `rid`:

```json
→ {"cmd": "params", "avatar": "main", "values": {"FaceAngleX": 12, "MouthOpen": 0.4}, "hold": false}
```

`"hold": false` makes each message a pulse that Hexcast lets go of right after, so when the frames stop, the model's own motion takes back over. With `hold` (the default) the last value stays until `release`. A message per frame is fine, and the Activity log folds a stream into one line every few seconds.

#### Speech

```json
→ {"cmd": "speak", "avatar": "main", "url": "http://127.0.0.1:5005/line.wav", "text": "Hello chat!", "rid": 3}
← {"ok": true, "avatar": "main", "id": "4ba10010f863", "bytes": 81964, "mime": "audio/wav", "overlays": 1, "rid": 3}
← {"type": "event", "event": "speech_start", "avatar": "main", "id": "4ba10010f863", "duration": 2.5, "text": "Hello chat!", …}
← {"type": "event", "event": "speech_end", "avatar": "main", "id": "4ba10010f863", "duration": 2.51, …}
```

- **The audio** is a `url` or `audio_b64`. Hexcast fetches a `url` itself, so the address has to work from the Hexcast PC. `audio_b64` is the file's bytes in base64 (a `data:` URL works too). It can be WAV, MP3, OGG, FLAC or WebM.
- **Options** are the same as over REST: `volume`, `text` (for the log) and `interrupt`. Without `interrupt`, lines queue.
- **On the socket `speak` answers at once** (there is no `wait`). Match `speech_end` / `speech_error` to the answer's `id` to know when the line has played.
- **`overlays`** is how many OBS sources play the line. With 0, nobody hears it and no speech events will come.

#### Events

Every connected bot gets every event, for every avatar, including what someone does in the Avatars tab:

```json
← {"type": "event", "event": "motion_end", "avatar": "main", "name": "wave", "id": "5ece8cae61", "reason": "replaced", "role": "obs", "at": 1760412345.12}
```

| `event` | Fields | When |
| --- | --- | --- |
| `speech_start` | `id`, `duration` (s), `text` | a line starts playing |
| `speech_end` | `id`, `duration` (as played) | the line has played to its end |
| `speech_error` | `id`, `duration`, `error` | it didn't: `stopped` (`stop_speaking`, or a line with `interrupt`), or the audio could not be played |
| `motion_start` | `id`, `name` | a motion from a `motion` call (`id` is the call's answer's) or from an emotion (no `id`) begins |
| `motion_end` | `id`, `name`, `reason` | it is over: `finished` (it ran out, back to idle), `replaced` (another motion took over; its `motion_start` comes right after) or `stopped` (`stop_motion`). A motion plays once unless the call said `loop`; a looping one ends only when replaced or stopped |
| `throw_hit` | `id`, `n`, `item`, `sound` | one thing of a `throw` hit the avatar (`id`: the throw's, from the call's answer; `n`: which thing, from 0) |
| `loaded` | `model` | a model has loaded on an overlay (after `reload`, a model change, or an OBS source opening) |
| `error` | `message` | an overlay couldn't do something: an unknown expression or motion, a model or item that failed to load, or the overlay lost its graphics memory and is reloading itself (`avatar` is empty) |

**Events come from the overlays**, so with none open nothing comes. An OBS source showing the avatar's overlay sends them all (`"role": "obs"`). The Avatars tab's preview sends `motion_start`, `loaded` and `error` too (`"role": "preview"`), but not the speech events or `motion_end`, because those report what happened on stream. Two OBS sources on the same overlay both report, so match on `id`. `at` is when Hexcast passed the event on (Unix time, seconds).

Config changes (an avatar created, renamed, moved) are not sent to bots: ask `avatars` or `get` when you need the current state.

#### The rest of the API, by name

Every command above works as `{"cmd": …, "avatar": …, …}`, and so do `speak`, `list` (every avatar's settings) and `info` (the model, as `GET …/info`). The rest of the REST API is there too, by name. Each one *is* its REST call (same checks, same answer), with the path's parts as fields and everything else as the body:

| `cmd` | Fields | Same as |
| --- | --- | --- |
| `status` · `avatars` · `overlays` · `models` · `items` · `devices` | | `GET …/status` · `/avatars` · `/overlays` · `/models` · `/items` · `/devices` |
| `get` | `avatar` | `GET /avatar/api/avatars/<avatar>`: its settings and live state |
| `params_live` | `avatar` | `GET …/<avatar>/params/live` |
| `model` · `color_presets` · `anchors` | `model` (or `avatar`: its model) | `GET /avatar/api/models/<model>` · `…/color_presets` · `…/anchors` |
| `settings` | `avatar`, any settings | `POST /avatar/api/avatars/<avatar>`, e.g. `"mouth": {"gain": 2}`, `"replace_expressions": false`, `"x": 30` |
| `create_avatar` | `avatar` (or `name`), `model`, `overlay`, … | `POST /avatar/api/avatars` |
| `rename_avatar` · `delete_avatar` | `avatar` (`to` for the new name) | `POST …/<avatar>/rename` · `…/delete` |
| `order` · `stage` | `names` · stage settings | `POST /avatar/api/order` · `/stage` |
| `create_overlay` · `delete_overlay` | `name` · `overlay` | `POST /avatar/api/overlays` · `…/<overlay>/delete` |
| `model_settings` | `model` (or `avatar`), the settings | `POST /avatar/api/models/<model>/settings` |
| `save_color_preset` · `import_vts_colors` | `model` (or `avatar`), the body | `POST …/models/<model>/color_presets` · `…/import` |
| `default_color_preset` · `delete_color_preset` · `color_preset_as_model` | `model` (or `avatar`), `preset` | `POST …/color_presets/<preset>/default` · `…/delete` · `…/as_model` |
| `save_anchor` · `delete_anchor` | `model` (or `avatar`); `name`, `pin` · `anchor` | `POST …/models/<model>/anchors` · `…/anchors/<anchor>/delete` |

```json
→ {"cmd": "settings", "avatar": "main", "mouth": {"gain": 2}, "replace_expressions": false, "rid": 4}
← {"ok": true, "avatar": {…the avatar's settings…}, "rid": 4}
→ {"cmd": "create_avatar", "avatar": "guest", "model": "akari", "overlay": "guest", "rid": 5}
→ {"cmd": "lipsync", "avatar": "main", "state": "toggle", "rid": 6}
← {"ok": true, "avatar": "main", "cmd": "lipsync", "state": "off", "lipsync": false, "rid": 6}
```

Only these stay off the socket: uploading or importing models and items (files), deleting a model or an item from the library, and installing the Live2D runtime (the streamer accepts Live2D's licence). The Avatars tab or REST does those.

#### Example: Node.js

Node 22 and later have `WebSocket` built in (older versions: `npm install ws`). A browser page works the same way.

```js
const ws = new WebSocket('ws://localhost:4747/avatar/ws/control');
let rid = 0;
const waiting = new Map();

function call(cmd, fields = {}) {                     // send one command, resolve with Hexcast's answer
  const id = ++rid;
  ws.send(JSON.stringify({ cmd, avatar: 'main', rid: id, ...fields }));
  return new Promise((resolve, reject) => waiting.set(id, { resolve, reject }));
}

ws.onmessage = (m) => {
  const msg = JSON.parse(m.data);
  if (msg.type === 'event') return console.log(msg.event, msg);
  const w = waiting.get(msg.rid);
  if (!w) return msg.ok === false && console.error('Hexcast:', msg.error);   // a streamed message failed
  waiting.delete(msg.rid);
  msg.ok === false ? w.reject(new Error(msg.error)) : w.resolve(msg);
};

ws.onopen = async () => {
  await call('emotion', { name: 'happy', for: 3 });
  const { state } = await call('lipsync', { state: 'toggle' });
  console.log('lipsync is', state);
};
```

#### Example: Python

[`hexcast_demo.py`](../catalog/avatar/examples/hexcast_demo.py) is a complete client that needs nothing but `pip install websockets`. It connects, lists the avatars and the chosen one's model, and asks `get` and `status` whether an OBS source shows it. Then it makes the avatar happy, looks left, nods, switches two expressions and plays two motions back to back, waiting for `motion_end`. It speaks a short hum (generated, standing in for your TTS) with the lipsync switched off and on again mid-line, waiting for `speech_end`. Finally it turns the head with a stream of frames and lets go.

Copy it into your bot and keep the `Avatar` class: `send()` waits for a command's reply, `stream()` sends frames without waiting, and `wait_for()` waits for an event (by `id`), keeping the events that arrive in between. Run it with `python hexcast_demo.py [avatar]` (it takes the first avatar when you leave the name out). Once the plugin is installed it is in `plugins/avatar/examples/`. Point `HEXCAST_WS` at the Hexcast PC's address when the bot runs on another PC.

## Performance

- One WebGL canvas draws every avatar; an avatar costs what its model costs, nothing more.
- A hidden avatar (or one faded out) isn't updated at all.
- **A hidden avatar is let go of.** An overlay loads only the avatars it shows. A minute after an avatar is hidden, its model, its items and its background picture leave memory (the browser's and the graphics card's) — so an overlay can hold a hundred PNGtubers and pay only for the few on screen. Showing one loads it first; it fades in once it is there (a PNGtuber or a model from this PC's library: a fraction of a second; a big Live2D model: up to a second or two). What a bot tells a hidden avatar is kept: emotions, expressions, a PNGtuber's state, held parameters and colours are there when it comes back, and a motion asked for while it loads plays once it is there.
- **Keep ready** (next to **Visible**, or `"keep_loaded": true`) keeps an avatar loaded while it is hidden, so it appears at once — for the few big models you switch to during a stream. It costs their memory all the time.
- Also kept loaded while hidden: an avatar that a shown avatar hangs from, an avatar a Soundboard clip is locked to while the clip plays, an avatar things are being thrown at, and (in the tab's preview only) the avatar selected in the tab.
- Two avatars showing the same model share its pictures; they go when neither needs them.
- What a model's pictures take is their size unpacked — width × height × 4 bytes each — not the size of the files: an 8192×8192 texture is about 256 MB however small the PNG is.
- **Idle → Update rate** runs an avatar at 30 or 20 fps — for one that hardly moves; **Stage → Frame rate cap** caps the whole OBS source.
- No camera, no tracking, no extra program: the work is the model's own deformation and drawing, done on the GPU of the PC running OBS.
- The bar above the preview shows the OBS source's frame rate, the time each avatar takes per frame, how many of the overlay's avatars are loaded and about how much memory their pictures take — and, for the selected avatar, its share or "not loaded (hidden)".
- A **procedural avatar** is drawn by its own hidden page, so the frame time above does not include it. The bar shows how many pictures a second it hands over and how long one takes, and names the ones that cannot keep up (`drawn`, `draw_ms` and `wanted` for each avatar in `GET /avatar/api/status`).
- **In OBS every procedural avatar shares one processor core and one graphics process**, whichever overlay or browser source it is on, so their costs add up and the heaviest one slows them all. Splitting them over several OBS sources does not help. What does: a lower **Idle → Update rate** for the heavy one, fewer on screen at once, or **Spout output** with each heavy avatar on an overlay of its own (Windows, with a Spout plugin in OBS) — each overlay is then drawn in a browser of its own. Four detailed characters asked for 60 fps ran at about 35 each in OBS, and at 45–59 each that way, on the same PC.
- **Judge procedural avatars in OBS or Chrome, not Firefox.** A character that mixes WebGL and 2D drawing has its pieces copied off the graphics card and back in Firefox: the same four ran at 3–4 fps there. The bar says so when an overlay is open in Firefox.
- If the browser takes the graphics memory back (too much loaded at once, or a graphics driver reset), nothing would draw until the source reloads: the OBS overlay reloads itself (after 1 s, longer apart when it keeps happening) and says so in the tab's log and to bots as an `error` event.

## Files

| | |
| --- | --- |
| `config/avatar.json` | every avatar's settings (its overlay, placement, idle, mouth, emotions, items, colors, light, outline, backgrounds), the list of overlays and the stage settings |
| `config/avatar_runtime/` | the downloaded Live2D runtime and when its license was accepted |
| `media/avatars/models/<id>/` (PNGtuber) | its pictures and `pngtuber.json` (the rig: states, roles or layers, bounce ...) |
| `media/avatars/models/<id>/` | a model as shipped, plus `hexcast.json` (Hexcast's settings for it: mappings, idle animation, physics), `hexcast.info.json` (its parameters, cached), `hexcast.colors.json` (its colour presets and which is the default) and `hexcast.anchors.json` (its pin points) - a PNGtuber has the last two too |
| `media/video/<clip>.json` | a Soundboard clip's settings (position, volume, trim, chroma key, cooldown) - and, if it is locked to an avatar, its `attach` |
| `media/avatars/items/<id>/` | an item |
| `plugins/avatar/examples/hexcast_demo.py` | a starter script for a bot: connects to the control WebSocket and moves an avatar ([above](#websocket)) |

## Live2D licensing

Live2D's Cubism Core is Live2D Inc.'s software under the [Live2D Proprietary Software License Agreement](https://www.live2d.com/eula/live2d-proprietary-software-license-agreement_en.html), and the renderer embeds Live2D's Cubism Framework ([Live2D Open Software License](https://www.live2d.com/eula/live2d-open-software-license-agreement_en.html)). Hexcast doesn't ship either: each streamer reads and accepts Live2D's terms in the Avatars tab, and the files are downloaded to that PC from Live2D and npm. Live2D asks publishers of apps that load users' own models ("expandable applications") for a [publication license](https://www.live2d.com/en/sdk/license/expandable/). Your models' own terms (from their artist and rigger) apply as well.

## Troubleshooting

- **An avatar appears a moment after it is shown** — it was hidden for over a minute, so its model had been let go of and loads first (see [Performance](#performance)). Tick **Keep ready** on the ones that must appear at once.
- **The overlay goes blank for a moment and comes back** — the browser took the graphics memory back and the overlay reloaded itself (the tab's log says so). If it keeps happening, too much is loaded at once: untick **Keep ready** where you don't need it, or use smaller textures.
- **The overlay stays empty** — the Live2D runtime isn't set up (open the tab), the avatar is hidden, or its model can't be drawn (the tab says why). Or the avatar is on another overlay: each source shows only its own (the tab says which overlay you are looking at, and its URL). `?note=1` on the overlay URL shows problems on the overlay itself.
- **Two avatars scale and move together in OBS** — they are on the same overlay, which is one source. Make an overlay for one of them (**+ Overlay**, then **Overlay** on its Placement tab) and add that URL as its own Browser source.
- **No sound from speech** — tick **Control audio via OBS** on the browser source (or OBS plays nothing from it), and check `overlays` in the `speak` answer.
- **A model hangs in the air / is not where its parent's head is** — it only hangs from a parent on its own overlay (the Placement tab says when it does not), and a pin point the parent's *current* model lacks falls back to the free spot. Choose the pin point again, or drag the child onto the part in the preview.
- **A locked clip plays at its old place on the Soundboard overlay** — no open Avatars overlay draws that avatar (OBS is closed, or the avatar is on an overlay whose source is not open), so the Soundboard played it as it always did; the play call said `"attached": false`. A locked clip is silent unless the overlay source has *Control audio via OBS* ticked.
- **The mouth moves too little / all the time** — raise **Gain** / raise **Cutoff** on the Mouth tab; watch the meters.
- **"saved by Cubism Editor 5.3"** — export the model again for Cubism 5.0 – 5.2.
- **A model shows two versions of a part at once** (four arms ...) — Hexcast picks the parts its animations use; if the wrong set shows, switch it with **Parameters → Parts** or the `parts` call.
- **An expression or motion is missing** — it must be a `.exp3.json` / `.motion3.json` inside the model's folder; press **⟳** next to the model (or `POST …/reload`) after adding files.
- **The device list is empty** — numpy / soundcard are missing: press **Repair** on the Avatars card in **+**. On Linux a loopback needs PulseAudio or PipeWire.
- **On a Mac the mouth stays shut and the line under Device says "only silence so far"** — macOS has not allowed the microphone: switch **Terminal** on under **System Settings → Privacy & Security → Microphone**, then restart Hexcast. Playback devices are not listed on a Mac: it cannot record what a speaker plays (use BlackHole, as a recording device).
- **My microphone does nothing, but Voicemeeter / a virtual cable works** — look at the line under **Device** on the Mouth tab: it says whether Hexcast is recording the device and how loud the input is (or why it can't). Hexcast records with `soundcard` first; a plain (often mono USB) microphone can report a Windows audio format `soundcard` doesn't understand, and then Hexcast records it through PortAudio (`sounddevice`) instead — the line says "through PortAudio". If that package is missing, press **Repair** on the Avatars card in **+** (it installs `sounddevice`). "almost nothing is coming in" means the device is muted, turned down in Windows' Sound settings, or not the microphone you are talking into (Windows' *Let desktop apps access your microphone* privacy switch can also silence it).
