"""CLI controller for managing nested sessions and talking to a running SessionHost."""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any

from .host import SessionHost
from .native_conversations import create_native_conversation
from .registry import (
    Registry,
    new_session_id,
    resolve_max_concurrent_children,
    resolve_worker_idle_ttl_seconds,
)
from .worktree import create_worktree, is_git_repo

DEFAULT_STATE_DIR = os.path.expanduser("~/.agy-sessions")


def _host_info_path(state_dir: str) -> str:
    return os.path.join(os.path.abspath(os.path.expanduser(state_dir)), "host.json")


def _post_host(state_dir: str, path: str, body: dict[str, Any]) -> Any:
    info_path = _host_info_path(state_dir)
    if not os.path.exists(info_path):
        raise RuntimeError(f"Host not running (missing {info_path}); start it with: python3 -m agy_sessions.cli host")
    with open(info_path, "r", encoding="utf-8") as f:
        info = json.load(f)
    url = f"http://127.0.0.1:{info['port']}{path}"
    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Agy-Token": info["token"]},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(exc.read().decode("utf-8", errors="ignore") or str(exc)) from exc
    if not payload.get("ok"):
        raise RuntimeError(payload.get("error", "request failed"))
    return payload.get("result")


def cmd_host(args: argparse.Namespace) -> int:
    state_dir = os.path.abspath(os.path.expanduser(args.state_dir))
    os.makedirs(state_dir, exist_ok=True)
    db_path = args.db or os.path.join(state_dir, "registry.db")
    wt_root = os.path.join(state_dir, "worktrees")
    max_children = resolve_max_concurrent_children(args.max_concurrent_children, state_dir=state_dir)
    idle_ttl = resolve_worker_idle_ttl_seconds(args.worker_idle_ttl, state_dir=state_dir)
    host = SessionHost(
        db_path=db_path,
        worktree_root=wt_root,
        app_data_dir=args.app_data_dir,
        dangerously_skip_permissions=args.dangerously_skip_permissions,
        max_concurrent_children=max_children,
        worker_idle_ttl_seconds=idle_ttl,
    )
    port = host.start_http_server(port=args.port)
    info_path = _host_info_path(state_dir)
    with open(info_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "pid": os.getpid(),
                "port": port,
                "token": host.token,
                "db": db_path,
                "max_concurrent_children": max_children,
                "worker_idle_ttl_seconds": idle_ttl,
            },
            f,
            indent=2,
        )
    print(
        f"SessionHost listening on 127.0.0.1:{port} (db={db_path}, "
        f"max_concurrent_children={max_children}, worker_idle_ttl_seconds={idle_ttl})",
        flush=True,
    )

    stop_flag = False

    def handle_sig(_signum: int, _frame: Any) -> None:
        nonlocal stop_flag
        stop_flag = True

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)
    try:
        while not stop_flag:
            time.sleep(0.5)
    finally:
        if os.path.exists(info_path):
            os.remove(info_path)
        host.shutdown()
    return 0


