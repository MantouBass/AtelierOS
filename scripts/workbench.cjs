// Local development launcher. Stop requests target a session ID, never an unrelated PID.
const fs = require('node:fs');
const path = require('node:path');
const net = require('node:net');
const { spawn, spawnSync } = require('node:child_process');
const { randomUUID } = require('node:crypto');
const { ROOT, buildRuntimeEnv } = require('./runtime-env.cjs');
const { backendReady, waitForReady, openBrowser, frontendUrl } = require('./open-browser.js');
const env = buildRuntimeEnv();
const data = env.SCRIPT_TOOLBOX_DATA_DIR;
const sessionFile = path.join(data, 'workbench-session.json');
const stopFile = path.join(data, 'workbench-stop.json');
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
if (process.argv[2] === 'serve') {
  const {createBoundedWriter} = require('./bounded-log.cjs');
  const fallback=process.stderr.write.bind(process.stderr);
  try { fs.mkdirSync(path.join(data, 'logs'), {recursive: true}); }
  catch { fallback('Log directory unavailable; application continues.\n'); }
  for (const [stream, name] of [[process.stdout, 'stdout'], [process.stderr, 'stderr']]) {
    const write = createBoundedWriter(path.join(data, `logs/workbench.${name}.log`),5*1024*1024,3,()=>fallback('Log write failed; application continues.\n'));
    stream.write = (chunk, encoding, callback) => {
      write(chunk); const done = typeof encoding === 'function' ? encoding : callback;
      if (done) done(); return true;
    };
  }
}
function session() {
  try {
    const value = JSON.parse(fs.readFileSync(sessionFile, 'utf8'));
    if (value.projectRoot !== ROOT) throw new Error('Session belongs to another project');
    return value;
  } catch (error) { if (error.code === 'ENOENT') return null; throw error; }
}
function alive(pid) {
  if (!Number.isSafeInteger(pid) || pid <= 0) throw new Error('Invalid workbench session PID; session retained for inspection.');
  try { process.kill(pid, 0); return true; }
  catch (error) {
    if (error.code === 'ESRCH') return false;
    // EPERM and other probe failures say nothing about whether the owner died.
    // Do not erase the session or spawn another instance on that assumption.
    throw new Error(`Cannot verify AtelierOS process ${pid} (${error.code || 'probe failed'}); session retained. Run the launcher with the same permissions as the existing instance.`);
  }
}
async function health() {
  return backendReady(env);
}
async function waitReady() {
  return waitForReady(env, { onPending: () => {
    const active = session();
    if (!active || !alive(active.pid)) throw new Error('Workbench exited; see runtime/logs/workbench.stderr.log');
  } });
}
async function assertFree(port) {
  await new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once('error', () => reject(new Error(`Port ${port} is occupied; the existing application was left running.`)));
    server.listen(Number(port), '127.0.0.1', () => server.close(resolve));
  });
}
async function serve() {
  await assertFree(env.SCRIPT_TOOLBOX_BACKEND_PORT);
  await assertFree(env.SCRIPT_TOOLBOX_FRONTEND_PORT);
  if (env.SCRIPT_TOOLBOX_DEMO === '1') await assertFree(env.SCRIPT_TOOLBOX_MOCK_PORT);
  const record = { id: randomUUID(), pid: process.pid, projectRoot: ROOT, backendPort: env.SCRIPT_TOOLBOX_BACKEND_PORT, frontendPort: env.SCRIPT_TOOLBOX_FRONTEND_PORT };
  fs.writeFileSync(sessionFile, JSON.stringify(record), { flag: 'wx' });
  const children = [];
  let stopping = false;
  let interval;
  function shutdown() {
    if (stopping) return;
    stopping = true;
    clearInterval(interval);
    for (const child of children) {
      if (child.exitCode !== null) continue;
      if (process.platform === 'win32') spawnSync('taskkill.exe', ['/PID', String(child.pid), '/T', '/F'], { stdio: 'ignore', windowsHide: true });
      else child.kill('SIGTERM');
    }
    if (session()?.id === record.id) {
      fs.unlinkSync(sessionFile);
      if (fs.existsSync(stopFile)) fs.unlinkSync(stopFile);
    }
    process.exit(0);
  }
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
  const entries = [...(env.SCRIPT_TOOLBOX_DEMO === '1' ? ['start-mock.js'] : []), 'start-backend.js', 'start-frontend.js', 'open-browser.js'];
  for (const name of entries) {
    const child = spawn(process.execPath, [path.join(ROOT, 'scripts', name)], { cwd: ROOT, env, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true });
    child.stdout.setEncoding('utf8');child.stderr.setEncoding('utf8');
    child.stdout.on('data', chunk => process.stdout.write(chunk));
    child.stderr.on('data', chunk => process.stderr.write(chunk));
    children.push(child);
    child.on('error', error => { console.error(error.message); shutdown(); });
    child.on('exit', () => { if (name !== 'open-browser.js') shutdown(); });
  }
  interval = setInterval(() => {
    try { if (JSON.parse(fs.readFileSync(stopFile, 'utf8')).id === record.id) shutdown(); }
    catch (error) { if (error.code !== 'ENOENT') console.error(error.message); }
  }, 500);
}
async function main(action = process.argv[2] || 'start', {
  readSession = session, isAlive = alive, wait = waitReady, open = openBrowser,
  setup = () => require('./dev-setup.js'),
} = {}) {
  if (action === 'serve') return serve();
  if (action === 'status') { console.log(await health() ? 'AtelierOS is running.' : 'AtelierOS is stopped.'); return; }
  if (action === 'stop') {
    const active = session();
    if (!active) { console.log('AtelierOS is already stopped.'); return; }
    if (!alive(active.pid)) {
      fs.unlinkSync(sessionFile);
      console.log('Removed an expired AtelierOS session.');
      return;
    }
    fs.writeFileSync(stopFile, JSON.stringify({ id: active.id }));
    for (let i = 0; i < 60; i++) { if (!session()) { console.log('AtelierOS stopped.'); return; } await pause(500); }
    throw new Error('Stop request timed out. No unrelated process was terminated.');
  }
  if (action !== 'start') throw new Error('Use start, stop, or status.');
  const active = readSession();
  if (active && isAlive(active.pid)) {
    if (String(active.backendPort) !== env.SCRIPT_TOOLBOX_BACKEND_PORT || String(active.frontendPort) !== env.SCRIPT_TOOLBOX_FRONTEND_PORT) {
      throw new Error('Running session uses different ports; existing services were left untouched.');
    }
    await wait();
    open(env);
    console.log(`AtelierOS: ${frontendUrl(env)}`);
    return;
  }
  setup();
  if (process.exitCode) return;
  if (active) fs.unlinkSync(sessionFile);
  if (!session()) {
    const child = spawn(process.execPath, [__filename, 'serve'], { cwd: ROOT, env, detached: true, stdio: 'ignore', windowsHide: true });
    child.unref();
    for (let i = 0; i < 40 && !session(); i++) await pause(100);
  }
  await waitReady();
  console.log(`AtelierOS: http://127.0.0.1:${env.SCRIPT_TOOLBOX_FRONTEND_PORT}`);
}
module.exports = { main };
if (require.main === module) main().catch(error => { console.error(error.message); process.exitCode = 1; });
