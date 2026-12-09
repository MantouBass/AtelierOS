const path = require('node:path');
const ROOT = path.resolve(__dirname, '..');
const BACKEND_PORT = 17651;
const FRONTEND_PORT = 3068;
function port(value, fallback) {
  const parsed = Number(value || fallback);
  if (!Number.isInteger(parsed) || parsed < 1024 || parsed > 65535) throw new Error('Invalid workbench port');
  return String(parsed);
}
function buildRuntimeEnv(base = process.env) {
  const data = path.resolve(base.SCRIPT_TOOLBOX_DATA_DIR || path.join(ROOT, 'runtime'));
  const backend = port(base.SCRIPT_TOOLBOX_BACKEND_PORT, BACKEND_PORT);
  const frontend = port(base.SCRIPT_TOOLBOX_FRONTEND_PORT, FRONTEND_PORT);
  if (backend === frontend) throw new Error('Frontend and backend need different ports');
  return { ...base,
    SCRIPT_TOOLBOX_DATA_DIR: data, LUMENX_DATA_DIR: data, LUMENX_LOG_DIR: path.join(data, 'logs'),
    SCRIPT_TOOLBOX_BACKEND_PORT: backend, SCRIPT_TOOLBOX_FRONTEND_PORT: frontend,
    SCRIPT_TOOLBOX_PRELOAD_DEMUCS: 'false',
    NEXT_PUBLIC_BACKEND_PORT: backend, NEXT_PUBLIC_API_URL: `http://127.0.0.1:${backend}`,
    NEXT_TELEMETRY_DISABLED: '1', CI: '1', PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8',
    TEMP: path.join(data, 'temp'), TMP: path.join(data, 'temp'), TMPDIR: path.join(data, 'temp'),
    PORT: frontend, NO_PROXY: 'localhost,127.0.0.1', no_proxy: 'localhost,127.0.0.1',
  };
}
module.exports = { ROOT, BACKEND_PORT, FRONTEND_PORT, buildRuntimeEnv };
