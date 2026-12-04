# asfyn.dk district heating for Home Assistant

A custom integration that reads your district heating meter from the asfyn.dk
self-service portal and keeps the login alive.

It provides:

- **Long-term statistics** for heat energy (GJ) and heating water volume (m³),
  one value per day, placed on the day they belong to. Use these in the Energy
  dashboard.
- **Sensors** for the latest day, the month so far, the date of the latest
  reading, and the average, lowest and highest day over the last 30 days.

Readings arrive about a day late, and the portal has no hourly data.

## Installing

Copy `custom_components/asfyn` into the `custom_components` folder of your Home
Assistant configuration and restart Home Assistant. Then go to **Settings →
Devices & services → Add integration → asfyn.dk district heating**.

## Set it up once (recommended for a non-technical user)

The login renews itself every 2.5 hours, so once it's connected it **stays**
connected — the person whose heating this is never has to log in again. The
easiest way to get there is for someone more comfortable with computers to do
the one-time connection:

1. **She logs in once** at <https://www.asfyn.dk> with MitID — the one familiar
   step. asfyn keeps her logged in for days, so this doesn't have to line up
   with anything else.
2. **A helper connects it**, any time while that session is still alive, in
   person or over a screen-share / remote-desktop: on her still-logged-in
   asfyn.dk, click the **asfyn token** bookmark (below), then in her Home
   Assistant go to **Settings → Devices & services → Add integration →
   asfyn.dk district heating → Paste from asfyn**, paste, and submit.
3. **Done, permanently.** If Home Assistant is ever offline long enough that the
   login lapses, it shows a *reconnect* notice — the helper just repeats step 2.

The login belongs to whoever signed in at asfyn.dk, so the MitID login in step 1
must be **her** account, not the helper's.

## Logging in

The two ways to hand Home Assistant the login are below. For a non-technical
user, follow "Set it up once" above and use the bookmark.

### Recommended: the copy-token bookmark

A one-click bookmark copies your asfyn login — the refresh token, and your
customer number when the page knows it — so Home Assistant setup is just one
paste, with nothing else to type. The friendliest way to set it up is the
**picture guide** in [`install.html`](install.html): open it in your browser
and drag the button onto your bookmarks bar.
(Published copy, once GitHub Pages is on:
<https://sorenmichaelsen.github.io/asfyn-homeassistant/install.html>.)

The script runs only on www.asfyn.dk, reads only your asfyn login
(the `sso_refresh_token` cookie and the saved `vuex` state), and sends nothing
anywhere: the result only goes to your clipboard. Its source is in
[`tools/bookmarklet/bookmarklet.js`](tools/bookmarklet/bookmarklet.js).

**Create the bookmark once:**

1. Show the bookmarks bar (Cmd+Shift+B on Mac, Ctrl+Shift+B on Windows).
2. Right-click the bookmarks bar and choose **Add page…** (Brave/Chrome/Edge)
   or **Add Bookmark…** (Firefox). In Safari, bookmark any page and then
   **Edit Address** on it.
3. Name it `asfyn token`, and paste this whole line as the URL/address:

```text
javascript:(() => { if (location.hostname !== "www.asfyn.dk") { alert("Open www.asfyn.dk, log in with MitID, and click this bookmark again."); return; } const cookie = (name) => { const m = document.cookie.match(new RegExp("(?:^|;\\s*)" + name + "=([^;]+)")); return m ? m[1] : ""; }; const rawToken = cookie("sso_refresh_token"); if (!rawToken) { alert("You are not logged in at asfyn.dk. Log in with MitID, then click this bookmark again."); return; } const token = decodeURIComponent(rawToken).replace(/^"|"$/g, ""); let customer = ""; try { const state = decodeURIComponent(cookie("energifyn-selfservice-state")); const m = state.match(/"profile":"?(\d{4,})"?/); if (m) customer = m[1]; } catch (e) { } const payload = customer ? customer + "|" + token : token; const ok = customer ? "Copied your asfyn login. Paste it into Home Assistant now: it works only once." : "Copied your token. Paste it into Home Assistant now (it will ask for your customer number)."; const manual = () => prompt("Copy this (Cmd+C / Ctrl+C) and paste it into Home Assistant now:", payload); if (navigator.clipboard && navigator.clipboard.writeText) { navigator.clipboard.writeText(payload).then(() => alert(ok), manual); } else { manual(); } })();
```

**Then, each time you need a login:**

1. Open <https://www.asfyn.dk> and log in with MitID.
2. Click the **asfyn token** bookmark. It says *Copied*. (If the browser blocks
   the clipboard, a box appears: press Cmd+C / Ctrl+C.)
3. In Home Assistant, choose **Paste from asfyn**, paste, and submit. Usually
   there's nothing else to fill in; if it asks for a customer number, that's on
   your bill and in the portal.

Do step 3 right away. Each login works once, so whoever uses it first wins: if
the asfyn.dk website renews its own login before Home Assistant does, the copied
one is spent and you just click the bookmark again. Afterwards the asfyn.dk
website itself may log you out, because Home Assistant now holds the login.
Logging in there again doesn't affect Home Assistant.

### Alternative: log in with MitID through Home Assistant

1. Click **Open the MitID login** in the setup screen and log in.
2. You land on an asfyn.dk page, which doesn't recognise a login started by
   Home Assistant. It immediately starts its own login and moves on to a
   second address. That second address **can't** be used.
3. Open your browser history (Cmd+Y on Mac, Ctrl+H on Windows). Find the two
   most recent `www.asfyn.dk/select-customer/?code=…` entries and copy the
   **older** one (the lower of the two). Its `state=` starts with `ha-`.
4. Paste it into Home Assistant within 5 minutes, together with your customer
   number.

The login link carries a one-time security code (PKCE) that only your Home
Assistant knows, so the address you paste is useless to anyone else, and each
link works only once.

### Client secret

The login server authenticates the asfyn app with a client secret, and rejects
token requests without it (`invalid_client`). That value isn't really private —
it's published in the asfyn.dk web app every visitor downloads — so the
integration bundles it, and there's no field to fill in. If asfyn ever changes
it, setup will say *the login server rejected the app*, and the bundled value in
`custom_components/asfyn/api.py` needs updating.

## Staying logged in

The integration renews the login every 2.5 hours and stores the new refresh
token it gets back (each one works only once). As long as Home Assistant keeps
running, the login stays alive on its own and you should never have to log in
again. If it ever does lapse, Home Assistant shows a **Re-authenticate** notice:
log in at asfyn.dk, click the bookmark, and paste it.

If you have several addresses, setup asks which one has the heat meter.

## Energy dashboard

Go to **Settings → Dashboards → Energy**. Under **Gas consumption** (which also
accepts heat energy), add the statistic *Heat energy &lt;installation&gt;*. The
history fills in as soon as the first import finishes.

## Testing outside Home Assistant

```bash
pip install aiohttp
python3 tools/try_api.py <customer number> --twice
```

The script renews the login twice, lists your addresses and meters, and prints
this month's readings. It saves the newest refresh token to
`tools/refresh_token.txt`. Use that one for Home Assistant afterwards, because
the token you pasted has been used up.

## Automated tests

The tests run the integration inside a real Home Assistant (tested with
2026.10.4) against a fake asfyn.dk API:

```bash
pip install pytest-homeassistant-custom-component
python -m pytest
node tools/bookmarklet/test.mjs
```
