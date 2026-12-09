const { spawn } = require('node:child_process');
const path = require('node:path');
const { ROOT, buildRuntimeEnv } = require('./runtime-env.cjs');
const env = buildRuntimeEnv();
const frontend = spawn(process.execPath, [
  path.join(ROOT, 'frontend/scripts/run-next-dev.mjs'), '--hostname', '127.0.0.1',
], { cwd: path.join(ROOT, 'frontend'), stdio: 'inherit', env, windowsHide: true });
frontend.on('error', error => { console.error(error.message); process.exitCode = 1; });
frontend.on('exit', code => process.exit(code ?? 1));
