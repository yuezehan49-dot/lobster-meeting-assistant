/**
 * 龙虾脑 (Lobster Brain) — v0.2 任务引擎与实机调度服务端
 * 一句话遥控你的电脑（支持真机 Agent + 模拟演示双模式）
 *
 * 零依赖（仅 Node.js 内置模块），一条命令即可运行：
 *   node server.js
 * 可选环境变量：
 *   PORT=3399              服务端口
 *   AGENT_TOKEN=secret     开启 Agent 接口鉴权（Bearer / X-Agent-Token）
 *   STEP_TIMEOUT_MS=45000  真机单步无响应看门狗超时
 *   HEARTBEAT_TTL_MS=25000 真机心跳离线判定窗口
 */

const http = require('http');
const { randomBytes } = require('node:crypto');
const meetingControlKey = randomBytes(32).toString('hex');
const fs = require('fs');
const os = require('os');
const path = require('path');

let QRCode = null;
try { QRCode = require('qrcode'); } catch (_) { /* 保持零依赖兼容 */ }

let PORT = Number(process.env.PORT || 3399);
const AGENT_TOKEN = (process.env.AGENT_TOKEN || '').trim();
const HEARTBEAT_TTL_MS = Number(process.env.HEARTBEAT_TTL_MS || 25000);
const STEP_TIMEOUT_MS = Number(process.env.STEP_TIMEOUT_MS || 45000);
const QUEUE_TIMEOUT_MS = Number(process.env.QUEUE_TIMEOUT_MS || 20000);

const DATA_DIR = process.env.DATA_DIR ? path.resolve(process.env.DATA_DIR) : path.join(__dirname, 'data');
const EVIDENCE_DIR = path.join(DATA_DIR, 'evidence');
const TASKS_FILE = path.join(DATA_DIR, 'tasks.jsonl');
const PUBLIC_DIR = path.join(__dirname, 'public');

const SIM_DEVICE_ID = 'SIM-WIN-DEMO';

// ---------------------------------------------------------------------------
// 存储层：任务 + 设备注册表 + Long-Poll 等待队列 + SSE 客户端
// ---------------------------------------------------------------------------
const tasks = new Map();           // taskId -> task
const taskOrder = [];              // 插入顺序
const sseClients = new Set();      // SSE 响应集合
const devices = new Map();         // deviceId -> device record
const claimWaiters = new Map();    // deviceId -> Set<fn>

// 内置模拟设备（无真机在线或用户手动选择“模拟演示”时使用）
devices.set(SIM_DEVICE_ID, {
  id: SIM_DEVICE_ID,
  name: 'WIN-DEMO（内置模拟器）',
  platform: 'Windows 11',
  osVersion: 'Simulated',
  agentVersion: 'sim-0.2',
  mode: 'simulated',
  isReal: false,
  online: true,
  status: 'idle',
  paused: false,
  pausedBy: null,
  capabilities: ['movie_play', 'meeting_open', 'meeting_join', 'meeting_create'],
  installedApps: { browser: 'Edge (Simulated)', wemeet: true, uia: true, playwright: false },
  currentTaskId: null,
  lastSeen: Date.now(),
  onlineSince: Date.now(),
  heartbeatCount: 0,
  cancelTaskIds: [],
});

function persist(task) {
  try {
    fs.mkdirSync(DATA_DIR, { recursive: true });
    fs.appendFileSync(TASKS_FILE, JSON.stringify(task) + '\n');
  } catch (e) {
    console.error('[persist] 写入失败:', e.message);
  }
}

function loadHistory() {
  if (!fs.existsSync(TASKS_FILE)) return;
  const lines = fs.readFileSync(TASKS_FILE, 'utf-8').trim().split('\n');
  for (const line of lines) {
    if (!line.trim()) continue;
    try {
      const t = JSON.parse(line);
      if (!t.executionMode) t.executionMode = 'simulated';
      if (!tasks.has(t.id)) {
        tasks.set(t.id, t);
        taskOrder.push(t.id);
      } else {
        tasks.set(t.id, t);
      }
    } catch (_) { /* 忽略坏行 */ }
  }
}

function seedDemoData() {
  if (taskOrder.length > 0) return;
  const now = Date.now();
  const samples = [
    { instruction: '搜索一部热门电影并播放相关视频', intent: 'movie_play', ok: true, dur: 8200 },
    { instruction: '加入腾讯会议，会议码1234', intent: 'meeting_join', ok: true, dur: 6400, code: '1234' },
    { instruction: '创建一个腾讯会议', intent: 'meeting_create', ok: true, dur: 5200 },
    { instruction: '搜索一部热门电影并播放相关视频', intent: 'movie_play', ok: true, dur: 9100 },
    { instruction: '加入腾讯会议 88660022', intent: 'meeting_join', ok: true, dur: 7000, code: '88660022' },
    { instruction: '帮我放个电影看看', intent: 'movie_play', ok: true, dur: 8600 },
    { instruction: '加入腾讯会议，会议码12', intent: 'meeting_join', ok: false, dur: 3100, err: 'ERR_MEETING_CODE' },
    { instruction: '帮我订一张明天去上海的高铁票', intent: 'unsupported', ok: false, dur: 900, err: 'ERR_UNSUPPORTED' },
    { instruction: '创建一个腾讯会议', intent: 'meeting_create', ok: true, dur: 5500 },
    { instruction: '加入腾讯会议，会议码5201314', intent: 'meeting_join', ok: true, dur: 6800, code: '5201314' },
    { instruction: '搜索一部热门电影并播放相关视频', intent: 'movie_play', ok: false, dur: 12000, err: 'ERR_AGENT_TIMEOUT' },
    { instruction: '我想看科幻片', intent: 'movie_play', ok: true, dur: 8900 },
    { instruction: '加入会议 908070', intent: 'meeting_join', ok: true, dur: 6200, code: '908070' },
    { instruction: '开个腾讯会议', intent: 'meeting_create', ok: true, dur: 5100 },
  ];
  samples.forEach((s, i) => {
    const createdAt = now - (samples.length - i) * 47 * 60 * 1000;
    const t = buildTask(s.instruction, {
      createdAt,
      deviceId: SIM_DEVICE_ID,
      executionMode: 'simulated',
      forced: { intent: s.intent, code: s.code },
    });
    finalizeSeededTask(t, s);
    tasks.set(t.id, t);
    taskOrder.push(t.id);
    persist(t);
  });
}

// ---------------------------------------------------------------------------
// 意图解析（规则版 NLU + 参数抽取，预留可插拔 LLM 升级口）
// ---------------------------------------------------------------------------
function extractMovieQuery(text) {
  const quoted = text.match(/[《“"']([^》”"']{1,24})[》”"']/);
  if (quoted && quoted[1]) return quoted[1].trim();
  const genreMatch = text.match(/(科幻|喜剧|动作|悬疑|动画|爱情|恐怖|纪录|犯罪|战争|武侠|历史)片?/);
  if (genreMatch) return `热门${genreMatch[1]}电影`;
  const named = text.match(/(?:播放|搜一下|搜索|看(?:一下)?|放(?:个|一部)?)\s*([^\s，。,.!?！？]{2,18})/);
  if (named && named[1] && !/(一部|热门|热映|电影|影片|视频|片子|相关)/.test(named[1])) {
    return named[1];
  }
  return '今日热映电影';
}

