# OBS Link

One connection from Hexcast to OBS, shared by every plugin that needs to know what OBS is doing: which scene is live, the list of scenes, a picture of a scene. You set the OBS address and password once, here.

Made by [JocTeev](https://www.twitch.tv/jocteev) and shared with Hexcast.

By itself OBS Link shows nothing on stream. It does two things for the other plugins:

- **Add to OBS**: a button next to every plugin's OBS address that makes the Browser source in OBS for you.
- **A place per scene**: **Captions**, **Chips**, **Ticker**, **Pictures** and **Net Dive** can sit somewhere else in each scene, and follow OBS when you switch.

New to Hexcast? [Start here](getting_started.md).

Install **OBS Link** from the **+** tab (or `python hexcast.py plugins install obs_link`). It needs OBS 28 or later.

Contents: [Set it up](#set-it-up) · [Add to OBS](#add-to-obs) · [A place per scene](#a-place-per-scene) · [The tab](#the-tab) · [API](#api) · [For plugin authors](#for-plugin-authors) · [Troubleshooting](#troubleshooting)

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
- The Soundboard's own source (and the Games overlay, when Games is installed) is on the OBS Link tab under **Add Hexcast to OBS**.

Audio is left as OBS sets it. For a source that plays sound (Soundboard, Clips, Music), tick **Control audio via OBS** in its properties in OBS if you want it in the mixer.

## A place per scene

Captions, Chips, Ticker, Pictures and Net Dive show a row of scene tabs above their preview while OBS Link is connected. Pick a scene and place things: that layout is used while that scene is live. **All scenes** is what every scene without its own layout uses. OBS Link looks at OBS once a second, so an overlay moves within a second of a scene switch.

An overlay opened with `?scene=Name` always shows that scene's layout and does not follow OBS.

## The tab

- **Connection**: connected or not, the live scene, and the reason when it is not connected.
- **Add Hexcast to OBS**: the Soundboard's source, with its Add to OBS button.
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

## Troubleshooting

- **"OBS did not answer"**: OBS is not running, or its WebSocket server is switched off (step 2), or the port is different.
- **"OBS refused the password"**: copy it again from **Show Connect Info**.
- **Connected, but Pictures or Net Dive show no scene tabs**: reload their tab; the scenes are read when the tab opens.
