import { spawnSync } from "node:child_process";
import path from "node:path";
import {mkdirSync, mkdtempSync} from "node:fs";

// Keep Vite's transforms and worker temporary files out of app data and the
// shared OS temp directory. Each invocation gets an independent directory.
const workRoot = path.resolve("..", "work", "frontend-tests");
mkdirSync(workRoot, {recursive: true});
const runRoot = mkdtempSync(path.join(workRoot, "run-"));
const tempRoot = path.join(runRoot, "tmp");
mkdirSync(tempRoot);

const rawArgs = process.argv.slice(2);
const filteredArgs = rawArgs.filter((arg) => arg !== "--runInBand");

const hasVitestMode = filteredArgs.some((arg) =>
  arg === "run" || arg === "watch" || arg === "related",
);

const vitestEntry = path.resolve("node_modules", "vitest", "vitest.mjs");
const args = [vitestEntry];
if (!filteredArgs.some((arg) => arg.startsWith("--configLoader"))) {
  // Vite's bundled-config loader renames files under node_modules; Windows
  // scanners can hold those files open. The runner loads the same config in
  // memory and leaves node_modules untouched.
  args.push("--configLoader", "runner");
}
if (!hasVitestMode) {
  args.push("run");
}
args.push(...filteredArgs);

const result = spawnSync(process.execPath, args, {
  stdio: "inherit",
  env: {...process.env, TEMP: tempRoot, TMP: tempRoot,
    SCRIPT_TOOLBOX_VITE_CACHE_DIR: path.join(runRoot, "vite-cache")},
});

if (typeof result.status === "number") {
  process.exit(result.status);
}
process.exit(1);
