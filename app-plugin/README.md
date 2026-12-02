# Antigravity Nested Sessions Plugin

Antigravity App 双模式插件（`global` 左侧全页 + `aux_pane` 侧边栏 + `inline` 预览），提供 `git worktree` 隔离的多分支子会话编排、持久化追踪与回传确认工作台，以及 `rules/AGENTS.md` 和 `skills/nested-sessions/SKILL.md`。

## 与自带 `subagent` 的简单选型

Antigravity 自带 `invoke_subagent` 已在标签栏 `+` 菜单提供原生查看、步骤展开、追问输入框及自动唤醒父对话；日常短任务**优先用自带 `subagent`**。

本插件适用于以下场景：
- **跨对话、跨重启持久追踪**：状态、`acp_session_id` 与独立 `git worktree` 分支保留在 `~/.agy-sessions/`，服务重启后发消息自动 `session/resume` 续跑。
- **全量模型粒度**：可直接选用 `agy models` 中的全部具体模型（不仅限 4 档）。
- **可控的异步回传节奏**：汇报按父会话分组暂存在「待回传」队列中，由你点选「回传」或「附为下轮上下文」，不会强行打断当前对话。
- **接入与衍生**：通过「接入已有」纳管现有 CLI 会话、绑定原生 App 对话、只读 Fork 上下文，或通过 `spawn-native-child` 建左侧原生栏子对话。

## 目录与运行数据

- 共享本机状态目录：`~/.agy-sessions/`（`host.json`、`registry.db`、`ui_prefs.json`、`worktrees/`、`host.log`、`mcp_server.log`）。
- 严格只读访问 `~/.gemini/antigravity/`，绝不写入原生宿主数据目录；子会话绝不自动合并或推送分支。

## 安装与文档

```bash
# 在仓库根目录执行
(cd app-plugin/ui && npm install && npm run build && npm test)
python3 app-plugin/install_plugin.py
```

安装目标为 `~/.gemini/config/plugins/agy-nested-sessions/`。完整说明、CLI 速查与开发规划见主仓库：
- [README.md](../README.md)
- [PLAN.md](../PLAN.md)
- [SPEC_嵌套会话与消息传递.md](../SPEC_嵌套会话与消息传递.md)
