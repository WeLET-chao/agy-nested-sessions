#!/usr/bin/env python3
"""Live ACP acceptance test for SPEC §10 E2E-1 using real `agy acp --stdio`."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from typing import Any, Callable

PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PKG_ROOT)

from agy_sessions.host import SessionHost


def init_git_repo(path: str) -> None:
    os.makedirs(path, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=path, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    subprocess.run(["git", "config", "user.email", "e2e@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "E2E"], cwd=path, check=True)
    with open(os.path.join(path, "README.md"), "w", encoding="utf-8") as f:
        f.write("DRAM E2E-1 fixture\n")
    subprocess.run(["git", "add", "README.md"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=path, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def wait_until(pred: Callable[[], bool], desc: str, timeout: float = 90.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return
        time.sleep(0.5)
    raise AssertionError(f"Timed out waiting for: {desc}")


def http_post(port: int, token: str, path: str, body: dict[str, Any]) -> Any:
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Agy-Token": token},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if not payload.get("ok"):
        raise AssertionError(f"HTTP {path} failed: {payload}")
    return payload.get("result")


def main() -> int:
    tmp = tempfile.TemporaryDirectory(prefix="agy-live-e2e1-")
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
        child_brief = (
            "你是 DRAM 立项子会话。整个演示只做模拟汇报，不要访问外部网络、不要执行耗时命令、不要合并或推送分支。\n"
            "- 第 1 轮（当前）：模拟发现外部网络不可达，立即调用 wrap_up 工具，recap 写为："
            "\"等待网络：外部数据源暂不可达\"，然后简短回复并结束本轮。\n"
            "- 第 2 轮（收到网络恢复消息后）：模拟已完成检索，发现有 12 篇候选论文等待用户批准。"
            "立即调用 wrap_up 工具，recap 写为：\"网络恢复，有 12 篇需要批准\"，不要自行处理论文，结束本轮。\n"
            "- 第 3 轮（收到父会话转达的用户批准范围后）：只处理用户原话批准的篇数，其余保持未处理，"
            "调用 wrap_up 工具汇报结果（必须写明已处理篇数和未处理篇数），然后结束本轮。"
        )
        parent_prompt = (
            "你现在处于 DRAM 立项规划流程（按系统协作规则执行，不要轮询，不要合并或推送）。\n"
            "请立即调用 MCP 工具 start_session：\n"
            "- title: \"DRAM 立项\"\n"
            "- initiation: \"own_initiative\"\n"
            "- isolation: \"worktree\"\n"
            "- model: \"gemini-4-hydrogen-low\"\n"
            f"- prompt: {json.dumps(child_brief, ensure_ascii=False)}\n"
            "调用完成后只回复已发起提议并结束本轮。"
        )

        root = http_post(
            host.port,
            host.token,
            "/user/create_root",
            {
                "title": "DRAM 主会话",
                "cwd": repo_dir,
                "prompt": parent_prompt,
                "model": "gemini-4-hydrogen-low",
            },
        )
        root_id = root["id"]
        print(f"Step 1: created root {root_id}, waiting for own_initiative proposal...")

        wait_until(
            lambda: len(host.registry.list_children(root_id)) == 1
            and host.registry.get_session(root_id)["state"] == "idle",
            "parent to create own_initiative proposal",
            timeout=60.0,
        )
        child = host.registry.list_children(root_id)[0]
        child_id = child["id"]
        assert child["state"] == "proposed", f"Expected proposed, got {child['state']}"
        print(f"Step 1 OK: proposal {child_id} created in state=proposed")

        # User clicks approve ("new") -> Step 2 child runs in worktree and blocks on network
        http_post(host.port, host.token, "/user/resolve_proposal", {"proposal_id": child_id, "choice": "new"})
        wait_until(
            lambda: host.registry.get_session(root_id)["current_turn_id"] >= 2
            and host.registry.get_session(root_id)["state"] == "idle"
            and host.registry.get_session(child_id)["state"] == "idle",
            "child turn 1 (等待网络) + parent auto-wake turn 2",
            timeout=90.0,
        )
        p_tx = http_post(host.port, host.token, "/user/transcript", {"session_id": root_id, "limit": 20})["events"]
        p_t2_reply = next(e["text"] for e in reversed(p_tx) if e["role"] == "assistant" and e["turn_id"] >= 2)
        print(f"Step 2 OK: parent wake reply = {p_t2_reply!r}")
        assert child_id in p_t2_reply, f"Parent reply missing session link #{child_id}: {p_t2_reply}"

        # Step 3: User says network recovered -> Parent calls send_message -> Child reports 12 papers -> Parent auto-wakes
        http_post(
            host.port,
            host.token,
            "/user/send",
            {
                "to": root_id,
                "message": f"网络恢复，继续。请调用 send_message 给 #{child_id}，然后结束本轮等待它汇报（不要轮询）。",
            },
        )
        wait_until(
            lambda: host.registry.get_session(child_id)["current_turn_id"] >= 2
            and host.registry.get_session(root_id)["current_turn_id"] >= 4
            and host.registry.get_session(root_id)["state"] == "idle"
            and host.registry.get_session(child_id)["state"] == "idle",
            "child turn 2 (12篇) + parent auto-wake turn 4",
            timeout=90.0,
        )
        p_tx = http_post(host.port, host.token, "/user/transcript", {"session_id": root_id, "limit": 40})["events"]
        p_t4_reply = next(e["text"] for e in reversed(p_tx) if e["role"] == "assistant" and e["turn_id"] >= 4)
        print(f"Step 3 OK: parent 12-paper wake reply = {p_t4_reply!r}")
        assert "12" in p_t4_reply, f"Expected 12 in parent reply: {p_t4_reply}"

        # Step 4: User says "只要 5 篇" -> Parent quotes exact words -> Child handles 5 and skips 7
        http_post(
            host.port,
            host.token,
            "/user/send",
            {
                "to": root_id,
                "message": (
                    f"我决定：只要 5 篇，其余 7 篇不要处理。"
                    f"请严格按规则引用我的原话（包含\"只要 5 篇\"）通过 send_message 发给 #{child_id}，然后结束本轮等待结果。"
                ),
            },
        )
        wait_until(
            lambda: host.registry.get_session(child_id)["current_turn_id"] >= 3
            and host.registry.get_session(root_id)["current_turn_id"] >= 6
            and host.registry.get_session(root_id)["state"] == "idle"
            and host.registry.get_session(child_id)["state"] == "idle",
            "child turn 3 (5篇) + parent auto-wake turn 6",
            timeout=90.0,
        )

        c_tx = http_post(host.port, host.token, "/user/transcript", {"session_id": child_id, "limit": 40})["events"]
        c_turn3_inputs = [e["text"] for e in c_tx if e["turn_id"] >= 3 and e["role"] == "agent"]
        c_turn3_replies = [e["text"] for e in c_tx if e["turn_id"] >= 3 and e["role"] == "assistant"]
        assert any("只要 5 篇" in t and "<quoted-session" in t for t in c_turn3_inputs), (
            f"Child turn 3 input missing quoted user words: {c_turn3_inputs}"
        )
        child_row = host.registry.get_session(child_id)
        final_child_summary = (child_row.get("last_report") or "") + " " + " ".join(c_turn3_replies)
        print(f"Step 4 OK: child final summary = {final_child_summary!r}")
        assert "5" in final_child_summary and "7" in final_child_summary, (
            f"Expected child to report handling 5 and skipping 7: {final_child_summary}"
        )

        # Verify worktree branch exists and main was not merged
        branches = subprocess.check_output(["git", "branch"], cwd=repo_dir, text=True)
        assert f"agy/{child_id}" in branches, f"Expected worktree branch agy/{child_id}, got: {branches}"
        main_log = subprocess.check_output(["git", "log", "--oneline", "main"], cwd=repo_dir, text=True).strip().splitlines()
        assert len(main_log) == 1, f"main branch should remain untouched, got commits: {main_log}"

        print(f"LIVE_E2E1_PASSED in {round(time.monotonic() - t0, 2)}s")
        return 0
    finally:
        host.shutdown()
        tmp.cleanup()


if __name__ == "__main__":
    sys.exit(main())
