<div align="center">
<img src="public/assets/lobster.svg" alt="龙虾脑 · 会议助手" width="82">
<h1>龙虾脑 · 腾讯会议助手</h1>
<p>手机扫一次码，电脑帮你打开腾讯会议、按号入会或进入个人会议室。每一步都能在手机上看到。</p>
<p><code>Node.js</code> · <code>Python</code> · <code>SSE</code> · <code>Windows UI Automation</code> · <code>macOS</code> · <code>Swift / AppKit</code></p>
<p><a href="#quickstart">快速启动</a> · <a href="#phone">手机配对</a> · <a href="#desktop">电脑端接入</a> · <a href="#meetings">快速会议</a> · <a href="#api">接口</a> · <a href="#troubleshooting">排错</a></p>
</div>

[查看版本与修改日志](CHANGELOG.md) · [演示脚本](docs/启动说明.md) · [Agent 手册](agent/README.md) · [完整 PRD](docs/龙虾脑-PRD-完整版.md)

## 先看一次入会

在手机上点「输入会议码加入」，补全会议号。电脑端依次检查客户端、填写信息、核对音视频状态，并把结果传回手机。漏填号码时，任务会停在解析阶段，页面会说明缺少什么。

| ① 执行到哪一步了 | ② 完成后看结果 | ③ 忘记填会议号 |
| :---: | :---: | :---: |
| ![模拟入会，正在确认音视频开关](acceptance/steps.jpg) | ![模拟入会成功，展示步骤和耗时](acceptance/success.jpg) | ![没有识别到会议码，提示修改后重试](acceptance/missing.jpg) |

以上是 **内置模拟器** 的实际页面截图。`1234` 只用于示范。模拟结果中的「成功」表示演示流程走完，电脑没有加入任何会议。

> [!IMPORTANT]
> 只看效果，安装 Node.js 就能运行。接入电脑需要 Python Agent。**Mac 自动入会和建会另需「龙虾脑会议助手」**，本仓库提供连接代码和本机号码输入框，未包含该独立应用及其构建源码。没有它也能跑模拟、预演、查看看板和尝试打开客户端。

> [!WARNING]
> 这是独立开发的本地项目，与腾讯会议官方无隶属关系。请在自己控制的电脑和可信局域网中使用。默认服务可被局域网访问，提供明文 HTTP 和任务历史接口。请勿将端口映射到公网，也不要分享带控制权限的二维码。

<a id="quickstart"></a>

## 快速启动

### 只用电脑，先试模拟器

准备 Git、Node.js 18 或更高版本和 npm。在 macOS 或 Linux 终端运行以下命令。

```bash
git clone https://github.com/yuezehan49-dot/lobster-meeting-assistant.git
cd lobster-meeting-assistant
npm ci
LISTEN_HOST=127.0.0.1 npm start
```

在 Windows PowerShell 中，前三条命令相同，最后一条换成下面两行。

```powershell
$env:LISTEN_HOST = "127.0.0.1"
npm start
```

