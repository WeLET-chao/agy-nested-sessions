"""ACP (Agent Client Protocol) runtime managing one `agy acp --stdio` process per session."""

from __future__ import annotations

import json
import os
import re
import select
import subprocess
import threading
import time
from typing import Any, Callable


class AcpError(Exception):
    """Raised on ACP protocol or subprocess errors."""


class AcpTimeoutError(AcpError):
    """Raised when an ACP RPC call exceeds inactivity or total timeout."""

    def __init__(
        self,
        message: str,
        *,
        partial_text: str = "",
        updates: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.partial_text = partial_text
        self.updates = list(updates or [])


def _extract_text_from_updates(notifs: list[dict[str, Any]]) -> str:
    chunks: list[str] = []
    for n in notifs:
        if n.get("method") != "session/update":
            continue
        upd = n.get("params", {}).get("update", {})
        if upd.get("sessionUpdate") == "agent_message_chunk":
            content = upd.get("content", {})
            if content.get("type") == "text":
                chunks.append(content.get("text", ""))
    return "".join(chunks)


class AcpSessionRuntime:
    """Single-session JSON-RPC 2.0 client driving `agy acp --stdio`."""

    def __init__(
        self,
        *,
        app_data_dir: str = "antigravity-cli",
        dangerously_skip_permissions: bool = False,
        permission_handler: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        self.app_data_dir = app_data_dir
        self.dangerously_skip_permissions = dangerously_skip_permissions
        self.permission_handler = permission_handler
        self.proc: subprocess.Popen[str] | None = None
        self.acp_session_id: str = ""
        self._next_id = 1
        self._io_lock = threading.Lock()
        self._stderr_lines: list[str] = []
        self._err_thread: threading.Thread | None = None
        self._closed = False

    def _drain_stderr(self) -> None:
        assert self.proc is not None and self.proc.stderr is not None
        for line in self.proc.stderr:
            self._stderr_lines.append(line.rstrip())

    def _default_permission_response(self, params: dict[str, Any]) -> dict[str, Any]:
        if self.permission_handler is not None:
            return self.permission_handler(params)
        # Enforce SPEC §7 rule 1: do not silently approve sensitive host/filesystem tools
        # on behalf of the user. Allow only read-only/internal agy-sessions MCP calls if prompted.
        tool_call = params.get("toolCall") or {}
        title = str(tool_call.get("title") or tool_call.get("name") or "")
        options = params.get("options") or []
        allow_opt = next(
            (o.get("optionId") for o in options if o.get("kind") in ("allow_once", "allow_always")),
            None,
        )
        reject_opt = next(
            (o.get("optionId") for o in options if o.get("kind") in ("reject_once", "reject_always")),
            None,
        )
        mcp_tools = (
            "start_session",
            "send_message",
            "list_sessions",
            "get_session",
            "read_transcript",
            "dismiss_task",
            "wrap_up",
        )
        if allow_opt and any(t in title for t in mcp_tools):
            return {"outcome": {"outcome": "selected", "optionId": allow_opt}}
        if reject_opt:
            return {"outcome": {"outcome": "selected", "optionId": reject_opt}}
        return {"outcome": {"outcome": "cancelled"}}

    def _rpc(
        self,
        method: str,
        params: dict[str, Any],
        timeout: float | None = 60.0,
        *,
        idle_timeout: float | None = None,
        on_update: Callable[[dict[str, Any]], None] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        assert self.proc is not None and self.proc.stdin is not None and self.proc.stdout is not None
        with self._io_lock:
            req_id = self._next_id
            self._next_id += 1
            payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
            self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()

            notifications: list[dict[str, Any]] = []
            now = time.monotonic()
            last_activity = now
            total_deadline = (now + timeout) if timeout is not None else None
            while True:
                if self._closed:
                    raise AcpError("ACP runtime closed")
                now = time.monotonic()
                if idle_timeout is not None and (now - last_activity) >= idle_timeout:
                    raise AcpTimeoutError(
                        f"Timed out waiting for ACP activity on {method} (idle > {int(idle_timeout)}s)",
                        partial_text=_extract_text_from_updates(notifications),
                        updates=notifications,
                    )
                if total_deadline is not None and now >= total_deadline:
                    raise AcpTimeoutError(
                        f"Timed out waiting for ACP response to {method} (exceeded {int(timeout or 0)}s)",
                        partial_text=_extract_text_from_updates(notifications),
                        updates=notifications,
                    )

                wait_slice = 0.5
                if idle_timeout is not None:
                    wait_slice = min(wait_slice, max(0.01, idle_timeout - (now - last_activity)))
                if total_deadline is not None:
                    wait_slice = min(wait_slice, max(0.01, total_deadline - now))

                rlist, _, _ = select.select([self.proc.stdout], [], [], wait_slice)
                if not rlist:
                    if self.proc.poll() is not None:
                        err_tail = "\n".join(self._stderr_lines[-10:])
                        raise AcpError(f"ACP process exited rc={self.proc.returncode}: {err_tail}")
                    continue
                line = self.proc.stdout.readline()
                if not line:
                    err_tail = "\n".join(self._stderr_lines[-10:])
                    raise AcpError(f"ACP stdout closed unexpectedly: {err_tail}")
                line = line.strip()
                if not line:
                    continue
                last_activity = time.monotonic()
                msg = json.loads(line)
                if msg.get("id") == req_id:
                    if "error" in msg:
                        raise AcpError(f"ACP {method} error: {msg['error']}")
                    return msg, notifications
                if "id" in msg and "method" in msg:
                    notifications.append(msg)
                    if msg["method"] == "session/request_permission":
                        result = self._default_permission_response(msg.get("params") or {})
                        last_activity = time.monotonic()
                        resp = {"jsonrpc": "2.0", "id": msg["id"], "result": result}
                    else:
                        resp = {
                            "jsonrpc": "2.0",
                            "id": msg["id"],
                            "error": {"code": -32601, "message": f"Unsupported client method: {msg['method']}"},
                        }
                    self.proc.stdin.write(json.dumps(resp) + "\n")
                    self.proc.stdin.flush()
                else:
                    notifications.append(msg)
                    if on_update is not None and msg.get("method") == "session/update":
                        try:
                            on_update(msg)
                        except Exception:
                            pass

    def start(
        self,
        *,
        cwd: str,
        mcp_servers: list[dict[str, Any]] | None = None,
        model: str | None = None,
        mode: str | None = None,
        resume_session_id: str | None = None,
    ) -> str:
        cmd = ["agy", "acp", "--stdio", "--app-data-dir", self.app_data_dir]
        if self.dangerously_skip_permissions:
            cmd.append("--dangerously-skip-permissions")
        self.proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._err_thread = threading.Thread(target=self._drain_stderr, daemon=True)
        self._err_thread.start()

        self._rpc("initialize", {"protocolVersion": 1, "clientCapabilities": {}}, timeout=30.0)
        if resume_session_id:
            start_resp, _ = self._rpc(
                "session/resume",
                {
                    "sessionId": resume_session_id,
                    "cwd": os.path.abspath(cwd),
                    "mcpServers": mcp_servers or [],
                },
                timeout=30.0,
            )
            sid = start_resp.get("result", {}).get("sessionId") or resume_session_id
        else:
            start_resp, _ = self._rpc(
                "session/new",
                {"cwd": os.path.abspath(cwd), "mcpServers": mcp_servers or []},
                timeout=30.0,
            )
            sid = start_resp.get("result", {}).get("sessionId")
        if not sid:
            raise AcpError(f"ACP start missing sessionId: {start_resp}")
        self.acp_session_id = sid

        if model:
            self._rpc("session/set_model", {"sessionId": sid, "modelId": model}, timeout=15.0)
        if mode:
            self._rpc("session/set_mode", {"sessionId": sid, "modeId": mode}, timeout=15.0)
        return sid

    def is_alive(self) -> bool:
        return bool(self.proc is not None and self.proc.poll() is None and not self._closed)

    def send_prompt(
        self,
        text: str,
        timeout: float | None = None,
        *,
        idle_timeout: float | None = None,
        on_update: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        if not self.acp_session_id:
            raise AcpError("ACP session not started")
        inactivity_timeout = (
            idle_timeout
            if idle_timeout is not None
            else float(os.environ.get("AGY_TURN_IDLE_TIMEOUT", "600"))
        )
        max_timeout = (
            timeout
            if timeout is not None
            else float(os.environ.get("AGY_TURN_MAX_TIMEOUT", "7200"))
        )
        try:
            resp, notifs = self._rpc(
                "session/prompt",
                {
                    "sessionId": self.acp_session_id,
                    "prompt": [{"type": "text", "text": text}],
                },
                timeout=max_timeout,
                idle_timeout=inactivity_timeout,
                on_update=on_update,
            )
        except AcpTimeoutError as exc:
            err_tail = "\n".join(self._stderr_lines[-5:]).strip()
            self.cancel()
            self.close()
            msg = str(exc) + (f" ({err_tail})" if err_tail else "")
            raise AcpTimeoutError(msg, partial_text=exc.partial_text, updates=exc.updates) from exc

        result = resp.get("result", {})
        return {
            "text": _extract_text_from_updates(notifs),
            "stop_reason": result.get("stopReason", "end_turn"),
            "updates": notifs,
        }

    def cancel(self) -> None:
        if not self.proc or self.proc.poll() is not None or not self.acp_session_id:
            return
        try:
            assert self.proc.stdin is not None
            note = {
                "jsonrpc": "2.0",
                "method": "session/cancel",
                "params": {"sessionId": self.acp_session_id},
            }
            self.proc.stdin.write(json.dumps(note) + "\n")
            self.proc.stdin.flush()
        except Exception:
            pass

    def close(self) -> None:
        self._closed = True
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self._err_thread is not None:
            self._err_thread.join(timeout=2)


def list_acp_sessions(*, app_data_dir: str = "antigravity-cli", timeout: float = 20.0) -> list[dict[str, Any]]:
    """Query `agy acp --stdio` for persisted ACP sessions in app_data_dir."""
    rt = AcpSessionRuntime(app_data_dir=app_data_dir)
    rt.proc = subprocess.Popen(
        ["agy", "acp", "--stdio", "--app-data-dir", app_data_dir],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    rt._err_thread = threading.Thread(target=rt._drain_stderr, daemon=True)
    rt._err_thread.start()
    try:
        rt._rpc("initialize", {"protocolVersion": 1, "clientCapabilities": {}}, timeout=timeout)
        resp, _ = rt._rpc("session/list", {}, timeout=timeout)
        sessions = (resp.get("result") or {}).get("sessions") or []
        return list(sessions)
    finally:
        rt.close()


_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_MODEL_LINE_RE = re.compile(r"^([a-z0-9][a-z0-9._-]{2,})(?:\t+|\s{2,})(.+)$")

DEFAULT_FALLBACK_MODELS: list[dict[str, str]] = [
    {"id": "gemini-4-neon-high", "name": "Gemini 4 Neon (High)", "group": "Gemini 4 Neon"},
    {"id": "gemini-4-neon-medium", "name": "Gemini 4 Neon (Medium)", "group": "Gemini 4 Neon"},
    {"id": "gemini-4-neon-low", "name": "Gemini 4 Neon (Low)", "group": "Gemini 4 Neon"},
    {"id": "gemini-4-carbon-high", "name": "Gemini 4 Carbon (High)", "group": "Gemini 4 Carbon"},
    {"id": "gemini-4-carbon-medium", "name": "Gemini 4 Carbon (Medium)", "group": "Gemini 4 Carbon"},
    {"id": "gemini-4-carbon-low", "name": "Gemini 4 Carbon (Low)", "group": "Gemini 4 Carbon"},
    {"id": "gemini-4-hydrogen-high", "name": "Gemini 4 Hydrogen (High)", "group": "Gemini 4 Hydrogen"},
    {"id": "gemini-4-hydrogen-medium", "name": "Gemini 4 Hydrogen (Medium)", "group": "Gemini 4 Hydrogen"},
    {"id": "gemini-4-hydrogen-low", "name": "Gemini 4 Hydrogen (Low)", "group": "Gemini 4 Hydrogen"},
    {"id": "claude-opus-5-5-high", "name": "Claude Opus 5.5 (High)", "group": "Claude Opus"},
    {"id": "claude-sonnet-5-5-high", "name": "Claude Sonnet 5.5 (High)", "group": "Claude Sonnet"},
]


def _classify_model_group(model_id: str, display_name: str) -> str:
    low_id = model_id.lower()
    if low_id.startswith("gemini-4-neon"):
        return "Gemini 4 Neon"
    if low_id.startswith("gemini-4-carbon"):
        return "Gemini 4 Carbon"
    if low_id.startswith("gemini-4-hydrogen"):
        return "Gemini 4 Hydrogen"
    if "orchestrator" in low_id:
        return "Orchestrator"
    if low_id.startswith("claude-opus"):
        return "Claude Opus"
    if low_id.startswith("claude-sonnet"):
        return "Claude Sonnet"
    base = display_name.split("(")[0].strip()
    return base or "Other"


def parse_agy_models_output(text: str) -> list[dict[str, str]]:
    """Parse `agy models` stdout (stripping spinner CRs & ANSI codes) into model dicts."""
    models: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw_line in (text or "").splitlines():
        segment = raw_line.split("\r")[-1]
        cleaned = _ANSI_ESCAPE_RE.sub("", segment).strip()
        if not cleaned:
            continue
        m = _MODEL_LINE_RE.match(cleaned)
        if not m:
            continue
        mid = m.group(1).strip()
        name = m.group(2).strip()
        if mid in seen:
            continue
        seen.add(mid)
        models.append({"id": mid, "name": name, "group": _classify_model_group(mid, name)})
    return models


def list_available_models(
    *,
    cache_path: str | None = None,
    ttl_seconds: int = 3600,
    force_refresh: bool = False,
    timeout: float = 15.0,
) -> list[dict[str, str]]:
    """Return available Antigravity models via `agy models`, using an optional JSON file cache."""
    resolved_cache = os.path.abspath(os.path.expanduser(cache_path)) if cache_path else None
    stale_models: list[dict[str, str]] = []

    if resolved_cache and os.path.exists(resolved_cache):
        try:
            with open(resolved_cache, "r", encoding="utf-8") as f:
                cached = json.load(f)
            if isinstance(cached, dict) and isinstance(cached.get("models"), list):
                stale_models = [m for m in cached["models"] if isinstance(m, dict) and m.get("id")]
                age = time.time() - os.path.getmtime(resolved_cache)
                if not force_refresh and stale_models and age <= ttl_seconds:
                    return stale_models
        except Exception:
            pass

    try:
        proc = subprocess.run(
            ["agy", "models"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )
        if proc.returncode == 0:
            parsed = parse_agy_models_output(proc.stdout)
            if parsed:
                if resolved_cache:
                    try:
                        os.makedirs(os.path.dirname(resolved_cache), exist_ok=True)
                        with open(resolved_cache, "w", encoding="utf-8") as f:
                            json.dump({"updated_at": int(time.time()), "models": parsed}, f, ensure_ascii=False, indent=2)
                    except OSError:
                        pass
                return parsed
    except Exception:
        pass

    return stale_models or list(DEFAULT_FALLBACK_MODELS)
