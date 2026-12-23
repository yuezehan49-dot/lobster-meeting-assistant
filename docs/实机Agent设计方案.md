# 「龙虾脑」实机 Agent 设计方案（v0.2 真机可靠版）

> 本文档承接 [PRD 可行性报告](PRD-可行性报告.md) 第 6–8 章（技术可行性、v0.2 真机可靠路线图、风险与对策）与 [产品方案](产品方案.md)，给出**可落地、可运维、可观测、安全可控**的实机 Agent 完整架构与工程设计。

---

## 1. 设计目标与解决的核心问题

v0.1 Demo 已验证产品闭环，但原有的 `agent/windows_agent.py` 仅是演示原型，存在 6 个阻塞真机落地的关键缺陷：

| v0.1 原型问题 | 真实运行后果 | v0.2 实机 Agent 解法 |
|---|---|---|
| 服务端总是走 `SimulatedAgent`，未真正下发任务给 Agent | 手机端看到的“成功”与电脑实际动作脱节 | 服务端引入设备注册中心 + 原子领单（Long-Poll Claim）+ 实时步骤回传 |
| 使用 `pyautogui.typewrite("今日热映电影")` | `typewrite` 仅支持 ASCII，中文输入静默失效 | 改为 **API/协议直达 → UIA ValuePattern → 剪贴板粘贴** 三层文本输入 |
| 使用固定像素坐标点击 + 盲等 `sleep(3)` | 不同分辨率/DPI 缩放/弹窗必失败 | 改为 **协议 URI + Windows UI Automation 控件树 + Playwright DOM + 显式等待** |
| 无设备心跳、无任务超时看门狗 | 电脑断网或软件卡死，手机端永久停在“执行中” | 5s 心跳 + 15s 离线判定 + 服务端步骤/总耗时 Watchdog 自动判超时 |
| 无可视化控制权与失败降级 | 违反 PRD §8.2 安全原则（电脑被操控不可见/不可暂停） | 常驻桌面浮窗 HUD（一键暂停/中止）+ 失败自动弹桌面引导卡片（PRD §8.1） |
| 无法验证/返回真实结果 | 电影永远返回硬编码《沙丘2》、建会返回假会议号 | 真实检索 B 站热映视频返回真实标题+链接；建会读取剪贴板/控件回传真实会议号 |

### v0.2 核心验收目标（对齐 PRD §5 & §7）
- **真机任务完成率** ≥ 80%（内测目标 ≥ 85%）
- **端到端派单延迟** < 500ms（通过 HTTP Long-Poll 实现，零额外依赖）
- **隐私合规默认安全**：默认仅本地留存诊断截图，**不向云端上传屏幕画面**（PRD §8.2）
- **用户控制权优先**：本地 HUD 与手机端均可一键暂停/恢复、随时中止任务

---

## 2. 总体架构

