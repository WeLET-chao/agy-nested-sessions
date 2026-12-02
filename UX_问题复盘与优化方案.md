# Antigravity Nested Sessions：UX 问题复盘与优化 Plan

日期：2026-12-01 CST  
适用范围：[app_mcp_server.py](app-plugin/server/app_mcp_server.py)、[app.js](app-plugin/ui/src/app.js)、[build.mjs](app-plugin/ui/build.mjs)、[native_conversations.py](agy_sessions/native_conversations.py)、[extension.js](ide-extension/extension.js)

---

## 一、现状复盘与问题清单（基于实机日志与代码核查）

### 实机观测事实
1. **日志观测（`~/.agy-sessions/mcp_server.log`）**：在约 20 分钟运行周期内累积 `40,035` 字节，绝大部分为每 `2.5s` 一次的 `tools/call name=app_get_snapshot ok elapsed_ms=0.1` 心跳记录；未记录到 `app_list_existing_sources` 调用，且 `~/.agy-sessions/host.log` 尚未生成（Host 尚未启动）。
2. **本机 Project 配置（`~/.gemini/config/projects/*.json`）**：存在 6 个配置文件，其中 4 个包含有效工作区目录（`project-a`、`project-b`、`Papers`、`workspace-alpha`，通过 `folderUri` 或 `gitFolder.folderUri` 指向 `/home/user/workspace/project-a`、`/home/user/workspace/project-b` 等），另有 `default-cli-project` 与 `swarm/swarm_board` 无目录配置。
3. **代码路径核查**：`app_mcp_server.py`、`app.js`、`native_conversations.py` 当前均未读取 `~/.gemini/config/projects/*.json`，且前端使用单把 `inFlight` 锁同时管轮询与用户点击。

### 分级问题清单

#### P0（核心操作门槛与交互阻断）

1. **目录只能纯手敲，且留空会落入插件安装目录**
   - 现状：`+ 新建` 与 `接入已有` 的工作目录均为普通 `<input type="text">`，无法点击选择，也无法感知已有 Project 根目录。
   - 缺陷：在 [app_mcp_server.py](app-plugin/server/app_mcp_server.py) 中，`app_create_root` / `app_bind_native_root` / `app_fork_native_root` 在 `cwd` 留空时默认取 `os.getcwd()`——由于插件 MCP Server 由 Antigravity 以插件安装目录为 `cwd` 启动，留空会直接把根会话与 git 操作定位到 `~/.gemini/config/plugins/agy-nested-sessions/`。
2. **原生对话缺少 Project 筛选，且手动 ID 输入框前置造成误导**
   - 现状：[native_conversations.py](agy_sessions/native_conversations.py) 调用 `ConversationService/ListConversations` 时未传 `projectId`、也未返回会话所属的 `projectId` / `projectName`；界面将 `手动输入 ACP Session ID` / `手动输入原生对话 ID` 放在列表上方，列表也无搜索框。
   - 缺陷：用户难以从跨项目混排的列表中定位目标会话，且在列表未返回前容易误以为“只能手填 UUID”。
3. **后台轮询与用户点击共用同一把 `inFlight` 锁，操作可能被静默丢弃**
   - 现状：[app.js](app-plugin/ui/src/app.js) 中，`setInterval(..., 2500)` 调用 `refreshAll()` 会置 `inFlight = true`；而所有按钮回调经过 `runAction()`，只要 `inFlight` 为 `true` 就直接 `return`。
   - 缺陷：用户点击按钮若恰好落在 2.5s 轮询请求期间，点击会被直接吞掉且无任何提示。
4. **`app_list_existing_sources` 同步串行等待 `agy acp` 冷启动，拖慢并遮蔽原生列表**
   - 现状：`app_list_existing_sources` 在同一次 RPC 内先执行 `list_acp_sessions()`（需冷启动一次临时 `agy acp --stdio` 进程执行 `initialize` + `session/list`），再执行 `list_native_conversations()`。
   - 缺陷：即便用户只想点选「原生对话」，也必须等待 2–4 秒的 ACP 子进程探测完成；若 `agy acp` 超时失败，还可能导致局部列表无反馈且缺少加载态指示。