function parseInstruction(raw) {
  const text = (raw || '').trim();
  if (!text) {
    return {
      intent: 'unsupported',
      params: {},
      error: {
        code: 'ERR_EMPTY_INPUT',
        message: '指令为空',
        suggestion: '请输入一句自然语言指令，例如：搜索一部热门电影并播放相关视频',
      },
    };
  }

  const wantsJoin = /(加入|进入|入会|进会)/.test(text) && /(会议|腾讯会议)/.test(text);
  const wantsOpen = /(打开|启动|唤起|调出|拉起|运行)/.test(text) && /腾讯\s*会议/.test(text);
  const wantsCreate = /(创建|发起|开个|开一个|新建|(?<!打)开\s*(?:腾讯)?会议)/.test(text) && /会议/.test(text);
  const wantsMovie = /(电影|影片|视频|片子|看片|放个|播放|科幻片|喜剧片|动作片|悬疑片|动画片|热映)/.test(text);

  if (wantsJoin) {
    // 去掉空格/短横线后的会议号也支持，如 886-002-233
    const normalizedForDigits = text.replace(/(\d)[-\s]+(?=\d)/g, '$1');
    const validDigits = normalizedForDigits.match(/(?<!\d)\d{3,11}(?!\d)/);
    const anyDigits = normalizedForDigits.match(/\d+/);
    const nickMatch = text.match(/(?:昵称|名字叫?|叫)\s*[:：]?\s*([^\s，。,.]{1,16})/);
    const params = {};
    if (nickMatch && nickMatch[1]) params.nickname = nickMatch[1];

    if (!anyDigits) {
      return {
        intent: 'meeting_join',
        params,
        error: {
          code: 'ERR_MISSING_PARAM',
          message: '未识别到会议码',
          suggestion: '请补充 3-11 位数字会议码，例如：加入腾讯会议，会议码1234',
        },
      };
    }
    if (!validDigits) {
      return {
        intent: 'meeting_join',
        params: { ...params, rawCode: anyDigits[0] },
        error: {
          code: 'ERR_MEETING_CODE',
          message: `会议码“${anyDigits[0]}”格式不正确（需为 3–11 位数字）`,
          suggestion: '请检查会议号后重试，例如：加入腾讯会议，会议码1234',
        },
      };
    }
    return { intent: 'meeting_join', params: { ...params, meetingCode: validDigits[0] } };
  }

  if (wantsOpen) {
    return { intent: 'meeting_open', params: {} };
  }

  if (wantsCreate) {
    const topicMatch = text.match(/(?:主题|标题|叫)\s*[:：]?\s*([^\s，。,.]{1,24})/);
    return {
      intent: 'meeting_create',
      params: topicMatch && topicMatch[1] ? { topic: topicMatch[1] } : {},
    };
  }

  if (wantsMovie) {
    return {
      intent: 'movie_play',
      params: { query: extractMovieQuery(text) },
    };
  }

  return {
    intent: 'unsupported',
    params: {},
    error: {
      code: 'ERR_UNSUPPORTED',
      message: '该指令暂不在白名单支持范围内',
      suggestion: '支持搜索热门电影并播放视频，或打开、加入、创建腾讯会议',
    },
  };
}

function wantsFailureDemo(text) {
  return /模拟失败|测试失败|演示失败/.test(text || '');
}

// ---------------------------------------------------------------------------
// 任务构造与计划模板
// ---------------------------------------------------------------------------
function newTaskId() {
  const d = new Date();
  const ymd = d.getFullYear() * 10000 + (d.getMonth() + 1) * 100 + d.getDate();
  return `T-${ymd}-${String(tasks.size + 1).padStart(4, '0')}`;
}

function planFor(intent, params, deviceLabel = SIM_DEVICE_ID, isReal = false) {
  const base = [{
    name: `连接设备 ${deviceLabel}`,
    detail: isReal ? '真机 Agent 领单 · 安全白名单校验' : '心跳检测 · 模拟通道建立',
    ms: 600,
  }];
  if (intent === 'movie_play') {
    const q = (params && params.query) || '今日热映电影';
    return base.concat([
      { name: `检索热映电影“${q}”`, detail: isReal ? '调用 B 站检索接口获取真实高热度视频' : '识别热度 Top1：《沙丘2》', ms: 900 },
      { name: '打开浏览器并加载播放页', detail: isReal ? '唤起本机浏览器直达真实播放页并置顶窗口' : '打开 Edge 访问 bilibili.com', ms: 900 },
      { name: '触发播放与状态确认', detail: isReal ? '确认页面加载/触发播放 · 留存本地诊断截图' : '进入正片/预告播放页', ms: 900 },
      { name: '回传执行结果', detail: '真实视频标题与播放链接回传手机端', ms: 500 },
    ]);
  }
  if (intent === 'meeting_open') {
    return base.concat([
      { name: '打开腾讯会议', detail: isReal ? '启动客户端并检查前台窗口' : '模拟打开客户端', ms: 800 },
    ]);
  }
  if (intent === 'meeting_join') {
    return base.concat([
      { name: '检测并唤起腾讯会议客户端', detail: isReal ? '探测安装路径 · wemeet:// 协议唤起并等待主窗口' : '检测已安装 · 唤起客户端', ms: 900 },
      { name: `自动填入会议码 ${params.meetingCode || ''}`, detail: isReal ? 'UIA 控件定位 / 剪贴板粘贴填码（防输入法干扰）' : '自动填入会议号', ms: 800 },
      { name: '确认麦克风静音与关摄像头', detail: '安全护栏：默认静音、不开摄像头', ms: 800 },
      { name: '点击加入并校验入会状态', detail: isReal ? '等待会中窗口出现，异常时降级弹出桌面引导卡' : '等待会议连接 · 麦克风默认静音', ms: 900 },
      { name: '回传执行结果', detail: '入会状态与诊断摘要回传手机端', ms: 500 },
    ]);
  }
  if (intent === 'meeting_create') {
    return base.concat([
      { name: '检测并唤起腾讯会议客户端', detail: isReal ? '启动客户端并检查前台窗口' : '检测已安装 · 唤起客户端', ms: 900 },
      { name: '点击“快速会议”并配置静音', detail: isReal ? 'UIA 定位快速会议 · 默认静音不开摄像头' : '进入快速会议配置', ms: 800 },
      { name: '进入会议并生成会议室', detail: '等待会议房间初始化完成', ms: 900 },
      { name: '提取会议号与邀请链接', detail: isReal ? '读取 UIA / 邀请剪贴板解析真实会议号与链接' : '会议号 + 邀请链接复制到剪贴板', ms: 800 },
      { name: '回传执行结果', detail: '会议号与邀请链接回传手机端', ms: 500 },
    ]);
  }
  return base;
}

