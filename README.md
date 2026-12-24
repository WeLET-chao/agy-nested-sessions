# Antigravity Nested Sessions (`agy-nested-sessions`)

本地多分支嵌套会话编排器，包含后台守护进程 `SessionHost`、Antigravity App 双模式 MCP App 插件（`app-plugin/`）、Antigravity IDE Webview 扩展（`ide-extension/`）与 CLI 工具（`agy_sessions/cli.py`）。

---

## 一、它适合什么场景，与自带 `subagent` 有何区别？

> **前提事实**：Antigravity 自带 `invoke_subagent` 并非“无头黑盒”——在原生标签栏 `+` 菜单中已有 `Subagents` / `Side Questions` / `Background Tasks` 查看面板，支持展开 `Worked for ...` 执行步骤、在多 subagent 间切换，并通过底部原生输入框直接 `Message subagent` 追问，且完成后**会自动唤醒父对话**。

### 对比一览

| 维度 | Antigravity 自带 `invoke_subagent` | `agy-nested-sessions` 插件 |
| --- | --- | --- |
| **交互与渲染视图** | 原生面板查看与追问，原生 Markdown / 步骤展开 / `@` `/` `+` 附件体验最完整 | 插件内轻量级面板查看对话流、折叠工具步骤、`git status/diff`，或通过 `spawn-native-child` 建左侧原生栏子对话 |
| **跨对话与跨重启持久化** | 绑定单条父对话生命周期 | 状态、`acp_session_id`、对话流与独立 `git worktree` 持久化在 `~/.agy-sessions/registry.db`，重启后收到消息自动 `session/resume` 续跑 |
| **分支与交付生命周期** | 随 subagent 清理可回收临时工作区 | 每个子会话保留独立分支与 worktree（`~/.agy-sessions/worktrees/`），绝不自动合并或推送，供人逐个评审后手动处理 |
| **模型选择粒度** | 4 档（`inherit` / `flash_lite` / `flash` / `pro`） | 直接列出并可选 `agy models` 中的全部具体模型 |
| **父会话唤醒与打断控制** | **原生支持**完成即自动唤醒当前 App 父对话 | 原生 App 父会话受平台限制无法自动唤醒（需点一次 `回传`）；仅当父会话本身是 `SessionHost` 托管的 CLI/ACP 根会话时才自动唤醒；通知先进入 `待回传` 队列不强行打断当前轮 |
| **接入与复用已有会话** | 仅支持新建 | `接入已有` 支持纳管现有 CLI/ACP 会话、绑定已有原生 App 对话、只读 Fork 原生对话上下文，或派生左侧原生栏子对话 |
| **运维成本** | 零额外守护进程 | 需运行本地 `SessionHost`（支持插件一键启动），并在事后按需归档会话 / 清理 worktree |

### 选型建议

- **大多数常规子任务（几分钟内完成、需要原生长步骤体验与自动回传父对话）**：**优先使用自带 `subagent`**。
- **需要长期跨重启保留的独立分支开发、指定具体非 4 档模型、纳管已有 CLI 会话，或不希望子任务完成时强行打断当前对话**：使用 `agy-nested-sessions`。

---

## 二、架构概览

```text
Antigravity App (MCP App UI: global / aux_pane / inline) ──┐
Antigravity IDE Extension (ide-extension/ Webview)          ├──▶ SessionHost HTTP API (127.0.0.1:<port>, X-Agy-Token)
MCP stdio / App Server (8 Tools)                            ──┘         │
                                                                         ├── Registry (SQLite WAL: ~/.agy-sessions/registry.db)
                                                                         ├── Git Worktree (~/.agy-sessions/worktrees/<sid>)
                                                                         ├── AcpSessionRuntime (`agy acp --stdio --app-data-dir antigravity-cli`)
                                                                         └── Native Sync (只读 ~/.gemini/antigravity/ + ConversationService)
```

