// Use a fresh loopback server for each test run or recording. Never contact a live Agent.
const { fork } = require('node:child_process');
const { randomBytes } = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { once } = require('node:events');

module.exports = async function startServer() {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'lobster-demo-'));
  const token = randomBytes(24).toString('hex');
  const child = fork(path.resolve(__dirname, '../server.js'), [], {
    env: { ...process.env, LISTEN_HOST: '127.0.0.1', PORT: '0', DATA_DIR: dataDir,
      AGENT_TOKEN: token, PUBLIC_URL: 'http://localhost:3399' },
    stdio: ['ignore', 'ignore', 'inherit', 'ipc'],
  });
  const closed = once(child, 'close');
  const stop = async () => {
    if (child.exitCode === null && !child.killed) child.kill();
    await closed;
    fs.rmSync(dataDir, { recursive: true, force: true });
  };
  try {
    const [{ port }] = await Promise.race([
      once(child, 'message', { signal: AbortSignal.timeout(10000) }),
      closed.then(() => { throw new Error('Server stopped before becoming ready'); }),
    ]);
    return { url: 'http://127.0.0.1:' + port, token, stop };
  } catch (error) {
    await stop();
    throw error;
  }
};
