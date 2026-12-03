// Prints the bookmark address (javascript:...) built from bookmarklet.js.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

export function buildBookmarklet() {
  const src = readFileSync(new URL("./bookmarklet.js", import.meta.url), "utf8");
  const code = src
    .split("\n")
    .filter((line) => !line.trim().startsWith("//"))
    .map((line) => line.trim())
    .join(" ")
    .replace(/\s+/g, " ")
    .trim();
  if (code.includes("%")) throw new Error("'%' would be decoded by the browser");
  return "javascript:" + code;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === resolve(process.argv[1])) {
  console.log(buildBookmarklet());
}