- **Registry**（[registry.py](agy_sessions/registry.py)）：SQLite WAL 持久化会话树（v1 `MAX_DEPTH=1`）、FIFO `messages` 队列、`notifications`、`events`（含流式 `tool_steps`）、`turn_reports` 与 7 天提案过期。
- **ACP Runtime**（[acp_runtime.py](agy_sessions/acp_runtime.py)）：每个托管会话启动独立 `agy acp --stdio --app-data-dir antigravity-cli` 进程（完全隔离，绝不写入 `~/.gemini/antigravity/`）；采用“有活动即重置”的空闲超时（`AGY_TURN_IDLE_TIMEOUT=600` 秒，单轮上限 `AGY_TURN_MAX_TIMEOUT=7200` 秒）及 1.5 秒节流流式落库。
- **Host Daemon**（[host.py](agy_sessions/host.py)）：按会话串行消费收件箱、处理敏感权限阻塞审批、节流同步 worktree 实时 Git 分支、`SessionHost` 重启后按 `acp_session_id` 惰性恢复会话。
- **Git Worktree 隔离**（[worktree.py](agy_sessions/worktree.py)）：按需为子会话创建独立分支（默认 `agy/<session_id>`），并在快照和回合结束时无子进程开销地同步当前 `HEAD` 分支名。
- **App 插件与前端**（[app_mcp_server.py](app-plugin/server/app_mcp_server.py)、[app.js](app-plugin/ui/src/app.js)）：提供侧边面板（`aux_pane`）与左侧全局视图（`global`），内置一键「引用」按钮（通过 `updateModelContext` + `session://` 资源直接将子会话挂为左侧主对话原生上下文胶囊）、按父会话分组的防误触回传卡片、纯 DOM XSS-safe Markdown 渲染（支持 `h1`–`h6`、加粗内嵌套代码、`file://` 点击跳转与 `<quoted-session>` 徽标折叠）。

---

## 三、安装与更新

### 安装 / 更新 App 插件

```bash
git clone https://github.com/WeLET-chao/agy-nested-sessions.git
cd agy-nested-sessions/app-plugin/ui
npm install && npm run build && npm test
cd ../..
python3 app-plugin/install_plugin.py
```

插件会安装到 `~/.gemini/config/plugins/agy-nested-sessions/`（自动写入当前仓库的 `--repo-path`），与 CLI / IDE 扩展共享 `~/.agy-sessions/host.json` 和 `registry.db`。若后台运行着旧版 `SessionHost` 且确认无正在执行（`running`/`starting`）的子会话，可重启 `SessionHost` 使后端变更生效。

### Windows Desktop + WSL 桥接安装与多主机聚合

1. **Windows 桌面版 + WSL 后端桥接安装**（在 WSL 终端内执行）：

```bash
python3 app-plugin/install_plugin.py --wsl
# 如有多个 WSL 发行版，可指定 --wsl-distro Ubuntu-22.04
```

脚本会将静态插件文件复制到 Windows 用户目录的 `~/.gemini/config/plugins/agy-nested-sessions/`，并生成通过 `wsl.exe` 启动 WSL 内 `app_mcp_server.py` 的 `mcp_config.json`。安装后在桌面版重载/重启使 MCP 与 `SessionHost` 运行在 WSL 内。

2. **多主机 SSH 聚合（可选）**：在执行 `SessionHost` / MCP 的同一台机器（如 WSL）创建 `~/.agy-sessions/remotes.json`（推荐配合 `~/.ssh/config` 别名与 `ControlMaster` 免密复用）：

```json
{
  "remotes": [
    {
      "id": "gpu-box",
      "label": "GPU Server",
      "ssh_target": "gpu-box",
      "state_dir": "~/.agy-sessions"
    }
  ]
}
```

配置后仅当可用主机超过 1 台时，插件顶栏会自动出现主机过滤条并按主机分组展示会话。远端主机支持查看记录、Git 改动、发消息、权限/提议审批、中断与归档；跨主机待办汇报保留「复制汇报」与「已读」（不跨机器自动注入远端原生对话，也不支持在远端直接新建根任务）。

### CLI 常用命令

```bash
# 在仓库根目录执行
# 启动 / 停止 / 重启 Host 守护进程（也可点击插件顶栏状态按钮启动或安全重启）
python3 -m agy_sessions.cli host
python3 -m agy_sessions.cli stop
python3 -m agy_sessions.cli restart           # 有运行中子会话时默认拦截，加 --force 强制重启

# 根会话与子会话管理
python3 -m agy_sessions.cli create-root --title "Main Task" --cwd /path/to/repo --prompt "..."
python3 -m agy_sessions.cli list
python3 -m agy_sessions.cli send <session_id_or_name> "你的回复"
python3 -m agy_sessions.cli approve <proposal_id> new   # 或: here
python3 -m agy_sessions.cli dismiss <proposal_id>
python3 -m agy_sessions.cli cancel <session_id_or_name>
python3 -m agy_sessions.cli permission <request_id> allow   # 或: reject
python3 -m agy_sessions.cli transcript <session_id_or_name>

# 接入已有 / 原生左侧栏子会话
python3 -m agy_sessions.cli adopt-acp <acp_session_id> --cwd /path/to/repo --prompt "..."
python3 -m agy_sessions.cli bind-native <conversation_id> --cwd /path/to/repo
python3 -m agy_sessions.cli fork-native <conversation_id> --cwd /path/to/repo --prompt "..."
python3 -m agy_sessions.cli spawn-native-child --title "Short Title" --cwd /path/to/repo --prompt "..."
```