const RESULT_TEMPLATES = {
  movie_play: (p) => ({
    summary: `已为你播放《沙丘2》相关视频（搜索词：${(p && p.query) || '今日热映电影'}）`,
    link: 'https://www.bilibili.com/video/BV1GJ411x7h7',
    linkText: '在浏览器中查看播放页',
  }),
  meeting_open: () => ({
    summary: '模拟演示已完成。要在电脑上打开腾讯会议，请选择处于真机执行模式的设备。',
    link: null,
    linkText: null,
  }),
  meeting_join: (p) => ({
    summary: `已加入腾讯会议（会议码 ${p.meetingCode}），麦克风默认静音、摄像头关闭`,
    link: null,
    linkText: null,
  }),
  meeting_create: () => ({
    summary: '腾讯会议已创建：会议号 886 002 233，邀请链接已复制到电脑剪贴板',
    link: 'https://meeting.tencent.com/dm/demo-invite',
    linkText: '打开会议邀请链接',
  }),
};

function buildTask(instruction, opts = {}) {
  const createdAt = opts.createdAt || Date.now();
  const forced = opts.forced || null;
  const parsed = forced && forced.intent
    ? {
      intent: forced.intent,
      params: forced.code ? { meetingCode: forced.code } : (forced.intent === 'movie_play' ? { query: '今日热映电影' } : {}),
      error: forced.intent === 'unsupported' ? parseInstruction(instruction).error : null,
    }
    : parseInstruction(instruction);

  return {
    id: newTaskId(),
    instruction,
    intent: parsed.intent,
    params: parsed.params || {},
    device: opts.deviceId || SIM_DEVICE_ID,
    executionMode: opts.executionMode || 'simulated', // execute | dry-run | simulated
    retryOf: opts.retryOf || null,
    status: 'received', // received -> parsing -> queued -> executing -> success | failed
    steps: [],
    createdAt,
    startedAt: null,
    lastProgressAt: createdAt,
    finishedAt: null,
    durationMs: null,
    result: null,
    error: parsed.error || null,
    evidence: [],
  };
}

function finalizeSeededTask(task, s) {
  task.status = s.ok ? 'success' : 'failed';
  task.startedAt = task.createdAt + 400;
  task.finishedAt = task.createdAt + s.dur;
  task.lastProgressAt = task.finishedAt;
  task.durationMs = s.dur;
  task.steps = planFor(task.intent, task.params, task.device, false).map((st) => ({ ...st, status: s.ok ? 'done' : 'failed' }));
  if (s.ok) {
    const tpl = RESULT_TEMPLATES[task.intent];
    task.result = typeof tpl === 'function' ? tpl(task.params) : tpl;
  } else {
    task.error = {
      code: s.err,
      message: s.err === 'ERR_MEETING_CODE' ? '会议码格式不正确（需 3-11 位数字）'
        : s.err === 'ERR_AGENT_TIMEOUT' ? '执行设备响应超时，任务中止'
          : '该指令暂不在白名单支持范围内',
      suggestion: s.err === 'ERR_MEETING_CODE' ? '请检查会议码后重试，例如：加入腾讯会议，会议码1234'
        : s.err === 'ERR_AGENT_TIMEOUT' ? '请确认电脑在线后点击“重试”'
          : '当前支持：① 搜索热门电影并播放视频 ② 加入/创建腾讯会议',
    };
  }
}

// ---------------------------------------------------------------------------
// SSE 广播与设备工具
// ---------------------------------------------------------------------------
function broadcast(event) {
  const payload = `data: ${JSON.stringify(event)}\n\n`;
  for (const res of sseClients) {
    try { res.write(payload); } catch (_) { sseClients.delete(res); }
  }
}

function emitUpdate(task) {
  broadcast({ type: 'task_update', task });
}

function serializeDevice(d) {
  return {
    id: d.id,
    name: d.name,
    platform: d.platform,
    osVersion: d.osVersion,
    agentVersion: d.agentVersion,
    mode: d.mode,
    isReal: d.isReal,
    online: d.online,
    status: d.online ? (d.paused ? 'paused' : d.status) : 'offline',
    paused: d.paused,
    pausedBy: d.pausedBy,
    capabilities: d.capabilities,
    installedApps: d.installedApps,
    currentTaskId: d.currentTaskId,
    lastSeen: d.lastSeen,
    onlineSince: d.onlineSince,
  };
}

function emitDevices() {
  broadcast({ type: 'devices_update', devices: listDevices() });
}

function listDevices() {
  const arr = Array.from(devices.values()).map(serializeDevice);
  // 真机在前，在线优先，模拟器放最后
  return arr.sort((a, b) => {
    if (a.isReal !== b.isReal) return a.isReal ? -1 : 1;
    if (a.online !== b.online) return a.online ? -1 : 1;
    return (b.lastSeen || 0) - (a.lastSeen || 0);
  });
}

function wakeClaimWaiters(deviceId) {
  const set = claimWaiters.get(deviceId);
  if (!set || set.size === 0) return;
  for (const fn of Array.from(set)) {
    set.delete(fn);
    try { fn(); } catch (_) { /* ignore */ }
  }
}

function pickTargetDevice(requestedDeviceId) {
  const reqId = (requestedDeviceId || 'auto').trim();
  if (reqId && reqId !== 'auto') {
    const dev = devices.get(reqId);
    if (!dev) {
      return {
        error: {
          code: 'ERR_DEVICE_OFFLINE',
          message: `未找到设备 ${reqId}`,
          suggestion: '请刷新页面重新选择在线设备，或启动本机 Agent 后重试',
        },
      };
    }
    if (!dev.online) {
      return {
        device: dev,
        error: {
          code: 'ERR_DEVICE_OFFLINE',
          message: `真机设备 ${dev.name || dev.id} 当前离线`,
          suggestion: '请确认电脑已运行 python agent/windows_agent.py 且网络连通，或临时切换为“内置模拟器”演示',
        },
      };
    }
    if (dev.paused) {
      return {
        device: dev,
        error: {
          code: 'ERR_AGENT_PAUSED',
          message: `设备 ${dev.name || dev.id} 当前处于“暂停接管”状态`,
          suggestion: '请在电脑浮窗或手机顶部点击「恢复控制」后再下发任务',
        },
      };
    }
    return { device: dev };
  }

  // auto 路由：优先在线真机（execute 优先于 dry-run）
  const onlineReal = Array.from(devices.values()).filter((d) => d.isReal && d.online);
  if (onlineReal.length > 0) {
    const active = onlineReal.filter((d) => !d.paused);
    if (active.length === 0) {
      return {
        device: onlineReal[0],
        error: {
          code: 'ERR_AGENT_PAUSED',
          message: `当前在线真机 ${onlineReal[0].name || onlineReal[0].id} 已暂停远程控制`,
          suggestion: '请先点击「恢复控制」，或显式切换为“内置模拟器”继续演示',
        },
      };
    }
    active.sort((a, b) => {
      if (a.mode !== b.mode) return a.mode === 'execute' ? -1 : 1;
      if ((a.status === 'idle') !== (b.status === 'idle')) return a.status === 'idle' ? -1 : 1;
      return (b.lastSeen || 0) - (a.lastSeen || 0);
    });
    return { device: active[0] };
  }

  // 无真机在线时自动回落内置模拟器，确保零配置 Demo 开箱即用
  return { device: devices.get(SIM_DEVICE_ID) };
}

