const crypto = require('node:crypto');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { ROOT, buildRuntimeEnv } = require('./runtime-env.cjs');

const READINESS = Object.freeze({ backendTimeoutMs: 5000, frontendTimeoutMs: 30000, totalTimeoutMs: 120000 });
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const frontendUrl = env => `http://127.0.0.1:${env.SCRIPT_TOOLBOX_FRONTEND_PORT}`;
const rootFingerprint = root => crypto.createHash('sha256').update(path.normalize(root).toLowerCase(), 'utf8').digest('hex');

async function backendReady(env, { fetchImpl = globalThis.fetch, timeoutMs = READINESS.backendTimeoutMs, root = ROOT } = {}) {
  try {
    const response = await fetchImpl(`http://127.0.0.1:${env.SCRIPT_TOOLBOX_BACKEND_PORT}/health`, { signal: AbortSignal.timeout(timeoutMs) });
    if (!response.ok) return false;
    const value = await response.json();
    if (value.application !== 'script-toolbox') return false;
    if (typeof value.project_root_hash === 'string') {
      return value.project_root_hash.toLowerCase() === rootFingerprint(root);
    }
    return typeof value.project_root === 'string' && value.project_root.toLowerCase() === root.toLowerCase();
  } catch { return false; }
}

async function waitForReady(env = buildRuntimeEnv(), {
  fetchImpl = globalThis.fetch, now = Date.now, sleep = pause, onPending = () => {},
  totalTimeoutMs = READINESS.totalTimeoutMs, root = ROOT,
} = {}) {
  const deadline = now() + totalTimeoutMs;
  let delay = 250;
  while (now() < deadline) {
    onPending();
    if (await backendReady(env, { fetchImpl, root, timeoutMs: Math.min(READINESS.backendTimeoutMs, deadline - now()) })) {
      const remaining = deadline - now();
      if (remaining <= 0) break;
      try {
        // One cold Next compilation may legitimately take more than 3–5 seconds.
        const response = await fetchImpl(frontendUrl(env), { signal: AbortSignal.timeout(Math.min(READINESS.frontendTimeoutMs, remaining)) });
        if (response.ok && now() < deadline) return frontendUrl(env);
      } catch { /* Still compiling; retry only within the shared total budget. */ }
    }
    onPending();
    const remaining = deadline - now();
    if (remaining <= 0) break;
    await sleep(Math.min(delay, remaining));
    delay = Math.min(delay * 2, 2000);
  }
  throw new Error('Script Toolbox did not become ready within 120 seconds. See runtime/logs.');
}

function openBrowser(env = buildRuntimeEnv(), { spawnImpl = spawn, platform = process.platform } = {}) {
  if (env.SCRIPT_TOOLBOX_OPEN_BROWSER === '0') return;
  const command = platform === 'win32' ? 'explorer.exe' : platform === 'darwin' ? 'open' : 'xdg-open';
  const child = spawnImpl(command, [frontendUrl(env)], { detached: true, stdio: 'ignore', windowsHide: true });
  child.on('error', error => console.error(error.message));
  child.unref();
}

async function ready() {
  const env = buildRuntimeEnv();
  const url = await waitForReady(env);
  console.log(`Script Toolbox is ready: ${url}`);
  openBrowser(env);
}

module.exports = { READINESS, backendReady, waitForReady, openBrowser, frontendUrl };
if (require.main === module) ready().catch(error => { console.error(error.message); process.exitCode = 1; });