5. **离线状态缺乏清晰的零配置衔接**
   - 现状：Host 未运行时，界面只显示 `离线` 和 `Host 未运行`，用户在未点 `启动 Host` 前，即使展开各表单也感知不到哪些操作会自动启动 Host、哪些不会。

#### P1（布局空间、能力补齐与日志可读性）

6. **320px 窄左侧栏内嵌创建/接入面板，挤压会话树**
   - 现状：无论宽屏 `global` 全页还是窄栏 `aux_pane`，`#existing-panel` 和 `#create-root-form` 都塞在 `.left-pane`（宽屏固定 `320px`）中，展开后直接把会话树挤出首屏视口。
7. **缺少模型选择器与偏好持久化**
   - 现状：UI 无法指定根会话或 Fork 会话的 `model`（如 `gemini-4-hydrogen-low` / `medium` / `high`）；同时 MCP App 运行在隔离 origin iframe 中，关掉面板后 `localStorage` 不可靠，上次使用的工作目录、Project、默认模型均会丢失。
8. **会话管理与 worktree 运维动作不足**
   - 现状：无法隐藏/归档已完成或失败的历史会话，无法在界面一键复制 `#ses_<8hex>`、worktree 路径或分支名，也看不到子会话分支相对基准分支的改动状态（`git status --short` / `git diff --stat`）。
9. **`mcp_server.log` 被 2.5s 轮询刷屏**
   - 现状：每 2.5s 追加一条 `app_get_snapshot ok elapsed_ms=0.1`，20 分钟即占 40 KB，淹没启动探测信息、真实错误和慢请求；且启动行未打印 `ANTIGRAVITY_LS_ADDRESS` 是否可用，不利于排查 `ConversationService` 是否走盘面回退。

#### P2（视觉反馈与微交互细节）

10. **局部加载态与错误反馈不足**：列表加载、按钮执行期间缺少明确禁用态与 `加载中…` 提示，顶部错误条无法点击关闭；面板缺少清晰的空态操作引导。

---

## 二、优化目标与设计原则

1. **零手敲优先**：Project、工作目录、原生对话、ACP 会话、模型全部支持“列表点选 + 关键词搜索”，手填路径或 UUID 收纳进次级折叠项（`<details>`），不再抢占首屏视觉焦点。
2. **点击零丢弃**：将后台轮询（`pollInFlight`）与用户操作串行队列彻底分离；确保点击永远执行且不突破 Antigravity MCP App 的 4 路并发调用上限。
3. **偏好服务端持久化**：把最近选择的目录、Project、默认模型写入 `~/.agy-sessions/ui_prefs.json`，跨面板开关与跨会话稳定保留。
4. **自解释布局（遵循全局 Rule 5）**：不堆叠大段帮助说明文字，用左侧列表选人/选目录、右侧执行向导与对话的分工直接完成解释；保持纯 DOM 渲染防 XSS、IME 安全提交与自适应高度输入框。

---

## 三、分阶段优化 Plan（M6A / M6B）

### Phase 1（M6A — 消除核心操作门槛，优先实施）

#### 1. Project 列表、目录浏览器与偏好持久化（后端 + MCP Server）
- **扩展 [native_conversations.py](agy_sessions/native_conversations.py)**：
  - 新增 `list_projects(config_dir=...)`：只读解析 `~/.gemini/config/projects/*.json`（跳过无有效本地目录的条目如 `swarm/swarm_board`），提取 `{id, name, folders}`，解析 `folderUri` 与 `gitFolder.folderUri` 去掉 `file://` 前缀并按目录是否存在标注 `exists`。
  - 新增 `browse_directory(path=None)`：安全列举目标目录下的直接子目录（过滤隐藏目录，支持切回隐藏显示或上一级 `..`、快捷根 `~`），标注每个子目录是否为 `.git` 仓库（`is_git: bool`）及当前路径本身是否为 git 仓库。
  - 增强 `list_native_conversations(limit=30, project_id=None, ...)`：
    - 直连 `ConversationService/ListConversations` 时，若传入 `project_id` 则透传 `"projectId"` 字段；同时读取响应里的 `metadata.projectId`，结合 `list_projects()` 映射出 `project_id` 与 `project_name`。
    - 磁盘扫描回退模式同样返回统一结构（`project_id: ""`, `project_name: ""`）。
