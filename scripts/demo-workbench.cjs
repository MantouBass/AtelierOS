// A separate local instance with fake HTTP providers and its own user data.
const path = require('node:path');
const fs = require('node:fs');
const {spawnSync} = require('node:child_process');
const {ROOT} = require('./runtime-env.cjs');
const root = path.join(ROOT, 'work', 'creation-demo');
Object.assign(process.env, {
  SCRIPT_TOOLBOX_DEMO: '1', NEXT_PUBLIC_SCRIPT_TOOLBOX_DEMO: '1',
  SCRIPT_TOOLBOX_DATA_DIR: path.join(root, 'runtime'),
  SCRIPT_TOOLBOX_BACKEND_CWD: path.join(root, 'project'),
  SCRIPT_TOOLBOX_BACKEND_PORT: '17661', SCRIPT_TOOLBOX_FRONTEND_PORT: '3078',
  SCRIPT_TOOLBOX_MOCK_PORT: '17659', SCRIPT_TOOLBOX_NEXT_DIST_DIR: '.next-demo',
  PYTHONUTF8: '1', PYTHONPATH: ROOT,
});
if ((process.argv[2] || 'start') === 'start') {
  fs.mkdirSync(process.env.SCRIPT_TOOLBOX_BACKEND_CWD, {recursive: true});
  const result = spawnSync(path.join(ROOT, '.venv', 'Scripts', 'python.exe'), [path.join(ROOT, 'scripts/seed-creation-demo.py')], {cwd: ROOT, env: process.env, stdio: 'inherit', windowsHide: true});
  if (result.status !== 0) process.exit(result.status || 1);
}
require('./workbench.cjs');
