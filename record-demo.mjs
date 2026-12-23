// Record only the temporary simulator. Never connect to a user's existing controller.
import { chromium } from 'playwright';
import path from 'node:path';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';
import startServer from './tests/isolated-server.cjs';

const out = fileURLToPath(new URL('./deliverables/', import.meta.url));
fs.mkdirSync(out, { recursive: true });
const target = path.join(out, 'lobster-demo-' + Date.now() + '.webm');
const server = await startServer();
let browser;
try {
  browser = await chromium.launch();
  const size = { width: 1280, height: 900 };
  const context = await browser.newContext({ viewport: size, recordVideo: { dir: out, size } });
  const page = await context.newPage();
  const video = page.video();
  await page.goto(server.url);
  await page.selectOption('#deviceSelect', 'SIM-WIN-DEMO');
  async function run(instruction, status) {
    await page.fill('#instruction', instruction);
    await page.waitForTimeout(950);
    await page.click('#sendBtn');
    const task = page.locator('#taskSection').filter({ hasText: instruction });
    await task.locator('.status-badge.' + status).waitFor({ timeout: 25000 });
    await page.waitForTimeout(2800);
  }
  await run('搜索一部热门电影并播放相关视频', 'success');
  await run('加入腾讯会议，会议码1234', 'success');
  await run('加入会议但忘了会议码', 'failed');
  await page.goto(server.url + '/dashboard');
  await page.addStyleTag({ content: '.qr-banner { display: none }' });
  await page.waitForSelector('#kpiTotal');
  await page.waitForTimeout(3000);
  await page.mouse.wheel(0, 520);
  await page.waitForTimeout(3000);
  await context.close();
  await video.saveAs(target);
  await video.delete();
  console.log('已保存模拟演示', target);
} finally {
  try { await browser?.close(); } finally { await server.stop(); }
}
