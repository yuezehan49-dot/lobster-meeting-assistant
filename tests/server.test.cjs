const { before, after, test } = require('node:test');
const assert = require('node:assert/strict');
const { setTimeout: delay } = require('node:timers/promises');
const startServer = require('./isolated-server.cjs');

const sim = 'SIM-WIN-DEMO';
let server;
before(async () => { server = await startServer(); });
after(async () => { await server?.stop(); });

async function api(path, body, expected = 200, headers = {}) {
  const opts = body ? {
    method: 'POST', body: JSON.stringify(body),
    headers: { 'Content-Type': 'application/json', ...headers },
  } : {};
  const resp = await fetch(server.url + '/api/' + path, { ...opts, signal: AbortSignal.timeout(5000) });
  const value = await resp.json();
  assert.equal(resp.status, expected, JSON.stringify(value));
  return value;
}
async function finished(id) {
  for (let i = 0; i < 120; i++) {
    const { task } = await api('tasks/' + id);
    if (['success', 'failed'].includes(task.status)) return task;
    await delay(100);
  }
  assert.fail('Timed out waiting for ' + id);
}

test('a fresh service exposes the two pages, demo history and a simulator', async () => {
  assert.equal((await api('health')).authRequired, true);
  assert.equal((await api('stats')).stats.total, 14);
  assert.deepEqual((await api('devices')).devices.map(d => d.id), [sim]);
  for (const path of ['/', '/mobile', '/dashboard', '/assets/lobster.svg']) {
    assert.equal((await fetch(server.url + path)).status, 200);
  }
});

test('SSE starts with an initial device list', async () => {
  const response = await fetch(server.url + '/api/events', { signal: AbortSignal.timeout(3000) });
  const stream = response.body.getReader();
  try {
    let message = '';
    while (!message.includes('\n\n')) {
      const { value, done } = await stream.read();
      assert.equal(done, false);
      message += Buffer.from(value).toString();
    }
    const event = JSON.parse(message.split('\n')[0].replace(/^data: /, ''));
    assert.equal(event.type, 'connected');
    assert.equal(event.devices[0].id, sim);
  } finally {
    await stream.cancel();
  }
});

test('invalid input fails before execution and a corrected retry succeeds in simulation', async () => {
  const { task } = await api('tasks', { instruction: '加入腾讯会议', deviceId: sim }, 201);
  assert.equal((await finished(task.id)).error.code, 'ERR_MISSING_PARAM');
  const retry = await api('tasks/' + task.id + '/retry',
    { instruction: '加入腾讯会议 12-34', deviceId: sim }, 201);
  const result = await finished(retry.task.id);
  assert.equal(result.retryOf, task.id);
  assert.equal(result.params.meetingCode, '1234');
  assert.equal(result.executionMode, 'simulated');
  assert.equal(result.status, 'success');
  assert.equal((await api('stats')).stats.selfHealRate, 100);
});

test('cancellation survives delayed simulator callbacks', async () => {
  const { task } = await api('tasks', { instruction: '打开腾讯会议', deviceId: sim }, 201);
  await api('tasks/' + task.id + '/cancel', {});
  await delay(450);
  const cancelled = await finished(task.id);
  assert.equal(cancelled.status, 'failed');
  assert.equal(cancelled.error.code, 'ERR_USER_CANCELLED');
});

test('an unclaimed execute queue checks the source, number length and explicit confirmation', async () => {
  const deviceId = 'TEST-QUEUE-ONLY';
  const device = { deviceId, mode: 'execute' };
  await api('agent/register', device, 401);
  await api('agent/register', device, 200, { 'X-Agent-Token': server.token });
  await api('tasks', { deviceId, instruction: '加入腾讯会议 1234' }, 400);
  const request = { deviceId, instruction: '发起快速会议' };
  const challenge = await api('tasks', request, 409);
  assert.equal(challenge.confirmMeeting, 'create');
  request.confirmMeeting = 'create';
  await api('tasks', request, 403, { Origin: 'https://example.invalid' });
  const { task } = await api('tasks', request, 201);
  assert.equal(task.status, 'queued');
  assert.equal(task.meetingConfirmed, true);
  await api('tasks/' + task.id + '/cancel', {});
  await api('tasks/' + task.id + '/retry', { deviceId }, 409);
});
