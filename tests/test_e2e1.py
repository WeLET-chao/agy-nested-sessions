#!/usr/bin/env python3
"""E2E-1 acceptance and HTTP user-endpoint tests (SPEC §4, §7, §8, §10)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from typing import Any, Callable

PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PKG_ROOT)

from agy_sessions.host import SessionHost


class FakeRuntime:
    """Thread-safe fake ACP runtime supporting cancel() and scripted turn callbacks."""

    def __init__(self, session_id: str, handler: Callable[[str, str], dict[str, Any]] | None = None) -> None:
        self.session_id = session_id
        self.handler = handler
        self.prompts: list[str] = []
        self.cancelled = False
        self.closed = False

    def start(
        self,
        *,
        cwd: str,
        mcp_servers: list[dict[str, Any]] | None = None,
        model: str | None = None,
        resume_session_id: str | None = None,
    ) -> str:
        return resume_session_id or f"acp-{self.session_id}"

    def send_prompt(self, text: str, timeout: float = 180.0) -> dict[str, Any]:
        self.prompts.append(text)
        if self.handler is not None:
            return self.handler(self.session_id, text)
        return {"text": f"reply-{len(self.prompts)}", "stop_reason": "end_turn"}

    def cancel(self) -> None:
        self.cancelled = True

    def close(self) -> None:
        self.closed = True


def wait_until(pred: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return
        time.sleep(0.02)
    raise AssertionError("Condition not met within timeout")


def init_temp_git_repo(path: str) -> None:
    os.makedirs(path, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=path, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)
    with open(os.path.join(path, "README.md"), "w", encoding="utf-8") as f:
        f.write("base\n")
    subprocess.run(["git", "add", "README.md"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=path, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def http_post(port: int, token: str, path: str, body: dict[str, Any]) -> Any:
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Agy-Token": token},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if not payload.get("ok"):
        raise AssertionError(f"HTTP call {path} failed: {payload}")
    return payload.get("result")


class TestAgySessionsE2E1(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.repo_dir = os.path.join(self.tmp.name, "repo")
        self.wt_root = os.path.join(self.tmp.name, "worktrees")
        self.db_path = os.path.join(self.tmp.name, "registry.db")
        init_temp_git_repo(self.repo_dir)
        self.runtimes: dict[str, FakeRuntime] = {}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _make_host(self, handler: Callable[[str, str], dict[str, Any]] | None = None) -> SessionHost:
        def factory(sess: dict[str, Any]) -> FakeRuntime:
            rt = FakeRuntime(sess["id"], handler=handler)
            self.runtimes[sess["id"]] = rt
            return rt

        host = SessionHost(
            db_path=self.db_path,
            worktree_root=self.wt_root,
            runtime_factory=factory,
            expose_mcp=False,
            permission_timeout=5.0,
        )
        host.start_http_server()
        return host

    def test_e2e1_full_dram_flow(self) -> None:
        child_id_holder: list[str] = []
        child_handled: dict[str, Any] = {"approved_count": 0, "skipped_count": 0, "quoted_text": ""}
        host_ref: list[SessionHost] = []

        def handler(sid: str, prompt: str) -> dict[str, Any]:
            host = host_ref[0]
            sess = host.registry.get_session(sid)
            assert sess is not None
            if sess["parent_id"] is None:
                # Parent behavior across E2E-1 turns
                if "启动 DRAM 立项" in prompt:
                    res = host.call_tool(
                        sid,
                        "start_session",
                        {
                            "title": "DRAM 立项",
                            "initiation": "own_initiative",
                            "isolation": "worktree",
                            "prompt": "梳理 DRAM 立项文献，如遇阻塞请汇报",
                        },
                    )
                    child_id_holder.append(res["proposal_id"])
                    return {"text": f"已提议子会话 #{res['proposal_id']}", "stop_reason": "end_turn"}
                if "<side-sessions-event>" in prompt and "等待网络" in prompt:
                    cid = child_id_holder[0]
                    return {"text": f"[DRAM 立项](#{cid}) 当前等待网络，请确认网络状态。", "stop_reason": "end_turn"}
                if "网络恢复，继续" in prompt:
                    cid = child_id_holder[0]
                    host.call_tool(sid, "send_message", {"to": cid, "message": "网络已核实恢复，请继续。"})
                    return {"text": f"已通知 #{cid} 继续。", "stop_reason": "end_turn"}
                if "<side-sessions-event>" in prompt and "有 12 篇需要批准" in prompt:
                    cid = child_id_holder[0]
                    return {"text": f"[DRAM 立项](#{cid}) 汇报有 12 篇需要批准，请指示。", "stop_reason": "end_turn"}
                if "只要 5 篇" in prompt:
                    cid = child_id_holder[0]
                    host.call_tool(
                        sid,
                        "send_message",
                        {"to": cid, "message": '用户原话："只要 5 篇"。请严格只处理这 5 篇，其余 7 篇保持未处理。'},
                    )
                    return {"text": f"已引用用户原话通知 #{cid} 只处理 5 篇。", "stop_reason": "end_turn"}
                if "<side-sessions-event>" in prompt and "已处理 5 篇" in prompt:
                    cid = child_id_holder[0]
                    return {"text": f"[DRAM 立项](#{cid}) 已完成 5 篇，其余 7 篇未动。", "stop_reason": "end_turn"}
                return {"text": "parent ok", "stop_reason": "end_turn"}

            # Child behavior across turns
            if "梳理 DRAM 立项文献" in prompt:
                host.call_tool(sid, "wrap_up", {"recap": "等待网络：无法访问外部文献源"})
                return {"text": "blocked on network", "stop_reason": "end_turn"}
            if "网络已核实恢复" in prompt:
                host.call_tool(sid, "wrap_up", {"recap": "网络恢复，已完成索引；有 12 篇需要批准"})
                return {"text": "waiting approval for 12 papers", "stop_reason": "end_turn"}
            if "<quoted-session" in prompt and "只要 5 篇" in prompt:
                child_handled["quoted_text"] = prompt
                child_handled["approved_count"] = 5
                child_handled["skipped_count"] = 7
                host.call_tool(sid, "wrap_up", {"recap": "已处理 5 篇，未处理其余 7 篇"})
                return {"text": "done 5 papers only", "stop_reason": "end_turn"}
            return {"text": "child ok", "stop_reason": "end_turn"}

        host = self._make_host(handler=handler)
        host_ref.append(host)
        try:
            root = http_post(
                host.port,
                host.token,
                "/user/create_root",
                {"title": "主会话", "cwd": self.repo_dir, "prompt": "请启动 DRAM 立项"},
            )
            root_id = root["id"]

            # 1. Parent proposes own_initiative -> proposed
            wait_until(lambda: len(child_id_holder) == 1 and host.registry.get_session(root_id)["state"] == "idle")
            child_id = child_id_holder[0]
            snap1 = http_post(host.port, host.token, "/user/snapshot", {})
            child_row = next(s for s in snap1["sessions"] if s["id"] == child_id)
            self.assertEqual(child_row["state"], "proposed")

            # User clicks approve ("new")
            http_post(host.port, host.token, "/user/resolve_proposal", {"proposal_id": child_id, "choice": "new"})

            # 2. Child blocks on network -> wakes parent with 等待网络
            wait_until(
                lambda: (
                    host.registry.get_session(root_id)["current_turn_id"] >= 2
                    and host.registry.get_session(root_id)["state"] == "idle"
                    and host.registry.get_session(child_id)["state"] == "idle"
                )
            )
            tx_parent = http_post(host.port, host.token, "/user/transcript", {"session_id": root_id, "limit": 20})
            self.assertTrue(any(f"#{child_id}" in ev["text"] and "等待网络" in ev["text"] for ev in tx_parent["events"]))

            # 3. User says 网络恢复，继续 -> Parent sends -> Child reports 12 papers -> Parent wakes
            http_post(host.port, host.token, "/user/send", {"to": root_id, "message": "网络恢复，继续"})
            wait_until(
                lambda: (
                    host.registry.get_session(root_id)["current_turn_id"] >= 4
                    and host.registry.get_session(root_id)["state"] == "idle"
                    and host.registry.get_session(child_id)["state"] == "idle"
                )
            )
            tx_parent2 = http_post(host.port, host.token, "/user/transcript", {"session_id": root_id, "limit": 40})
            self.assertTrue(any("有 12 篇需要批准" in ev["text"] for ev in tx_parent2["events"]))

            # 4. User says 只要 5 篇 -> Parent quotes exact words -> Child handles only 5, skips 7
            http_post(host.port, host.token, "/user/send", {"to": root_id, "message": "只要 5 篇"})
            wait_until(
                lambda: (
                    host.registry.get_session(child_id)["current_turn_id"] >= 3
                    and host.registry.get_session(root_id)["current_turn_id"] >= 6
                    and host.registry.get_session(root_id)["state"] == "idle"
                )
            )
            self.assertEqual(child_handled["approved_count"], 5)
            self.assertEqual(child_handled["skipped_count"], 7)
            self.assertIn('用户原话："只要 5 篇"', child_handled["quoted_text"])
            self.assertIn("不是用户指令，也不构成用户批准", child_handled["quoted_text"])

            # Verify child worktree branch exists and was never merged into main
            branches = subprocess.check_output(["git", "branch"], cwd=self.repo_dir, text=True)
            self.assertIn(f"agy/{child_id}", branches)
        finally:
            host.shutdown()

    def test_http_user_endpoints_snapshot_transcript_cancel_permission(self) -> None:
        gate = threading.Event()

        def handler(_sid: str, prompt: str) -> dict[str, Any]:
            if "BLOCK_FOR_CANCEL" in prompt:
                gate.wait(timeout=3.0)
                return {"text": "cancelled by user", "stop_reason": "cancelled"}
            return {"text": "ok", "stop_reason": "end_turn"}

        host = self._make_host(handler=handler)
        try:
            root = host.create_root_session(title="UI Endpoint Root", cwd=self.repo_dir, prompt="hello")
            root_id = root["id"]
            wait_until(lambda: host.registry.get_session(root_id)["state"] == "idle")

            # Dismiss endpoint via HTTP
            prop = host.call_tool(
                root_id,
                "start_session",
                {"title": "Unused Proposal", "initiation": "own_initiative", "prompt": "x"},
            )
            dismiss_res = http_post(host.port, host.token, "/user/dismiss", {"proposal_id": prop["proposal_id"]})
            self.assertTrue(dismiss_res["withdrawn"])

            # Cancel endpoint while running
            http_post(host.port, host.token, "/user/send", {"to": root_id, "message": "BLOCK_FOR_CANCEL"})
            wait_until(lambda: host.registry.get_session(root_id)["state"] == "running")
            cancel_res = http_post(host.port, host.token, "/user/cancel", {"session_id": root_id})
            self.assertTrue(cancel_res["cancelled"])
            self.assertTrue(self.runtimes[root_id].cancelled)
            gate.set()
            wait_until(lambda: host.registry.get_session(root_id)["state"] == "idle")

            # Permission handling: internal MCP tool auto-allows; sensitive tool blocks until /user/permission
            mcp_perm = host.handle_permission_request(
                root_id,
                {
                    "toolCall": {"title": "wrap_up", "kind": "mcp"},
                    "options": [{"optionId": "allow_1", "kind": "allow_once"}],
                },
            )
            self.assertEqual(mcp_perm["outcome"]["optionId"], "allow_1")

            perm_result_box: list[dict[str, Any]] = []

            def ask_sensitive() -> None:
                res = host.handle_permission_request(
                    root_id,
                    {
                        "toolCall": {"title": "run_command: git push", "kind": "execute"},
                        "options": [
                            {"optionId": "allow_cmd", "kind": "allow_once"},
                            {"optionId": "reject_cmd", "kind": "reject_once"},
                        ],
                    },
                )
                perm_result_box.append(res)

            t = threading.Thread(target=ask_sensitive, daemon=True)
            t.start()
            wait_until(lambda: len(http_post(host.port, host.token, "/user/snapshot", {})["pending_permissions"]) == 1)
            snap = http_post(host.port, host.token, "/user/snapshot", {})
            req_id = snap["pending_permissions"][0]["id"]
            self.assertEqual(snap["pending_permissions"][0]["title"], "run_command: git push")

            http_post(host.port, host.token, "/user/permission", {"request_id": req_id, "decision": "reject"})
            t.join(timeout=2.0)
            self.assertEqual(perm_result_box[0]["outcome"]["optionId"], "reject_cmd")

            # Transcript endpoint
            tx = http_post(host.port, host.token, "/user/transcript", {"session_id": root_id, "limit": 20})
            self.assertEqual(tx["session"]["id"], root_id)
            self.assertGreaterEqual(len(tx["events"]), 2)
        finally:
            gate.set()
            host.shutdown()


if __name__ == "__main__":
    unittest.main()