1. 打开 [控制页](http://127.0.0.1:3399/)，在顶部设备列表选 **WIN-DEMO（内置模拟器） · 模拟演示**。即使同时有真机在线，本次选择也只走模拟器。
2. 输入 `加入腾讯会议，会议码1234`，点「执行任务」。等任务卡显示「成功」，查看每个步骤和总耗时。
3. 试一次 `加入腾讯会议`，观察缺参提示。再输入完整示例，或用「修改后重试」补全。
4. 打开 [运营看板](http://127.0.0.1:3399/dashboard)，对照任务编号查看刚才的记录。按 `Ctrl+C` 可停止服务。

只想浏览界面时，克隆后也可以跳过 `npm ci`，直接运行 `LISTEN_HOST=127.0.0.1 node server.js`。缺少 `qrcode` 时二维码接口会返回 503。无需数据库、模型密钥、腾讯云账号或前端编译步骤。

### 三种执行模式

| 控制页显示 | 任务字段 `executionMode` | 由谁执行 | 什么算成功 |
| --- | --- | --- | --- |
| 模拟演示 | `simulated` | Node 内置模拟器 | 模拟步骤结束。邀请、状态和耗时仅供演示 |
| 真机预演 | `dry-run` | 运行在电脑上的 Python Agent | 注册、领单、参数和预演流程走通。视频检索仍可能访问网络 |
| 真机执行 | `execute` | 显式开启 `--execute` 的 Agent | 执行器按平台返回结果。涉及会议时应同时核对客户端、会议号和音视频开关 |

**设备选「自动」时**，系统优先选在线且未暂停的真机，执行模式优先于预演，同模式优先空闲设备，再比较最近心跳。真机全部暂停时会提示暂停。没有在线真机时才回退到模拟器。多人或多台电脑同时运行时，请按设备名明确选择。

### 能说哪些话

| 输入或按钮 | 解析结果 | 实际动作 |
| --- | --- | --- |
| `帮我打开腾讯会议`、`启动腾讯会议` | `meeting_open` | 启动或切回客户端，检查前台窗口。到此为止 |
| `加入腾讯会议，会议码1234` | `meeting_join` | 模拟或预演可用短号。真机请替换为本人有权加入的完整号码 |
| `创建一个腾讯会议` | `meeting_create` | 尝试客户端原生建会入口。控件不可用时可能停止 |
| 「⚡ 快速会议」 | `meeting_create` | 仅对可用的执行设备生效。Mac 使用已配置的个人会议室 |
| `我想看科幻片`、`搜索一部热门电影并播放相关视频` | `movie_play` | 保留的视频演示场景。真机尝试打开 B 站视频或搜索页，自动播放受浏览器策略限制 |
| `加入腾讯会议`、`加入会议 12` | 参数错误 | 分别得到 `ERR_MISSING_PARAM`、`ERR_MEETING_CODE` |
| `帮我订一张高铁票` | `unsupported` | 超出白名单，拒绝执行 |

当前使用中文规则匹配和参数抽取。数字之间的空格和短横线会被合并。建议一次只给一个动作、一个会议号，避免误把其他数字当成会议号。昵称和主题能被解析，实际填写取决于平台和客户端。没有通用远程命令入口。

<a id="phone"></a>

## 用手机扫码配对

1. 停止上一步仅监听本机的服务。让手机和电脑连上同一可信 Wi-Fi，避免有客户端隔离的访客网络。
2. 在仓库根目录新开终端，运行 `npm start`。如沿用上面的 PowerShell 窗口，先执行 `Remove-Item Env:LISTEN_HOST -ErrorAction SilentlyContinue`。需要实机时建议先按下节设置 `AGENT_TOKEN`。
3. 在**运行服务的电脑**打开 [本机控制页](http://localhost:3399/)，点右上角「手机扫码」。也可以在 [本机看板](http://localhost:3399/dashboard) 找二维码。
4. 用手机系统相机扫码，保留打开的标签页。先在模拟器上试一句指令，再切换到指定的电脑。
5. 服务重启后重新扫码。如果只手输局域网地址，页面可能正常打开，但真实建会和按号入会会被拒绝。

| 常见入口 | 用途 |
| --- | --- |
| `/` 或 `/mobile` | 指令、设备选择、快捷按钮、当前任务和重试 |
| `/dashboard` | 扫码入口、设备状态、任务指标和最近流水 |
| `/api/health` | 检查服务版本及是否开启了 Agent 令牌 |
| `/api/network` | 排查服务选中的地址、网卡及二维码模块状态。请勿直接公开返回内容 |

二维码由本地服务生成。默认配置下，电脑从回环地址请求主入口二维码时，会额外附加一次服务生命周期内有效的控制凭据。手机把它存入当前标签页的 `sessionStorage`，再从地址栏移除。自定义 `PUBLIC_URL` 时不会附加这个凭据。局域网里的另一个浏览器打开看板，也无法靠远程看板生成带凭据的配对码。

<a id="desktop"></a>

## 让电脑接收指令

### 先做环境自检

推荐 Python 3.9 或更高版本。macOS 和 Windows 共用入口 `agent/windows_agent.py`，程序按实际操作系统选择驱动。以下以服务和 Agent 位于同一台电脑为例。

```bash
python3 agent/windows_agent.py --server http://127.0.0.1:3399 --doctor --json
python3 agent/windows_agent.py --server http://127.0.0.1:3399 --device-id DEMO-01 --name "会议电脑" --no-hud
```

第二条命令会持续执行。Windows 可将 `python3` 换成 `python`。打开看板，确认设备在线且模式为「真机预演」。在控制页选择这台电脑，发出 `打开腾讯会议`，结果应带有预演标识。通过后用 `Ctrl+C` 停止预演进程，再选择下面的真机方案。

| 自检字段 | 应该检查什么 |
| --- | --- |
| `server.ok` / `server.authRequired` | 服务是否可达、是否要求 Agent 令牌。健康检查通过后还要确认注册成功 |
| `apps.wemeet` / `apps.wemeetPath` | 客户端检测结果和本机路径 |
| `apps.uia` | 当前系统能否使用控件定位。Mac 还要看下面两项 |
| `apps.meetingHelper` | Mac 是否定位到符合要求的专用助手 |
| `apps.meetingAccessibility` | 专用助手能否操作腾讯会议 |
| `hudAvailable` | Python 是否能导入 Tkinter。无界面环境可加 `--no-hud` |
| `privacy.uploadScreenshots` | 默认关闭截图上传。发送诊断输出前请去掉本机路径和设备名 |

### 用同一个令牌启动服务和 Agent

`AGENT_TOKEN` 只保护 `/api/agent/*`，放在两个进程的环境中即可。下面的 macOS 示例会在同一终端生成临时值，后台启动服务，前台启动**预演**。先停掉已有的开发服务，避免端口冲突。需要从手机访问时，确保没有残留的 `LISTEN_HOST=127.0.0.1`。

```bash
export AGENT_TOKEN="$(openssl rand -hex 32)"
node server.js &
SERVER_PID=$!
python3 agent/windows_agent.py --server http://127.0.0.1:3399 --device-id DESK-01
```

停止前台 Agent 后，可在同一终端使用下面的真机命令连回该服务。使用结束后运行 `kill "$SERVER_PID"` 和 `unset AGENT_TOKEN`。Windows PowerShell 可用 `$env:AGENT_TOKEN = python -c "import secrets; print(secrets.token_hex(32))"` 生成，再从同一窗口用 `Start-Process node -ArgumentList "server.js"` 启动服务。单独新开的终端不会继承另一个终端临时设置的值。

### macOS

| 要做的事 | 所需条件 |
| --- | --- |
| 打开客户端 | 已安装腾讯会议，Agent 运行于已解锁的桌面会话。仅打开无需全局辅助功能权限 |
| 按号入会、尝试新建会议 | 已登录的 `/Applications/TencentMeeting.app`、单独安装的专用助手，以及该助手对腾讯会议的控制权限 |
| 使用个人会议室 | 满足上一项，首次填写还需要可运行 Swift / AppKit 的环境和本人账号的 10 位个人会议号 |

1. 先手动登录腾讯会议。打开「偏好设置 → 常规设置」，取消勾选「入会开启麦克风」和「入会开启摄像头」。保留首页和设置窗口，关闭多余对话框。
2. 若已安装配套助手，在「系统设置 → 隐私与安全 → 系统与 App 保护覆盖」中核对**仅允许该助手控制腾讯会议**。系统版本不同，入口名称可能不同。无需为此开放整台 Mac 的控制权限。
3. Agent 用 Spotlight 查找唯一一个 `local.lobster.meeting.control` 应用，检查 `Contents/MacOS/LobsterMeeting` 和代码签名标识。若有多份副本，可把 `LOBSTER_MEETING_HELPER` 设置为本人信任的助手 `.app` 绝对路径，再启动 Agent。该检查无法替代对来源的核实。
4. 自检确认条件满足后，再按下方命令启动真机模式。使用期间保持屏幕解锁，不要切换焦点或同时手动修改入会表单。

```bash
python3 agent/windows_agent.py --server http://127.0.0.1:3399 --device-id DESK-01 --name "会议电脑" --execute
```

如果没有配套应用，可阅读 [助手通信协议实现](agent/lobster_agent/drivers/meeting_helper.py) 和 [会议状态检查](agent/lobster_agent/executors/mac_meeting.py)。`personal_room.swift` 只负责输入个人号码，单独运行它无法完成会议控制。

### Windows 10 / 11

在能看到腾讯会议窗口的用户会话里运行。先确认客户端已安装、已登录，并手动关闭默认入会麦克风和摄像头。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r agent/requirements-windows.txt
.\.venv\Scripts\python.exe agent/windows_agent.py --server http://127.0.0.1:3399 --doctor --json
.\.venv\Scripts\python.exe agent/windows_agent.py --server http://127.0.0.1:3399 --device-id WIN-01 --execute
```

Windows 驱动使用 UI Automation 查找控件，必要时调用客户端协议、剪贴板和本机引导卡。安装位置特殊时可追加 `--wemeet-path` 指定程序路径。界面语言、版本、弹窗和焦点都会影响识别。请在电脑旁首次验证，特别是建会后的音视频开关和邀请信息。

更多参数见 [Agent 部署手册](agent/README.md)。当前没有提供 Linux 桌面会议驱动，Linux 可用于运行 Node 服务或体验模拟器。

<a id="meetings"></a>

## 「快速会议」到底会做什么

| 入口 | 提交时机 | 在 Mac 上的目标 |
| --- | --- | --- |
| 「打开腾讯会议」 | 点击后即下发 | 只显示客户端，适合先测试连通性 |
| 「输入会议码加入」 | 按钮先补全句首，填入完整会议号，发送后核对弹窗 | 加入邀请中指定的会议 |
| 「⚡ 快速会议」 | 按钮本身就是本次确认。已有配置时一次点击即可发出请求 | 进入本机保存的个人会议室，号码固定 |
| 输入 `发起快速会议` | 真实执行前弹窗确认 | 与快捷按钮使用相同的个人会议室路径 |
| 输入 `创建一个腾讯会议` | 真实执行前弹窗确认 | 尝试原生建会，客户端入口不可识别时返回提示 |
| 「在 Mac 上更换会议号并入会」 | 在相关错误卡中点击，再在 Mac 本地填写 | 保存新号码，并尝试立即加入 |

### 第一次用 Mac 个人会议室

1. 在腾讯会议点「头像 → 个人会议室」，确认是本人账号下的 **10 位个人会议号**。普通临时会议的号码不能代替它。
2. 手机选择在线、空闲且未暂停的「真机执行」设备，点「⚡ 快速会议」。
3. 第一次在 Mac 弹窗里输入号码，确认要进入后点「保存并入会」。取消填写会停止本次操作。后续点击将读取本地设置。
4. 如果出现密码、等候室、主持人审批或连接提示，请在客户端处理。看到「需确认」先检查电脑，避免重复提交。
5. 进入后核对会议身份、麦克风和摄像头。固定个人会议号可能被之前拿到号码的人再次使用，请按需要设置密码或等候室。

快捷按钮有进行中禁用和 1.5 秒防重复点击保护。忙碌、暂停、预演或只有模拟器时，不会通过这个按钮发起真实会议。Windows 的快捷入口尝试操控客户端原生快速会议，不使用 Mac 的个人号码文件。

### 我只想测试到提交前

选择「真机预演」，或在真机模式只执行「打开腾讯会议」。也可以在手动输入指令后停在确认弹窗并点「取消」。**不要用快捷会议按钮测试确认弹窗**。已提交给腾讯会议的动作无法靠「中止任务」撤销，需要在客户端离开或结束会议。

## 运营看板

![本地演示看板，含设备状态、完成率、耗时、近八小时柱状图、异常分布和最近任务](acceptance/dashboard.jpg)

截图使用全新数据目录和两次模拟请求，已隐藏扫码区域。第一次启动会写入 14 条模拟样本，因此示例中有 16 条任务、12 次成功和 4 次失败。这里的 75% 只描述这批数据。

| 指标 | 计算口径 |
| --- | --- |
| 累计任务 / 进行中 | 全部任务数 / 状态为接收、解析、排队或执行的任务数 |
| 任务完成率 | 成功数除以已结束任务数。失败、中止都进入分母 |
| 首次成功率 | 排除带 `retryOf` 的任务后计算成功率 |
| 异常自愈率 | 带 `retryOf` 的已结束任务中，重试成功的比例。没有重试时为 `null` |
| 真机完成 / 成功率 | 同时统计 `dry-run` 和 `execute`。如需衡量真实执行，按 `executionMode` 单独筛选 |
| P50 / 平均耗时 | 只纳入成功且耗时大于零的任务。接口单位为毫秒 |
| 趋势与流水 | 最近 8 个一小时窗口、意图分布、错误分布和最近 15 个任务 |

看板通过 SSE 接收更新，同时每隔 5 秒刷新一次。页面上的目标值来自产品设计，不代表实测承诺。

<a id="api"></a>

## 核心流程与本地接口

```mermaid
flowchart LR
    C["手机或电脑控制页"] -->|HTTP 指令| S["Node.js 服务"]
    S --> P{"白名单解析与设备选择"}
    P -->|模拟| M["内置模拟器"]
    P -->|真机| Q["按设备排队"]
    A["Python Agent"] -->|注册、心跳、长轮询| Q
    Q -->|返回任务| A
    A --> W["Windows UI Automation"]
    A --> H["macOS 客户端或专用助手"]
    M -->|步骤与结果| S
    A -->|步骤与结果| S
    S -->|SSE| C
    S -->|SSE 与统计| D["运营看板"]
    S -->|完成记录| F["本地 JSONL"]
```

### 发一个不会操作电脑的请求

先启动服务。下面这条命令显式指定 `SIM-WIN-DEMO`。即便已有真机在运行，也会走模拟分支。

```bash
curl -sS http://127.0.0.1:3399/api/tasks \
  -H 'Content-Type: application/json' \
  -d '{"instruction":"加入腾讯会议，会议码1234","deviceId":"SIM-WIN-DEMO"}'
```

HTTP 201 表示已接收任务。响应包含 `task.id`，请用它查询最终状态。下方脚本由 Node 直接取出编号并轮询，适合复制到 macOS / Linux 终端。

```bash
node --input-type=module <<'JS'
const api = 'http://127.0.0.1:3399/api';
const response = await fetch(api + '/tasks', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ deviceId: 'SIM-WIN-DEMO', instruction: '打开腾讯会议' })
});
if (!response.ok) throw new Error(await response.text());
const { task: created } = await response.json();
for (let i = 0; i < 30; i++) {
  const { task } = await (await fetch(api + '/tasks/' + created.id)).json();
  console.log(task.id, task.executionMode, task.status);
  if (['success', 'failed'].includes(task.status)) {
    console.log(task.result ?? task.error);
    break;
  }
  await new Promise(resolve => setTimeout(resolve, 500));
}
JS
```

### 状态和事件

- 接收后从 `received` 进入 `parsing`。指令或设备有问题时直接失败。
- 模拟任务进入 `executing`。真机任务先进入 `queued`，Agent 领单后才进入 `executing`。
- 终态是 `success` 或 `failed`。中止记录为 `failed`，错误为 `ERR_USER_CANCELLED`。重试接口创建新任务，`retryOf` 指向原编号。
- `steps[]` 中的步骤有 `pending`、`running`、`done` 和 `failed`。可通过 `detail`、`result.summary` 或 `error.suggestion` 显示当前进展和下一步。
- `GET /api/events` 是 `text/event-stream`。连接后先收到 `connected`，后续 JSON 的 `type` 区分 `task_update` 和 `devices_update`。断开后可通过任务详情和设备列表重新获取状态。

```bash
curl -N http://127.0.0.1:3399/api/events
```

### 控制页与看板 API

| 方法与路径 | 输入与返回 |
| --- | --- |
| `GET /api/health` | `ok`、`version`、`authRequired`、`time` |
| `GET /api/network` | 主访问地址、局域网地址列表、VPN 提示与二维码可用性 |
| `GET /api/qrcode` | 返回 SVG。可选 `text`，本机主入口有特殊的配对逻辑 |
| `GET /api/devices` | 设备 ID、在线状态、模式、暂停标志、当前任务和能力 |
| `POST /api/devices/:id/pause`、`/resume` | 暂停或恢复指定设备，返回最新设备状态 |
| `POST /api/tasks` | JSON 包含 `instruction` 和可选 `deviceId`。省略设备将自动路由 |
| `GET /api/tasks/:id`、`GET /api/tasks` | 查询单条任务、按新到旧获取全部任务 |
| `POST /api/tasks/:id/retry` | 可带修改后的 `instruction` 和 `deviceId`。省略设备时重新自动路由 |
| `POST /api/tasks/:id/cancel` | 中止未完成任务。已结束时返回 `alreadyFinished` |
| `GET /api/events`、`GET /api/stats` | 实时事件流、看板聚合数据 |
| `GET /api/evidence/:taskId/:filename` | 读取已上传的诊断文件。仅在信任的网络使用 |

**真机会议的确认流程**适用于 `execute` 下的入会与建会。真实入会必须是 9 至 11 位数字。服务检查请求来源和本机身份，远程请求还要带扫码取得的 `X-Meeting-Control`。缺少本次确认时返回 HTTP 409 和 `confirmMeeting`。控制页让使用者核对后重新提交，入会确认值是目标号，建会是 `create`。快捷按钮只对固定动作预先确认。重试会重新检查确认条件。不要将确认值当成访问密钥，或在自定义客户端里无条件自动确认。

| HTTP 结果 | 如何处理 |
| --- | --- |
| `201` | 继续看任务状态。参数解析失败也可能先收到 201 |
| `400` | 检查真实会议号位数或请求字段 |
| `401` | 检查服务端与 Agent 的令牌是否一致 |
| `403` | 从运行服务的电脑重新扫码，使用原控制页和同源接口 |
| `404` | 检查任务或设备 ID，确认当前连接的是同一个服务实例 |
| `409` | 向操作者展示待确认动作，取消时停止发送 |
| `503` | 二维码模块缺失时执行 `npm ci`，再重启服务 |

### Agent 协议

所有路由以 `/api/agent` 开头，均用 POST。启用 `AGENT_TOKEN` 后，可使用 `Authorization: Bearer <token>` 或 `X-Agent-Token`。请求体与响应处理详见 [protocol.py](agent/lobster_agent/protocol.py)。

| 子路径 | 作用 |
| --- | --- |
| `/register` | 注册设备、上报系统能力、执行模式和应用检测结果 |
| `/heartbeat` | 默认每 5 秒报告设备状态，接收暂停、中止信息 |
| `/claim` | 按设备长轮询取一条任务，默认等待 15 秒。空闲时可能收到 `task: null` |
| `/tasks/:id/progress` | 同步计划或步骤状态，返回当前任务与控制信息 |
| `/tasks/:id/complete`、`/tasks/:id/fail` | 上报摘要、附加信息，或失败步骤、错误码和建议 |
| `/tasks/:id/screenshot` | 仅在显式启用截图上传时使用 |

## 配置速查

| 环境变量 | 默认 | 使用建议 |
| --- | --- | --- |
| `PORT` | `3399` | 修改后同步更新 Agent 的 `--server`，手机重新扫码 |
| `LISTEN_HOST` | 未设置，使用 Node 默认监听地址 | 仅限本机演示时设为 `127.0.0.1`。需要手机访问时取消此设置 |
| `DATA_DIR` | 仓库下的 `data/` | 建议给演示和真实使用分配不同目录。空目录会生成示例 |
| `AGENT_TOKEN` | 空 | 为服务与 Agent 同时配置同一随机值。修改后都要重启 |
| `PUBLIC_URL` | 自动选择局域网 IPv4 | 自定义二维码指向。不会自动部署、创建隧道或启用 HTTPS |
| `HEARTBEAT_TTL_MS` | `25000` | 最近一次设备活动超过该窗口后判离线 |
| `QUEUE_TIMEOUT_MS` | `20000` | 等待真机领单的超时阈值 |
| `STEP_TIMEOUT_MS` | `45000` | 执行期间未收到进度的服务端超时阈值 |
| `LOBSTER_MEETING_HELPER` | Spotlight 自动发现 | Mac Agent 专用，指向本机可信助手应用目录 |

以上是进程环境变量，当前没有自动读取 `.env` 的步骤。服务端约每 3 秒检查一次超时，实际超时显示可能稍晚。

<a id="privacy"></a>

## 安全设计与本地数据

| 位置 | 内容 | 处理建议 |
| --- | --- | --- |
| `data/tasks.jsonl` | 完成的任务快照，可能包含原始指令、会议号、设备名、结果和邀请链接 | 本地明文文件。不要作为日志直接上传 |
| `agent/evidence/<taskId>/` | Agent 审计记录及部分步骤产生的诊断截图 | 截图可能包含其他窗口、头像和通知。发布前逐项检查 |
| `data/evidence/` | 显式使用 `--upload-screenshots` 后，服务端收到的诊断图片 | 默认不上传。启用前确认网络、访问者和保存期限 |
| `~/Library/Application Support/LobsterBrain/personal-meeting` | Mac 个人会议室的 10 位号码 | 本人所有的本地文件，写入权限模式 `0600`，没有加密。换账号时先核对 |
| 手机标签页 `sessionStorage` | 会议控制凭据 | 不转发二维码。遗失配对设备或怀疑泄露时，重启服务并重新配对 |
| `deliverables/` | 在本机生成的演示录屏 | 默认被 Git 忽略，公开前检查画面和二维码 |

**个人号码与普通指令的区别**　Mac 快捷动作从本地文件取号，给服务端的指令是固定文本，个人会议室路径的结果也不回传该号。自己把号码写进普通指令时，输入仍会进入任务、事件和历史。Windows 的部分引导和邀请提取流程还会使用系统剪贴板。

**网络边界**　Agent 鉴权和会议确认只覆盖各自的接口。任务查询、设备状态、SSE、暂停、中止等接口没有完整的用户身份隔离，部分响应允许跨域读取。HTTP 流量没有传输加密。在公共 Wi-Fi、共享办公网络或不确定访问范围时，使用 `LISTEN_HOST=127.0.0.1` 并停用不用的真机 Agent。

**清理与恢复**　先停止 Agent 和服务。要保留原始记录，可改用新的 `DATA_DIR` 启动演示，历史仍留在旧目录。彻底清理时，分别检查服务端任务、截图目录、Agent 诊断目录和本机个人号码。空历史会重新生成模拟样本。删除本机号码文件后，下次使用个人会议室会再次询问。

<a id="troubleshooting"></a>

## 常见问题与错误码

| 表现或错误码 | 先做什么 |
| --- | --- |
| `EADDRINUSE` | 端口正被占用。检查是否已启动服务，或修改 `PORT` 后同步更新所有入口 |
| 扫码后手机打不开 | 若设了 `LISTEN_HOST=127.0.0.1`，取消后重启。再查同一 Wi-Fi、访客隔离、防火墙和 VPN 路由 |
| 二维码不显示 | 检查 `/api/network` 里的 `qrAvailable`，在项目根目录执行 `npm ci` 并重启 |
| 能看页面却无法控制会议 | 使用电脑本机 `localhost` 页面重新配对，检查是否设置了 `PUBLIC_URL`，确认手机沿用扫码标签页 |
| 控制页显示成功，电脑没反应 | 查看任务的 `executionMode`。模拟和预演成功不会触发真实入会 |
| 「快速会议」提示需要真机 | 检查 Agent 是否用 `--execute` 启动，设备是否在线、未暂停且空闲 |
| `ERR_MISSING_PARAM` / `ERR_MEETING_CODE` | 填入正确会议号。解析阶段接受 3 至 11 位，真实提交要求 9 至 11 位 |
| `ERR_UNSUPPORTED` | 改用上方列出的四类指令，避免一条消息同时要求多步操作 |
| `ERR_DEVICE_OFFLINE` / `ERR_AGENT_PAUSED` | 核对心跳和设备名，在电脑或控制页恢复设备 |
| `ERR_AGENT_TIMEOUT` | 查 Agent 终端、网络和客户端弹窗。先确认是否已入会，再考虑重试 |
| `ERR_APP_NOT_INSTALLED` / `ERR_LOGIN_REQUIRED` | 安装客户端或修正路径，在电脑手动完成登录 |
| `ERR_ACCESSIBILITY` / `ERR_HELPER` | Mac 先看 `apps.meetingHelper`，再核对助手权限和路径。缺少助手时切回预演 |
| `ERR_DEFAULTS` / `ERR_MEDIA` | 在常规设置里关闭默认麦克风、摄像头，保留窗口并重新检查 |
| `ERR_FORM_CHANGED` / `ERR_WINDOW` / `ERR_FOCUS` | 检查遮挡和焦点。使用空白入会表单，勿在执行过程中切换窗口 |
| `ERR_ENTRY_CONTROL` | 当前客户端没有可用的随机建会入口。若能接受固定房间，可使用配置好的个人会议室 |
| `ERR_PERSONAL_ROOM` | 填本人 10 位号码。核对本机设置目录归属和权限 |
| `ERR_IN_MEETING` / `ERR_MEETING_BUSY` | 客户端可能已有会议或正在处理其他请求。先查看电脑，勿重复发起 |
| `ERR_MEETING_CONFIRM_REQUIRED` | 查看密码、等候室、入会被拒绝或状态未核实等提示。人工核实前不要连续重试 |

## 功能验收与测试方式

在仓库根目录执行以下命令。自动化测试不需要登录腾讯会议，也不会真实入会。

```bash
npm ci
npm run check
npm test
python3 -B -m unittest discover -s agent/tests
python3 -B agent/tests/test_agent_e2e.py
```

| 验收层 | 覆盖范围 | 本版记录 |
| --- | --- | --- |
| Node 语法检查 | 服务入口、录制脚本 | 通过 |
| [Node 集成测试](tests/server.test.cjs) | 临时回环端口，页面、初始化数据、SSE、缺参、重试、中止、鉴权和会议确认 | 5 项通过 |
| [Python 单元测试](agent/tests/) | 使用替身检查打开客户端、Mac 会议状态、个人号码保存和敏感字段处理 | 24 项通过 |
| [端到端脚本](agent/tests/test_agent_e2e.py) | 独立服务、随机令牌、Python 预演 Agent、暂停恢复、重试统计、无人领单的执行队列 | 12 组检查通过 |
| 浏览器演示 | 模拟入会进度、成功、漏填号码、看板 | [查看截图](acceptance/) |
| 真机验收 | Mac 专用助手、Windows UIA、真实入会或建会、音视频状态 | 需在对应系统和客户端单独核对，本次发布未进行真实会议测试 |

端到端脚本需要本机 `3499` 端口可用，视频预演可能联网。测试结果反映发布时的运行环境。腾讯会议升级后，窗口、控件或反馈文案变化都可能影响真机操作。

<details>
<summary>如何重录一段模拟演示视频</summary>

```bash
npm ci
npx playwright install chromium
npm run demo:record
```

[录屏脚本](record-demo.mjs) 使用 Playwright 自带的 Chromium，在临时目录和独立回环端口启动服务，选择 `SIM-WIN-DEMO`，依次演示视频检索、按号入会、缺参和看板。输出位于 `deliverables/lobster-demo-<时间戳>.webm`。录屏依赖只在开发时使用，运行控制页无需安装 Chromium。

</details>

## 代码入口与后续工作

| 要理解或修改的部分 | 从这里开始 |
| --- | --- |
| 意图解析、设备选择、队列、超时、统计和 HTTP 接口 | [server.js](server.js) 中的 `parseInstruction`、`pickTargetDevice`、`dispatchTask`、`runWatchdog`、`computeStats` |
| 手机操作、扫码授权、快速会议、任务卡 | [public/mobile.html](public/mobile.html) 中的 `requestTask`、`submitTask`、`renderTask` |
| 设备控制和指标展示 | [public/dashboard.html](public/dashboard.html) |
| 命令行和自检 | [入口](agent/windows_agent.py) · [参数](agent/lobster_agent/cli.py) · [自检](agent/lobster_agent/doctor.py) |
| Agent 调度与任务限制 | [runner.py](agent/lobster_agent/runner.py) · [safety.py](agent/lobster_agent/safety.py) · [evidence.py](agent/lobster_agent/evidence.py) |
| 客户端与操作系统适配 | [macOS](agent/lobster_agent/drivers/macos.py) · [Windows](agent/lobster_agent/drivers/windows.py) · [本机号码输入框](agent/lobster_agent/drivers/personal_room.swift) |
| 不同动作的执行逻辑 | [打开](agent/lobster_agent/executors/meeting_open.py) · [入会](agent/lobster_agent/executors/meeting_join.py) · [建会](agent/lobster_agent/executors/meeting_create.py) · [视频](agent/lobster_agent/executors/movie_play.py) |
| 产品背景和历史设计 | [可行性报告](docs/PRD-可行性报告.md) · [产品方案](docs/产品方案.md) · [实机 Agent 设计方案](docs/实机Agent设计方案.md) |

设计文档保留了早期目标和方案。现阶段更适合贡献的工作包括补充不同客户端版本的兼容性记录、分开展示模拟与真实执行指标、对任务历史做脱敏和保留期限管理。新增意图时，请同步更新服务端解析、Agent 白名单、执行器、页面提示和失败场景测试。

提交 [Issue](https://github.com/yuezehan49-dot/lobster-meeting-assistant/issues) 时请附上系统版本、客户端版本、执行模式、最小复现步骤、预期结果和错误码。用虚构号码复现，移除设备名、账号、邀请链接、令牌和二维码。

## 仓库范围

当前发布包含本仓库内的源代码、测试、开发文档和模拟演示截图。腾讯会议客户端、配套的独立 Mac 助手及个人运行数据均未随仓库分发。仓库暂未指定开源许可证。