function findNextQueuedTaskForDevice(deviceId) {
  for (const id of taskOrder) {
    const t = tasks.get(id);
    if (t && t.status === 'queued' && t.device === deviceId) {
      return t;
    }
  }
  return null;
}

// ---------------------------------------------------------------------------
// 任务调度：解析 -> 真机入队 OR 模拟执行
// ---------------------------------------------------------------------------
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function dispatchTask(task, routeError = null) {
  task.status = 'parsing';
  task.startedAt = Date.now();
  task.lastProgressAt = Date.now();
  emitUpdate(task);

  if (routeError) {
    task.status = 'failed';
    task.error = routeError;
    task.finishedAt = Date.now();
    task.durationMs = task.finishedAt - task.createdAt;
    persist(task);
    emitUpdate(task);
    return;
  }

  if (task.error) {
    await sleep(250);
    task.status = 'failed';
    task.finishedAt = Date.now();
    task.durationMs = task.finishedAt - task.createdAt;
    persist(task);
    emitUpdate(task);
    return;
  }

  const dev = devices.get(task.device);
  if (dev && dev.isReal) {
    task.status = 'queued';
    task.executionMode = dev.mode || 'dry-run';
    const plan = task.meetingConfirmed && dev.installedApps?.meetingHelper
      ? ['检查会议助手和本次确认', '定位腾讯会议', '检查会议入口和音视频设置',
        task.intent === 'meeting_join' ? '提交入会请求' : '请求快速会议', '核实会中状态']
        .map(name => ({ name, detail: '' }))
      : planFor(task.intent, task.params, dev.name || dev.id, true);
    task.steps = plan.map((st) => ({
      name: st.name,
      detail: st.detail,
      status: 'pending',
    }));
    task.lastProgressAt = Date.now();
    emitUpdate(task);
    wakeClaimWaiters(dev.id);
    return;
  }

  // 内置 SimulatedAgent 演示模式
  await executeSimulatedTask(task);
}

async function executeSimulatedTask(task) {
  await sleep(350);
  if (task.status === 'failed') return; // 已取消

  task.status = 'executing';
  task.executionMode = 'simulated';
  const plan = planFor(task.intent, task.params, task.device, false);
  task.steps = plan.map((st) => ({ ...st, status: 'pending' }));
  task.lastProgressAt = Date.now();
  emitUpdate(task);

  const failDemo = wantsFailureDemo(task.instruction);
  const failAt = failDemo ? Math.min(3, plan.length - 1) : -1;

  for (let i = 0; i < task.steps.length; i++) {
    if (task.status === 'failed') return; // 被取消
    const step = task.steps[i];
    step.status = 'running';
    task.lastProgressAt = Date.now();
    emitUpdate(task);
    await sleep(step.ms);

    if (task.status === 'failed') return; // 被取消

    if (i === failAt) {
      step.status = 'failed';
      task.status = 'failed';
      task.error = {
        code: 'ERR_AGENT_TIMEOUT',
        message: '执行设备响应超时，任务中止（演示用失败路径）',
        suggestion: '请确认电脑在线、腾讯会议/浏览器未被占用后点击“一键重试”',
      };
      task.finishedAt = Date.now();
      task.durationMs = task.finishedAt - task.createdAt;
      persist(task);
      emitUpdate(task);
      return;
    }
    step.status = 'done';
    task.lastProgressAt = Date.now();
    emitUpdate(task);
    await sleep(120);
  }

  task.status = 'success';
  const tpl = RESULT_TEMPLATES[task.intent];
  task.result = typeof tpl === 'function' ? tpl(task.params) : tpl;
  task.finishedAt = Date.now();
  task.durationMs = task.finishedAt - task.createdAt;
  persist(task);
  emitUpdate(task);
}

// ---------------------------------------------------------------------------
// 后台看门狗：设备心跳检测 + 真机任务超时兜底
// ---------------------------------------------------------------------------
function runWatchdog() {
  const now = Date.now();
  let devicesChanged = false;

  for (const dev of devices.values()) {
    if (!dev.isReal) {
      dev.lastSeen = now;
      continue;
    }
    if (dev.online && now - dev.lastSeen > HEARTBEAT_TTL_MS) {
      dev.online = false;
      dev.status = 'offline';
      dev.currentTaskId = null;
      devicesChanged = true;
      console.log(`[watchdog] 设备离线: ${dev.id}`);
    }
  }

  for (const id of taskOrder) {
    const t = tasks.get(id);
    if (!t || (t.status !== 'queued' && t.status !== 'executing')) continue;
    const dev = devices.get(t.device);
    if (!dev || !dev.isReal) continue;

    const elapsed = now - (t.lastProgressAt || t.createdAt);
    if (!dev.online) {
      t.status = 'failed';
      t.error = {
        code: 'ERR_DEVICE_OFFLINE',
        message: `真机设备 ${dev.name || dev.id} 心跳中断，任务已中止`,
        suggestion: '请检查电脑网络与 Agent 进程状态，恢复在线后点击“一键重试”',
      };
      t.finishedAt = now;
      t.durationMs = now - t.createdAt;
      const runningStep = t.steps.find((s) => s.status === 'running');
      if (runningStep) runningStep.status = 'failed';
      persist(t);
      emitUpdate(t);
    } else if (t.status === 'queued' && elapsed > QUEUE_TIMEOUT_MS) {
      t.status = 'failed';
      t.error = {
        code: 'ERR_AGENT_TIMEOUT',
        message: '等待真机领单超时，可能设备正忙或队列拥堵',
        suggestion: '请稍等当前任务结束或点击“一键重试”',
      };
      t.finishedAt = now;
      t.durationMs = now - t.createdAt;
      persist(t);
      emitUpdate(t);
    } else if (t.status === 'executing' && elapsed > STEP_TIMEOUT_MS) {
      t.status = 'failed';
      t.error = {
        code: 'ERR_AGENT_TIMEOUT',
        message: `真机单步执行超过 ${Math.round(STEP_TIMEOUT_MS / 1000)}s 无响应，已自动超时保护`,
        suggestion: '请检查电脑屏幕是否有弹窗遮挡或软件未登录，处理后点击“一键重试”',
      };
      t.finishedAt = now;
      t.durationMs = now - t.createdAt;
      const runningStep = t.steps.find((s) => s.status === 'running');
      if (runningStep) runningStep.status = 'failed';
      if (dev.currentTaskId === t.id) {
        dev.currentTaskId = null;
        dev.status = 'idle';
        devicesChanged = true;
      }
      persist(t);
      emitUpdate(t);
    }
  }

  if (devicesChanged) emitDevices();
}

setInterval(runWatchdog, 3000).unref();

// ---------------------------------------------------------------------------
// 统计（对齐 PRD §5.1 指标金字塔）
// ---------------------------------------------------------------------------
function median(values) {
  if (!values.length) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : Math.round((sorted[mid - 1] + sorted[mid]) / 2);
}

