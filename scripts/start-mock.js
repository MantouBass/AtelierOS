const path = require('node:path');
const {spawn} = require('node:child_process');
const {ROOT, buildRuntimeEnv} = require('./runtime-env.cjs');
const env = buildRuntimeEnv();
if (env.SCRIPT_TOOLBOX_DEMO !== '1') throw new Error('Mock server is for the isolated simulation only');
const child = spawn(path.join(ROOT, '.venv', 'Scripts', 'python.exe'), [path.join(ROOT, 'scripts/mock-creation-server.py'), '--port', env.SCRIPT_TOOLBOX_MOCK_PORT], {cwd: ROOT, env, stdio: 'inherit', windowsHide: true});
child.on('error', error => {console.error(error.message); process.exitCode = 1;});
child.on('exit', code => process.exit(code ?? 1));
