// Copies the asfyn.dk refresh token to the clipboard, for Home Assistant.
// Click it while logged in on www.asfyn.dk. It reads only the
// sso_refresh_token cookie that the asfyn.dk website stores for itself, and
// sends nothing anywhere: the token only goes to your clipboard.
// Build the bookmark address with: node tools/bookmarklet/build.mjs
(() => {
  if (location.hostname !== "www.asfyn.dk") {
    alert("Open www.asfyn.dk, log in with MitID, and click this bookmark again.");
    return;
  }
  const match = document.cookie.match(/(?:^|;\s*)sso_refresh_token=([^;]+)/);
  if (!match || !match[1]) {
    alert("You are not logged in at asfyn.dk. Log in with MitID, then click this bookmark again.");
    return;
  }
  const token = decodeURIComponent(match[1]).replace(/^"|"$/g, "");
  const done = () =>
    alert("Refresh token copied. Paste it into Home Assistant now: it works only once, and asfyn.dk may use it up if you wait.");
  const manual = () =>
    prompt("Copy this refresh token (Cmd+C / Ctrl+C) and paste it into Home Assistant now:", token);
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(token).then(done, manual);
  } else {
    manual();
  }
})();