function computeStats() {
  const all = taskOrder.map((id) => tasks.get(id)).filter(Boolean);
  const finished = all.filter((t) => t.status === 'success' || t.status === 'failed');
  const success = finished.filter((t) => t.status === 'success');
  const firstTryFinished = finished.filter((t) => !t.retryOf);
  const firstTrySuccess = firstTryFinished.filter((t) => t.status === 'success');
  const retryFinished = finished.filter((t) => Boolean(t.retryOf));
  const retrySuccess = retryFinished.filter((t) => t.status === 'success');
  const realFinished = finished.filter((t) => t.executionMode === 'execute' || t.executionMode === 'dry-run');
  const realSuccess = realFinished.filter((t) => t.status === 'success');

  const intentDist = {};
  const errorDist = {};
  for (const t of all) {
    intentDist[t.intent] = (intentDist[t.intent] || 0) + 1;
    if (t.error && t.status === 'failed') {
      errorDist[t.error.code] = (errorDist[t.error.code] || 0) + 1;
    }
  }

  const buckets = [];
  const now = Date.now();
  for (let i = 7; i >= 0; i--) {
    const start = now - (i + 1) * 3600 * 1000;
    const end = now - i * 3600 * 1000;
    buckets.push({
      label: new Date(end).getHours() + ':00',
      count: all.filter((t) => t.createdAt >= start && t.createdAt < end).length,
    });
  }

  const durations = success.map((t) => t.durationMs || 0).filter((v) => v > 0);
  const deviceList = listDevices();
  const realDevices = deviceList.filter((d) => d.isReal);

  return {
    total: all.length,
    running: all.filter((t) => ['received', 'parsing', 'queued', 'executing'].includes(t.status)).length,
    success: success.length,
    failed: finished.length - success.length,
    successRate: finished.length ? +(success.length / finished.length * 100).toFixed(1) : 0,
    firstTrySuccessRate: firstTryFinished.length ? +(firstTrySuccess.length / firstTryFinished.length * 100).toFixed(1) : 0,
    selfHealRate: retryFinished.length ? +(retrySuccess.length / retryFinished.length * 100).toFixed(1) : null,
    retryCount: retryFinished.length,
    realTaskCount: realFinished.length,
    realSuccessRate: realFinished.length ? +(realSuccess.length / realFinished.length * 100).toFixed(1) : null,
    p50DurationMs: median(durations),
    avgDurationMs: durations.length ? Math.round(durations.reduce((s, v) => s + v, 0) / durations.length) : 0,
    devices: deviceList,
    realDevicesOnline: realDevices.filter((d) => d.online).length,
    realDevicesTotal: realDevices.length,
    authRequired: Boolean(AGENT_TOKEN),
    intentDist,
    errorDist,
    hourly: buckets,
    recent: all.slice(-15).reverse(),
  };
}

// ---------------------------------------------------------------------------
// HTTP 工具 & 鉴权
// ---------------------------------------------------------------------------
const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
};

function serveStatic(req, res, urlPath) {
  const file = urlPath === '/' ? '/mobile.html' : urlPath;
  const fp = path.join(PUBLIC_DIR, path.normalize(file));
  if (!fp.startsWith(PUBLIC_DIR) || !fs.existsSync(fp) || fs.statSync(fp).isDirectory()) {
    res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
    res.end('404 Not Found');
    return;
  }
  res.writeHead(200, { 'Content-Type': MIME[path.extname(fp)] || 'application/octet-stream' });
  res.end(fs.readFileSync(fp));
}

function readBody(req, maxBytes = 6 * 1024 * 1024) {
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks = [];
    req.on('data', (c) => {
      size += c.length;
      if (size > maxBytes) {
        reject(new Error('PAYLOAD_TOO_LARGE'));
        req.destroy();
        return;
      }
      chunks.push(c);
    });
    req.on('end', () => {
      const raw = Buffer.concat(chunks).toString('utf-8');
      try { resolve(JSON.parse(raw || '{}')); } catch (_) { resolve({}); }
    });
    req.on('error', () => resolve({}));
  });
}

function json(res, code, obj) {
  if (res.writableEnded) return;
  res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(JSON.stringify(obj));
}

function checkAgentAuth(req, res) {
  if (!AGENT_TOKEN) return true;
  const headerToken = req.headers['x-agent-token']
    || ((req.headers.authorization || '').startsWith('Bearer ') ? req.headers.authorization.slice(7).trim() : '');
  if (headerToken !== AGENT_TOKEN) {
    json(res, 401, { ok: false, error: { code: 'ERR_UNAUTHORIZED', message: 'Agent 鉴权失败，请检查 --token 配置' } });
    return false;
  }
  return true;
}

