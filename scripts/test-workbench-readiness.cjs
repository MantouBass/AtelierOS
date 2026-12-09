'use strict';

const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const path = require('node:path');
const { waitForReady, backendReady } = require('./open-browser.js');
const workbench = require('./workbench.cjs');
const { ROOT, buildRuntimeEnv } = require('./runtime-env.cjs');

async function run() {
  const env = buildRuntimeEnv();

  // 1. backendReady rejects mismatched project_root and accepts matching script-toolbox
  const wrongOk = await backendReady(env, {
    root: ROOT,
    fetchImpl: async () => ({
      ok: true,
      json: async () => ({ application: 'script-toolbox', project_root: 'X:\\unrelated' }),
    }),
  });
  assert.equal(wrongOk, false);

  const rightOk = await backendReady(env, {
    root: ROOT,
    fetchImpl: async () => ({
      ok: true,
      json: async () => ({ application: 'script-toolbox', project_root: ROOT }),
    }),
  });
  assert.equal(rightOk, true);

  const rootHash = crypto.createHash('sha256').update(path.normalize(ROOT).toLowerCase(), 'utf8').digest('hex');
  const wrongHashOk = await backendReady(env, {
    root: ROOT,
    fetchImpl: async () => ({
      ok: true,
      json: async () => ({ application: 'script-toolbox', project_root_hash: '0'.repeat(64) }),
    }),
  });
  assert.equal(wrongHashOk, false);

  const rightHashOk = await backendReady(env, {
    root: ROOT,
    fetchImpl: async () => ({
      ok: true,
      json: async () => ({ application: 'script-toolbox', project_root_hash: rootHash }),
    }),
  });
  assert.equal(rightHashOk, true);

  // 2. waitForReady tolerates slow/retried frontend cold compilation and succeeds
  let frontendCalls = 0;
  let clock = 0;
  const url = await waitForReady(env, {
    root: ROOT,
    now: () => clock,
    sleep: async (ms) => { clock += ms; },
    totalTimeoutMs: 60000,
    fetchImpl: async (target) => {
      if (String(target).endsWith('/health')) {
        return { ok: true, json: async () => ({ application: 'script-toolbox', project_root: ROOT }) };
      }
      frontendCalls += 1;
      if (frontendCalls < 3) throw new Error('compiling');
      return { ok: true };
    },
  });
  assert.equal(url, `http://127.0.0.1:${env.SCRIPT_TOOLBOX_FRONTEND_PORT}`);
  assert.equal(frontendCalls, 3);

  // 3. Re-running start on an already-live session calls wait + openBrowser without setup()
  let waitCalled = 0;
  let openCalled = 0;
  let setupCalled = 0;
  await workbench.main('start', {
    readSession: () => ({
      pid: 99999,
      backendPort: env.SCRIPT_TOOLBOX_BACKEND_PORT,
      frontendPort: env.SCRIPT_TOOLBOX_FRONTEND_PORT,
    }),
    isAlive: () => true,
    wait: async () => { waitCalled += 1; },
    open: () => { openCalled += 1; },
    setup: () => { setupCalled += 1; },
  });
  assert.equal(waitCalled, 1);
  assert.equal(openCalled, 1);
  assert.equal(setupCalled, 0);

  console.log('ALL WORKBENCH READINESS TESTS PASSED');
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
