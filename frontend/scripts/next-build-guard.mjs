import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';

function defaultIsAlive(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

function normalize(value) {
  const resolved = path.resolve(value);
  return process.platform === 'win32' ? resolved.toLowerCase() : resolved;
}

/**
 * @param {{sessionFile?: string, projectRoot?: string, isAlive?: (pid: number) => boolean}} [options]
 */
export function readLiveWorkbenchSession({ sessionFile, projectRoot, isAlive = defaultIsAlive } = {}) {
  if (!sessionFile || !existsSync(sessionFile)) return null;

  let record;
  try {
    record = JSON.parse(readFileSync(sessionFile, 'utf8'));
  } catch {
    return null;
  }

  if (!record || !Number.isInteger(record.pid) || record.pid <= 0) return null;
  if (!record.projectRoot || normalize(record.projectRoot) !== normalize(projectRoot)) return null;
  if (!isAlive(record.pid)) return null;

  return record;
}

/**
 * @param {{sessionFile?: string, projectRoot?: string, isAlive?: (pid: number) => boolean}} [options]
 */
export function assertNoLiveWorkbench(options = {}) {
  const record = readLiveWorkbenchSession(options);
  if (!record) return;

  const port = record.frontendPort ? ` on port ${record.frontendPort}` : '';
  throw new Error(
    `Script Toolbox is running${port}. A production build replaces frontend/.next and breaks the live dev server. ` +
      'Stop the app first, or set SCRIPT_TOOLBOX_NEXT_DIST_DIR to an isolated output directory.',
  );
}
