# Antigravity Nested Sessions 开发演进与规划（PLAN）

更新日期：2026-12-02 CST · 仓库：[agy-nested-sessions](README.md)

---

## 一、已完成阶段总览

### Phase T0：平台能力实机核实（已完成）
- 文档：[T0_能力核实报告.md](T0_能力核实报告.md)
- 核实 `agy acp --stdio` 支持长连接多轮对话、`session/set_model`、`session/request_permission`、`session/resume` 与独立 `--app-data-dir antigravity-cli`。
- 核实原生 `ConversationService` 仅暴露 `Create / List / Get / Update / DeleteConversation`，不存在向已有原生对话注入新消息的官方 RPC。

### Phase M1–M3：v1 Core + Host + IDE Webview 扩展（已完成）
- 规格：[SPEC_嵌套会话与消息传递.md](SPEC_嵌套会话与消息传递.md)
- 完成 SQLite WAL Registry（[registry.py](agy_sessions/registry.py)）、Git Worktree 隔离（[worktree.py](agy_sessions/worktree.py)）、`SessionHost` 守护进程与调度器（[host.py](agy_sessions/host.py)）、ACP 运行时（[acp_runtime.py](agy_sessions/acp_runtime.py)）、MCP stdio 桥（[mcp_stdio.py](agy_sessions/mcp_stdio.py)）以及 Antigravity IDE Webview 扩展（[extension.js](ide-extension/extension.js)）。

### Phase M4–M5：Antigravity App 双模式 MCP App 插件（已完成）
- 目录：[app-plugin/](app-plugin/)
- 将 MCP 工具与交互界面封装为原生 App 插件：支持全局左侧栏（`global`）创建/驱动自动唤醒根会话、对话侧边栏（`aux_pane`）挂接当前 App 对话并管理子会话、行内预览卡片（`inline`），以及「接入已有」（纳管 CLI、绑定原生、只读 Fork 原生）。

### Phase M6A / M6B：UX 问题复盘与全面重构（已完成）
- 文档：[UX_问题复盘与优化方案.md](UX_问题复盘与优化方案.md)
- 修复默认路径落入插件目录缺陷、新增 Project 快捷目录与目录浏览器、偏好持久化（`ui_prefs.json`）、轮询/用户队列分离、`agy models` 全量模型下拉、归档开关、只读 Git 改动检查、`light-dark()` 主题与 Windows/Linux 跨端字号字体适配。
- 完成父会话分组防误触回传卡片（`待回传 → <parent>` 匹配校验 + 二次确认）与 `unborn HEAD` / `slugify` 等细节优化。

### Phase M7：实机稳定性、原生左侧栏子会话与渲染同步修复（已完成）
1. **ACP 超时与流式可观测性**：将 180s 硬墙钟超时改为“收到流式事件即重置”的 `idle_timeout=600s`（总上限 `7200s`），保留局部输出与 `tool_steps` 折叠展示，失败/重启后自动 `session/resume`。
2. **`send_message` 重启恢复与孤儿根会话修复**：`SessionHost` 重启后 `_wake_worker` 惰性重建 worker 并从持久化 `acp_session_id` 恢复，拒绝向被动 `external:*` 节点注入，避免缺少 `conversation_id` 时产生孤儿根会话。
3. **原生左侧栏子对话模式（`spawn-native-child`）**：支持通过 `ConversationService/CreateConversation` 创建独立左侧栏原生对话并挂入 `SessionHost` 父子树，联动只读运行态与原生 transcript 回退读取。
4. **对话渲染与分支实时同步（本轮完成）**：
   - 支持 `h1`–`h6` 标题与加粗（`**...**`）嵌套行内代码渲染；
   - UI 侧将外层 `<quoted-session>` 防注入包装折叠为徽标标签（不改变后端原始安全提示注入）；
   - `SessionHost` 快照与回合完成时无子进程开销地同步 worktree 当前真实 `HEAD` 分支名。

---

## 二、明确放弃的路线与架构约束（不做清单）

1. **不做未公开内部 RPC 探测或桌面 UI 点击模拟**：仅使用官方 `ConversationService`、MCP Apps `ui/message` / `ui/open-link` 与 `agy acp --stdio`。
2. **不写入 `~/.gemini/antigravity/`**：所有对原生数据库与转录文件的访问严格保持只读（`file:...?mode=ro`）；插件与主宿主状态分离。
3. **不强制改动 Antigravity 宿主面板绑定**：`aux_pane` 静态绑定与工具 Lazy/Eager 策略由宿主插件框架控制，不绕过宿主机制。
4. **绝不自动合并或推送子会话分支**：Git 改动评审与合并决策始终保留在用户本人手里。

---

## 三、后续演进定位（收敛维护原则）

结合对 Antigravity 自带 `invoke_subagent` 能力的复核（自带 `subagent` 已在标签栏 `+` 菜单内置完整查看面板、步骤展开、底部追问输入框及原生父会话自动唤醒）：

- **不再重复投入重 UI 功能去复刻自带 `subagent`**：常规单轮或短周期委托任务应直接鼓励使用宿主自带 `subagent`。
- **插件聚焦在 3 个差异化边界并保持轻量可维护**：
  1. 长期留存的多 `git worktree` 分支任务与跨重启 `session/resume`；
  2. 全量模型选择（`agy models`）与非打断式队列回传；
  3. 纳管已有 CLI 会话、`spawn-native-child` 原生侧栏挂接与只读 Fork 接力。
- 后续仅按真实使用中的缺陷做精准手术式修复（如渲染兼容、worktree 状态同步、实机稳定性），不新增投机性抽象或冗余功能。