- **扩展 [app_mcp_server.py](app-plugin/server/app_mcp_server.py)**：
  - 新增偏好读写（`~/.agy-sessions/ui_prefs.json`）：保存 `{last_cwd, recent_cwds, last_project_id, last_model}`。
  - 修复 `cwd` 默认值解析链：`显式传入 > ui_prefs.last_cwd > 第一个存在目录的用户 Project > os.path.expanduser("~")`——彻底消除落入插件目录的风险。
  - 新增 App 专用工具（`visibility: ["app"]`）：
    - `app_list_projects`：返回项目列表 + `ui_prefs` + 推荐默认目录。
    - `app_browse_directory` (`path?`)：返回当前路径、父路径、子目录列表（含 `is_git`）及项目快捷目录。
    - `app_save_prefs` (`last_cwd?`, `last_project_id?`, `last_model?`)。
  - **拆分数据源查询工具**：
    - `app_list_native_sources` (`project_id?`, `query?`, `limit?`)：毫秒级直接返回原生对话（附所属项目），不触发任何 `agy acp` 子进程。
    - `app_list_acp_sources` (`limit?`)：独立查询持久化 ACP/CLI 会话，仅在用户切到 **ACP 会话** 标签或点刷新时调用。
  - **日志降噪**：`mcp_server.log` 启动时记录 `ls_available`（是否存在 `ANTIGRAVITY_LS_ADDRESS` & `ANTIGRAVITY_CSRF_TOKEN`）和 `state_dir`；默认跳过正常的 `app_get_snapshot` / `app_get_transcript` 成功日志（仅记录错误、耗时 `> 200ms` 的慢调用，以及所有创建/发送/授权/接管等写操作）。

#### 2. 前端交互重构（[build.mjs](app-plugin/ui/build.mjs)、[app.js](app-plugin/ui/src/app.js)、[helpers.js](app-plugin/ui/src/helpers.js)）
- **交互式目录选择器（复用组件）**：
  - 在 `+ 新建` 与 `接入已有` 中不再展示裸文本路径输入框作为主入口，改为可点击的 **目录按钮**（例如显示 `/home/user/workspace [git] ▾`）。
  - 点击展开目录选择浮层/内联面板：
    1. **Antigravity 项目快捷胶囊**：直接按项目名展示按钮（如 `workspace-alpha · /home/user/workspace/project-a`、`project-beta · /home/user/workspace/project-b`、`Papers · .../journals`）与最近使用目录；点一下立即选中。
    2. **可点击文件夹导航**：面包屑 + `上级目录` + 子目录列表（带 `git` 角标，单击进入子目录，点击 **选用此目录** 确定并同步写入 `ui_prefs`）。
    3. **兜底手填**：折叠的 `<details><summary>手动输入路径</summary>...</details>`。
- **原生对话按 Project + 搜索挑选**：
  - **接入已有 → 原生对话** 标签顶部提供：Project 下拉框（`全部项目` + 各项目名）+ 关键词过滤框 + 刷新按钮；下方直接点选对话卡片的 **绑定分组** / **Fork 接力**。
  - 把 `手动输入原生对话 ID` / `手动输入 ACP Session ID` 收入底部的折叠 `<details>`，不再干扰首屏。
- **全页视图空间合理分配**：
  - 在 `>= 720px` 宽屏（`global` 左侧栏全页）下，**新建根会话** 与 **接入已有** 面板渲染在 `.right-pane` 主工作区顶部（替代或并排于详情区），`320px` 的 `.left-pane` 专注展示待确认卡片和完整会话树，不再互相挤压。
