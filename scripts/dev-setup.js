// Startup validates dependencies. Installation/model downloads are explicit operations.
const fs = require('node:fs');
const path = require('node:path');
const { ROOT, buildRuntimeEnv } = require('./runtime-env.cjs');
const env = buildRuntimeEnv();
const python = path.join(ROOT, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const required = [python, path.join(ROOT, 'node_modules/concurrently'), path.join(ROOT, 'frontend/node_modules/next')];
if (required.some(file => !fs.existsSync(file))) {
  console.error('Script Toolbox dependencies are missing. See README.md for setup instructions.');
  process.exitCode = 1;
} else {
  fs.mkdirSync(path.join(env.SCRIPT_TOOLBOX_DATA_DIR, 'logs'), { recursive: true });
  fs.mkdirSync(path.join(env.SCRIPT_TOOLBOX_DATA_DIR, 'temp'), { recursive: true });
  console.log('Script Toolbox: independent runtime ready; automatic model downloads are disabled.');
}