```
┌────────────────────────┐            SSE 实时流 / HTTP            ┌──────────────────────────────────────┐
│    手机端 & 运营看板     │ ◀────────────────────────────────────▶ │         龙虾脑任务引擎 (server.js)       │
│  - 设备选择 / 真机状态   │                                        │  - NLU 意图与参数解析 (白名单拦截)     │
│  - 步骤级实时进度        │                                        │  - 设备注册表 & 心跳监控 (15s 离线)     │
│  - 一键暂停 / 取消 / 重试│                                        │  - 任务路由 (真机优先 / 模拟演示回退)   │
└────────────────────────┘                                        │  - 原子领单队列 (Long-Poll Claim)      │
                                                                  │  - Watchdog 超时看门狗 & 指标聚合     │
                                                                  └──────────────────┬───────────────────┘
                                                                                     │ HTTP Long-Poll + JSON
                                                                                     │ (Bearer Token 可选鉴权)
                                                                                     ▼
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                 实机 Agent (agent/lobster_agent)                                          │
│                                                                                                          │
│  ┌───────────────────┐   ┌────────────────────┐   ┌───────────────────────┐   ┌──────────────────────┐  │
│  │  Protocol Client  │   │   Safety & Guard   │   │  Desktop Control HUD  │   │  Evidence Archiver   │  │
│  │  - register       │   │  - 意图/参数二次白名单│   │  - 始终可见运行态浮窗  │   │  - 执行前/后/失败截图 │  │
│  │  - heartbeat (5s) │   │  - 本地/远程暂停同步 │   │  - 一键暂停 / 中止任务 │   │  - 默认仅落本地磁盘   │  │
│  │  - long-poll claim│   │  - 步骤前取消检查   │   │  - 失败降级引导卡片   │   │  - 显式开启才允许上传 │  │
│  │  - progress/result│   │  - PyAutoGUI角落急停│   │  - 剪贴板自动预填     │   │  - 结构化审计日志     │  │
│  └─────────┬─────────┘   └──────────┬─────────┘   └───────────┬───────────┘   └──────────┬───────────┘  │
│            └────────────────────────┴─────────────┬───────────┴──────────────────────────┘              │
│                                                   ▼                                                     │
│                              ┌─────────────────────────────────────────┐                                │
│                              │        Scenario Executors (白名单场景)    │                                │
│                              │  - movie_play    (热映电影检索+播放)      │                                │
│                              │  - meeting_join  (腾讯会议自动入会+静音)  │                                │
│                              │  - meeting_create(快速建会+回传邀请)      │                                │
│                              └────────────────────┬────────────────────┘                                │
│                                                   ▼                                                     │
│                              ┌─────────────────────────────────────────┐                                │
│                              │         OS Automation Drivers           │                                │
│                              │  - WindowsDriver: UIA(pywinauto/uiauto) │                                │
│                              │    + WinReg/Path 探测 + Edge/Chrome     │                                │
│                              │    + PowerShell 剪贴板 + pyautogui 兜底 │                                │
│                              │  - MacOSDriver: open + AppleScript      │                                │
│                              │    + pbcopy/pbpaste + screencapture     │                                │
│                              └─────────────────────────────────────────┘                                │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

### 为什么选「HTTP Long-Poll + 零外部硬依赖内核」？
1. **无公网暴露面**：Agent 位于用户内网 Windows 电脑上，主动出站访问服务端，无需端口映射、无需开放远程桌面端口。
2. **准实时派单**：`POST /api/agent/claim` 挂起最长 15s，一旦手机端提交任务立即唤醒响应，派单延迟 < 200ms；同时兼容企业代理/防火墙，且服务端继续保持 Node.js 零第三方依赖。
3. **渐进式能力探测**：Agent 核心（网络、心跳、HUD、协议唤起、B 站 API 检索）仅用 Python 标准库；安装 `pywinauto` / `uiautomation` / `playwright` / `Pillow` 后自动解锁完整 UIA 控件树与浏览器 DOM 精确控制。

---

## 3. 通信协议与任务状态机

### 3.1 完整任务状态机
```
received ──▶ parsing ──▶ queued ──▶ executing ──▶ success
               │            │            │
               │(解析失败)   │(用户取消/   │(执行失败/超时/取消)
               ▼            │ 设备离线)   ▼
             failed ◀───────┴───────── failed
```
- **原子领单**：只有处于 `queued` 且归属该设备（或 `auto`）的任务才能被单个 Agent 原子 `claim`，彻底杜绝多 Agent 重复执行或与模拟器竞态。
- **双端取消**：手机端调用 `POST /api/tasks/:id/cancel` 后，服务端标记任务已取消并通过下次 heartbeat / progress 响应中的 `control.cancelTaskIds` 通知 Agent；Agent 在每个步骤执行前检查取消标记并立即中止。

### 3.2 Agent API 契约

| 接口 | 方法 | 说明 |
|---|---|---|
| `/api/agent/register` | `POST` | 上报 `deviceId`, `name`, `platform`, `osVersion`, `agentVersion`, `mode`(`execute`/`dry-run`), `capabilities`, `installedApps` |
| `/api/agent/heartbeat` | `POST` | 每 5s 上报 `deviceId`, `status`, `paused`, `currentTaskId`, `installedApps`；服务端返回 `control: { paused, cancelTaskIds }` |
| `/api/agent/claim` | `POST` | Long-Poll 领单（`deviceId`, `waitMs`），有任务时立刻返回 `{ task }`，支持被暂停指令提前唤醒 |
| `/api/agent/tasks/:id/progress` | `POST` | 步骤级进度上报（`stepIndex`, `status`, `name`, `detail`, `durationMs`），服务端立即 SSE 推送给手机端 |
| `/api/agent/tasks/:id/complete` | `POST` | 上报真实结果（`summary`, `link`, `linkText`, `metadata`, `evidence`） |
| `/api/agent/tasks/:id/fail` | `POST` | 上报结构化异常（`code`, `message`, `suggestion`, `failedStepIndex`, `degradedToGuide`, `evidence`） |
| `/api/agent/tasks/:id/screenshot` | `POST` | **仅用户显式启用 `--upload-screenshots` 时调用**，上传诊断截图供排查 |
| `/api/devices/:id/pause` / `resume` | `POST` | 手机端/看板远程一键暂停或恢复电脑端 Agent |
| `/api/tasks/:id/cancel` / `retry` | `POST` | 手机端取消运行中任务 / 一键重试失败任务（记录 `retryOf` 用于计算异常自愈率） |

---

## 4. 四层渐进定位与降级策略（核心可靠性设计）

针对 PRD §8.1「桌面自动化脆弱性」，每个场景严格遵循**由稳到柔**的四层降级链，绝不把盲点像素坐标作为主路径：

```
Layer 1: 协议 URI & 公开 API（最稳，零 UI 依赖）
   │ 失败或需要界面交互
   ▼