- **解耦轮询与点击 + 可见性感知**：
  - 用独立 `pollInFlight` 仅保护后台 2.5s/5s 轮询（`document.visibilityState === "visible"` 时才轮询，离线状态降频至 5s）；用户点击走独立的串行操作队列 `actionQueue`，确保任何用户点击都不会因后台轮询在途而被丢弃，且同一时间最多并发 1 个操作 + 1 个轮询（≤ 2 路，低于 4 路限制）。
  - **ACP 会话** 标签切换到时展示局部 `正在读取 ACP 持久化会话…` 状态，不再阻塞原生对话渲染。

---

### Phase 2（M6B — 日常效率与运维打磨）

1. **模型选择与记忆**：
   - 在 `+ 新建`、**接管 ACP**、**Fork 原生** 表单增加模型选择器（`跟随默认`、`gemini-4-hydrogen-low`、`gemini-4-hydrogen-medium`、`gemini-4-hydrogen-high` 及可选自定义），默认读取 `ui_prefs.last_model`。
2. **Worktree 状态查看与一键复制**：
   - 在 `host.py` / `worktree.py` 增加只读 `get_worktree_status(session_id)`（运行 `git status --short` 与 `git diff --stat`），只在用户点击「查看改动」时按需加载展示。
   - 会话详情头部增加一键复制 `#ses_xxxxxxxx`、分支名与目录路径按钮。
3. **会话归档与清理**：
   - 增加 `/user/archive`（将已完成或失败的会话置为 `archived`），会话列表默认隐藏已归档项，提供「显示已归档」开关切换查看。
4. **IDE 扩展体验对齐（[extension.js](ide-extension/extension.js)）**：
   - `createRoot` 与后续扩展操作改用 VS Code 原生 `vscode.window.showOpenDialog({ canSelectFolders: true })` 选取目录（兼容远程工作区目录），并用 `showQuickPick` 选模型，取代纯 `showInputBox` 手敲。

---

## 四、实施顺序、文件清单与验收标准

### 涉及文件
- 后端：`agy_sessions/native_conversations.py`、`agy_sessions/host.py`、`agy_sessions/worktree.py`（M6B）
- App 插件：`app-plugin/server/app_mcp_server.py`、`app-plugin/ui/src/helpers.js`、`app-plugin/ui/src/app.js`、`app-plugin/ui/build.mjs`、`app-plugin/ui/test_ui.mjs`
- IDE 扩展（M6B）：`ide-extension/extension.js`、`ide-extension/tests/test_ide_extension.js`
- 测试：`tests/test_app_plugin.py`、`tests/test_e2e1.py`、`tests/test_core.py`

### 验收标准
1. **目录挑选与默认路径**：`app_list_projects` 能读出用户已有 Project 目录；`app_browse_directory` 可点选浏览子目录并标注 `is_git`；未显式传 `cwd` 时绝不会落到 `~/.gemini/config/plugins/agy-nested-sessions/`。
2. **原生对话筛选**：`app_list_native_sources` 返回带 `project_id` / `project_name` 的会话列表，支持按 Project 与关键词过滤，且不触发 `agy acp` 冷启动；手动输入区默认折叠。
3. **无阻塞交互**：前端测试验证后台轮询在途时用户点击仍入队执行；`app.html` 单文件继续满足 `< 10 MiB`、CSP 与 `[hidden]` 规则。
4. **日志清晰度**：`~/.agy-sessions/mcp_server.log` 记录启动配置与真实写操作/错误，不再被 2.5s 成功心跳刷屏。
5. **回归全绿**：`test_core.py`、`test_e2e1.py`、`test_app_plugin.py`、`test_ui.mjs`、`test_ide_extension.js` 全部通过，并重新安装插件且 `RefreshMcpServers` 成功。

### 已知边界（受限于 MCP App 沙箱机制）
- MCP App 运行在隔离 iframe 中，无法直接调用操作系统的原生文件选择弹窗；因此目录选择通过服务端 `app_browse_directory` + Antigravity Project 快捷列表在面板内完成，IDE 侧边栏（M6B）则使用原生 `showOpenDialog`。
