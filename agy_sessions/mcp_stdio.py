"""Stdio MCP (Model Context Protocol) JSON-RPC 2.0 bridge forwarding SPEC §4 tools to SessionHost."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

TOOLS: list[dict[str, Any]] = [
    {
        "name": "start_session",
        "description": "Start or propose a child session with optional git worktree isolation and model selection.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short title (<= 60 chars)."},
                "initiation": {"type": "string", "enum": ["offer", "user_asked", "own_initiative"]},
                "prompt": {"type": "string", "description": "Initial brief for the child session."},
                "context": {"type": "string", "enum": ["fork", "fresh"], "default": "fresh"},
                "isolation": {
                    "type": "string",
                    "enum": ["worktree", "shared"],
                    "default": "worktree",
                    "description": (
                        "Isolation mode. 'worktree' (default) creates a dedicated branch/worktree and requires "
                        "cwd to be a Git repo with at least 1 commit (create an initial commit first or use 'shared')."
                    ),
                },
                "cwd": {
                    "type": "string",
                    "description": "Workspace directory. In 'worktree' mode must be inside a Git repo with >= 1 commit.",
                },
                "base_branch": {"type": "string"},
                "branch_name": {"type": "string"},
                "model": {"type": "string"},
                "proposal_id": {"type": "string"},
            },
            "required": ["title", "initiation"],
        },
    },
    {
        "name": "send_message",
        "description": "Send a message to another session (delivers immediately if idle, queues if running).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "to": {"type": "string", "description": "Target session_id or unique short name."},
                "message": {"type": "string"},
            },
            "required": ["to", "message"],
        },
    },
    {
        "name": "list_sessions",
        "description": "List linked sessions (or all sessions when linked=false).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "linked": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "get_session",
        "description": "Get detailed state for a session by id or 'self'.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "default": "self"},
            },
        },
    },
    {
        "name": "read_transcript",
        "description": "Paginated read of another session's transcript wrapped as quoted untrusted data.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "before": {"type": "integer"},
                "limit": {"type": "integer", "default": 40},
            },
            "required": ["id"],
        },
    },
    {
        "name": "dismiss_task",
        "description": "Withdraw a pending proposal that has not yet been started.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "proposal_id": {"type": "string"},
                "reason": {"type": "string"},
            },
            "required": ["proposal_id"],
        },
    },
    {
        "name": "wrap_up",
        "description": "Record a structured end-of-turn recap for the parent session and user.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "recap": {"type": "string"},
                "ask": {"type": "string"},
                "actions": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["recap"],
        },
    },
]


def call_host_tool(host_url: str, token: str, caller_id: str, tool: str, args: dict[str, Any]) -> Any:
    url = host_url.rstrip("/") + "/tool"
    body = json.dumps({"caller_id": caller_id, "tool": tool, "args": args}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "X-Agy-Token": token},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=620) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(err_body or str(exc)) from exc
    if not payload.get("ok"):
        raise RuntimeError(payload.get("error", "Host returned failure"))
    return payload.get("result")


def serve_stdio() -> int:
    host_url = os.environ.get("AGY_HOST_URL", "")
    token = os.environ.get("AGY_HOST_TOKEN", "")
    caller_id = os.environ.get("AGY_SESSION_ID", "")

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue

        req_id = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}

        # Notifications have no id
        if req_id is None:
            continue

        if method == "initialize":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": params.get("protocolVersion", "2024-11-05"),
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "agy-sessions", "version": "0.1.0"},
                },
            }
        elif method == "ping":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {}}
        elif method == "tools/list":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
        elif method == "tools/call":
            tool_name = params.get("name", "")
            tool_args = params.get("arguments") or {}
            try:
                res = call_host_tool(host_url, token, caller_id, tool_name, tool_args)
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
                        "isError": False,
                    },
                }
            except Exception as exc:
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": str(exc)}],
                        "isError": True,
                    },
                }
        else:
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }

        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(serve_stdio())