Layer 2: 语义控件树（Windows UI Automation / Playwright DOM）
   │ 控件改版未命中
   ▼
Layer 3: 受控快捷键 + 剪贴板粘贴（无坐标、支持中文）
   │ 仍无法确认成功 / 软件未安装 / 登录弹窗阻断
   ▼
Layer 4: 失败存档 + 桌面引导卡片降级（Degraded Guide Card）
         - 本地保存现场截图
         - 会议码/链接自动写入剪贴板
         - 电脑屏幕弹出置顶引导卡片
         - 手机端收到明确错误码 + 人话原因 + 修复建议
```

### 4.1 场景 A：搜索热门电影并播放相关视频（`movie_play`）
1. **步骤 1 · 环境与权限校验**：检查 Agent 未暂停、浏览器可用、任务未取消。
2. **步骤 2 · 实时检索热映电影视频**：
   - 从指令提取可选检索词（如“科幻片”→`热门科幻电影`；默认`今日热映电影 预告 影评`）。
   - 调用 B 站公开检索接口（带规范 User-Agent 与超时保护），按播放量/热度筛选真实视频，拿到**真实标题、UP 主、播放页 URL (`https://www.bilibili.com/video/BV...`)**；若网络受限则优雅降级为直达 B 站热映电影搜索结果页。
3. **步骤 3 · 浏览器打开并触发播放**：
   - **优先路径（Playwright 模式，如已安装）**：以可见模式打开播放页，等待 `<video>` 就绪，尝试点击播放并确认非暂停态。
   - **零依赖真机路径（默认即用）**：通过操作系统原生命令唤起 Edge/Chrome/默认浏览器直接打开真实视频播放页，激活浏览器前台窗口。
4. **步骤 4 · 本地证据存档与真实结果回传**：
   - 本地保存执行后截图（默认不上传）。
   - 向手机端回传**真实电影/视频标题 + 可点击播放链接 + 执行模式标签**。

### 4.2 场景 B1：加入腾讯会议（`meeting_join`）
1. **步骤 1 · 参数二次校验 & 软件探测**：
   - Agent 侧再次正则校验 `meetingCode` 为 3–11 位数字。
   - Windows 上扫描注册表（`HKCU/HKLM Uninstall` + `wemeet` URI Handler）及常见安装目录定位 `wemeetapp.exe`；macOS 上检测 `/Applications/TencentMeeting.app`。若未安装直接返回 `ERR_APP_NOT_INSTALLED` 并弹引导卡片。
2. **步骤 2 · 唤起客户端**：
   - 优先通过 `wemeet://page/inmeeting?meeting_code=<code>` 唤起，或直接启动客户端进程并等待主窗口就绪（显式轮询窗口句柄，最长达 12s，拒绝盲 `sleep`）。
   - 若检测到登录界面（“微信登录 / 手机号登录”），立刻停止点击并返回 `ERR_LOGIN_REQUIRED`。
3. **步骤 3 · UI Automation 控件定位与填码（Windows）**：
   - 通过 `pywinauto(backend='uia')`（备选 `uiautomation`）在腾讯会议主窗口查找并点击「加入会议」按钮（多文案匹配：`加入会议` / `Join Meeting`）。
   - 在入会弹窗定位会议号输入框（`Edit` 控件，`Name` 含“会议号”），使用 `ValuePattern` 或**剪贴板粘贴**填入会议码（彻底避免输入法状态干扰）。
   - 若指定了昵称，同理填入昵称输入框。
4. **步骤 4 · 安全静音护栏（PRD §8.2 强制）**：
   - 入会前检查「开启麦克风」「开启摄像头」复选框（`CheckBox`），若为勾选状态则自动取消勾选；勾选「自动连接音频」。
   - 点击「加入会议」确认按钮，等待进入会中窗口；进入后再做一次静音状态核验（未命中 UIA 时兜底 `Alt+A`）。
5. **步骤 5 · 失败降级 & 结果回传**：
   - 任一控件未命中时，自动将会议码写入系统剪贴板、弹出本地「一键辅助入会」引导卡片，并向手机端回传结构化错误（`ERR_UI_LOCATOR_FAILED` / `ERR_MEETING_JOIN_FAILED`）。

