# Live Now

Shows which channels on your list are streaming right now, as a feed on the **Ticker**. A channel appears when it goes live and drops off when it ends. When nobody is live the feed is empty and takes no room on the ticker.

Made by [JocTeev](https://www.twitch.tv/jocteev) and shared with Hexcast.

Install **Live Now** from the **+** tab (or `python hexcast.py plugins install live_now`). It brings the shared Twitch connection with it.

## What it needs

- **A Twitch account signed in** on a Twitch tab (Twitch, Bot-Free Redeems, Chat Timers or Giveaways). Live Now asks Twitch with that sign-in; no extra permission is needed.
- **The [Ticker](ticker.md) plugin**, with its overlay in OBS.

Without either, the tab says what is missing and nothing else is affected.

## Set it up

1. Open the **Live Now** tab.
2. Type the Twitch names under **Channels to watch**, one per line or separated by commas. Pasted `twitch.tv/...` links are fine. At most 100.
3. Press **Save**. It checks right away, then every minute.

**Live right now** shows who is live and when it last checked. **Check now** asks Twitch at once.

## Settings

- **Line**: what one channel looks like on the ticker. `{name}`, `{login}`, `{game}`, `{title}` and `{viewers}` are filled in. Out of the box: `{name} - {game}`.
- **Ticker feed badge**: the label in front of the feed (`🔴 ALSO LIVE`). It is set when the feed is first made; after that, change it on the Ticker tab.
- **Ticker feed name**: `live` out of the box.
- **Check every**: seconds; 30 is the shortest.
- **Enabled**: off empties the feed.

Your own channel is left out (`skip_self`). If Twitch cannot be reached, the last good list stays on the ticker. Settings are kept in `config/live_now.json`.

## API

```
GET  /live-now/api/status   → settings, who is live now, when it last checked, and any error
POST /live-now/api/config   → merge and save any of enabled, channels, interval, feed, label, template, skip_self
POST /live-now/api/check    → check Twitch now
```

```
curl -X POST http://localhost:4747/live-now/api/config -H "Content-Type: application/json" -d "{\"channels\":[\"somestreamer\",\"anotherone\"]}"
```
