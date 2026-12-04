// Copies your asfyn.dk login for Home Assistant: the refresh token, and your
// customer number when the page knows it. Click it while logged in on
// www.asfyn.dk. It reads only the asfyn.dk cookies that hold your own login
// (sso_refresh_token and the selected customer), and sends nothing anywhere:
// the result only goes to your clipboard.
// Build the bookmark address with: node tools/bookmarklet/build.mjs
(() => {
  if (location.hostname !== "www.asfyn.dk") {
    alert("Open www.asfyn.dk, log in with MitID, and click this bookmark again.");
    return;
  }
  const cookie = (name) => {
    const m = document.cookie.match(new RegExp("(?:^|;\\s*)" + name + "=([^;]+)"));
    return m ? m[1] : "";
  };
  const rawToken = cookie("sso_refresh_token");
  if (!rawToken) {
    alert("You are not logged in at asfyn.dk. Log in with MitID, then click this bookmark again.");
    return;
  }
  const token = decodeURIComponent(rawToken).replace(/^"|"$/g, "");
  let customer = "";
  try {
    const state = decodeURIComponent(cookie("energifyn-selfservice-state"));
    const m = state.match(/"profile":"?(\d{4,})"?/);
    if (m) customer = m[1];
  } catch (e) {
    // ignore: fall back to copying just the token
  }
  const payload = customer ? customer + "|" + token : token;
  const ok = customer
    ? "Copied your asfyn login. Paste it into Home Assistant now: it works only once."
    : "Copied your token. Paste it into Home Assistant now (it will ask for your customer number).";
  const manual = () =>
    prompt("Copy this (Cmd+C / Ctrl+C) and paste it into Home Assistant now:", payload);
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(payload).then(() => alert(ok), manual);
  } else {
    manual();
  }
})();
