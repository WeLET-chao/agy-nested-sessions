---
name: nested-sessions
description: Use the Antigravity Nested Sessions MCP App (open_sessions_panel) and session tools (start_session, send_message, list_sessions, get_session, read_transcript, dismiss_task, archive_session, wrap_up) to inspect or coordinate isolated git-worktree child sessions and relay child updates.
---

# Nested Sessions Workflow

## 1. Open the Interactive UI
- Call `open_sessions_panel` (with `{}` or `session_id`, and `conversation_id` when in a native App conversation so the panel verifies relay target match) to open/focus **Nested Sessions** in the side pane (`aux_pane`) or left sidebar (`global`). `start_session` already renders an inline preview; use `open_sessions_panel(session_id=...)` when you want the persistent side pane focused.
- In **global** view, users can create and drive `SessionHost`-managed root sessions with automatic parent wakeup (`<side-sessions-event>`).
- In **aux_pane / inline** view, child sessions launched from a native Antigravity App conversation attach to the external root (`acp_session_id="external"` or `"external:<conversation_id>"`). **Native App conversations do NOT auto-wake on child completion** — before ending your turn, briefly remind the user to click **回传到当前对话** / **回传** in the side pane once the child finishes.
- Users can also click **接入已有** in the panel to:
  1. **Adopt an existing CLI 会话** (`session/resume`) as a Host-managed root with automatic wakeup;
  2. **Bind a specific App 对话** (`ListConversations`) as a grouped external root;
  3. **Fork an App 对话** (read-only `transcript.jsonl` brief) into a brand new Host-managed root with automatic wakeup without touching the original conversation.

## 2. Launching and Messaging Child Sessions
- **Reuse vs. New Session (1 session ≈ 1 branch/milestone)**: check linked sessions (or any user-pinned `引用` context) before dispatching:
  - Prefer `send_message` to continue an existing child session for fixes, QA polish, review follow-ups on the **same unmerged branch**, or whenever the user explicitly names or pins (`引用`) that session.
  - Prefer `start_session` for a **new milestone/branch after the prior branch is merged into `main`**, for parallel independent tasks, or when a prior child's context has grown long and the task has shifted (align the new title with the new milestone, and archive merged sessions once done).
- Propose or start a child session with `start_session`:
  - `initiation`: `"own_initiative"` (waits in `proposed` until user opens it), `"offer"` (waits synchronously for `"new"` / `"here"`), or `"user_asked"` (starts immediately when user asked for a separate session).
  - Keep `isolation="worktree"` whenever code or files may be modified (`cwd` must already be a Git repo with >= 1 commit; for an empty/brand-new repo create an initial commit first or pass `isolation="shared"`).
- In native App conversations, leave `caller_id` empty and pass `conversation_id` on both `start_session` and `open_sessions_panel` so the child attaches under this conversation's group and relay cards automatically verify the active target window.
- Use `send_message` to deliver follow-up messages to running/idle child sessions; always quote the user's exact approval words when relaying permissions.
- Use `list_sessions`, `get_session`, and `read_transcript` to verify child status and output before reporting to the user; use `dismiss_task` to withdraw an obsolete proposal.
- **Periodic cleanup with `archive_session`**: after a child branch is merged into `main` or the user confirms a child task is complete/abandoned and the child is `idle`/`failed`, call `archive_session(id=..., reason=...)` to archive it and immediately free its idle ACP process (reversible; worktree and transcript stay intact). Periodically check `list_sessions(linked=true)` before starting a new milestone to tidy up finished children, and never archive `running`/`starting` or unmerged sessions without user confirmation.

## 3. Quick Parameter Reference
- `start_session`: required `title` (<=60 chars), `initiation` (`user_asked` | `offer` | `own_initiative`); optional `prompt`, `cwd`, `isolation` (`worktree` default, requires Git repo >=1 commit | `shared`), `context` (`fresh` default | `fork`), `branch_name`, `base_branch`, `model`, `turn_idle_timeout_seconds` (optional per-session ACP silence timeout in seconds, default 600; pass e.g. `1800` or `3600` for long simulations), `conversation_id` (native App conversations; omit `caller_id`). Returns `session_id`, `name`, `status`, `cwd`, `worktree_path`, `branch`, `root_id`.
- `open_sessions_panel`: optional `session_id`, `cwd`, `conversation_id` (pass current conversation ID so relay cards verify target).
- `send_message`: required `to` (`session_id` or unique `name`), `message`.
- `list_sessions`: optional `linked` (`false` lists all).
- `get_session`: optional `id` (`"self"` default).
- `read_transcript`: required `id`; optional `before`, `limit` (40).
- `dismiss_task`: required `proposal_id`; optional `reason`.
- `archive_session`: required `id` (`session_id` or unique `name`); optional `archived` (`true` default, `false` to restore), `reason`. Refuses `running`/`starting` sessions.
- `wrap_up`: required `recap`; optional `ask`, `actions`, `conversation_id` (pass in spawned native child conversations).

## 4. Native Left-Sidebar Child Mode (`spawn-native-child`)
When the user wants a heavy child task to have **full native left-sidebar UI** (diff Review, Artifacts, direct follow-up input) while keeping the main coordinator conversation concise with `git worktree` isolation and `wrap_up` reporting:
```bash
PYTHONPATH="${AGY_SESSIONS_REPO_PATH:-/path/to/agy-nested-sessions}" python3 -m agy_sessions.cli spawn-native-child \
  --title "<short title>" --cwd "<repo path>" --prompt "<task brief>"
```
- Creates an isolated git worktree (`--isolation shared` for non-git), calls `ConversationService/CreateConversation` under the current project, and registers the child under this conversation in `SessionHost` (remind the child to call `wrap_up(conversation_id=...)`, or read its transcript via `read_transcript`).