// Only the local dashboard issues a meeting-control QR. A remote page cannot
// turn an ordinary LAN request into a real meeting or reuse an old retry.
function localController(req) {
  const ip = req.socket.remoteAddress || '';
  return ['127.0.0.1', '::1', '::ffff:127.0.0.1'].includes(ip)
    && /^(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?$/i.test(req.headers.host || '');
}

function allowMeeting(req, res, task, body) {
  if (task.executionMode !== 'execute' || task.error ||
      !['meeting_create', 'meeting_join'].includes(task.intent)) return true;
  const origin = req.headers.origin;
  if ((origin && origin !== 'http://' + req.headers.host && origin !== 'https://' + req.headers.host)
      || (!localController(req) && req.headers['x-meeting-control'] !== meetingControlKey)) {
    json(res, 403, { ok: false, message: '请用手机重新扫描 Mac 本机控制页的二维码，连接后再操作会议。' });
    return false;
  }
  if (task.intent === 'meeting_join' && !/^[0-9]{9,11}$/.test(task.params.meetingCode)) {
    json(res, 400, { ok: false, message: '请填写邀请中的完整会议号（9 至 11 位数字）。' });
    return false;
  }
  const expected = task.intent === 'meeting_join' ? task.params.meetingCode : 'create';
  if (body.confirmMeeting !== expected) {
    json(res, 409, { ok: false, confirmMeeting: expected, message: expected === 'create'
      ? '确认在电脑上发起快速会议？' : '确认在电脑上加入会议 ' + expected + '？' });
    return false;
  }
  task.meetingConfirmed = true;
  return true;
}

function getAgentControl(dev) {
  return {
    paused: Boolean(dev.paused),
    pausedBy: dev.pausedBy || null,
    cancelTaskIds: Array.isArray(dev.cancelTaskIds) ? dev.cancelTaskIds.slice(-10) : [],
  };
}

function getNetworkInfo() {
  const ifaces = os.networkInterfaces();
  const lanIps = [];
  let hasVpnTun = false;
  for (const [name, addrs] of Object.entries(ifaces)) {
    for (const addr of addrs || []) {
      if (addr.family !== 'IPv4' || addr.internal) continue;
      if (addr.address.startsWith('198.18.') || /^utun|tun|tap/i.test(name)) {
        hasVpnTun = true;
        continue;
      }
      lanIps.push({ iface: name, ip: addr.address, url: `http://${addr.address}:${PORT}/` });
    }
  }
  const publicUrl = (process.env.PUBLIC_URL || '').trim().replace(/\/+$/, '');
  const localOnly = process.env.LISTEN_HOST === '127.0.0.1';
  const primaryUrl = publicUrl ? `${publicUrl}/` : localOnly ? `http://127.0.0.1:${PORT}/`
    : (lanIps[0] ? lanIps[0].url : `http://localhost:${PORT}/`);
  return { port: PORT, primaryUrl, publicUrl: publicUrl || null, lanIps, hasVpnTun, qrAvailable: Boolean(QRCode) };
}

// ---------------------------------------------------------------------------
// 路由
// ---------------------------------------------------------------------------
const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, `http://${req.headers.host || 'localhost'}`);
  const p = url.pathname;

  res.setHeader('X-Frame-Options', 'DENY');
  // 允许局域网手机浏览器跨域/预检平滑访问
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type, Authorization, X-Agent-Token');
  if (req.method === 'OPTIONS') {
    res.writeHead(204);
    res.end();
    return;
  }

  // 页面与静态资源
  if (req.method === 'GET' && (p === '/' || p === '/mobile' || p === '/dashboard' || p.startsWith('/assets'))) {
    return serveStatic(req, res, p === '/mobile' ? '/mobile.html' : p === '/dashboard' ? '/dashboard.html' : p);
  }

  // 局域网与手机扫码信息
  if (req.method === 'GET' && p === '/api/network') {
    return json(res, 200, { ok: true, network: getNetworkInfo() });
  }

  // 手机扫码直连二维码 (SVG)
  if (req.method === 'GET' && p === '/api/qrcode') {
    const {primaryUrl: primary, publicUrl} = getNetworkInfo();
    let target = url.searchParams.get('text') || primary;
    if (localController(req) && target === primary && !publicUrl) {
      target += '#meeting=' + meetingControlKey;
      res.removeHeader('Access-Control-Allow-Origin');
      res.setHeader('Cross-Origin-Resource-Policy', 'same-origin');
    }
    if (!QRCode) {
      return json(res, 503, { ok: false, message: '未安装 qrcode 包，请在本机使用控制页' });
    }
    try {
      const svg = await QRCode.toString(target, { type: 'svg', margin: 1, width: 220 });
      res.writeHead(200, { 'Content-Type': 'image/svg+xml; charset=utf-8', 'Cache-Control': 'no-store' });
      res.end(svg);
      return;
    } catch (e) {
      return json(res, 500, { ok: false, message: e.message });
    }
  }

  // Opt-in 诊断截图访问
  if (req.method === 'GET' && p.startsWith('/api/evidence/')) {
    const rel = p.slice('/api/evidence/'.length);
    const safePath = path.resolve(EVIDENCE_DIR, rel);
    if (!safePath.startsWith(path.resolve(EVIDENCE_DIR)) || !fs.existsSync(safePath) || fs.statSync(safePath).isDirectory()) {
      return json(res, 404, { ok: false, message: '证据文件不存在' });
    }
    res.writeHead(200, { 'Content-Type': MIME[path.extname(safePath)] || 'application/octet-stream' });
    res.end(fs.readFileSync(safePath));
    return;
  }

  // 健康检查
  if (req.method === 'GET' && p === '/api/health') {
    return json(res, 200, { ok: true, version: '0.2.0', authRequired: Boolean(AGENT_TOKEN), time: Date.now() });
  }

  // ---------------- 用户端 & 看板 API ----------------

  // 设备列表
  if (req.method === 'GET' && p === '/api/devices') {
    return json(res, 200, { ok: true, devices: listDevices() });
  }

  // 远程暂停 / 恢复设备
  const pauseMatch = p.match(/^\/api\/devices\/([^/]+)\/(pause|resume)$/);
  if (req.method === 'POST' && pauseMatch) {
    const devId = decodeURIComponent(pauseMatch[1]);
    const action = pauseMatch[2];
    const dev = devices.get(devId);
    if (!dev) return json(res, 404, { ok: false, message: '设备不存在' });
    dev.paused = action === 'pause';
    dev.pausedBy = dev.paused ? 'remote' : null;
    if (!dev.paused && dev.status === 'paused') dev.status = dev.currentTaskId ? 'busy' : 'idle';
    emitDevices();
    wakeClaimWaiters(dev.id);
    return json(res, 200, { ok: true, device: serializeDevice(dev) });
  }

  // 创建任务
  if (req.method === 'POST' && p === '/api/tasks') {
    const body = await readBody(req);
    const instruction = String(body.instruction || '');
    const route = pickTargetDevice(body.deviceId);
    const targetDev = route.device || devices.get(SIM_DEVICE_ID);
    const task = buildTask(instruction, {
      deviceId: targetDev.id,
      executionMode: targetDev.isReal ? (targetDev.mode || 'dry-run') : 'simulated',
      retryOf: body.retryOf || null,
    });
    if (!route.error && !allowMeeting(req, res, task, body)) return;
    tasks.set(task.id, task);
    taskOrder.push(task.id);
    emitUpdate(task);
    dispatchTask(task, route.error || null);
    return json(res, 201, { ok: true, task });
  }

  // 一键重试任务（保留 retryOf 链路，统计异常自愈率）
  const retryMatch = p.match(/^\/api\/tasks\/([^/]+)\/retry$/);
  if (req.method === 'POST' && retryMatch) {
    const orig = tasks.get(decodeURIComponent(retryMatch[1]));
    if (!orig) return json(res, 404, { ok: false, message: '原任务不存在' });
    const body = await readBody(req);
    const nextInstruction = String(body.instruction || orig.instruction || '');
    const route = pickTargetDevice(body.deviceId || 'auto');
    const targetDev = route.device || devices.get(SIM_DEVICE_ID);
    const task = buildTask(nextInstruction, {
      deviceId: targetDev.id,
      executionMode: targetDev.isReal ? (targetDev.mode || 'dry-run') : 'simulated',
      retryOf: orig.id,
    });
    if (!route.error && !allowMeeting(req, res, task, body)) return;
    tasks.set(task.id, task);
    taskOrder.push(task.id);
    emitUpdate(task);
    dispatchTask(task, route.error || null);
    return json(res, 201, { ok: true, task });
  }

  // 取消任务
  const cancelMatch = p.match(/^\/api\/tasks\/([^/]+)\/cancel$/);
  if (req.method === 'POST' && cancelMatch) {
    const t = tasks.get(decodeURIComponent(cancelMatch[1]));
    if (!t) return json(res, 404, { ok: false, message: '任务不存在' });
    if (t.status === 'success' || t.status === 'failed') {
      return json(res, 200, { ok: true, task: t, alreadyFinished: true });
    }
    t.status = 'failed';
    t.error = {
      code: 'ERR_USER_CANCELLED',
      message: '任务已由用户主动中止',
      suggestion: '如需重新执行，可随时修改指令或点击“一键重试”',
    };
    t.finishedAt = Date.now();
    t.durationMs = t.finishedAt - t.createdAt;
    const runningStep = t.steps.find((s) => s.status === 'running');
    if (runningStep) runningStep.status = 'failed';

    const dev = devices.get(t.device);
    if (dev && dev.isReal) {
      if (!dev.cancelTaskIds.includes(t.id)) dev.cancelTaskIds.push(t.id);
      if (dev.currentTaskId === t.id) {
        dev.currentTaskId = null;
        dev.status = 'idle';
      }
      wakeClaimWaiters(dev.id);
      emitDevices();
    }
    persist(t);
    emitUpdate(t);
    return json(res, 200, { ok: true, task: t });
  }

  // 查询单个任务
  if (req.method === 'GET' && p.startsWith('/api/tasks/')) {
    const id = decodeURIComponent(p.slice('/api/tasks/'.length));
    const t = tasks.get(id);
    return t ? json(res, 200, { ok: true, task: t }) : json(res, 404, { ok: false, message: '任务不存在' });
  }

  // 任务列表
  if (req.method === 'GET' && p === '/api/tasks') {
    return json(res, 200, { ok: true, tasks: taskOrder.map((id) => tasks.get(id)).reverse() });
  }

  // 运营统计
  if (req.method === 'GET' && p === '/api/stats') {
    return json(res, 200, { ok: true, stats: computeStats() });
  }

  // SSE 实时事件流
  if (req.method === 'GET' && p === '/api/events') {
    res.writeHead(200, {
      'Content-Type': 'text/event-stream; charset=utf-8',
      'Cache-Control': 'no-cache',
      Connection: 'keep-alive',
    });
    res.write(`data: ${JSON.stringify({ type: 'connected', devices: listDevices() })}\n\n`);
    sseClients.add(res);
    req.on('close', () => sseClients.delete(res));
    return;
  }

  // ---------------- 实机 Agent 专用协议 API ----------------

  // 1. Agent 注册
  if (req.method === 'POST' && p === '/api/agent/register') {
    if (!checkAgentAuth(req, res)) return;
    const body = await readBody(req);
    const deviceId = String(body.deviceId || '').trim();
    if (!deviceId || deviceId === SIM_DEVICE_ID) {
      return json(res, 400, { ok: false, message: 'deviceId 无效' });
    }
    const existing = devices.get(deviceId);
    const now = Date.now();
    const dev = {
      id: deviceId,
      name: String(body.name || deviceId),
      platform: String(body.platform || 'Unknown'),
      osVersion: String(body.osVersion || ''),
      agentVersion: String(body.agentVersion || '0.2.0'),
      mode: body.mode === 'execute' ? 'execute' : 'dry-run',
      isReal: true,
      online: true,
      status: 'idle',
      paused: Boolean(body.paused),
      pausedBy: body.paused ? 'local' : null,
      capabilities: Array.isArray(body.capabilities) ? body.capabilities : ['movie_play', 'meeting_join', 'meeting_create'],
      installedApps: body.installedApps || {},
      currentTaskId: null,
      lastSeen: now,
      onlineSince: existing && existing.online ? existing.onlineSince : now,
      heartbeatCount: (existing ? existing.heartbeatCount : 0) + 1,
      cancelTaskIds: existing ? existing.cancelTaskIds : [],
    };
    devices.set(deviceId, dev);
    emitDevices();
    console.log(`[agent] 真机已注册: ${dev.id} (${dev.platform}, mode=${dev.mode})`);
    return json(res, 200, { ok: true, device: serializeDevice(dev), control: getAgentControl(dev) });
  }

  // 2. Agent 心跳（同步本机状态与远程暂停/取消指令）
  if (req.method === 'POST' && p === '/api/agent/heartbeat') {
    if (!checkAgentAuth(req, res)) return;
    const body = await readBody(req);
    const deviceId = String(body.deviceId || '').trim();
    const dev = devices.get(deviceId);
    if (!dev || !dev.isReal) {
      return json(res, 404, { ok: false, needRegister: true, message: '设备未注册，请重新 register' });
    }
    const wasOffline = !dev.online;
    dev.online = true;
    dev.lastSeen = Date.now();
    dev.heartbeatCount += 1;
    if (body.status) dev.status = String(body.status);
    if (body.installedApps) dev.installedApps = body.installedApps;
    if (typeof body.localPaused === 'boolean') {
      // 本地 HUD 显式切换暂停时同步给服务端
      if (body.localPaused && !dev.paused) {
        dev.paused = true;
        dev.pausedBy = 'local';
      } else if (!body.localPaused && dev.paused && dev.pausedBy === 'local') {
        dev.paused = false;
        dev.pausedBy = null;
      }
    }
    if (body.currentTaskId !== undefined) dev.currentTaskId = body.currentTaskId;
    if (wasOffline || body.forceSync) emitDevices();
    return json(res, 200, { ok: true, device: serializeDevice(dev), control: getAgentControl(dev) });
  }

  // 3. Agent 原子领单（Long-Poll，零依赖准实时派单）
  if (req.method === 'POST' && p === '/api/agent/claim') {
    if (!checkAgentAuth(req, res)) return;
    const body = await readBody(req);
    const deviceId = String(body.deviceId || '').trim();
    const waitMs = Math.min(Math.max(Number(body.waitMs || 15000), 500), 25000);
    const dev = devices.get(deviceId);
    if (!dev || !dev.isReal) {
      return json(res, 404, { ok: false, needRegister: true, message: '设备未注册' });
    }
    dev.online = true;
    dev.lastSeen = Date.now();

    const tryClaim = () => {
      if (dev.paused) return null;
      const next = findNextQueuedTaskForDevice(deviceId);
      if (!next) return null;
      next.status = 'executing';
      next.lastProgressAt = Date.now();
      dev.status = 'busy';
      dev.currentTaskId = next.id;
      emitUpdate(next);
      emitDevices();
      return next;
    };

    const immediate = tryClaim();
    if (immediate || dev.paused) {
      return json(res, 200, { ok: true, task: immediate, control: getAgentControl(dev) });
    }

    // 挂起等待新任务或控制变更
    let finished = false;
    let timer = null;
    const waiters = claimWaiters.get(deviceId) || new Set();
    claimWaiters.set(deviceId, waiters);

    const finish = () => {
      if (finished) return;
      finished = true;
      if (timer) clearTimeout(timer);
      waiters.delete(finish);
      const claimed = tryClaim();
      json(res, 200, { ok: true, task: claimed, control: getAgentControl(dev) });
    };

    waiters.add(finish);
    timer = setTimeout(finish, waitMs);
    req.on('close', () => {
      finished = true;
      if (timer) clearTimeout(timer);
      waiters.delete(finish);
    });
    return;
  }

  // 4. Agent 上报步骤级进度
  const progressMatch = p.match(/^\/api\/agent\/tasks\/([^/]+)\/progress$/);
  if (req.method === 'POST' && progressMatch) {
    if (!checkAgentAuth(req, res)) return;
    const taskId = decodeURIComponent(progressMatch[1]);
    const t = tasks.get(taskId);
    if (!t) return json(res, 404, { ok: false, message: '任务不存在' });
    const body = await readBody(req);
    const dev = devices.get(t.device);
    if (dev && dev.isReal) dev.lastSeen = Date.now();

    if (t.status === 'failed' && t.error && t.error.code === 'ERR_USER_CANCELLED') {
      return json(res, 200, { ok: true, cancelled: true, task: t });
    }

    t.lastProgressAt = Date.now();
    if (Array.isArray(body.steps)) {
      t.steps = body.steps;
    } else if (typeof body.stepIndex === 'number') {
      const idx = body.stepIndex;
      while (t.steps.length <= idx) {
        t.steps.push({ name: `步骤 ${t.steps.length + 1}`, detail: '', status: 'pending' });
      }
      const step = t.steps[idx];
      if (body.name) step.name = String(body.name);
      if (body.detail !== undefined) step.detail = String(body.detail);
      if (body.status) step.status = String(body.status);
      if (typeof body.durationMs === 'number') step.durationMs = body.durationMs;
      if (body.screenshotUrl) step.screenshotUrl = String(body.screenshotUrl);
    }
    emitUpdate(t);
    return json(res, 200, { ok: true, cancelled: false, task: t, control: dev ? getAgentControl(dev) : null });
  }

  // 5. Agent 上报成功结果
  const completeMatch = p.match(/^\/api\/agent\/tasks\/([^/]+)\/complete$/);
  if (req.method === 'POST' && completeMatch) {
    if (!checkAgentAuth(req, res)) return;
    const taskId = decodeURIComponent(completeMatch[1]);
    const t = tasks.get(taskId);
    if (!t) return json(res, 404, { ok: false, message: '任务不存在' });
    const body = await readBody(req);

    if (t.status === 'failed' && t.error && t.error.code === 'ERR_USER_CANCELLED') {
      return json(res, 200, { ok: true, ignored: true, task: t });
    }

    t.status = 'success';
    t.result = {
      summary: String((body.result && body.result.summary) || '任务已完成'),
      link: (body.result && body.result.link) || null,
      linkText: (body.result && body.result.linkText) || null,
      metadata: (body.result && body.result.metadata) || {},
    };
    if (Array.isArray(body.evidence)) t.evidence = body.evidence;
    t.steps.forEach((s) => { if (s.status === 'running' || s.status === 'pending') s.status = 'done'; });
    t.finishedAt = Date.now();
    t.lastProgressAt = t.finishedAt;
    t.durationMs = t.finishedAt - t.createdAt;

    const dev = devices.get(t.device);
    if (dev && dev.isReal) {
      dev.lastSeen = Date.now();
      dev.status = 'idle';
      dev.currentTaskId = null;
      emitDevices();
    }
    persist(t);
    emitUpdate(t);
    return json(res, 200, { ok: true, task: t });
  }

  // 6. Agent 上报失败与降级信息
  const failMatch = p.match(/^\/api\/agent\/tasks\/([^/]+)\/fail$/);
  if (req.method === 'POST' && failMatch) {
    if (!checkAgentAuth(req, res)) return;
    const taskId = decodeURIComponent(failMatch[1]);
    const t = tasks.get(taskId);
    if (!t) return json(res, 404, { ok: false, message: '任务不存在' });
    const body = await readBody(req);

    t.status = 'failed';
    const err = body.error || {};
    t.error = {
      code: String(err.code || 'ERR_AGENT_EXECUTION'),
      message: String(err.message || '真机执行失败'),
      suggestion: String(err.suggestion || '请检查电脑端应用状态后点击“一键重试”'),
      degradedToGuide: Boolean(err.degradedToGuide),
      localScreenshotPath: err.localScreenshotPath || null,
    };
    if (typeof err.failedStepIndex === 'number' && t.steps[err.failedStepIndex]) {
      t.steps[err.failedStepIndex].status = 'failed';
    } else {
      const running = t.steps.find((s) => s.status === 'running');
      if (running) running.status = 'failed';
    }
    if (Array.isArray(body.evidence)) t.evidence = body.evidence;
    t.finishedAt = Date.now();
    t.lastProgressAt = t.finishedAt;
    t.durationMs = t.finishedAt - t.createdAt;

    const dev = devices.get(t.device);
    if (dev && dev.isReal) {
      dev.lastSeen = Date.now();
      dev.status = 'idle';
      dev.currentTaskId = null;
      emitDevices();
    }
    persist(t);
    emitUpdate(t);
    return json(res, 200, { ok: true, task: t });
  }

  // 7. Opt-in 诊断截图上传（仅当 Agent 显式启用 --upload-screenshots 时触发）
  const shotMatch = p.match(/^\/api\/agent\/tasks\/([^/]+)\/screenshot$/);
  if (req.method === 'POST' && shotMatch) {
    if (!checkAgentAuth(req, res)) return;
    const taskId = decodeURIComponent(shotMatch[1]).replace(/[^a-zA-Z0-9_-]/g, '');
    const t = tasks.get(taskId);
    if (!t) return json(res, 404, { ok: false, message: '任务不存在' });
    let body;
    try {
      body = await readBody(req, 5 * 1024 * 1024);
    } catch (e) {
      return json(res, 413, { ok: false, message: '截图体积超过 5MB 上限' });
    }
    if (!body.dataBase64) return json(res, 400, { ok: false, message: '缺少 dataBase64' });
    const stage = String(body.stage || 'capture').replace(/[^a-zA-Z0-9_-]/g, '');
    const taskDir = path.join(EVIDENCE_DIR, taskId);
    fs.mkdirSync(taskDir, { recursive: true });
    const filename = `${Date.now()}-${stage}.png`;
    fs.writeFileSync(path.join(taskDir, filename), Buffer.from(body.dataBase64, 'base64'));
    const urlPath = `/api/evidence/${taskId}/${filename}`;
    t.evidence = t.evidence || [];
    t.evidence.push({ stage, url: urlPath, createdAt: Date.now() });
    emitUpdate(t);
    return json(res, 201, { ok: true, url: urlPath });
  }

  json(res, 404, { ok: false, message: 'Not Found' });
});

loadHistory();
seedDemoData();
server.listen(PORT, process.env.LISTEN_HOST || undefined, () => {
  PORT = server.address().port;
  if (process.send) process.send({ port: PORT });
  const netInfo = getNetworkInfo();
  const host = process.env.LISTEN_HOST === '127.0.0.1' ? '127.0.0.1' : 'localhost';
  console.log('');
  console.log('  🦞 龙虾脑 v0.2 任务引擎已启动（支持实机 Agent + 模拟演示双模式）');
  console.log(`  · 本机入口     http://${host}:${PORT}/`);
  if (host === '127.0.0.1') console.log('  · 仅限本机访问，手机不可连接');
  else console.log(`  · 手机扫码地址 ${netInfo.primaryUrl}`);
  console.log(`  · 运营数据看板 http://${host}:${PORT}/dashboard`);
  console.log(`  · 真机接入命令 python3 agent/windows_agent.py --server http://${host}:${PORT} --execute`);
  if (AGENT_TOKEN) console.log('  · Agent 鉴权   已启用（请为 Agent 设置相同的 AGENT_TOKEN）');
  console.log('');
});
