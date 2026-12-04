// Runs the built bookmarklet against fake pages: node tools/bookmarklet/test.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { buildBookmarklet } from "./build.mjs";

const bookmark = buildBookmarklet();
const code = decodeURIComponent(bookmark.slice("javascript:".length));

async function run({ host = "www.asfyn.dk", cookie = "", clipboard = "ok" } = {}) {
  const seen = { alerts: [], prompts: [], copied: null };
  const navigator = {};
  if (clipboard !== "missing") {
    navigator.clipboard = {
      writeText: (text) => {
        if (clipboard === "blocked") return Promise.reject(new Error("NotAllowedError"));
        seen.copied = text;
        return Promise.resolve();
      },
    };
  }
  vm.runInNewContext(code, {
    location: { hostname: host },
    document: { cookie },
    navigator,
    alert: (m) => seen.alerts.push(m),
    prompt: (m, v) => seen.prompts.push([m, v]),
    decodeURIComponent,
  });
  await new Promise((r) => setTimeout(r, 0));
  return seen;
}

const TOKEN = "2B5F0C1D9E8A7B6C5D4E3F2A1B0C9D8E7F6A5B4C3D2E1F0A9B8C7D6E5F4A3B2C";
let r;

r = await run({ host: "accounts.forsyningslogin.dk", cookie: `sso_refresh_token=${TOKEN}` });
assert.equal(r.copied, null);
assert.match(r.alerts[0], /Open www\.asfyn\.dk/);

r = await run({ cookie: "sso_access_token=abc; other=1" });
assert.equal(r.copied, null);
assert.match(r.alerts[0], /not logged in/);

r = await run({ cookie: `umb_refresh_token=x; sso_access_token=eyJ.a.b; sso_refresh_token=${TOKEN}; foo=bar` });
assert.equal(r.copied, TOKEN);
assert.match(r.alerts[0], /copied your token/i);

r = await run({ cookie: `xsso_refresh_token=nope; sso_refresh_token=%22${TOKEN}%22` });
assert.equal(r.copied, TOKEN, "decodes and unquotes, ignores look-alike names");

r = await run({ cookie: `sso_refresh_token=${TOKEN}`, clipboard: "blocked" });
assert.equal(r.copied, null);
assert.equal(r.prompts[0][1], TOKEN, "falls back to a prompt to copy by hand");

r = await run({ cookie: `sso_refresh_token=${TOKEN}`, clipboard: "missing" });
assert.equal(r.prompts[0][1], TOKEN);

// Customer number read from the energifyn-selfservice-state cookie (URL-encoded
// JSON, as the real site stores it) -> combined "<customer>|<token>".
const stateCookie =
  "energifyn-selfservice-state=" +
  encodeURIComponent(JSON.stringify({ selfService: { selection: { profile: "12345678", ins: 1 } } }));
r = await run({ cookie: `sso_refresh_token=${TOKEN}; ${stateCookie}` });
assert.equal(r.copied, `12345678|${TOKEN}`, "copies customer and token together");
assert.match(r.alerts[0], /asfyn login/);

// No customer cookie -> token only, no crash.
r = await run({ cookie: `sso_refresh_token=${TOKEN}` });
assert.equal(r.copied, TOKEN);

// Malformed customer cookie -> token only.
r = await run({ cookie: `sso_refresh_token=${TOKEN}; energifyn-selfservice-state=not%20json` });
assert.equal(r.copied, TOKEN);

for (const rel of ["../../README.md", "../../install.html"]) {
  const text = readFileSync(new URL(rel, import.meta.url), "utf8");
  const needle = rel.endsWith(".html") ? bookmark.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;") : bookmark;
  assert.ok(text.includes(needle), `${rel} is out of date: rebuild the bookmarklet and update it`);
}

console.log("bookmarklet: all checks passed");
