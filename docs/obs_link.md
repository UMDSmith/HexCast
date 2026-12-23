# OBS Link

One connection from Hexcast to OBS, shared by every plugin that needs to know what OBS is doing: which scene is live, the list of scenes, a picture of a scene. You set the OBS address and password once, here.

Made by [JocTeev](https://www.twitch.tv/jocteev) and shared with Hexcast.

By itself OBS Link shows nothing on stream. It does two things for the other plugins:

- **Add to OBS**: a button next to every plugin's OBS address that makes the Browser source in OBS for you.
- **A place per scene**: **Captions**, **Chips**, **Ticker**, **Pictures**, **Net Dive**, **Twitch** (chat and alerts), **Countdown**, **Giveaways**, **Music** and **Clips** can sit somewhere else in each scene, and follow OBS when you switch.

New to Hexcast? [Start here](getting_started.md).

Install **OBS Link** from the **+** tab (or `python hexcast.py plugins install obs_link`). It needs OBS 28 or later.

Contents: [Set it up](#set-it-up) · [Add to OBS](#add-to-obs) · [A place per scene](#a-place-per-scene) · [Scene layout](#scene-layout) · [The tab](#the-tab) · [API](#api) · [For plugin authors](#for-plugin-authors) · [Troubleshooting](#troubleshooting)

## Set it up

1. In OBS open **Tools > WebSocket Server Settings**.
2. Tick **Enable WebSocket server**. The port is 4455 unless you changed it.
3. Press **Show Connect Info** and copy the password.
4. On the **OBS Link** tab paste the password and press **Save and connect**.

The dot in the top bar is green while OBS answers. When OBS is closed nothing breaks: the plugins that use the link fall back to their shared placement, and the link comes back within 10 seconds of OBS starting.

If OBS runs on another computer, put that computer's address in **OBS computer**.

## Add to OBS

While OBS Link runs, every plugin tab has an **Add to OBS** button next to its OBS address. Press it, then **Add** next to a scene or **Add to every scene**.

- The Browser source is made at 1920×1080, on top of the scene, with **Shutdown source when not visible** unticked. On a canvas of another size it is scaled to fill the canvas.
- It is one source, named after its address (`/chips/overlay` is **Hexcast chips**), shared by every scene you add it to.
- If a source with that name is already there, it is reused. If its address is different (another port, another computer), the address is updated.
- Nothing is ever removed from OBS, and no other source is touched.
- A source inside an OBS **group** counts as in the scene the group is in, so it is reused and not made a second time.
- The Soundboard's own source, and the other overlays that fill the screen (Games, Throw, Discord), are switched on per scene in the list under **Scene layout** on the OBS Link tab, like every other overlay.

Audio is left as OBS sets it. For a source that plays sound (Soundboard, Clips, Music), tick **Control audio via OBS** in its properties in OBS if you want it in the mixer.

## A place per scene

Captions, Chips, Ticker, Pictures, Net Dive, Twitch (chat and alerts), Countdown, Giveaways, Music and Clips show a row of scene tabs next to their placement settings while OBS Link is connected. The place is always set on the plugin's own tab; without OBS Link those tabs do not show and each overlay has one place, set the same way. Pick a scene and place things: that layout is used while that scene is live. **All scenes** is what every scene without its own layout uses. OBS Link looks at OBS once a second, so an overlay moves within a second of a scene switch.

An overlay opened with `?scene=Name` always shows that scene's layout and does not follow OBS.

## Scene layout

The **Scene layout** card on the OBS Link tab shows every Hexcast overlay piece on one picture of a scene: the Twitch chat and alerts and their backgrounds, the countdown, each ticker, each placed chip, the captions parts, the picture box and the Net Dive badge, each in its plugin's colour.

- **Tick the scenes an overlay is in.** Each overlay in the list under the picture has a tick box per OBS scene. A tick makes its Browser source in that scene (or switches it back on); a tick taken away switches the source off in that scene (the eye in OBS) and removes nothing. A source you added by hand counts too, whatever it is called: it is matched by its address.
- **Sources inside a group** count too. Their tick is on while both their own eye and the group's eye are on, and the tick switches their own eye, inside the group. While the group itself is switched off in that scene a tick cannot show the source: you are told to switch the group on in OBS, and no second source is made.
- **The picture shows what is in the scene.** Only the pieces of overlays that are switched on in the picked scene are drawn (on **All scenes**: in any scene). **Also show pieces that are not in this scene** draws the rest, dimmed.
- **Pick a scene** in the row of tabs. What you set is for that scene only. **All scenes** is the place every scene without its own uses.
- **Drag a box** to move it, **drag a corner** to resize it. It is saved as you let go, by the plugin that owns it, so the plugin's own tab shows the same place.
- **Where pieces overlap**, small pieces are drawn above large ones; click a name in the list under the picture to bring that piece to the front.
- **The list** has, per plugin: the scene tick boxes, **Hide in this scene** for each piece, **Same as all scenes** to drop a scene's own places, and a link to its tab. Overlays that fill the screen (Soundboard, Games, Throw, Discord) are in the list with their tick boxes and nothing to place. Clips (1.3 and later) is drawn as a box: where the clip plays.
- **Giveaways and Music** have no free box. They show in the list with their own choices (where, size or width, hide).
- **A dashed box** is a Twitch chat or alert that still uses its classic position; drag it and it is placed by its box from then on.
- **Chips with no spot yet** (stacked at the landing spot) are not drawn; place them once on the Chips tab.

**Line things up on the full screen** opens the same pieces as big as your monitor, with a grid, snapping and align buttons ([how it works](captions.md#lining-things-up-on-the-full-screen)).

**Show the scene from OBS** puts the scene as OBS shows it behind the pieces, so sources already in the scene are in it. **Refresh the picture** takes a new one. Avatars are not here: each avatar overlay is its own OBS source that you place in OBS.

Nothing needs this view. Every plugin keeps its own placement settings on its own tab, with or without OBS Link.

## The tab

- **Connection**: connected or not, the live scene, and the reason when it is not connected.
- **Scene layout**: which overlay is in which scene, and where its pieces sit (above).
- **Scenes**: the scenes OBS has, the live one in green. Click one for a picture of it.

Settings are kept in `config/obs_link.json` (`host`, `port`, `password`). The password can be left out of the file: set the environment variable `OBS_WS_PASSWORD` instead. The password is never sent back to a browser.

## API

```
GET  /obs-link/api/status                       → connected, the live scene, the last error, the address
GET  /obs-link/api/scenes                       → the scene names (top of the OBS list first) and which one is live
GET  /obs-link/api/screenshot?scene=Talk&width=960   → a picture of a scene as a data: URL (no scene: the live one)
POST /obs-link/api/config  {"host": "localhost", "port": 4455, "password": "..."}   → save and connect again
POST /obs-link/api/test                         → connect again and ask OBS for its version
GET  /obs-link/api/screenshot.jpg?scene=Talk    → the same picture as a plain image
GET  /obs-link/api/source?name=Hexcast chips    → which scenes hold that source
POST /obs-link/api/source  {"name": "Hexcast chips", "url": "http://localhost:4747/chips/overlay", "scenes": ["Talk"]}
GET  /obs-link/api/scene-sources                → the Browser sources of every scene (those inside its groups too: group, where,
                                                  own, group_on) and whether each is switched on (enabled: its own eye and its group's)
POST /obs-link/api/source/active  {"url": "http://localhost:4747/chips/overlay", "scene": "Talk", "on": true}   (off: switched off there, not removed)
                                                → make the Browser source and put it in those scenes ("all": every scene; none: the live one)
```

A password that is not sent with `config` is kept; send `""` to clear it.

## For plugin authors

Reach the connection from your plugin, and work without it when OBS Link is not installed:

```python
link = ctx.plugin("obs_link")                 # or hexcast_core.running_plugin("obs_link") in a request handler
obs = getattr(link, "OBSC", None) if link else None
scene = await obs.current_scene() if obs else ""      # "" when OBS cannot be reached
names = await obs.scenes() if obs else []
shot = await obs.screenshot(scene) if obs else ""     # a data: URL
ok, data = await obs.req("GetSceneItemId", {"sceneName": scene, "sourceName": "Camera"})
```

`req` passes any obs-websocket v5 request through. No call raises: one that cannot reach OBS answers `""`, `[]` or `(False, {})`, and the reason is in `obs.last_error`. The connection is made on the first call and made again after OBS restarts; while OBS cannot be reached it is tried once every 10 seconds and the calls in between answer at once. `current_scene()` asks OBS at most once a second.

Put `"recommends": ["obs_link"]` in your `plugin.json` so the + tab offers it.

**Scene changes.** Put a `scene_changed(scene)` function (plain or async) in your entry module and OBS Link calls it when OBS switches scene. `link.scene()` is the live scene as last seen (`""` when unknown).

**In your tab.** OBS Link loads `obs.js` into every page that has the top bar. It adds the Add to OBS button to any standard `.url` row whose address has `/overlay` in it (`data-obs-name="..."` on the row names the source yourself, `data-no-obs` leaves the row alone). `HexObs.sceneTabs(element, {onPick, has})` draws the row of scene tabs and `HexObs.shotUrl(scene)` is a picture of a scene. Wait for it with the `hexobs-ready` event; without OBS Link neither exists and your tab works as before.

### Joining the scene layout

A plugin's pieces show on the **Scene layout** card when it ships `static/scene_layout.js`. The script puts an adapter in `window.HexLayout` under the plugin's id; it talks to the plugin's own API, and OBS Link stores nothing.

```js
(window.HexLayout = window.HexLayout || {}).my_plugin = {
  tab: "/my-plugin",                              // the plugin's own tab
  overlays: [{ url: "/my-plugin/overlay" }],       // offered as Add to OBS
  load: function (scene) {                        // scene is "" for All scenes
    return fetch("/my-plugin/api/config?scene=" + encodeURIComponent(scene)).then(r => r.json()).then(c => ({
      items: [{ id: "box", label: "Scoreboard", kind: "box", x: c.x, y: c.y, w: c.w, h: c.h,   // % of the screen, top-left
                own: c.own, canHide: true, hidden: c.hidden }]
    }));
  },
  move: function (scene, id, box) { /* save {x, y, w, h} */ },
  hide: function (scene, id, on) { /* hide or show it there */ },
  reset: function (scene) { /* the scene goes back to the shared place */ }
};
```

An item is a `box` (x, y, w, h; `resize: false` for one that only moves, `"x"` or `"y"` for one that is sized one way only, `min_w` / `max_w`, `angle` in degrees, `off: true` drawn dashed), a `point` (x, y), or a `preset` with `fields` (`{key, label, value, options | type: "number"}`), saved through `set(scene, id, key, value)`. `own` says the scene has a place of its own, `note` is shown beside the name. Each call answers a promise. `GET /obs-link/api/layouts` lists the running plugins that have one.

The full-screen editor (`static/layout_editor.js` in Hexcast itself, 2.7.5 and later) uses the same adapters, and more when they are there: on an item `ax` / `ay` (0, 0.5 or 1: the point it grows from), `text` (how far in its words start, %), `free: true` (may hang over the edge of the screen) and `tied: "id"` (moves along with that item); on the adapter `preview(scene)` (addresses of overlay pages to show behind the boxes), `ready(windows, scene)` (they are loaded), `draw(windows, scene, id, box)` (show a piece there, not saved yet) and `sync(windows, scene)` (the settings changed).

## Troubleshooting

- **"OBS did not answer"**: OBS is not running, or its WebSocket server is switched off (step 2), or the port is different.
- **"OBS refused the password"**: copy it again from **Show Connect Info**.
- **Connected, but Pictures or Net Dive show no scene tabs**: reload their tab; the scenes are read when the tab opens.
