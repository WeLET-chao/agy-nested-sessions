"""Host daemon: Launcher, Inbox loop, Turn Watcher, Scheduler, and local HTTP RPC."""

from __future__ import annotations

import json
import os
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from .acp_runtime import AcpSessionRuntime, list_acp_sessions
from .native_conversations import (
    extract_native_conversation_brief,
    list_native_conversations,
    read_native_transcript_events,
    resolve_native_conversation_title,
)
from .prompts import (
    SYSTEM_RULES_TEXT,
    build_fork_brief,
    build_linked_context,
    format_wake_event,
    quote_cross_session,
    truncate_report,
)
from .registry import (
    DEFAULT_WORKER_IDLE_TTL_SECONDS,
    MAX_AUTO_WAKES,
    MAX_CONCURRENT_CHILDREN,
    MAX_OWN_INITIATIVE_PER_TURN,
    Registry,
    RegistryError,
)
from .worktree import (
    WorktreeError,
    create_worktree,
    get_worktree_status as wt_get_status,
    is_git_repo,
    read_worktree_head_branch,
)


def _host_log(message: str) -> None:
    try:
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        sys.stderr.write(f"[{ts}] [host] {message}\n")
        sys.stderr.flush()
    except Exception:
        pass


class _SessionWorker:
    def __init__(self, session_id: str, host: SessionHost) -> None:
        self.session_id = session_id
        self.host = host
        self.wake_event = threading.Event()
        self.stop_event = threading.Event()
        self._runtime_lock = threading.Lock()
        self._in_turn = False
        self.runtime: Any = None
        self.thread = threading.Thread(target=self._run, name=f"worker-{session_id}", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def notify(self) -> None:
        self.wake_event.set()

    def hibernate_runtime(self, *, reason: str = "idle", force: bool = False) -> bool:
        with self._runtime_lock:
            if (self._in_turn and not force) or self.runtime is None:
                return False
            rt = self.runtime
            self.runtime = None
        try:
            rt.close()
        except Exception:
            pass
        _host_log(f"worker hibernated runtime session={self.session_id} reason={reason}")
        return True

    def stop(self) -> None:
        self.stop_event.set()
        self.wake_event.set()
        with self._runtime_lock:
            rt = self.runtime
            self.runtime = None
        if rt is not None:
            try:
                rt.close()
            except Exception:
                pass
        if self.thread.is_alive() and threading.current_thread() is not self.thread:
            self.thread.join(timeout=5)

    def _run(self) -> None:
        try:
            sess = self.host.registry.get_session(self.session_id)
            if sess is None:
                return
            rt = self.host.runtime_factory(sess)
            self.runtime = rt
            mcp_servers = self.host.build_mcp_servers(self.session_id)
            resume_sid = self.host._resume_acp_ids.pop(self.session_id, None)
            if not resume_sid:
                persisted_acp = str(sess.get("acp_session_id") or "").strip()
                if persisted_acp and not persisted_acp.startswith("external"):
                    resume_sid = persisted_acp
            if resume_sid:
                acp_sid = rt.start(
                    cwd=sess["cwd"],
                    mcp_servers=mcp_servers,
                    model=sess.get("model"),
                    resume_session_id=resume_sid,
                )
            else:
                acp_sid = rt.start(
                    cwd=sess["cwd"],
                    mcp_servers=mcp_servers,
                    model=sess.get("model"),
                )
            _host_log(
                f"worker started session={self.session_id} acp_sid={acp_sid} "
                f"cwd={sess['cwd']} model={sess.get('model') or 'default'}"
            )
            if sess.get("pending_prompt"):
                self.host.registry.enqueue_message(
                    from_id=sess.get("parent_id") or "user",
                    to_id=self.session_id,
                    body=sess["pending_prompt"],
                    kind="user" if not sess.get("parent_id") else "agent",
                )
                self.host.registry.update_session(
                    self.session_id,
                    acp_session_id=acp_sid,
                    pending_prompt="",
                )
            elif self.host.registry.has_pending_messages(self.session_id):
                self.host.registry.update_session(self.session_id, acp_session_id=acp_sid)
            else:
                self.host.registry.update_session(self.session_id, acp_session_id=acp_sid, state="idle")
        except Exception as exc:
            _host_log(f"worker launch failed session={self.session_id} err={exc}")
            self.host.registry.update_session(self.session_id, state="failed", last_report=f"launch failed: {exc}")
            return

        last_active_mono = time.monotonic()
        while not self.stop_event.is_set():
            msg = self.host.registry.pop_next_message(self.session_id)
            if msg is None:
                ttl = float(getattr(self.host, "worker_idle_ttl_seconds", 0.0) or 0.0)
                if ttl > 0 and self.runtime is not None and (time.monotonic() - last_active_mono) >= ttl:
                    self.hibernate_runtime(reason=f"idle>{int(ttl)}s")
                wait_s = 0.5 if ttl <= 0 or ttl >= 2.0 else max(0.05, min(0.5, ttl / 3.0))
                self.wake_event.wait(timeout=wait_s)
                self.wake_event.clear()
                continue
            with self._runtime_lock:
                self._in_turn = True
            try:
                self._execute_turn(msg)
            finally:
                with self._runtime_lock:
                    self._in_turn = False
                last_active_mono = time.monotonic()

    def _execute_turn(self, msg: dict[str, Any]) -> None:
        if self.runtime is None or (hasattr(self.runtime, "is_alive") and not self.runtime.is_alive()):
            try:
                sess_cur = self.host.registry.get_session(self.session_id)
                if sess_cur is None:
                    return
                rt = self.host.runtime_factory(sess_cur)
                mcp_servers = self.host.build_mcp_servers(self.session_id)
                resume_id = sess_cur.get("acp_session_id") or None
                if resume_id and str(resume_id).startswith("external"):
                    resume_id = None
                _host_log(f"worker respawning runtime session={self.session_id} resume={resume_id or 'fresh'}")
                new_acp_sid = rt.start(
                    cwd=sess_cur["cwd"],
                    mcp_servers=mcp_servers,
                    model=sess_cur.get("model"),
                    resume_session_id=resume_id,
                )
                self.runtime = rt
                if new_acp_sid and new_acp_sid != sess_cur.get("acp_session_id"):
                    self.host.registry.update_session(self.session_id, acp_session_id=new_acp_sid)
            except Exception as exc:
                _host_log(f"worker respawn failed session={self.session_id} err={exc}")
                self.host.registry.update_session(self.session_id, state="failed", last_report=f"respawn failed: {exc}")
                return

        turn_id = self.host.registry.begin_turn(self.session_id)
        self.host.registry.append_event(
            session_id=self.session_id,
            turn_id=turn_id,
            role=msg["kind"],
            text=msg["body"],
        )

        prompt_text = self.host.compose_turn_prompt(self.session_id, turn_id, msg["body"], msg_kind=msg["kind"])
        t0 = time.monotonic()
        _host_log(f"turn begin session={self.session_id} turn={turn_id} kind={msg['kind']} chars={len(msg['body'])}")

        stream_chunks: list[str] = []
        live_event_id: int | None = None
        tool_steps: list[str] = []
        tool_event_id: int | None = None
        last_flush = [0.0]
        last_tool = [""]

        def _flush_tool_steps() -> None:
            nonlocal tool_event_id
            if not tool_steps:
                return
            txt = "\n".join(tool_steps)
            if tool_event_id is None:
                tool_event_id = self.host.registry.append_event(
                    session_id=self.session_id,
                    turn_id=turn_id,
                    role="tool_steps",
                    text=txt,
                )
            else:
                self.host.registry.update_event_text(tool_event_id, txt)

        def on_update(notif: dict[str, Any]) -> None:
            nonlocal live_event_id
            upd = (notif.get("params") or {}).get("update") or {}
            kind = str(upd.get("sessionUpdate") or "")
            if kind == "agent_message_chunk" and (upd.get("content") or {}).get("type") == "text":
                chunk = str((upd.get("content") or {}).get("text") or "")
                if chunk:
                    stream_chunks.append(chunk)
            elif kind in ("tool_call", "tool_call_update"):
                title = str(upd.get("title") or upd.get("name") or "").strip()
                if title:
                    last_tool[0] = title
                    if (not tool_steps or tool_steps[-1] != title) and len(tool_steps) < 50:
                        tool_steps.append(title)

            now_m = time.monotonic()
            if now_m - last_flush[0] >= 1.5:
                last_flush[0] = now_m
                _flush_tool_steps()
                if stream_chunks:
                    joined = "".join(stream_chunks)
                    if live_event_id is None:
                        live_event_id = self.host.registry.append_event(
                            session_id=self.session_id,
                            turn_id=turn_id,
                            role="assistant",
                            text=joined,
                        )
                    else:
                        self.host.registry.update_event_text(live_event_id, joined)
                preview = truncate_report(f"执行中: {last_tool[0]}" if last_tool[0] else "".join(stream_chunks)[-180:])
                if preview:
                    self.host.registry.update_session(self.session_id, last_report=preview)

        sess_meta = self.host.registry.get_session(self.session_id) or {}
        raw_idle_t = sess_meta.get("turn_idle_timeout_seconds")
        sess_idle_timeout = float(raw_idle_t) if raw_idle_t is not None and float(raw_idle_t) > 0 else None

        try:
            if isinstance(self.runtime, AcpSessionRuntime):
                default_max = float(os.environ.get("AGY_TURN_MAX_TIMEOUT", "7200"))
                max_t = max(default_max, sess_idle_timeout) if sess_idle_timeout is not None else None
                res = self.runtime.send_prompt(
                    prompt_text,
                    timeout=max_t,
                    idle_timeout=sess_idle_timeout,
                    on_update=on_update,
                )
            elif getattr(self.runtime, "accepts_idle_timeout", False):
                res = self.runtime.send_prompt(prompt_text, idle_timeout=sess_idle_timeout)
            else:
                res = self.runtime.send_prompt(prompt_text)
            stop_reason = res.get("stop_reason", "end_turn")
            assistant_text = res.get("text", "")
        except Exception as exc:
            elapsed_s = round(time.monotonic() - t0, 1)
            _host_log(f"turn error session={self.session_id} turn={turn_id} elapsed={elapsed_s}s err={exc}")
            _flush_tool_steps()
            partial_text = str(getattr(exc, "partial_text", "") or "") or "".join(stream_chunks)
            if partial_text:
                if live_event_id is not None:
                    self.host.registry.update_event_text(live_event_id, partial_text)
                else:
                    self.host.registry.append_event(
                        session_id=self.session_id,
                        turn_id=turn_id,
                        role="assistant",
                        text=partial_text,
                    )
            self.host.registry.append_event(
                session_id=self.session_id,
                turn_id=turn_id,
                role="error",
                text=str(exc),
            )
            self.host.registry.end_turn(self.session_id, new_state="failed", last_report=truncate_report(str(exc)))
            return

        elapsed_s = round(time.monotonic() - t0, 1)
        _host_log(
            f"turn end session={self.session_id} turn={turn_id} "
            f"elapsed={elapsed_s}s stop={stop_reason} chars={len(assistant_text)}"
        )
        _flush_tool_steps()
        if live_event_id is not None:
            self.host.registry.update_event_text(live_event_id, assistant_text)
        else:
            self.host.registry.append_event(
                session_id=self.session_id,
                turn_id=turn_id,
                role="assistant",
                text=assistant_text,
            )

        if stop_reason in ("error", "failed"):
            self.host.registry.end_turn(
                self.session_id,
                new_state="failed",
                last_report=truncate_report(assistant_text or f"turn {stop_reason}"),
            )
            return
        if stop_reason == "cancelled":
            self.host.registry.end_turn(
                self.session_id,
                new_state="idle",
                last_report=truncate_report(assistant_text or "cancelled"),
            )
            return

        rep = self.host.registry.get_turn_report(self.session_id, turn_id)
        raw_report = rep["recap"] if rep and rep.get("recap") else assistant_text
        short_report = truncate_report(raw_report)
        self.host.registry.end_turn(self.session_id, new_state="idle", last_report=short_report)
        self.host.on_turn_completed(self.session_id, turn_id, short_report)


_INTERNAL_MCP_TOOLS = (
    "start_session",
    "send_message",
    "list_sessions",
    "get_session",
    "read_transcript",
    "dismiss_task",
    "wrap_up",
)


class SessionHost:
    """Coordinates Registry, ACP workers, Inbox delivery, Turn Watcher, Scheduler, and HTTP RPC."""

    def __init__(
        self,
        *,
        db_path: str | None = None,
        worktree_root: str | None = None,
        app_data_dir: str = "antigravity-cli",
        runtime_factory: Callable[[dict[str, Any]], Any] | None = None,
        max_auto_wakes: int = MAX_AUTO_WAKES,
        max_concurrent_children: int = MAX_CONCURRENT_CHILDREN,
        max_own_initiative_per_turn: int = MAX_OWN_INITIATIVE_PER_TURN,
        offer_timeout: float = 600.0,
        expose_mcp: bool = True,
        dangerously_skip_permissions: bool = False,
        interactive_permissions: bool = True,
        permission_timeout: float = 300.0,
        worker_idle_ttl_seconds: float = DEFAULT_WORKER_IDLE_TTL_SECONDS,
        acp_list_fn: Callable[[], list[dict[str, Any]]] | None = None,
    ) -> None:
        self.registry = Registry(db_path=db_path)
        self.worktree_root = worktree_root
        self.app_data_dir = app_data_dir
        self.max_auto_wakes = max_auto_wakes
        self.max_concurrent_children = max_concurrent_children
        self.max_own_initiative_per_turn = max_own_initiative_per_turn
        self.offer_timeout = offer_timeout
        self.expose_mcp = expose_mcp
        self.dangerously_skip_permissions = dangerously_skip_permissions
        self.interactive_permissions = interactive_permissions
        self.permission_timeout = permission_timeout
        self.worker_idle_ttl_seconds = max(0.0, float(worker_idle_ttl_seconds))
        self.acp_list_fn = acp_list_fn or (lambda: list_acp_sessions(app_data_dir=self.app_data_dir))

        if runtime_factory is not None:
            self.runtime_factory = runtime_factory
        else:
            self.runtime_factory = lambda sess: AcpSessionRuntime(
                app_data_dir=self.app_data_dir,
                dangerously_skip_permissions=self.dangerously_skip_permissions,
                permission_handler=(
                    (lambda params, sid=sess["id"]: self.handle_permission_request(sid, params))
                    if (self.interactive_permissions and not self.dangerously_skip_permissions)
                    else None
                ),
            )

        self._workers: dict[str, _SessionWorker] = {}
        self._workers_lock = threading.RLock()
        self._sched_lock = threading.RLock()
        self._perm_lock = threading.RLock()
        self._proposal_events: dict[str, threading.Event] = {}
        self._pending_permissions: dict[str, dict[str, Any]] = {}
        self._permission_events: dict[str, threading.Event] = {}
        self._permission_decisions: dict[str, str] = {}
        self._pending_worktrees: dict[str, tuple[str, str | None, str | None]] = {}
        self._fork_briefs: dict[str, str] = {}
        self._resume_acp_ids: dict[str, str] = {}
        self._shutting_down = False

        self.token = secrets.token_hex(16)
        self._httpd: ThreadingHTTPServer | None = None
        self._http_thread: threading.Thread | None = None
        self.port: int = 0

    def start_http_server(self, host: str = "127.0.0.1", port: int = 0) -> int:
        parent_host = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _send(self, code: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:
                if self.headers.get("X-Agy-Token") != parent_host.token:
                    self._send(403, {"error": "unauthorized"})
                    return
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    data = json.loads(raw.decode("utf-8"))
                except Exception as exc:
                    self._send(400, {"error": f"invalid json: {exc}"})
                    return

                try:
                    if self.path == "/tool":
                        caller_id = data.get("caller_id", "")
                        tool_name = data.get("tool", "")
                        args = data.get("args") or {}
                        res = parent_host.call_tool(caller_id, tool_name, args)
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/create_root":
                        res = parent_host.create_root_session(**data)
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/send":
                        res = parent_host.send_user_message(data["to"], data["message"])
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/resolve_proposal":
                        res = parent_host.resolve_proposal(data["proposal_id"], data["choice"])
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/list":
                        res = parent_host.registry.list_sessions()
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/snapshot":
                        res = parent_host.get_snapshot()
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/transcript":
                        res = parent_host.get_user_transcript(
                            data["session_id"],
                            before=data.get("before"),
                            limit=int(data.get("limit") or 80),
                        )
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/cancel":
                        res = parent_host.cancel_session(data["session_id"])
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/permission":
                        res = parent_host.resolve_permission(data["request_id"], data["decision"])
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/dismiss":
                        res = parent_host._tool_dismiss_task("", {"proposal_id": data["proposal_id"]})
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/ensure_external_root":
                        res = parent_host.ensure_external_root(
                            title=data.get("title") or "Antigravity App",
                            cwd=data.get("cwd"),
                            conversation_id=data.get("conversation_id"),
                            native_app_data_dir=data.get("app_data_dir"),
                        )
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/register_native_child":
                        res = parent_host.register_native_child(
                            parent_conversation_id=str(data.get("parent_conversation_id") or ""),
                            child_conversation_id=str(data["child_conversation_id"]),
                            title=str(data.get("title") or ""),
                            cwd=str(data.get("cwd") or os.getcwd()),
                            worktree=data.get("worktree"),
                            parent_title=data.get("parent_title"),
                            native_app_data_dir=data.get("app_data_dir"),
                        )
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/ack_notifications":
                        res = parent_host.ack_notifications(
                            data["parent_id"],
                            notification_ids=data.get("notification_ids"),
                        )
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/list_acp_sessions":
                        res = parent_host.list_discoverable_acp_sessions()
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/adopt_acp_root":
                        res = parent_host.adopt_acp_root(
                            acp_session_id=data["acp_session_id"],
                            title=data.get("title"),
                            cwd=data.get("cwd") or os.getcwd(),
                            prompt=data.get("prompt") or "",
                            model=data.get("model"),
                        )
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/list_native_conversations":
                        res = parent_host.list_discoverable_native_conversations(
                            limit=int(data.get("limit") or 30),
                            project_id=data.get("project_id"),
                            query=str(data.get("query") or ""),
                            app_data_dir=data.get("app_data_dir"),
                        )
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/archive":
                        res = parent_host.archive_session(
                            data["session_id"],
                            archived=bool(data.get("archived", True)),
                        )
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/reparent":
                        res = parent_host.reparent_session(
                            data["session_id"],
                            data["new_parent_id"],
                        )
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/worktree_status":
                        res = parent_host.get_session_worktree_status(data["session_id"])
                        self._send(200, {"ok": True, "result": res})
                    elif self.path == "/user/fork_native_root":
                        res = parent_host.fork_native_root(
                            conversation_id=data["conversation_id"],
                            title=data.get("title"),
                            cwd=data.get("cwd") or os.getcwd(),
                            prompt=data.get("prompt") or "",
                            model=data.get("model"),
                            app_data_dir=data.get("app_data_dir"),
                        )
                        self._send(200, {"ok": True, "result": res})
                    else:
                        self._send(404, {"error": f"unknown path: {self.path}"})
                except Exception as exc:
                    self._send(400, {"ok": False, "error": str(exc)})

        self._httpd = ThreadingHTTPServer((host, port), Handler)
        self.port = int(self._httpd.server_address[1])
        self._http_thread = threading.Thread(target=self._httpd.serve_forever, name="agy-host-http", daemon=True)
        self._http_thread.start()
        return self.port

    def build_mcp_servers(self, session_id: str) -> list[dict[str, Any]]:
        if not self.expose_mcp or self.port == 0:
            return []
        pkg_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        existing_pp = os.environ.get("PYTHONPATH", "")
        py_path = f"{pkg_parent}:{existing_pp}" if existing_pp else pkg_parent
        return [
            {
                "name": "agy-sessions",
                "command": sys.executable,
                "args": ["-m", "agy_sessions.mcp_stdio"],
                "env": [
                    {"name": "AGY_HOST_URL", "value": f"http://127.0.0.1:{self.port}"},
                    {"name": "AGY_HOST_TOKEN", "value": self.token},
                    {"name": "AGY_SESSION_ID", "value": session_id},
                    {"name": "PYTHONPATH", "value": py_path},
                ],
            }
        ]

    def _spawn_worker(self, session_id: str) -> _SessionWorker:
        with self._workers_lock:
            existing = self._workers.get(session_id)
            if existing is not None and existing.thread.is_alive():
                return existing
            worker = _SessionWorker(session_id, self)
            self._workers[session_id] = worker
            worker.start()
            return worker

    def _wake_worker(self, session_id: str) -> bool:
        with self._workers_lock:
            w = self._workers.get(session_id)
            if w is not None and w.thread.is_alive():
                w.notify()
                return False
        sess = self.registry.get_session(session_id)
        if sess is None or sess["state"] in ("dismissed", "archived", "proposed"):
            return False
        if str(sess.get("acp_session_id") or "").startswith("external"):
            return False
        _host_log(
            f"lazy-respawning worker session={session_id} state={sess['state']} "
            f"acp_sid={sess.get('acp_session_id') or 'fresh'}"
        )
        self._spawn_worker(session_id)
        return True

    def compose_turn_prompt(self, session_id: str, turn_id: int, body: str, msg_kind: str = "user") -> str:
        linked = self.registry.list_sessions(caller_id=session_id, linked_only=True)
        ctx_block = build_linked_context(linked, self_id=session_id)
        parts: list[str] = []
        if turn_id == 1:
            parts.append(SYSTEM_RULES_TEXT)
            brief = self._fork_briefs.pop(session_id, "")
            if brief:
                parts.append(quote_cross_session("parent-fork", brief, kind="fork-context"))
        parts.append(ctx_block)
        if msg_kind == "user":
            pending_notifs = self.registry.drain_notifications(session_id)
            if pending_notifs:
                parts.append(format_wake_event(pending_notifs))
        parts.append(body)
        return "\n\n".join(parts)

    def _refresh_worktree_branch(self, sess: dict[str, Any] | None) -> dict[str, Any] | None:
        if sess is None:
            return None
        wt = sess.get("worktree")
        if not isinstance(wt, dict):
            return sess
        wt_path = str(wt.get("path") or sess.get("cwd") or "").strip()
        if not wt_path or not os.path.isdir(wt_path):
            return sess
        cur = read_worktree_head_branch(wt_path)
        if cur and cur != wt.get("branch"):
            try:
                return self.registry.update_session(sess["id"], worktree={**wt, "branch": cur})
            except RegistryError:
                return sess
        return sess

    def on_turn_completed(self, session_id: str, turn_id: int, short_report: str) -> None:
        with self._sched_lock:
            sess = self._refresh_worktree_branch(self.registry.get_session(session_id))
            if sess is None:
                return
            parent_id = sess.get("parent_id")
            if parent_id and not sess.get("forked_by_user"):
                self.registry.create_notification(
                    parent_id=parent_id,
                    child_id=session_id,
                    turn_id=turn_id,
                    report=short_report,
                    full_report_ref=f"{session_id}#{turn_id}",
                )
                self._maybe_wake_parent(parent_id)

            # Also check if this session itself is a root/parent that just became idle with queued notifications
            if not parent_id:
                self._maybe_wake_parent(session_id)

    def _maybe_wake_parent(self, parent_id: str) -> bool:
        parent = self.registry.get_session(parent_id)
        if parent is None or parent["state"] != "idle":
            return False
        if str(parent.get("acp_session_id") or "").startswith("external"):
            return False
        if self.registry.has_pending_messages(parent_id):
            return False
        children = self.registry.list_children(parent_id)
        for ch in children:
            if ch["state"] in ("starting", "running"):
                return False
            if ch["state"] == "idle" and self.registry.has_pending_messages(ch["id"]):
                return False
        if int(parent["auto_wake_count"]) >= self.max_auto_wakes:
            return False

        notifs = self.registry.drain_notifications(parent_id)
        if not notifs:
            return False

        self.registry.increment_auto_wake(parent_id)
        wake_body = format_wake_event(notifs)
        self.registry.enqueue_message(from_id="system", to_id=parent_id, body=wake_body, kind="system")
        self._wake_worker(parent_id)
        return True

    # --- Public & User operations ---

    def create_root_session(
        self,
        *,
        title: str,
        cwd: str,
        prompt: str = "",
        model: str | None = None,
    ) -> dict[str, Any]:
        sess = self.registry.create_session(
            title=title,
            cwd=cwd,
            parent_id=None,
            initiation="user_asked",
            context_mode="fresh",
            model=model,
            pending_prompt=prompt,
            initial_state="starting",
        )
        self._spawn_worker(sess["id"])
        return sess

    def send_user_message(self, to: str, message: str) -> dict[str, Any]:
        target = self.registry.resolve_session_ref(to)
        if target is None:
            raise RegistryError(f"Session not found: {to}")
        if target["state"] in ("dismissed", "archived"):
            raise RegistryError(f"Cannot send to session in state '{target['state']}'")
        if str(target.get("acp_session_id") or "").startswith("external"):
            raise RegistryError(
                "Cannot send message to passive external App conversation root; reply directly in the App conversation."
            )
        delivered_now = target["state"] == "idle" and not self.registry.has_pending_messages(target["id"])
        self.registry.enqueue_message(from_id="user", to_id=target["id"], body=message, kind="user")
        if target["state"] == "proposed":
            # User directly messaging a proposed session activates it
            self.resolve_proposal(target["id"], "new")
            resumed = True
        else:
            resumed = self._wake_worker(target["id"])
        _host_log(
            f"send_user_message to={target['id']} "
            f"delivered={'now' if delivered_now else 'queued'} resumed={resumed}"
        )
        return {"delivered": "now" if delivered_now else "queued", "session_id": target["id"], "resumed": resumed}

    def resolve_proposal(self, proposal_id: str, choice: str) -> dict[str, Any]:
        if choice not in ("new", "here"):
            raise RegistryError(f"Invalid proposal choice: {choice}")
        sess = self.registry.get_session(proposal_id)
        if sess is None:
            raise RegistryError(f"Proposal not found: {proposal_id}")
        if sess["state"] != "proposed":
            raise RegistryError(f"Session {proposal_id} is in state '{sess['state']}', not 'proposed'")

        if choice == "here":
            updated = self.registry.update_session(proposal_id, state="dismissed", user_choice="here")
            ev = self._proposal_events.get(proposal_id)
            if ev is not None:
                ev.set()
            return updated

        # choice == "new"
        updated = self.registry.update_session(proposal_id, user_choice="new")
        if sess["initiation"] == "own_initiative" or sess.get("pending_prompt"):
            self._activate_proposed_session(proposal_id)
            updated = self.registry.get_session(proposal_id)  # type: ignore[assignment]
        ev = self._proposal_events.get(proposal_id)
        if ev is not None:
            ev.set()
        return updated

    def _activate_proposed_session(self, session_id: str) -> None:
        sess = self.registry.get_session(session_id)
        if sess is None:
            raise RegistryError(f"Session not found: {session_id}")
        parent_id = sess.get("parent_id")
        if parent_id and self.registry.count_active_children(parent_id) >= self.max_concurrent_children:
            raise RegistryError(f"Max {self.max_concurrent_children} concurrent running children exceeded")
        wt_spec = self._pending_worktrees.pop(session_id, None)
        if wt_spec is not None and sess.get("worktree") is None:
            base_cwd, branch_name, base_branch = wt_spec
            if is_git_repo(base_cwd):
                worktree_info = create_worktree(
                    base_cwd,
                    session_id,
                    branch_name=branch_name,
                    base_branch=base_branch,
                    worktree_root=self.worktree_root,
                )
                self.registry.update_session(session_id, cwd=worktree_info["path"], worktree=worktree_info)
        self.registry.update_session(session_id, state="starting")
        self._spawn_worker(session_id)

    # --- MCP Tool Dispatch (SPEC §4) ---

    def call_tool(self, caller_id: str, tool: str, args: dict[str, Any]) -> Any:
        self.registry.expire_proposals()
        if tool == "start_session":
            return self._tool_start_session(caller_id, args)
        if tool == "send_message":
            return self._tool_send_message(caller_id, args)
        if tool == "list_sessions":
            return self._tool_list_sessions(caller_id, args)
        if tool == "get_session":
            return self._tool_get_session(caller_id, args)
        if tool == "read_transcript":
            return self._tool_read_transcript(caller_id, args)
        if tool == "dismiss_task":
            return self._tool_dismiss_task(caller_id, args)
        if tool == "archive_session":
            return self._tool_archive_session(caller_id, args)
        if tool == "wrap_up":
            return self._tool_wrap_up(caller_id, args)
        raise RegistryError(f"Unknown tool: {tool}")

    def _tool_start_session(self, caller_id: str, args: dict[str, Any]) -> dict[str, Any]:
        caller = self.registry.get_session(caller_id)
        if caller is None:
            raise RegistryError(f"Caller session not found: {caller_id}")

        title = str(args.get("title") or "").strip()
        if not title:
            raise RegistryError("start_session requires 'title'")
        initiation = args.get("initiation") or "user_asked"
        prompt = str(args.get("prompt") or "")
        context_mode = args.get("context") or "fresh"
        isolation = args.get("isolation") or "worktree"
        base_cwd = os.path.abspath(os.path.expanduser(args.get("cwd") or caller["cwd"]))
        model = args.get("model")

        def _session_result(
            target: dict[str, Any],
            status: str,
            *,
            include_session_id: bool = True,
            session_id_override: Any = None,
            include_proposal_id: bool = False,
            user_choice: str | None = None,
        ) -> dict[str, Any]:
            wt = target.get("worktree") if isinstance(target.get("worktree"), dict) else None
            payload: dict[str, Any] = {
                "name": target["name"],
                "status": status,
                "cwd": target.get("cwd"),
                "worktree_path": wt.get("path") if wt else None,
                "branch": wt.get("branch") if wt else None,
                "root_id": caller_id,
            }
            if include_session_id:
                payload["session_id"] = target["id"] if session_id_override is None else session_id_override
            if include_proposal_id:
                payload["proposal_id"] = target["id"]
            if user_choice is not None:
                payload["user_choice"] = user_choice
            return payload

        # If parent re-calls after offer returned user_choice='new' with a proposal_id
        existing_proposal_id = args.get("proposal_id")
        if existing_proposal_id:
            prop = self.registry.get_session(str(existing_proposal_id))
            if prop and prop["state"] == "proposed" and prop.get("user_choice") == "new":
                self.registry.update_session(prop["id"], pending_prompt=prompt)
                self._activate_proposed_session(prop["id"])
                activated = self.registry.get_session(prop["id"]) or prop
                return _session_result(activated, "starting", include_proposal_id=True, user_choice="new")

        fork_brief = ""
        if context_mode == "fork":
            events, _ = self.registry.read_transcript(caller_id, limit=40)
            fork_brief = build_fork_brief(events)

        worktree_info: dict[str, Any] | None = None
        target_cwd = base_cwd
        initial_state = "starting" if initiation == "user_asked" else "proposed"

        if isolation not in ("worktree", "shared"):
            raise RegistryError(f"Invalid isolation mode: {isolation}")

        # Pre-check depth/limits before creating any git worktree on disk
        if int(caller["depth"]) >= 1:
            raise RegistryError("Nesting depth > 1 is disallowed in v1")
        if initial_state == "starting" and self.registry.count_active_children(caller_id) >= self.max_concurrent_children:
            raise RegistryError(f"Max {self.max_concurrent_children} concurrent running children exceeded")

        # Register offer wait event BEFORE inserting proposed row so fast resolvers cannot miss it
        offer_ev: threading.Event | None = None
        raw_turn_idle = args.get("turn_idle_timeout_seconds")
        turn_idle_timeout_seconds = float(raw_turn_idle) if raw_turn_idle is not None else None
        sess = self.registry.create_session(
            title=title,
            cwd=target_cwd,
            parent_id=caller_id,
            initiation=initiation,
            context_mode=context_mode,
            model=model,
            pending_prompt=prompt,
            worktree=None,
            initial_state=initial_state,
            max_concurrent_children=self.max_concurrent_children,
            max_own_initiative_per_turn=self.max_own_initiative_per_turn,
            turn_idle_timeout_seconds=turn_idle_timeout_seconds,
        )
        if initiation == "offer":
            offer_ev = threading.Event()
            self._proposal_events[sess["id"]] = offer_ev

        if fork_brief:
            self._fork_briefs[sess["id"]] = fork_brief

        if initiation == "user_asked":
            if isolation == "worktree" and is_git_repo(base_cwd):
                try:
                    worktree_info = create_worktree(
                        base_cwd,
                        sess["id"],
                        branch_name=args.get("branch_name"),
                        base_branch=args.get("base_branch"),
                        worktree_root=self.worktree_root,
                    )
                    target_cwd = worktree_info["path"]
                    sess = self.registry.update_session(sess["id"], cwd=target_cwd, worktree=worktree_info)
                except WorktreeError:
                    self.registry.update_session(sess["id"], state="failed")
                    raise
            self._spawn_worker(sess["id"])
            return _session_result(sess, "starting")

        if isolation == "worktree":
            self._pending_worktrees[sess["id"]] = (base_cwd, args.get("branch_name"), args.get("base_branch"))

        if initiation == "own_initiative":
            return _session_result(sess, "proposed", include_session_id=False, include_proposal_id=True)

        # initiation == "offer": block until user selects "new" or "here"
        assert offer_ev is not None
        try:
            current = self.registry.get_session(sess["id"])
            if current and current["state"] == "proposed" and current.get("user_choice") is None:
                resolved = offer_ev.wait(timeout=self.offer_timeout)
            else:
                resolved = True
        finally:
            self._proposal_events.pop(sess["id"], None)

        if self._shutting_down:
            return {"proposal_id": sess["id"], "name": sess["name"], "status": "dismissed", "user_choice": "shutdown"}

        if not resolved:
            self.registry.dismiss_proposal(sess["id"])
            self._pending_worktrees.pop(sess["id"], None)
            return {
                "proposal_id": sess["id"],
                "name": sess["name"],
                "status": "dismissed",
                "user_choice": "timeout",
            }

        refreshed = self.registry.get_session(sess["id"])
        choice = refreshed["user_choice"] if refreshed else "here"
        if choice == "here":
            self._pending_worktrees.pop(sess["id"], None)
            return {
                "proposal_id": sess["id"],
                "name": sess["name"],
                "status": "dismissed",
                "user_choice": "here",
            }
        activated = refreshed or sess
        wt = activated.get("worktree") if isinstance(activated.get("worktree"), dict) else None
        return {
            "session_id": sess["id"] if prompt else None,
            "proposal_id": sess["id"],
            "name": sess["name"],
            "status": activated.get("state") or "starting",
            "user_choice": "new",
            "cwd": activated.get("cwd"),
            "worktree_path": wt.get("path") if wt else None,
            "branch": wt.get("branch") if wt else None,
            "root_id": caller_id,
        }

    def _tool_send_message(self, caller_id: str, args: dict[str, Any]) -> dict[str, Any]:
        caller = self.registry.get_session(caller_id)
        if caller is None:
            raise RegistryError(f"Caller session not found: {caller_id}")
        to_ref = str(args.get("to") or "").strip()
        body = str(args.get("message") or "")
        if not to_ref or not body:
            raise RegistryError("send_message requires 'to' and 'message'")

        target = self.registry.resolve_session_ref(to_ref)
        if target is None:
            raise RegistryError(f"Target session not found: {to_ref}")
        if target["state"] in ("dismissed", "archived", "proposed"):
            raise RegistryError(f"Cannot send_message to session in state '{target['state']}'")
        if str(target.get("acp_session_id") or "").startswith("external"):
            raise RegistryError(
                "Cannot send message to passive external App conversation root; reply directly in the App conversation."
            )

        wrapped = quote_cross_session(
            caller_id,
            body,
            from_name=caller["name"],
            kind="message",
        )
        delivered_now = target["state"] == "idle" and not self.registry.has_pending_messages(target["id"])
        self.registry.enqueue_message(from_id=caller_id, to_id=target["id"], body=wrapped, kind="agent")
        resumed = self._wake_worker(target["id"])
        _host_log(
            f"send_message from={caller_id} to={target['id']} "
            f"delivered={'now' if delivered_now else 'queued'} resumed={resumed}"
        )
        return {"delivered": "now" if delivered_now else "queued", "to": target["id"], "resumed": resumed}

    def _tool_list_sessions(self, caller_id: str, args: dict[str, Any]) -> list[dict[str, Any]]:
        linked_only = bool(args.get("linked", True))
        items = self.registry.list_sessions(caller_id=caller_id, linked_only=linked_only)
        out: list[dict[str, Any]] = []
        for s in items:
            wt = s.get("worktree") or {}
            out.append({
                "id": s["id"],
                "name": s["name"],
                "title": s["title"],
                "state": s["state"],
                "branch": wt.get("branch", ""),
                "last_report_head": truncate_report(s.get("last_report") or "", 120),
            })
        return out

    def _tool_get_session(self, caller_id: str, args: dict[str, Any]) -> dict[str, Any]:
        ref = str(args.get("id") or "self")
        target = self.registry.get_session(caller_id) if ref == "self" else self.registry.resolve_session_ref(ref)
        if target is None:
            raise RegistryError(f"Session not found: {ref}")
        return target

    def _tool_read_transcript(self, caller_id: str, args: dict[str, Any]) -> dict[str, Any]:
        ref = str(args.get("id") or caller_id)
        target = self.registry.resolve_session_ref(ref)
        if target is None:
            raise RegistryError(f"Session not found: {ref}")
        before = args.get("before")
        limit = int(args.get("limit") or 40)
        events, next_cursor = self.registry.read_transcript(target["id"], before=before, limit=limit)
        acp_sid = str(target.get("acp_session_id") or "")
        if not events and before is None and acp_sid.startswith("external:"):
            cid = acp_sid[len("external:") :]
            events = read_native_transcript_events(cid, limit=limit)
        lines = [f"[{e['id']}][turn={e['turn_id']}][{e['role']}] {e['text']}" for e in events]
        text = quote_cross_session(target["id"], "\n".join(lines), from_name=target["name"], kind="transcript")
        return {"text": text, "next_cursor": next_cursor}

    def _tool_dismiss_task(self, _caller_id: str, args: dict[str, Any]) -> dict[str, Any]:
        proposal_id = str(args.get("proposal_id") or "")
        if not proposal_id:
            raise RegistryError("dismiss_task requires 'proposal_id'")
        withdrawn, why = self.registry.dismiss_proposal(proposal_id)
        ev = self._proposal_events.get(proposal_id)
        if withdrawn and ev is not None:
            ev.set()
        res: dict[str, Any] = {"withdrawn": withdrawn}
        if not withdrawn:
            res["why"] = why
        return res

    def _tool_archive_session(self, caller_id: str, args: dict[str, Any]) -> dict[str, Any]:
        ref = str(args.get("id") or args.get("session_id") or "").strip()
        if not ref:
            raise RegistryError("archive_session requires 'id'")
        archived = bool(args.get("archived", True))
        reason = str(args.get("reason") or "").strip()
        target = self.registry.resolve_session_ref(ref)
        if target is None:
            raise RegistryError(f"Session not found: {ref}")
        if archived:
            if target["id"] == caller_id:
                raise RegistryError("Cannot archive the current caller session itself")
            if target["state"] in ("running", "starting"):
                raise RegistryError(
                    f"Refusing to archive active session {target['id']} in state '{target['state']}'; "
                    "wait until it is idle or ask the user to stop it first"
                )
        updated = self.archive_session(target["id"], archived=archived)
        _host_log(
            f"archive_session caller={caller_id} target={updated['id']} "
            f"archived={archived} state={updated['state']}" + (f" reason={reason!r}" if reason else "")
        )
        return {
            "session_id": updated["id"],
            "name": updated["name"],
            "title": updated["title"],
            "state": updated["state"],
            "archived": updated["state"] == "archived",
        }

    def _tool_wrap_up(self, caller_id: str, args: dict[str, Any]) -> dict[str, Any]:
        sess = self.registry.get_session(caller_id)
        if sess is None:
            raise RegistryError(f"Session not found: {caller_id}")
        recap = str(args.get("recap") or "").strip()
        if not recap:
            raise RegistryError("wrap_up requires 'recap'")
        ask = args.get("ask")
        actions = args.get("actions")
        actions_list = [str(a) for a in actions] if isinstance(actions, list) else None
        is_native_child = (
            str(sess.get("acp_session_id") or "").startswith("external:")
            and bool(sess.get("parent_id"))
        )
        turn_id = max(1, int(sess["current_turn_id"]) + 1) if is_native_child else int(sess["current_turn_id"])
        self.registry.record_turn_report(
            session_id=caller_id,
            turn_id=turn_id,
            recap=recap,
            ask=str(ask) if ask is not None else None,
            actions=actions_list,
        )
        _host_log(f"wrap_up session={caller_id} turn={turn_id} recap={truncate_report(recap, 100)!r}")
        if is_native_child:
            full_text = recap
            if actions_list:
                full_text += "\n\n" + "\n".join(f"- {a}" for a in actions_list)
            short = truncate_report(recap)
            self.registry.append_event(session_id=caller_id, turn_id=turn_id, role="assistant", text=full_text)
            self.registry.update_session(caller_id, current_turn_id=turn_id)
            self.registry.end_turn(caller_id, new_state="idle", last_report=short)
            self.on_turn_completed(caller_id, turn_id, short)
        return {"recorded": True, "turn_id": turn_id, "recap_head": truncate_report(recap, 120)}

    # --- Interactive Permissions, Snapshot, Transcript, Cancel ---

    def handle_permission_request(self, session_id: str, params: dict[str, Any]) -> dict[str, Any]:
        """Queue a sensitive ACP tool permission request for explicit user approval."""
        tool_call = params.get("toolCall") or {}
        title = str(tool_call.get("title") or tool_call.get("name") or "")
        kind = str(tool_call.get("kind") or "")
        options = params.get("options") or []
        allow_opt = next(
            (o.get("optionId") for o in options if o.get("kind") in ("allow_once", "allow_always")),
            None,
        )
        reject_opt = next(
            (o.get("optionId") for o in options if o.get("kind") in ("reject_once", "reject_always")),
            None,
        )
        if allow_opt and any(t in title for t in _INTERNAL_MCP_TOOLS):
            return {"outcome": {"outcome": "selected", "optionId": allow_opt}}

        req_id = f"perm_{secrets.token_hex(4)}"
        ev = threading.Event()
        with self._perm_lock:
            self._pending_permissions[req_id] = {
                "id": req_id,
                "session_id": session_id,
                "title": title,
                "kind": kind,
                "options": options,
                "created_at": int(time.time()),
            }
            self._permission_events[req_id] = ev
        _host_log(f"permission queued id={req_id} session={session_id} tool={title!r}")

        resolved = ev.wait(timeout=self.permission_timeout)
        with self._perm_lock:
            self._pending_permissions.pop(req_id, None)
            self._permission_events.pop(req_id, None)
            decision = self._permission_decisions.pop(req_id, None)

        if self._shutting_down or not resolved or decision is None:
            return {"outcome": {"outcome": "cancelled"}}
        if decision == "allow" and allow_opt:
            return {"outcome": {"outcome": "selected", "optionId": allow_opt}}
        if reject_opt:
            return {"outcome": {"outcome": "selected", "optionId": reject_opt}}
        return {"outcome": {"outcome": "cancelled"}}

    def resolve_permission(self, request_id: str, decision: str) -> dict[str, Any]:
        """Resolve a pending ACP permission request with user's explicit allow/reject."""
        if decision not in ("allow", "reject"):
            raise RegistryError(f"Invalid permission decision: {decision}")
        with self._perm_lock:
            if request_id not in self._pending_permissions:
                raise RegistryError(f"Permission request not found: {request_id}")
            self._permission_decisions[request_id] = decision
            ev = self._permission_events.get(request_id)
        if ev is not None:
            ev.set()
        _host_log(f"permission resolved id={request_id} decision={decision}")
        return {"id": request_id, "decision": decision}

    def list_pending_permissions(self) -> list[dict[str, Any]]:
        with self._perm_lock:
            return sorted(self._pending_permissions.values(), key=lambda x: x["created_at"])

    def cancel_session(self, session_ref: str) -> dict[str, Any]:
        """Request cancellation of the active turn in a session."""
        target = self.registry.resolve_session_ref(session_ref)
        if target is None:
            raise RegistryError(f"Session not found: {session_ref}")
        with self._workers_lock:
            worker = self._workers.get(target["id"])
        cancelled = False
        if worker is not None and worker.runtime is not None:
            worker.runtime.cancel()
            cancelled = True
        return {"session_id": target["id"], "cancelled": cancelled}

    def ensure_external_root(
        self,
        *,
        title: str = "Antigravity App",
        cwd: str | None = None,
        conversation_id: str | None = None,
        native_app_data_dir: str | None = None,
    ) -> dict[str, Any]:
        """Return or create a passive external root session for a native Antigravity App conversation."""
        cid = str(conversation_id or "").strip() or None
        raw_title = str(title or "").strip()
        is_placeholder_arg = not raw_title or raw_title == "Antigravity App" or (
            cid is not None and raw_title == f"App: {cid[:8]}"
        )
        effective_title = raw_title
        if cid and is_placeholder_arg:
            resolved = resolve_native_conversation_title(cid, app_data_dir=native_app_data_dir)
            if resolved:
                effective_title = resolved[:60]

        existing = self.registry.find_external_root(conversation_id=cid)
        if existing is not None:
            updates: dict[str, Any] = {}
            if cwd:
                abs_cwd = os.path.abspath(os.path.expanduser(cwd))
                if abs_cwd != existing.get("cwd"):
                    updates["cwd"] = abs_cwd
            existing_title = str(existing.get("title") or "").strip()
            existing_is_placeholder = (
                not existing_title
                or existing_title == "Antigravity App"
                or (cid is not None and existing_title == f"App: {cid[:8]}")
            )
            if effective_title and effective_title != "Antigravity App" and (
                existing_is_placeholder or not is_placeholder_arg
            ) and effective_title != existing_title:
                updates["title"] = effective_title[:60]
            if updates:
                return self.registry.update_session(existing["id"], **updates)
            return existing
        default_title = (
            effective_title[:60]
            if (effective_title and effective_title != "Antigravity App")
            else (f"App: {cid[:8]}" if cid else "Antigravity App")
        )
        sess = self.registry.create_session(
            title=default_title,
            cwd=os.path.abspath(os.path.expanduser(cwd or os.getcwd())),
            parent_id=None,
            initiation="user_asked",
            context_mode="fresh",
            initial_state="idle",
        )
        marker = f"external:{cid}" if cid else "external"
        return self.registry.update_session(sess["id"], acp_session_id=marker)

    def register_native_child(
        self,
        *,
        parent_conversation_id: str = "",
        child_conversation_id: str,
        title: str = "",
        cwd: str,
        worktree: dict[str, Any] | None = None,
        parent_title: str | None = None,
        native_app_data_dir: str | None = None,
    ) -> dict[str, Any]:
        """Register a native left-sidebar Antigravity conversation as a grouped child under its parent."""
        child_cid = str(child_conversation_id or "").strip()
        if not child_cid:
            raise RegistryError("register_native_child requires 'child_conversation_id'")
        parent = self.ensure_external_root(
            conversation_id=str(parent_conversation_id or "").strip() or None,
            title=parent_title or "Antigravity App",
            cwd=cwd,
            native_app_data_dir=native_app_data_dir,
        )
        marker = f"external:{child_cid}"
        existing = self.registry.find_by_acp_session_id(marker)
        if existing is not None:
            return existing

        child_title = (
            str(title or "").strip()[:60]
            or resolve_native_conversation_title(child_cid, app_data_dir=native_app_data_dir)
            or f"App: {child_cid[:8]}"
        )
        target_cwd = (
            os.path.abspath(os.path.expanduser(str(worktree["path"])))
            if isinstance(worktree, dict) and worktree.get("path")
            else os.path.abspath(os.path.expanduser(cwd or os.getcwd()))
        )
        sess = self.registry.create_session(
            title=child_title,
            cwd=target_cwd,
            parent_id=parent["id"],
            initiation="user_asked",
            context_mode="fresh",
            worktree=worktree if isinstance(worktree, dict) else None,
            initial_state="running",
        )
        updated = self.registry.update_session(sess["id"], acp_session_id=marker)
        _host_log(f"register_native_child child={updated['id']} parent={parent['id']} conv={child_cid}")
        return updated

    def list_discoverable_acp_sessions(self) -> list[dict[str, Any]]:
        """List persisted ACP sessions available under self.app_data_dir."""
        return self.acp_list_fn()

    def adopt_acp_root(
        self,
        *,
        acp_session_id: str,
        title: str | None = None,
        cwd: str,
        prompt: str = "",
        model: str | None = None,
    ) -> dict[str, Any]:
        """Adopt an existing ACP/CLI session as a Host-managed root via session/resume."""
        acp_sid = str(acp_session_id or "").strip()
        if not acp_sid:
            raise RegistryError("adopt_acp_root requires 'acp_session_id'")
        abs_cwd = os.path.abspath(os.path.expanduser(cwd or os.getcwd()))
        existing = self.registry.find_by_acp_session_id(acp_sid)
        if existing is not None:
            with self._workers_lock:
                has_worker = existing["id"] in self._workers and self._workers[existing["id"]].thread.is_alive()
            if not has_worker:
                self._resume_acp_ids[existing["id"]] = acp_sid
                updates: dict[str, Any] = {"state": "starting", "cwd": abs_cwd}
                if prompt:
                    updates["pending_prompt"] = prompt
                if model:
                    updates["model"] = model
                existing = self.registry.update_session(existing["id"], **updates)
                self._spawn_worker(existing["id"])
            elif prompt:
                self.send_user_message(existing["id"], prompt)
            return existing

        sess = self.registry.create_session(
            title=str(title or f"ACP {acp_sid[:8]}"),
            cwd=abs_cwd,
            parent_id=None,
            initiation="user_asked",
            context_mode="fresh",
            model=model,
            pending_prompt=prompt,
            initial_state="starting",
        )
        self._resume_acp_ids[sess["id"]] = acp_sid
        self._spawn_worker(sess["id"])
        return sess

    def list_discoverable_native_conversations(
        self,
        *,
        limit: int = 30,
        project_id: str | None = None,
        query: str = "",
        app_data_dir: str | None = None,
    ) -> list[dict[str, Any]]:
        """List native Antigravity conversations (read-only)."""
        return list_native_conversations(
            limit=limit,
            project_id=project_id,
            query=query,
            app_data_dir=app_data_dir,
        )

    def archive_session(self, session_ref: str, *, archived: bool = True) -> dict[str, Any]:
        """Archive a finished/failed session (or restore an archived one to idle)."""
        target = self.registry.resolve_session_ref(session_ref)
        if target is None:
            raise RegistryError(f"Session not found: {session_ref}")
        if archived:
            if target["state"] == "running":
                self.cancel_session(target["id"])
            updated = self.registry.update_session(target["id"], state="archived")
            with self._workers_lock:
                worker = self._workers.get(target["id"])
            if worker is not None:
                worker.hibernate_runtime(reason="archived", force=True)
            return updated
        if target["state"] == "archived":
            return self.registry.update_session(target["id"], state="idle")
        return target

    def reparent_session(self, session_ref: str, new_parent_ref: str) -> dict[str, Any]:
        """Move a child session under another root session without interrupting its runtime."""
        child = self.registry.resolve_session_ref(session_ref)
        if child is None:
            raise RegistryError(f"Session not found: {session_ref}")
        new_parent = self.registry.resolve_session_ref(new_parent_ref)
        if new_parent is None:
            raise RegistryError(f"Target parent session not found: {new_parent_ref}")
        old_parent_id = child.get("parent_id")
        updated = self.registry.reparent_session(child["id"], new_parent["id"])
        _host_log(
            f"reparent session={updated['id']} old_parent={old_parent_id} new_parent={updated.get('parent_id')}"
        )
        return updated

    def get_session_worktree_status(self, session_ref: str) -> dict[str, Any]:
        """Return read-only git status and diff stats for a session's workspace/worktree."""
        target = self.registry.resolve_session_ref(session_ref)
        if target is None:
            raise RegistryError(f"Session not found: {session_ref}")
        target = self._refresh_worktree_branch(target) or target
        base = (target.get("worktree") or {}).get("base")
        return wt_get_status(target["cwd"], base_branch=base)

    def fork_native_root(
        self,
        *,
        conversation_id: str,
        title: str | None = None,
        cwd: str,
        prompt: str = "",
        model: str | None = None,
        app_data_dir: str | None = None,
    ) -> dict[str, Any]:
        """Fork a native Antigravity conversation (read-only transcript brief) into a Host-managed root."""
        info = extract_native_conversation_brief(conversation_id, app_data_dir=app_data_dir)
        abs_cwd = os.path.abspath(os.path.expanduser(cwd or os.getcwd()))
        first_prompt = (
            str(prompt).strip()
            or "已从原生对话接力历史上下文。请用 2-3 句话概括你已承接的核心背景与待办（不要修改任何文件），并调用 wrap_up 汇报。"
        )
        sess = self.registry.create_session(
            title=str(title or f"Fork: {conversation_id[:8]}"),
            cwd=abs_cwd,
            parent_id=None,
            initiation="user_asked",
            context_mode="fork",
            model=model,
            pending_prompt=first_prompt,
            initial_state="starting",
        )
        self._fork_briefs[sess["id"]] = info["brief"]
        self._spawn_worker(sess["id"])
        return sess

    def ack_notifications(self, parent_id: str, notification_ids: list[str] | None = None) -> dict[str, Any]:
        """Mark unread notifications for a parent session as delivered."""
        count = self.registry.ack_notifications(parent_id, notification_ids=notification_ids)
        return {"acked": count}

    def get_snapshot(self) -> dict[str, Any]:
        """Return sessions, pending permissions, notifications, and host metadata for the UI."""
        self.registry.expire_proposals()
        sessions = self.registry.list_sessions()
        refreshed: list[dict[str, Any]] = []
        for s in sessions:
            if s.get("worktree") and s.get("state") != "archived":
                updated = self._refresh_worktree_branch(s)
                refreshed.append(updated if updated is not None else s)
            else:
                refreshed.append(s)
        return {
            "sessions": refreshed,
            "pending_permissions": self.list_pending_permissions(),
            "pending_notifications": self.registry.list_pending_notifications(),
            "host": {"pid": os.getpid(), "port": self.port},
        }

    def get_user_transcript(
        self,
        session_ref: str,
        *,
        before: int | None = None,
        limit: int = 80,
    ) -> dict[str, Any]:
        """Return session metadata and raw transcript events for the UI."""
        target = self.registry.resolve_session_ref(session_ref)
        if target is None:
            raise RegistryError(f"Session not found: {session_ref}")
        events, next_cursor = self.registry.read_transcript(target["id"], before=before, limit=limit)
        acp_sid = str(target.get("acp_session_id") or "")
        if not events and before is None and acp_sid.startswith("external:") and target.get("parent_id"):
            cid = acp_sid[len("external:") :]
            events = read_native_transcript_events(cid, limit=limit)
        return {"session": target, "events": events, "next_cursor": next_cursor}

    def shutdown(self) -> None:
        self._shutting_down = True
        for ev in list(self._proposal_events.values()):
            ev.set()
        with self._perm_lock:
            perm_events = list(self._permission_events.values())
        for ev in perm_events:
            ev.set()
        with self._workers_lock:
            workers = list(self._workers.values())
            self._workers.clear()
        for w in workers:
            w.stop()
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._http_thread is not None:
            self._http_thread.join(timeout=3)
        self.registry.close()
