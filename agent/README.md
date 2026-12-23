# 龙虾脑 · 实机 Agent 部署与使用说明（v0.2）

`agent/` 是部署在用户电脑（Windows 10/11 主目标，同时支持 macOS 原生验证）上的**真机执行器**，提供设备注册、5s 心跳、Long-Poll 准实时领单、Windows UI Automation 控件树定位、常驻桌面控制浮窗（HUD）、失败降级引导卡片与本地诊断记录。

> 真机执行会改变电脑上的窗口和会议状态。先用 [模拟器](../README.md#quickstart) 或预演模式。Mac 自动入会和建会依赖另行安装的「龙虾脑会议助手」，当前仓库只含连接代码和本地号码输入框。

---

## 1. 模块结构

```text
agent/
├── windows_agent.py          # 兼容启动入口
├── requirements-windows.txt  # Windows 完整生产依赖（UIA 控件树 + 剪贴板 + 截图）
├── lobster_agent/
│   ├── cli.py                # 命令行参数解析
│   ├── config.py             # 配置模型（设备 ID、模式、隐私开关、超时）
│   ├── doctor.py             # --doctor 本机环境体检
│   ├── protocol.py           # 零依赖 HTTP / Long-Poll 协议客户端
│   ├── runner.py             # 注册、心跳、领单与任务生命周期调度
│   ├── safety.py             # 双端白名单校验、桌面 HUD 浮窗、失败引导卡片
│   ├── evidence.py           # 本地诊断截图存档与审计日志（默认不上传云端）
│   ├── bilibili.py           # B 站热映电影实时检索（返回真实标题与播放链接）
│   ├── drivers/              # OS 自动化驱动（Windows UIA / macOS AppleScript）
│   └── executors/            # 白名单场景执行器（movie_play / meeting_open / meeting_join / meeting_create）
└── tests/
    └── test_agent_e2e.py     # 服务端 + 实机 Agent 端到端自动化验收测试
```

---

## 2. 快速上手（3 步跑通真机闭环）

### 第一步：启动服务端
```bash
npm ci
npm start
```

### 第二步：环境自检（零依赖可直接运行）
```bash
python3 agent/windows_agent.py --server http://<服务端IP>:3399 --doctor
```

### 第三步：安装完整 Windows 控件树依赖并启动真机
```powershell
# Windows 推荐安装（解锁 pywinauto UIA 控件树、剪贴板与 Pillow 截图）
pip install -r agent/requirements-windows.txt

# 1) 先用默认 DRY-RUN 预演模式确认连接、心跳、浮窗与领单（不操控键鼠）
python agent/windows_agent.py --server http://<服务端IP>:3399

# 2) 确认无误后开启真机操控
python agent/windows_agent.py --server http://<服务端IP>:3399 --execute
```

> 若服务端启用了 `AGENT_TOKEN`，请在 Agent 进程中设置相同的环境变量。避免把密钥写进命令历史。

---

### 在 Mac 上打开腾讯会议

在手机端选择「真机执行」，点击「打开腾讯会议」或输入「帮我打开腾讯会议」。这条指令只显示客户端，不会建会、入会或读取剪贴板。程序优先请求显示首页，若未检测到可见窗口，再直接打开应用。若已有对话框挡住首页，可在腾讯会议菜单栏选择「窗口」→「显示主窗口」。

仅打开客户端无需辅助功能权限。真机入会和建会通过已安装的「龙虾脑会议助手」执行。项目用 Spotlight 定位唯一的 `local.lobster.meeting.control` 应用，可在本机使用 `LOBSTER_MEETING_HELPER` 指定该应用的绝对路径。请保留原应用及其仅限腾讯会议的授权。自检中 `meetingAccessibility` 表示该助手能否操作腾讯会议，不代表系统允许全局模拟点击。

1. 在 Mac 使用 `http://localhost:3399/`，手机请扫描本机页面的二维码。连接信息只在当前标签页中保留，重启服务后需重新扫码。请仅在可信局域网使用。不在聊天中转发此二维码。
2. 在腾讯会议的「偏好设置 → 常规设置」中保持「入会开启麦克风」和「入会开启摄像头」未勾选，保持该设置窗口和首页打开。若已打开空白的「加入会议」表单，助手会直接复核它。
3. 在 Mac 上使用「快速会议」时，第一次在本机弹窗填写腾讯会议「头像 → 个人会议室」里本人账号的 10 位号码，点「保存并入会」。此后点击按钮即提交一次入会请求，可能直接进入会议。个人会议号保存在 `~/Library/Application Support/LobsterBrain/personal-meeting`，权限为 `0600`。控制页的快速会议指令和结果中都不包含这个号码。首次设置使用本机的 Swift 和 AppKit。
4. 若腾讯会议提示「会议不存在」，请核对个人会议号，并在控制页选择「在 Mac 上更换会议号并入会」。客户端要求密码或无法核实会中状态时，请查看电脑上的窗口，避免重复提交。其他会议可点「输入会议码加入」，填好 9 至 11 位会议号后单独确认。
5. 控制页通过手机扫码凭据限制真实会议指令。局域网服务仍使用 HTTP，历史和事件接口不提供隐私隔离，请勿对公网开放。

---

## 3. 常用启动参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--server` | `http://localhost:3399` | 龙虾脑服务端地址 |
| `--device-id` | 自动按主机名生成 | 设备唯一 ID（如 `WIN-DESKTOP-01`） |
| `--name` | `<device-id> (<OS>)` | 手机端与看板展示名称 |
| `--token` | 读取 `AGENT_TOKEN` | 可选鉴权令牌 |
| `--execute` | 关闭（Dry-Run） | 显式开启真实桌面操控 |
| `--no-hud` | 开启 HUD | 关闭桌面右上角常驻状态浮窗 |
| `--no-guide-card` | 开启引导卡 | 关闭失败时弹出的本地引导卡片 |
| `--upload-screenshots` | **关闭（隐私默认）** | 仅显式传入时才将诊断截图上传至服务端 |
| `--browser` | `edge` | 首选浏览器（`edge` / `chrome` / `safari` / `default`） |
| `--wemeet-path` | 自动探测 | 手动指定腾讯会议客户端可执行文件路径 |
| `--doctor` | — | 运行环境体检并退出 |

---

## 4. 控制范围和本地数据

- 服务端与 Agent 都检查动作类型。当前支持 `movie_play`、`meeting_open`、`meeting_join` 和 `meeting_create`。
- 桌面浮窗和控制页提供暂停、中止等操作。中止无法撤回已提交给客户端的入会操作，请查看电脑上的实际状态。
- 真机使用前，手动确认腾讯会议默认关麦、关闭摄像头。不同平台和版本的控件定位能力有差异。
- 本地诊断目录默认为 `agent/evidence/`。截图可能包含屏幕上的敏感信息。默认不上传截图文件，任务字段、日志和错误详情仍可能包含会议信息。
- Windows 部分失败路径会填入剪贴板并显示本机引导卡。macOS 的专用助手遇到无法验证的状态时会停止并给出提示。
- 完整的网络、配对和数据说明见 [README](../README.md#privacy)。

## 5. 测试

在仓库根目录运行。端到端脚本使用 3499 端口、临时数据目录和预演 Agent。

```bash
python3 -B -m unittest discover -s agent/tests
python3 -B agent/tests/test_agent_e2e.py
```