def cmd_create_root(args: argparse.Namespace) -> int:
    res = _post_host(
        args.state_dir,
        "/user/create_root",
        {
            "title": args.title,
            "cwd": os.path.abspath(args.cwd),
            "prompt": args.prompt,
            "model": args.model,
        },
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_send(args: argparse.Namespace) -> int:
    res = _post_host(args.state_dir, "/user/send", {"to": args.session, "message": args.message})
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_approve(args: argparse.Namespace) -> int:
    res = _post_host(
        args.state_dir,
        "/user/resolve_proposal",
        {"proposal_id": args.proposal_id, "choice": args.choice},
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_dismiss(args: argparse.Namespace) -> int:
    res = _post_host(
        args.state_dir,
        "/tool",
        {"caller_id": "", "tool": "dismiss_task", "args": {"proposal_id": args.proposal_id}},
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_cancel(args: argparse.Namespace) -> int:
    res = _post_host(args.state_dir, "/user/cancel", {"session_id": args.session})
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_reparent(args: argparse.Namespace) -> int:
    res = _post_host(
        args.state_dir,
        "/user/reparent",
        {"session_id": args.session, "new_parent_id": args.new_parent},
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_permission(args: argparse.Namespace) -> int:
    res = _post_host(
        args.state_dir,
        "/user/permission",
        {"request_id": args.request_id, "decision": args.decision},
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_adopt_acp(args: argparse.Namespace) -> int:
    res = _post_host(
        args.state_dir,
        "/user/adopt_acp_root",
        {
            "acp_session_id": args.acp_session_id,
            "title": args.title,
            "cwd": os.path.abspath(args.cwd),
            "prompt": args.prompt,
            "model": args.model,
        },
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_bind_native(args: argparse.Namespace) -> int:
    res = _post_host(
        args.state_dir,
        "/user/ensure_external_root",
        {
            "conversation_id": args.conversation_id,
            "title": args.title,
            "cwd": os.path.abspath(args.cwd),
        },
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_fork_native(args: argparse.Namespace) -> int:
    res = _post_host(
        args.state_dir,
        "/user/fork_native_root",
        {
            "conversation_id": args.conversation_id,
            "title": args.title,
            "cwd": os.path.abspath(args.cwd),
            "prompt": args.prompt,
            "model": args.model,
        },
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _ensure_host_for_cli(state_dir: str, timeout: float = 8.0) -> None:
    resolved_state = os.path.abspath(os.path.expanduser(state_dir))
    os.makedirs(resolved_state, exist_ok=True)
    try:
        _post_host(resolved_state, "/user/snapshot", {})
        return
    except Exception:
        pass

    pkg_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    log_path = os.path.join(resolved_state, "host.log")
    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{pkg_parent}:{existing_pp}" if existing_pp else pkg_parent
    with open(log_path, "a", encoding="utf-8") as log_f:
        subprocess.Popen(
            [sys.executable, "-m", "agy_sessions.cli", "--state-dir", resolved_state, "host"],
            cwd=pkg_parent,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_f,
            stderr=log_f,
            start_new_session=True,
        )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            _post_host(resolved_state, "/user/snapshot", {})
            return
        except Exception:
            time.sleep(0.15)
    raise RuntimeError(f"Timed out starting SessionHost (see {log_path})")


def cmd_spawn_native_child(args: argparse.Namespace) -> int:
    abs_cwd = os.path.abspath(os.path.expanduser(args.cwd))
    _ensure_host_for_cli(args.state_dir)

    worktree_info: dict[str, Any] | None = None
    target_cwd = abs_cwd
    if args.isolation == "worktree" and is_git_repo(abs_cwd):
        worktree_info = create_worktree(
            abs_cwd,
            new_session_id(),
            branch_name=args.branch_name,
            base_branch=args.base_branch,
        )
        target_cwd = worktree_info["path"]

    wt_lines = [f"Working directory: `{target_cwd}`"]
    if worktree_info:
        wt_lines.append(f"Isolated git branch: `{worktree_info['branch']}` (from `{worktree_info['base']}`)")
    wt_lines.append("Hard rule: NEVER run `git push` or merge into `main` unless explicitly approved by the user.")

    full_prompt = (
        "[Nested Native Child Task]\n"
        + "\n".join(wt_lines)
        + "\n\n"
        + args.prompt.strip()
        + "\n\n[Completion Report]\n"
        "When you finish this task (or hit a blocker), call the `agy-nested-sessions` MCP tool "
        "`wrap_up(conversation_id=\"<this conversation's ID from context>\", recap=\"<concise summary>\", "
        "actions=[...])` so the parent conversation receives your completion report."
    )

    tags = [str(t).strip() for t in (args.tag or []) if str(t).strip()] or ["nested-child"]
    conv = create_native_conversation(
        title=args.title,
        prompt=full_prompt,
        project_id=str(args.project_id or "").strip() or None,
        model=args.model,
        tags=tags,
    )
    child_conv_id = str(conv.get("id") or "").strip()
    if not child_conv_id:
        raise RuntimeError(f"CreateConversation response missing id: {conv}")

    reg = _post_host(
        args.state_dir,
        "/user/register_native_child",
        {
            "parent_conversation_id": str(args.parent_conversation_id or "").strip(),
            "child_conversation_id": child_conv_id,
            "title": args.title,
            "cwd": abs_cwd,
            "worktree": worktree_info,
        },
    )
    wt = reg.get("worktree") if isinstance(reg.get("worktree"), dict) else worktree_info
    out = {
        "session_id": reg["id"],
        "parent_id": reg.get("parent_id"),
        "child_conversation_id": child_conv_id,
        "title": reg["title"],
        "cwd": reg["cwd"],
        "worktree_path": wt.get("path") if wt else None,
        "branch": wt.get("branch") if wt else None,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    db_path = args.db or os.path.join(os.path.abspath(os.path.expanduser(args.state_dir)), "registry.db")
    reg = Registry(db_path=db_path)
    try:
        sessions = reg.list_sessions()
    finally:
        reg.close()
    if args.json:
        print(json.dumps(sessions, ensure_ascii=False, indent=2))
    else:
        for s in sessions:
            wt = (s.get("worktree") or {}).get("branch", "-")
            print(f"{s['id']} | {s['name']:18s} | {s['state']:9s} | parent={s.get('parent_id') or '-':12s} | branch={wt} | {s['title']}")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    db_path = args.db or os.path.join(os.path.abspath(os.path.expanduser(args.state_dir)), "registry.db")
    reg = Registry(db_path=db_path)
    try:
        s = reg.resolve_session_ref(args.session)
    finally:
        reg.close()
    if not s:
        print(f"Session not found: {args.session}", file=sys.stderr)
        return 1
    print(json.dumps(s, ensure_ascii=False, indent=2))
    return 0


def cmd_transcript(args: argparse.Namespace) -> int:
    db_path = args.db or os.path.join(os.path.abspath(os.path.expanduser(args.state_dir)), "registry.db")
    reg = Registry(db_path=db_path)
    try:
        s = reg.resolve_session_ref(args.session)
        if not s:
            print(f"Session not found: {args.session}", file=sys.stderr)
            return 1
        events, nxt = reg.read_transcript(s["id"], before=args.before, limit=args.limit)
    finally:
        reg.close()
    for e in events:
        print(f"[{e['id']}][turn={e['turn_id']}][{e['role']}] {e['text']}")
    if nxt is not None:
        print(f"(next_cursor={nxt})")
    return 0


def cmd_stop(args: argparse.Namespace) -> int:
    info_path = _host_info_path(args.state_dir)
    if not os.path.exists(info_path):
        print("Host not running.")
        return 0
    with open(info_path, "r", encoding="utf-8") as f:
        info = json.load(f)
    pid = int(info["pid"])
    os.kill(pid, signal.SIGTERM)
    print(f"Sent SIGTERM to SessionHost pid={pid}")
    return 0


def cmd_restart(args: argparse.Namespace) -> int:
    info_path = _host_info_path(args.state_dir)
    old_pid: int | None = None
    if os.path.exists(info_path):
        try:
            with open(info_path, "r", encoding="utf-8") as f:
                old_info = json.load(f)
            old_pid = int(old_info["pid"]) if old_info.get("pid") else None
        except Exception:
            old_info = {}
        try:
            snap = _post_host(args.state_dir, "/user/snapshot", {})
        except Exception:
            snap = None
        if isinstance(snap, dict):
            active = [
                s
                for s in (snap.get("sessions") or [])
                if s.get("state") in ("running", "starting")
                and not str(s.get("acp_session_id") or "").startswith("external")
            ]
            if active and not args.force:
                print(
                    f"Refusing to restart SessionHost: {len(active)} active session(s) running. "
                    "Pass --force to interrupt and restart.",
                    file=sys.stderr,
                )
                return 2
        if old_pid:
            try:
                os.kill(old_pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                try:
                    os.kill(old_pid, 0)
                except ProcessLookupError:
                    break
                except PermissionError:
                    break
                time.sleep(0.1)
            if os.path.exists(info_path):
                try:
                    with open(info_path, "r", encoding="utf-8") as f:
                        cur = json.load(f)
                    if cur.get("pid") == old_pid:
                        os.remove(info_path)
                except Exception:
                    pass

    _ensure_host_for_cli(args.state_dir)
    with open(info_path, "r", encoding="utf-8") as f:
        new_info = json.load(f)
    print(
        json.dumps(
            {
                "restarted": True,
                "old_pid": old_pid,
                "pid": new_info.get("pid"),
                "port": new_info.get("port"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agy-sessions", description="Nested Antigravity sessions host & CLI")
    p.add_argument("--state-dir", default=DEFAULT_STATE_DIR)
    p.add_argument("--db", default=None)
    sub = p.add_subparsers(dest="command", required=True)

    ph = sub.add_parser("host", help="Run the SessionHost daemon")
    ph.add_argument("--port", type=int, default=0)
    ph.add_argument("--app-data-dir", default="antigravity-cli")
    ph.add_argument("--dangerously-skip-permissions", action="store_true")
    ph.add_argument(
        "--max-concurrent-children",
        type=int,
        default=None,
        help="Max concurrent running/starting children per parent (default: env AGY_MAX_CONCURRENT_CHILDREN, config.json, or 8)",
    )
    ph.add_argument(
        "--worker-idle-ttl",
        type=float,
        default=None,
        help="Seconds before an idle ACP worker hibernates to free memory; 0 disables (default: env AGY_WORKER_IDLE_TTL_SECONDS, config.json, or 1800)",
    )
    ph.set_defaults(func=cmd_host)

    pr = sub.add_parser("create-root", help="Create and start a root session")
    pr.add_argument("--title", required=True)
    pr.add_argument("--cwd", default=".")
    pr.add_argument("--prompt", default="")
    pr.add_argument("--model", default=None)
    pr.set_defaults(func=cmd_create_root)

    ps = sub.add_parser("send", help="Send a user message to a session")
    ps.add_argument("session")
    ps.add_argument("message")
    ps.set_defaults(func=cmd_send)

    pa = sub.add_parser("approve", help="Resolve a pending offer/own_initiative proposal")
    pa.add_argument("proposal_id")
    pa.add_argument("choice", choices=["new", "here"])
    pa.set_defaults(func=cmd_approve)

    pd = sub.add_parser("dismiss", help="Dismiss a pending proposal")
    pd.add_argument("proposal_id")
    pd.set_defaults(func=cmd_dismiss)

    pc = sub.add_parser("cancel", help="Cancel the running turn of a session")
    pc.add_argument("session")
    pc.set_defaults(func=cmd_cancel)

    prep = sub.add_parser("reparent", help="Move a session under another root session")
    prep.add_argument("session")
    prep.add_argument("new_parent")
    prep.set_defaults(func=cmd_reparent)

    pperm = sub.add_parser("permission", help="Approve or reject a pending ACP tool permission")
    pperm.add_argument("request_id")
    pperm.add_argument("decision", choices=["allow", "reject"])
    pperm.set_defaults(func=cmd_permission)

    padopt = sub.add_parser("adopt-acp", help="Adopt an existing ACP/CLI session as a Host root")
    padopt.add_argument("acp_session_id")
    padopt.add_argument("--title", default=None)
    padopt.add_argument("--cwd", default=".")
    padopt.add_argument("--prompt", default="")
    padopt.add_argument("--model", default=None)
    padopt.set_defaults(func=cmd_adopt_acp)

    pbind = sub.add_parser("bind-native", help="Bind a native Antigravity conversation as a grouped external root")
    pbind.add_argument("conversation_id")
    pbind.add_argument("--title", default=None)
    pbind.add_argument("--cwd", default=".")
    pbind.set_defaults(func=cmd_bind_native)

    pfork = sub.add_parser("fork-native", help="Fork a native conversation transcript brief into a Host root")
    pfork.add_argument("conversation_id")
    pfork.add_argument("--title", default=None)
    pfork.add_argument("--cwd", default=".")
    pfork.add_argument("--prompt", default="")
    pfork.add_argument("--model", default=None)
    pfork.set_defaults(func=cmd_fork_native)

    pspawn = sub.add_parser(
        "spawn-native-child",
        help="Create an isolated git worktree and launch a tracked native left-sidebar child conversation",
    )
    pspawn.add_argument("--title", required=True)
    pspawn.add_argument("--prompt", required=True)
    pspawn.add_argument("--cwd", default=".")
    pspawn.add_argument("--parent-conversation-id", default=os.environ.get("ANTIGRAVITY_CONVERSATION_ID", ""))
    pspawn.add_argument("--project-id", default=os.environ.get("ANTIGRAVITY_PROJECT_ID", ""))
    pspawn.add_argument("--model", default=None)
    pspawn.add_argument("--isolation", choices=["worktree", "shared"], default="worktree")
    pspawn.add_argument("--branch-name", default=None)
    pspawn.add_argument("--base-branch", default=None)
    pspawn.add_argument("--tag", action="append", default=[])
    pspawn.set_defaults(func=cmd_spawn_native_child)

    pl = sub.add_parser("list", help="List sessions from registry")
    pl.add_argument("--json", action="store_true")
    pl.set_defaults(func=cmd_list)

    psh = sub.add_parser("show", help="Show a session record")
    psh.add_argument("session")
    psh.set_defaults(func=cmd_show)

    pt = sub.add_parser("transcript", help="Print session transcript events")
    pt.add_argument("session")
    pt.add_argument("--before", type=int, default=None)
    pt.add_argument("--limit", type=int, default=40)
    pt.set_defaults(func=cmd_transcript)

    pstop = sub.add_parser("stop", help="Stop running SessionHost daemon")
    pstop.set_defaults(func=cmd_stop)

    prestart = sub.add_parser(
        "restart",
        help="Restart the SessionHost daemon (blocks if sessions are active unless --force)",
    )
    prestart.add_argument(
        "--force",
        action="store_true",
        help="Interrupt active ACP sessions and force restart",
    )
    prestart.set_defaults(func=cmd_restart)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
