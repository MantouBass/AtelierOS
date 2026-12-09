const { test } = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { ROOT, buildRuntimeEnv } = require('../scripts/runtime-env.cjs');

test('inherited LumenX profile and ports cannot select the original application', () => {
  const env = buildRuntimeEnv({ LUMENX_DATA_DIR: 'C:/original-profile', LUMENX_LOG_DIR: 'C:/original-logs', PORT: '3008', NEXT_PUBLIC_API_URL: 'http://localhost:17177' });
  assert.equal(env.SCRIPT_TOOLBOX_DATA_DIR, path.join(ROOT, 'runtime'));
  assert.equal(env.LUMENX_DATA_DIR, env.SCRIPT_TOOLBOX_DATA_DIR);
  assert.equal(env.LUMENX_LOG_DIR, path.join(ROOT, 'runtime/logs'));
  assert.equal(env.NEXT_PUBLIC_API_URL, 'http://127.0.0.1:17651');
  assert.equal(env.PORT, '3068');
  assert.equal(env.TEMP, path.join(ROOT, 'runtime/temp'));
  assert.equal(env.SCRIPT_TOOLBOX_PRELOAD_DEMUCS, 'false');
});
test('explicit isolated instances receive consistent frontend and backend ports', () => {
  const env = buildRuntimeEnv({ SCRIPT_TOOLBOX_DATA_DIR: path.join(ROOT, 'work/独立测试'), SCRIPT_TOOLBOX_BACKEND_PORT: '18651', SCRIPT_TOOLBOX_FRONTEND_PORT: '4068' });
  assert.equal(env.PORT, '4068');
  assert.equal(env.NEXT_PUBLIC_API_URL, 'http://127.0.0.1:18651');
  assert.equal(env.SCRIPT_TOOLBOX_DATA_DIR, path.join(ROOT, 'work/独立测试'));
});
test('invalid or colliding ports fail before launching services', () => {
  assert.throws(() => buildRuntimeEnv({ SCRIPT_TOOLBOX_BACKEND_PORT: 'not-a-port' }));
  assert.throws(() => buildRuntimeEnv({ SCRIPT_TOOLBOX_BACKEND_PORT: '80' }));
  assert.throws(() => buildRuntimeEnv({ SCRIPT_TOOLBOX_BACKEND_PORT: '3068' }));
});