### 4.3 场景 B2：创建腾讯会议（`meeting_create`）
1. **步骤 1 · 软件探测与唤起**：检测腾讯会议客户端并激活主窗口。
2. **步骤 2 · 快速建会**：通过 UIA 点击「快速会议」→ 确保麦克风/摄像头默认关闭 → 点击「进入会议」。
3. **步骤 3 · 提取真实会议号与邀请链接**：
   - 优先通过 UIA 控件树点击「复制邀请」/ 会议信息按钮，或触发快捷键 `Alt+S`；
   - 读取系统剪贴板文本，正则提取真实 9–11 位会议号与 `https://meeting.tencent.com/...` 邀请链接；
   - 回传真实会议号与邀请链接到手机端（同时保留在电脑剪贴板方便直接转发）。

---

## 5. 错误码体系扩展（兼容并补齐 PRD §3.4）

| 错误码 | 触发场景 | 责任层 | 降级行为 |
|---|---|---|---|
| `ERR_EMPTY_INPUT` | 指令为空 | Server NLU | 提示输入示例 |
| `ERR_MISSING_PARAM` | 加入会议缺少会议码 | Server NLU | 引导补充会议码 |
| `ERR_MEETING_CODE` | 会议码非 3–11 位数字 | Server + Agent 双重校验 | 提示正确格式 |
| `ERR_UNSUPPORTED` | 超出白名单场景 | Server + Agent 双重校验 | 列出当前支持清单 |
| `ERR_DEVICE_OFFLINE` | 指定真机离线 / 心跳丢失 | Server | 提示检查 Agent 或切换模拟模式 |
| `ERR_AGENT_PAUSED` | 用户已开启暂停接管 | Server / Agent | 提示点击「恢复控制」后重试 |
| `ERR_USER_CANCELLED` | 用户在手机端或 PC HUD 中止任务 | Server / Agent | 立即停止后续步骤 |
| `ERR_APP_NOT_INSTALLED` | PC 未安装腾讯会议或浏览器 | Agent | 弹出安装引导卡片 + 下载指引 |
| `ERR_LOGIN_REQUIRED` | 腾讯会议未登录被登录页阻塞 | Agent | 弹出桌面登录提醒卡片 |
| `ERR_UI_LOCATOR_FAILED` | 软件改版或弹窗遮挡导致控件未找到 | Agent | 会议码入剪贴板 + 桌面引导卡片 + 本地截图存档 |
| `ERR_AGENT_TIMEOUT` | 步骤或整任务超时 / Agent 失联 | Server Watchdog / Agent | 建议检查电脑状态后一键重试 |

---

## 6. 安全与隐私护栏（对齐 PRD §8.2）

1. **双端意图白名单**：即使服务端被篡改下发非白名单意图，Agent 侧仍硬编码仅允许 `movie_play`、`meeting_join`、`meeting_create`，**绝不提供任意 Shell / 任意点击 / 文件读写接口**。
2. **默认 Dry-Run 安全阀**：命令行默认处于 `--dry-run` 模式，只有用户显式传入 `--execute` 才会真实操控电脑。
3. **常驻可视控制权（HUD）**：执行期间桌面右上角常驻状态浮窗，清晰标注“龙虾脑运行中”，提供**一键暂停**与**中止当前任务**按钮；同时保留鼠标移至屏幕左上角急停（PyAutoGUI Failsafe）。
4. **隐私最小化（本地截图默认不上传）**：执行前/后/失败截图仅保存在本机 `agent/evidence/<task_id>/` 供用户自查或线下排障；**仅当用户主动开启 `--upload-screenshots` 时才上传**，严格遵守 PRD「MVP 默认不回传屏幕画面」。
5. **可选令牌鉴权**：服务端配置 `AGENT_TOKEN` 后，所有 `/api/agent/*` 接口强制校验 `X-Agent-Token` / `Authorization: Bearer`。

---

## 7. 运维自检与 Windows 部署（`--doctor`）

实机 Agent 提供内置诊断命令：
```bash
python agent/windows_agent.py --doctor
```
自动检查并输出结构化体检报告：
- 操作系统 / Python 版本 / 屏幕分辨率与 DPI 缩放
- 服务端连通性 & 鉴权状态
- 浏览器探测（Edge / Chrome / 默认浏览器）
- 腾讯会议安装路径与 `wemeet://` 协议注册状态
- 自动化引擎就绪度（`pywinauto` UIA、`uiautomation`、`playwright`、`pyautogui`、`pyperclip`、`Pillow`、`tkinter` HUD）
- 给出缺失依赖的一键修复命令，大幅降低 50 人内测期的环境排查成本。
