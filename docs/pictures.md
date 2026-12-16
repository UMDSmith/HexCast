# Pictures

Put a picture on stream without showing a whole monitor. Drop pictures on the tab, click one, and it appears inside a box you placed: a TV on your set, a corner of the screen. A bot can show and hide pictures too.

Made by [JocTeev](https://www.twitch.tv/jocteev) and shared with Hexcast.

Install **Pictures** from the **+** tab (or `python hexcast.py plugins install pictures`).

- **Panel:** `http://<host>:4747/pictures`
- **OBS browser source:** `http://<host>:4747/pictures/overlay` (1920×1080, stretched over the whole canvas)

Contents: [Set it up](#set-it-up) · [Adding pictures](#adding-pictures) · [Where pictures appear](#where-pictures-appear) · [Look](#look) · [API](#api) · [Troubleshooting](#troubleshooting)

## Set it up

1. Open the **Pictures** tab and copy the address under **OBS browser source**.
2. In OBS add a **Browser** source with that address, 1920×1080, covering the whole canvas.
3. Put that same source in your other scenes with **Add Existing**, so it is one shared source.
4. Move it up or down the source list to put pictures in front of or behind things (a TV frame, your avatar).

Nothing is drawn while no picture is showing.

## Adding pictures

- **Drag** files onto the tab from a folder, or drag a picture straight out of a browser.
- **Ctrl+V** pastes a copied picture or a copied link.
- **Choose files…** or paste a link into the box and press Enter.

PNG, JPG, GIF (animated too), WebP, AVIF and BMP, up to 40 MB each. They are kept in `media/pictures/`. The type is read from the file itself, not from its name.

Click a picture to put it on stream. Click it again, or press **Hide**, to take it down. One picture shows at a time; a new one takes the place of the old one. Tick **Show on stream as soon as it is dropped** to skip the click.

## Where pictures appear

Under **Where pictures appear**, drag the dashed box to move it and drag a corner to resize it. **Full screen** makes it the whole canvas.

With the **[OBS Link](obs_link.md)** plugin installed and connected:

- there is a tab per OBS scene, and the backdrop is a real picture of that scene, so you can line the box up with the TV on your set;
- each scene can have its own box; what you place with a scene picked is for that scene only, and **All scenes** is used everywhere else (**Same as all scenes** drops a scene's own box);
- **Hide pictures in this scene** hides them there;
- the overlay follows OBS: when you switch scenes, the picture moves to that scene's box within a second.

Without OBS Link one placement is used everywhere.

## Look

- **Fit**: the whole picture inside the box, or fill the box and cut the edges off.
- **Comes in with**: fade, pop, slide up, or nothing.
- **Takes itself down after**: seconds; 0 keeps it up until it is hidden or replaced.
- **Glow and shadow** around the picture.

## API

Every address takes GET (values in the address) or POST (a JSON body).

```
/pictures/api/show?name=cat.png            → show a picture from the gallery
/pictures/api/show?name=cat.png&seconds=10 → ... and take it down after 10 seconds
/pictures/api/show?url=https://...         → bring a picture in from the web and show it
/pictures/api/import?url=https://...       → bring it in without showing it (show=1 shows it)
/pictures/api/hide                         → take the picture down
/pictures/api/list                         → the gallery and what is showing
/pictures/api/delete?name=cat.png          → remove a picture from the gallery
/pictures/api/status                       → what is showing, how many pictures, whether OBS is reachable
POST /pictures/api/upload                  → add files (multipart form, field "files")
GET|POST /pictures/api/config              → the settings
```

`config` takes `fit` (`contain` | `cover`), `transition` (`fade` | `pop` | `slide` | `none`), `auto_hide` (seconds), `frame`, `show_on_drop`, and one box at a time:

```json
{"placement": {"scene": "Talk", "box": {"x": 25, "y": 15, "w": 50, "h": 60}}}
```

The numbers are % of the screen. `"hidden": true` in the box hides pictures in that scene, `"box": null` puts the scene back on the shared placement, and leaving `scene` out sets the shared placement. Settings are kept in `config/pictures.json`.

## Troubleshooting

- **Nothing shows in OBS**: check the Browser source is 1920×1080 and in the scene that is live, and that pictures are not hidden in that scene.
- **No scene tabs**: install OBS Link and connect it; the OBS Link tab says what is missing. The tabs are the same ones Captions, Chips and Ticker show.
- **"That isn't a picture Hexcast can show"**: the file is not one of the types above (a video, or a web page that was saved with a picture's name).
