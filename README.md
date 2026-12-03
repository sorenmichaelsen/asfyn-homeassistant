# asfyn.dk district heating for Home Assistant

A custom integration that reads your district heating meter from the asfyn.dk
self-service portal and keeps the login alive.

It provides:

- **Long-term statistics** for heat energy (GJ) and heating water volume (m³),
  one value per day, placed on the day they belong to. Use these in the Energy
  dashboard.
- **Sensors** for the latest day, the month so far, and the date of the latest
  reading.

Readings arrive about a day late, and the portal has no hourly data.

## Installing

Copy `custom_components/asfyn` into the `custom_components` folder of your Home
Assistant configuration and restart Home Assistant. Then go to **Settings →
Devices & services → Add integration → asfyn.dk district heating**.

## Logging in

Setup offers two ways in. The bookmark is the easiest.

### Recommended: the copy-token bookmark

The asfyn.dk website keeps your login in a cookie called `sso_refresh_token`.
A bookmark with a small script (a "bookmarklet") copies it to your clipboard
in one click. The script runs only on www.asfyn.dk, reads only that cookie,
and sends nothing anywhere: the token only goes to your clipboard. Its source
is in [`tools/bookmarklet/bookmarklet.js`](tools/bookmarklet/bookmarklet.js).

**Create the bookmark once:**

1. Show the bookmarks bar (Cmd+Shift+B on Mac, Ctrl+Shift+B on Windows).
2. Right-click the bookmarks bar and choose **Add page…** (Brave/Chrome/Edge)
   or **Add Bookmark…** (Firefox). In Safari, bookmark any page and then
   **Edit Address** on it.
3. Name it `asfyn token`, and paste this whole line as the URL/address:

```text
javascript:(() => { if (location.hostname !== "www.asfyn.dk") { alert("Open www.asfyn.dk, log in with MitID, and click this bookmark again."); return; } const match = document.cookie.match(/(?:^|;\s*)sso_refresh_token=([^;]+)/); if (!match || !match[1]) { alert("You are not logged in at asfyn.dk. Log in with MitID, then click this bookmark again."); return; } const token = decodeURIComponent(match[1]).replace(/^"|"$/g, ""); const done = () => alert("Refresh token copied. Paste it into Home Assistant now: it works only once, and asfyn.dk may use it up if you wait."); const manual = () => prompt("Copy this refresh token (Cmd+C / Ctrl+C) and paste it into Home Assistant now:", token); if (navigator.clipboard && navigator.clipboard.writeText) { navigator.clipboard.writeText(token).then(done, manual); } else { manual(); } })();
```

**Then, each time you need a token:**

1. Open <https://www.asfyn.dk> and log in with MitID.
2. Click the **asfyn token** bookmark. It says *Refresh token copied*. (If
   the browser blocks the clipboard, a box with the token appears: press
   Cmd+C / Ctrl+C.)
3. In Home Assistant, choose **Paste a refresh token**, paste it, and enter
   your customer number (kundenummer), which is on your bill and in the portal.

Do step 3 right away. Each token works once, so whoever uses it first wins:
if the asfyn.dk website renews its own login before Home Assistant does, the
copied token is spent and you just click the bookmark again. Afterwards the
asfyn.dk website itself may log you out, because Home Assistant now holds the
login. Logging in there again doesn't affect Home Assistant.

You can also copy the cookie by hand: developer tools (Cmd+Option+I) →
**Application → Cookies → https://www.asfyn.dk** → `sso_refresh_token`.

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

The asfyn.dk website sends a "client secret" with its own token requests. It
isn't yet known whether the login server requires it from other clients. If
setup says *the login server rejected the app*, it does; the field for it is
left empty by default and this integration doesn't ship one.

## Staying logged in

Every 3 hours the integration renews the login and stores the new refresh token
it gets back (each one works only once). The login server will probably still
require a new MitID login now and then (the portal's own cookie lasts 30
days). When that happens, Home Assistant shows a **Re-authenticate** notice:
log in at asfyn.dk, click the bookmark, and paste the new token.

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