### 给 Agent 暴露的 MCP 工具（9 个）

| 工具 | 作用 |
| --- | --- |
| `open_sessions_panel` | 在侧边栏（`aux_pane`）或全局栏聚焦 Nested Sessions 面板，可传 `session_id` 与当前原生 `conversation_id`（用于校验回传目标是否一致） |
| `start_session` | 创建子会话（`user_asked` 立即启动 / `offer` 阻塞等待用户选 `new` 或 `here` / `own_initiative` 待确认卡片） |
| `send_message` | 向目标 `session_id` 或唯一 `name` 发消息（空闲立即执行，运行中排队；Host 重启后支持 `session/resume`） |
| `list_sessions` | 列出所有或当前关联会话摘要与状态 |
| `get_session` | 获取单个会话元数据（支持 `"self"`） |
| `read_transcript` | 分页读取会话对话记录（Host 托管会话或原生左侧栏子会话只读记录），自动包裹 `<quoted-session>` 防注入标记 |
| `dismiss_task` | 撤回尚未被用户打开的 `proposed` 提议卡片 |
| `archive_session` | 归档已结束/空闲的子会话（或 `archived=false` 恢复），可逆无损并立即释放空闲 ACP 进程；默认拒绝归档运行中会话 |
| `wrap_up` | 子会话每轮结束前提交简明 `recap`（生成父会话通知与 UI 状态摘要） |

---

## 四、安全边界与平台限制

- **严格只读原生存储**：所有对 `~/.gemini/antigravity/` 的读取仅使用只读打开或 SQLite `file:...?mode=ro`；ACP 运行时使用独立的 `--app-data-dir antigravity-cli`。
- **不自动合并与推送**：子会话默认规则禁止擅自合并分支或推送远端；跨会话文本统一以 `<quoted-session>` / `<side-sessions-event>` 标记为数据而非用户批准。
- **官方接口限制**：`ConversationService` 仅公开 `Create / List / Get / Update / DeleteConversation`，没有 `SendMessage` 注入接口；MCP Apps 的 `app.sendMessage` 也仅作用于当前聚焦窗口。因此插件坚持“不使用未公开内部 RPC 或桌面模拟点击”，原生 App 父会话通过面板「回传」按钮完成确认回传。
- **v1 配额限制**：最大嵌套深度 `1`；单个父会话默认最多 `8` 个并发子会话（可通过 `cli host --max-concurrent-children N`、环境变量 `AGY_MAX_CONCURRENT_CHILDREN` 或 `~/.agy-sessions/config.json` 中的 `max_concurrent_children` 配置）；空闲子会话默认 `1800` 秒（30 分钟）自动休眠释放 `agy acp` 进程（归档时立即释放，再次发消息自动 `session/resume` 恢复；可通过 `--worker-idle-ttl`、`AGY_WORKER_IDLE_TTL_SECONDS` 或 `config.json` 的 `worker_idle_ttl_seconds` 配置，`0` 禁用）；每轮最多 `3` 个 `own_initiative` 提议；最多 `5` 次连续无人干预自动唤醒；`context="fork"` 采用父对话截断摘要交接。

---

## 五、测试验证

```bash
# UI 构建与单元测试（在仓库根目录执行）
(cd app-plugin/ui && npm run build && npm test)

# Python 全量单元测试 + 确定性 E2E + App 插件接口测试
python3 -m unittest discover -s tests -p 'test_*.py' -v

# IDE Webview 扩展语法与单元测试
node --check ide-extension/extension.js
node ide-extension/tests/test_ide_extension.js

# 实机 ACP 端到端测试（会启动真实 `agy acp --stdio` 进程）
python3 tests/test_live_acp.py
python3 tests/test_live_e2e1.py
```

---

## 六、相关设计文档

- **开发演进与规划总结**：[PLAN.md](PLAN.md)
- **核心架构与协议规格书**：[SPEC_嵌套会话与消息传递.md](SPEC_嵌套会话与消息传递.md)
- **T0 实机能力核实报告**：[T0_能力核实报告.md](T0_能力核实报告.md)
- **UX 问题复盘与优化方案（M6A / M6B）**：[UX_问题复盘与优化方案.md](UX_问题复盘与优化方案.md)
