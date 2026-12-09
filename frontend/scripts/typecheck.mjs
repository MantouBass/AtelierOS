import { spawnSync } from "node:child_process";
import path from "node:path";

process.env.NEXT_TELEMETRY_DISABLED = "1";
process.env.CI = "1";

const tscEntry = path.resolve("node_modules", "typescript", "bin", "tsc");

function runNodeCli(entry, args) {
  const result = spawnSync(process.execPath, [entry, ...args], {
    stdio: "inherit",
  });

  if (typeof result.status === "number") {
    return result.status;
  }
  return 1;
}

// Type checking must not implicitly build, overwrite caches, or start services.
process.exit(runNodeCli(tscEntry, ["--noEmit", "--incremental", "false"]));
