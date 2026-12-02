#!/usr/bin/env python3
"""Live E2E integration test with real `agy acp --stdio` parent and child sessions."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time

PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PKG_ROOT)

from agy_sessions.host import SessionHost


def init_git_repo(path: str) -> None:
    os.makedirs(path, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=path, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    subprocess.run(["git", "config", "user.email", "e2e@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "E2E"], cwd=path, check=True)
    with open(os.path.join(path, "README.md"), "w", encoding="utf-8") as f:
        f.write("Nested session live E2E fixture: CODE-README-123\n")
    subprocess.run(["git", "add", "README.md"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=path, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def wait_until(pred, desc: str, timeout: float = 90.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return
        time.sleep(0.5)
    raise AssertionError(f"Timed out waiting for: {desc}")


def main() -> int:
    tmp = tempfile.TemporaryDirectory(prefix="agy-nested-e2e-")
    repo_dir = os.path.join(tmp.name, "repo")
    wt_root = os.path.join(tmp.name, "worktrees")
    db_path = os.path.join(tmp.name, "registry.db")
    init_git_repo(repo_dir)

    host = SessionHost(
        db_path=db_path,
        worktree_root=wt_root,
        app_data_dir="antigravity-cli",
        expose_mcp=True,
        dangerously_skip_permissions=True,
    )
    port = host.start_http_server()
    print(f"Host started on 127.0.0.1:{port}")

    try:
        t0 = time.monotonic()
        parent_prompt = (
            "You have the agy-sessions MCP tools. "
            "Do these steps now:\n"
            "1. Call start_session with title='Child Worker', initiation='user_asked', "
            "isolation='worktree', model='gemini-4-hydrogen-low', "
            "prompt='Remember code word NOVA-88. Call wrap_up with recap=\"Ready with NOVA-88\" and reply DONE.'\n"
            "2. After start_session returns, reply only STARTED and end your turn immediately without polling."
        )
        root = host.create_root_session(
            title="Live Parent",
            cwd=repo_dir,
            prompt=parent_prompt,
            model="gemini-4-hydrogen-low",
        )
        root_id = root["id"]
        print(f"Created root session: {root_id}")

        # Wait for parent to spawn child and auto-wake once child finishes turn 1
        wait_until(
            lambda: len(host.registry.list_children(root_id)) == 1,
            "parent to call start_session via MCP and spawn child",
            timeout=60.0,
        )
        child = host.registry.list_children(root_id)[0]
        child_id = child["id"]
        print(f"Parent spawned child via MCP: {child_id} worktree={child.get('worktree')}")
        assert child.get("worktree") and os.path.isdir(child["worktree"]["path"]), "worktree missing!"

        wait_until(
            lambda: (
                host.registry.get_session(root_id)["current_turn_id"] >= 2
                and host.registry.get_session(root_id)["state"] == "idle"
                and host.registry.get_session(child_id)["state"] == "idle"
            ),
            "child turn 1 completion + automatic parent wake turn 2 completion",
            timeout=90.0,
        )
        print("Auto-wake completed! Parent auto_wake_count =", host.registry.get_session(root_id)["auto_wake_count"])

        # Send a follow-up message to child (Turn 2) and verify child remembers NOVA-88
        send_res = host.call_tool(
            root_id,
            "send_message",
            {"to": child_id, "message": "What was your code word? Reply with only the code word."},
        )
        print("send_message result:", send_res)
        wait_until(
            lambda: (
                host.registry.get_session(child_id)["current_turn_id"] >= 2
                and host.registry.get_session(child_id)["state"] == "idle"
            ),
            "child turn 2 completion",
            timeout=60.0,
        )

        child_events, _ = host.registry.read_transcript(child_id, limit=20)
        parent_events, _ = host.registry.read_transcript(root_id, limit=20)
        print("Parent events:")
        for e in parent_events:
            print(f"  [{e['turn_id']}][{e['role']}] {e['text'][:160]!r}")
        print("Child events:")
        for e in child_events:
            print(f"  [{e['turn_id']}][{e['role']}] {e['text'][:160]!r}")

        child_turn2_replies = [e["text"] for e in child_events if e["turn_id"] >= 2 and e["role"] == "assistant"]
        assert any("NOVA-88" in t for t in child_turn2_replies), f"Expected NOVA-88 in {child_turn2_replies}"
        parent_wake_inputs = [e["text"] for e in parent_events if e["role"] == "system"]
        assert any("NOVA-88" in t for t in parent_wake_inputs), f"Expected NOVA-88 in wake event: {parent_wake_inputs}"

        print(f"LIVE_ACP_E2E_PASSED in {round(time.monotonic() - t0, 2)}s")
        return 0
    finally:
        host.shutdown()
        tmp.cleanup()


if __name__ == "__main__":
    sys.exit(main())
