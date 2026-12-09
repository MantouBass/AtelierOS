const { spawn } = require('node:child_process');
const path = require('node:path');
const { ROOT, buildRuntimeEnv } = require('./runtime-env.cjs');
const env = buildRuntimeEnv();
const workingDirectory = path.resolve(env.SCRIPT_TOOLBOX_BACKEND_CWD || ROOT);
const relative = path.relative(ROOT, workingDirectory);
if (relative.startsWith('..') || path.isAbsolute(relative)) throw new Error('Backend data must stay inside this project');
const python = path.join(ROOT, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const backend = spawn(python, [
  '-m', 'uvicorn', 'src.apps.comic_gen.api:app',
  ...(env.SCRIPT_TOOLBOX_DEMO === '1' ? [] : ['--reload', '--reload-dir', path.join(ROOT, 'src')]),
  '--port', env.SCRIPT_TOOLBOX_BACKEND_PORT, '--host', '127.0.0.1',
], { cwd: workingDirectory, stdio: 'inherit', env, windowsHide: true });
backend.on('error', error => { console.error(error.message); process.exitCode = 1; });
backend.on('exit', code => process.exit(code ?? 1));
