# Start here: the easy setup

This is the shortest way from a fresh Hexcast to overlays in OBS. It takes about ten minutes.

The idea: install **OBS Link** first. After that Hexcast can put its own Browser sources into OBS, so you never copy an address or type 1920×1080 again.

Contents: [1. Start Hexcast](#1-start-hexcast) · [2. Connect OBS](#2-connect-obs-obs-link) · [3. The Soundboard source](#3-put-the-soundboard-in-obs) · [4. Pick your plugins](#4-pick-your-plugins) · [5. Add each one to OBS](#5-add-each-one-to-obs) · [6. A different layout per scene](#6-a-different-layout-per-scene) · [Without OBS Link](#without-obs-link) · [If something does not work](#if-something-does-not-work)

## 1. Start Hexcast

Start it (`start.bat` on Windows, `start.command` on a Mac, `./start.sh` on Linux) and open `http://localhost:4747/` in your browser. You see one tab, **Soundboard**, and a **+**.

## 2. Connect OBS (OBS Link)

1. Click **+**, find **OBS Link**, press **Install**.
2. In OBS open **Tools > WebSocket Server Settings**, tick **Enable WebSocket server**, press **Show Connect Info** and copy the password.
3. On the **OBS Link** tab paste the password and press **Save and connect**. It says **connected** and shows your scenes.

OBS must be version 28 or later. If OBS runs on another computer, put that computer's address in **OBS computer**.

## 3. Put the Soundboard in OBS

On the **OBS Link** tab, under **Scene layout**, find **Soundboard** in the list and tick every scene. This is the source that plays your clips, and the Twitch alerts and the games use it too.

If you want its volume in the OBS mixer, open the source's properties in OBS once and tick **Control audio via OBS**.

## 4. Pick your plugins

Install only what you will use. Each one is a tab of its own.

| You are | Install | Why |
| --- | --- | --- |
| Anyone | **OBS Link** | the setup below, and a layout per scene |
| A Twitch streamer with a bot | **Twitch** | chat and alert overlays, shoutouts |
| A Twitch streamer without a bot | **Bot-Free Redeems** | redeems, `!commands` and bits fire clips with no bot |
| Running an AI co-host or AI vtuber | **Avatars**, **Captions**, **Net Dive** | the model on screen, what it says as text, a badge while it looks things up |
| Playing with other AI vtubers | **mar.io Collab** | one conversation, with turns (you need an access key from Mario) |
| Wanting things on screen | **Chips**, **Ticker**, **Countdown**, **Pictures** | labels and counters, a scrolling bar, a timer, pictures in a box |
| Wanting chat to play | **Games**, **Throw**, **Giveaways**, **Chat Timers** | casino games, things thrown at you, giveaways, timed chat lines |
| Playing media | **Clips**, **Music** | Twitch clips and shoutout clips, YouTube Music or local music |
| In a community | **Live Now**, **Discord** | who else is live (on the Ticker), who is talking in Discord |

A good first set for most people: **OBS Link**, then **Twitch** or **Bot-Free Redeems**, then **Chips**.

## 5. Add each one to OBS

Open the plugin's tab. Next to its OBS address there is an **Add to OBS** button:

1. Press **Add to OBS**. Your scenes are listed, the live one marked.
2. Press **Add** next to a scene, or **Add to every scene**.

That is all. The source is made at 1920×1080 on top of the scene, and it keeps running when hidden (the **Shutdown source when not visible** box is left unticked for you). The same source is used in every scene, so it is one thing to manage in OBS. Drag it down the source list in OBS if it should sit behind something.

Hexcast only ever adds to OBS. It never removes or changes your other sources.

## 6. A different layout per scene

**Captions**, **Chips**, **Ticker**, **Pictures**, **Net Dive**, **Twitch** (chat and alerts), **Countdown**, **Giveaways** and **Music** can sit in a different place in each scene, or stay hidden in one.

On the plugin's tab, next to where you place things, a row of scene tabs appears. Pick a scene and place things as usual: the picture behind the preview is that scene, and what you set is for that scene only. **All scenes** is the layout every other scene uses. When you switch scenes in OBS, the overlay moves within a second.

To lay out a whole scene at once, open the **OBS Link** tab and use **Scene layout**: every overlay piece from every plugin is on one picture of the scene, and you drag each to its place. It saves to the same settings as the plugins' own tabs.

## Without OBS Link

Everything works without it; you do the OBS part by hand. For each plugin: copy the address on its tab, add a **Browser** source in OBS with that address at 1920×1080, stretch it over the canvas, and untick **Shutdown source when not visible**. One layout is then used in every scene.

## If something does not work

- **OBS Link says "not connected"**: OBS is closed, or its WebSocket server is off (step 2), or the password is wrong. The line under it says which.
- **No Add to OBS button**: OBS Link is not installed or was stopped. Check the **+** tab.
- **A source is in OBS but shows nothing**: most overlays are empty until there is something to show. Use the tab's own test or preview button.
- **Sound plays but not on stream**: the Soundboard source needs **Control audio via OBS** ticked in OBS, or your desktop audio captured.
- More, per plugin: each tab has a section on the **Help** page, and a page under [docs/](.).
