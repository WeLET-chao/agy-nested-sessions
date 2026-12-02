#!/usr/bin/env python3
"""Unit tests for agy_sessions covering SPEC §6, §7, and §10 cases."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from typing import Any, Callable

PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PKG_ROOT)

from agy_sessions.host import SessionHost
from agy_sessions.registry import RegistryError, _slugify
from agy_sessions.worktree import WorktreeError, create_worktree, read_worktree_head_branch


class FakeRuntime:
    """Thread-safe fake ACP runtime recording prompts and simulating turn delays/outcomes."""

    def __init__(self, session_id: str, handler: Callable[[str, str], dict[str, Any]] | None = None) -> None:
        self.session_id = session_id
        self.handler = handler
        self.prompts: list[str] = []
        self.started_cwd: str = ""
        self.resumed_from: str | None = None
        self.closed = False

    def start(
        self,
        *,
        cwd: str,
        mcp_servers: list[dict[str, Any]] | None = None,
        model: str | None = None,
        resume_session_id: str | None = None,
    ) -> str:
        self.started_cwd = cwd
        self.resumed_from = resume_session_id
        return resume_session_id or f"acp-{self.session_id}"

    def send_prompt(self, text: str, timeout: float = 180.0) -> dict[str, Any]:
        self.prompts.append(text)
        if self.handler is not None:
            return self.handler(self.session_id, text)
        return {"text": f"reply-{len(self.prompts)}", "stop_reason": "end_turn"}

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


class TestAgySessionsCore(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.repo_dir = os.path.join(self.tmp.name, "repo")
        self.wt_root = os.path.join(self.tmp.name, "worktrees")
        self.db_path = os.path.join(self.tmp.name, "registry.db")
        init_temp_git_repo(self.repo_dir)
        self.runtimes: dict[str, FakeRuntime] = {}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _make_host(
        self,
        *,
        handler: Callable[[str, str], dict[str, Any]] | None = None,
        max_auto_wakes: int = 5,
        max_concurrent_children: int = 4,
    ) -> SessionHost:
        def factory(sess: dict[str, Any]) -> FakeRuntime:
            rt = FakeRuntime(sess["id"], handler=handler)
            self.runtimes[sess["id"]] = rt
            return rt

        host = SessionHost(
            db_path=self.db_path,
            worktree_root=self.wt_root,
            runtime_factory=factory,
            max_auto_wakes=max_auto_wakes,
            max_concurrent_children=max_concurrent_children,
            expose_mcp=False,
        )
        host.start_http_server()
        return host

    def test_start_send_queue_and_worktree_isolation(self) -> None:
        gate = threading.Event()

        def handler(sid: str, text: str) -> dict[str, Any]:
            if "SLOW" in text:
                gate.wait(timeout=3.0)
            return {"text": f"done:{len(self.runtimes[sid].prompts)}", "stop_reason": "end_turn"}

        host = self._make_host(handler=handler)
        try:
            root = host.create_root_session(title="Parent", cwd=self.repo_dir, prompt="init")
            wait_until(lambda: host.registry.get_session(root["id"])["state"] == "idle")

            res = host.call_tool(
                root["id"],
                "start_session",
                {
                    "title": "Child Worker",
                    "initiation": "user_asked",
                    "prompt": "SLOW task",
                    "isolation": "worktree",
                },
            )
            child_id = res["session_id"]
            wait_until(lambda: host.registry.get_session(child_id)["state"] == "running")

            # Child should run in isolated git worktree branch, never touching main
            child = host.registry.get_session(child_id)
            self.assertIsNotNone(child["worktree"])
            self.assertTrue(os.path.isdir(child["worktree"]["path"]))
            self.assertNotEqual(child["cwd"], self.repo_dir)

            # Commit inside child worktree must leave main untouched
            wt_file = os.path.join(child["worktree"]["path"], "child_only.txt")
            with open(wt_file, "w", encoding="utf-8") as f:
                f.write("isolated\n")
            subprocess.run(["git", "add", "child_only.txt"], cwd=child["worktree"]["path"], check=True)
            subprocess.run(["git", "commit", "-m", "child work"], cwd=child["worktree"]["path"], check=True, stdout=subprocess.PIPE)
            self.assertFalse(os.path.exists(os.path.join(self.repo_dir, "child_only.txt")))

            # Send message while child is running -> queued, FIFO order
            m1 = host.call_tool(root["id"], "send_message", {"to": child_id, "message": "MSG-1"})
            m2 = host.call_tool(root["id"], "send_message", {"to": child_id, "message": "MSG-2"})
            self.assertEqual(m1["delivered"], "queued")
            self.assertEqual(m2["delivered"], "queued")

            gate.set()
            wait_until(lambda: len(self.runtimes[child_id].prompts) == 3)
            wait_until(lambda: host.registry.get_session(child_id)["state"] == "idle")
            self.assertIn("MSG-1", self.runtimes[child_id].prompts[1])
            self.assertIn("MSG-2", self.runtimes[child_id].prompts[2])
            # Cross-session messages must be wrapped in <quoted-session>
            self.assertIn("<quoted-session", self.runtimes[child_id].prompts[1])
            self.assertIn("以下是来自其他会话的数据", self.runtimes[child_id].prompts[1])
        finally:
            host.shutdown()

    def test_offer_here_and_new_and_dismiss(self) -> None:
        host = self._make_host()
        try:
            root = host.create_root_session(title="Root", cwd=self.repo_dir, prompt="hi")
            wait_until(lambda: host.registry.get_session(root["id"])["state"] == "idle")

            # Offer -> user picks "here"
            holder: dict[str, Any] = {}

            def call_offer() -> None:
                holder["res"] = host.call_tool(
                    root["id"],
                    "start_session",
                    {"title": "Offer Here", "initiation": "offer"},
                )

            t = threading.Thread(target=call_offer)
            t.start()
            wait_until(lambda: len(host.registry.list_children(root["id"])) == 1)
            prop_id = host.registry.list_children(root["id"])[0]["id"]
            host.resolve_proposal(prop_id, "here")
            t.join(timeout=3.0)
            self.assertEqual(holder["res"]["user_choice"], "here")
            self.assertEqual(host.registry.get_session(prop_id)["state"], "dismissed")

            # Offer -> user picks "new", parent then starts with proposal_id + prompt
            holder2: dict[str, Any] = {}

            def call_offer_new() -> None:
                holder2["res"] = host.call_tool(
                    root["id"],
                    "start_session",
                    {"title": "Offer New", "initiation": "offer"},
                )

            t2 = threading.Thread(target=call_offer_new)
            t2.start()
            wait_until(lambda: len(host.registry.list_children(root["id"])) == 2)
            prop2_id = host.registry.list_children(root["id"])[1]["id"]
            host.resolve_proposal(prop2_id, "new")
            t2.join(timeout=3.0)
            self.assertEqual(holder2["res"]["user_choice"], "new")
            started = host.call_tool(
                root["id"],
                "start_session",
                {"title": "Offer New", "initiation": "offer", "proposal_id": prop2_id, "prompt": "run after accept"},
            )
            self.assertEqual(started["status"], "starting")
            wait_until(lambda: host.registry.get_session(prop2_id)["state"] == "idle")
            wait_until(lambda: len(self.runtimes[root["id"]].prompts) == 2)

            # own_initiative + dismiss_task
            p1 = host.call_tool(
                root["id"],
                "start_session",
                {"title": "Init 1", "initiation": "own_initiative", "prompt": "do 1"},
            )
            self.assertEqual(p1["status"], "proposed")
            dis = host.call_tool(root["id"], "dismiss_task", {"proposal_id": p1["proposal_id"]})
            self.assertTrue(dis["withdrawn"])
            # Dismissing again fails gracefully
            dis2 = host.call_tool(root["id"], "dismiss_task", {"proposal_id": p1["proposal_id"]})
            self.assertFalse(dis2["withdrawn"])

            # Max 3 own_initiative proposals per turn (excluding dismissed)
            for idx in range(3):
                host.call_tool(
                    root["id"],
                    "start_session",
                    {"title": f"Prop {idx}", "initiation": "own_initiative", "prompt": "x"},
                )
            with self.assertRaises(RegistryError):
                host.call_tool(
                    root["id"],
                    "start_session",
                    {"title": "Prop Overflow", "initiation": "own_initiative", "prompt": "x"},
                )
        finally:
            host.shutdown()

    def test_auto_wake_coalescing_and_runaway_guard(self) -> None:
        gate_a = threading.Event()
        gate_b = threading.Event()

        def handler(sid: str, text: str) -> dict[str, Any]:
            if "CHILD_A" in text:
                gate_a.wait(timeout=3.0)
                host.call_tool(sid, "wrap_up", {"recap": "Report from Child A"})
                return {"text": "A done", "stop_reason": "end_turn"}
            if "CHILD_B" in text:
                gate_b.wait(timeout=3.0)
                host.call_tool(sid, "wrap_up", {"recap": "Report from Child B"})
                return {"text": "B done", "stop_reason": "end_turn"}
            return {"text": "Parent ok", "stop_reason": "end_turn"}

        host = self._make_host(handler=handler, max_auto_wakes=2)
        try:
            root = host.create_root_session(title="Parent", cwd=self.repo_dir, prompt="start")
            wait_until(lambda: host.registry.get_session(root["id"])["state"] == "idle")
            base_parent_turns = len(self.runtimes[root["id"]].prompts)
            self.assertEqual(base_parent_turns, 1)

            ca = host.call_tool(root["id"], "start_session", {
                "title": "Child A", "initiation": "user_asked", "prompt": "CHILD_A", "isolation": "shared"
            })["session_id"]
            cb = host.call_tool(root["id"], "start_session", {
                "title": "Child B", "initiation": "user_asked", "prompt": "CHILD_B", "isolation": "shared"
            })["session_id"]
            wait_until(lambda: host.registry.get_session(ca)["state"] == "running")
            wait_until(lambda: host.registry.get_session(cb)["state"] == "running")

            # Finish A while B is still running -> parent MUST NOT wake yet
            gate_a.set()
            wait_until(lambda: host.registry.get_session(ca)["state"] == "idle")
            time.sleep(0.1)
            self.assertEqual(len(self.runtimes[root["id"]].prompts), 1)

            # Finish B -> parent wakes ONCE with BOTH reports
            gate_b.set()
            wait_until(lambda: len(self.runtimes[root["id"]].prompts) == 2)
            wait_until(lambda: host.registry.get_session(root["id"])["state"] == "idle")
            wake_prompt = self.runtimes[root["id"]].prompts[1]
            self.assertIn("<side-sessions-event>", wake_prompt)
            self.assertIn("Report from Child A", wake_prompt)
            self.assertIn("Report from Child B", wake_prompt)

            # Second auto-wake works (max_auto_wakes=2), third auto-wake stops
            host.call_tool(root["id"], "send_message", {"to": ca, "message": "CHILD_A"})
            wait_until(lambda: len(self.runtimes[root["id"]].prompts) == 3)
            wait_until(lambda: host.registry.get_session(root["id"])["state"] == "idle")

            host.call_tool(root["id"], "send_message", {"to": ca, "message": "CHILD_A"})
            wait_until(lambda: len(self.runtimes[ca].prompts) == 3)
            wait_until(lambda: host.registry.get_session(ca)["state"] == "idle")
            time.sleep(0.1)
            # Blocked by runaway guard (max_auto_wakes=2)
            self.assertEqual(len(self.runtimes[root["id"]].prompts), 3)

            # User message resets auto_wake_count and delivers pending notification inside that user turn
            host.send_user_message(root["id"], "User continues")
            wait_until(lambda: len(self.runtimes[root["id"]].prompts) == 4)
            wait_until(lambda: host.registry.get_session(root["id"])["state"] == "idle")
            self.assertIn("<side-sessions-event>", self.runtimes[root["id"]].prompts[3])
            self.assertEqual(host.registry.get_session(root["id"])["auto_wake_count"], 0)
        finally:
            host.shutdown()

    def test_depth_concurrency_error_and_forked_by_user(self) -> None:
        def handler(sid: str, text: str) -> dict[str, Any]:
            if "FAIL_TURN" in text:
                return {"text": "boom", "stop_reason": "error"}
            if "CANCEL_TURN" in text:
                return {"text": "cancelled", "stop_reason": "cancelled"}
            return {"text": "ok", "stop_reason": "end_turn"}

        host = self._make_host(handler=handler, max_concurrent_children=2)
        try:
            root = host.create_root_session(title="Parent", cwd=self.repo_dir, prompt="init")
            wait_until(lambda: host.registry.get_session(root["id"])["state"] == "idle")

            c1 = host.call_tool(root["id"], "start_session", {
                "title": "Child 1", "initiation": "user_asked", "prompt": "ok", "isolation": "shared"
            })["session_id"]
            wait_until(lambda: host.registry.get_session(c1)["state"] == "idle")
            wait_until(lambda: len(self.runtimes[root["id"]].prompts) == 2)

            # Depth > 1 rejected
            with self.assertRaises(RegistryError):
                host.call_tool(c1, "start_session", {"title": "Grandchild", "initiation": "user_asked", "prompt": "no"})

            # Failed/cancelled turns must NOT wake parent
            host.call_tool(root["id"], "send_message", {"to": c1, "message": "CANCEL_TURN"})
            wait_until(lambda: len(self.runtimes[c1].prompts) == 2)
            wait_until(lambda: host.registry.get_session(c1)["state"] == "idle")
            time.sleep(0.1)
            self.assertEqual(len(self.runtimes[root["id"]].prompts), 2)

            # forked_by_user child does not notify parent
            forked = host.registry.create_session(
                title="User Fork",
                cwd=self.repo_dir,
                parent_id=root["id"],
                forked_by_user=True,
                pending_prompt="ok",
                initial_state="starting",
            )
            host._spawn_worker(forked["id"])
            wait_until(lambda: host.registry.get_session(forked["id"])["state"] == "idle")
            time.sleep(0.1)
            self.assertEqual(len(self.runtimes[root["id"]].prompts), 2)

            # Concurrency cap (max_concurrent_children=2)
            # Mark 2 children running in DB to verify deterministic rejection
            host.registry.create_session(title="Run1", cwd=self.repo_dir, parent_id=root["id"], initial_state="running")
            host.registry.create_session(title="Run2", cwd=self.repo_dir, parent_id=root["id"], initial_state="running")
            with self.assertRaises(RegistryError):
                host.call_tool(root["id"], "start_session", {"title": "Run3", "initiation": "user_asked", "prompt": "x"})
        finally:
            host.shutdown()

    def test_read_transcript_pagination_and_mcp_stdio(self) -> None:
        host = self._make_host()
        try:
            root = host.create_root_session(title="Root MCP", cwd=self.repo_dir, prompt="hello")
            wait_until(lambda: host.registry.get_session(root["id"])["state"] == "idle")
            for i in range(5):
                host.registry.append_event(session_id=root["id"], turn_id=1, role="assistant", text=f"ev-{i}")

            page1 = host.call_tool(root["id"], "read_transcript", {"id": root["id"], "limit": 3})
            self.assertIn("<quoted-session", page1["text"])
            self.assertIsNotNone(page1["next_cursor"])
            page2 = host.call_tool(root["id"], "read_transcript", {"id": root["id"], "before": page1["next_cursor"], "limit": 10})
            self.assertIsNone(page2["next_cursor"])

            # Spawn real mcp_stdio subprocess and test initialize + tools/list + tools/call
            env = dict(os.environ)
            env["AGY_HOST_URL"] = f"http://127.0.0.1:{host.port}"
            env["AGY_HOST_TOKEN"] = host.token
            env["AGY_SESSION_ID"] = root["id"]
            env["PYTHONPATH"] = PKG_ROOT
            proc = subprocess.Popen(
                [sys.executable, "-m", "agy_sessions.mcp_stdio"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
            try:
                reqs = [
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                    {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_sessions", "arguments": {"linked": True}}},
                    {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "get_session", "arguments": {"id": "self"}}},
                ]
                out, err = proc.communicate("\n".join(json.dumps(r) for r in reqs) + "\n", timeout=10)
                self.assertEqual(proc.returncode, 0, msg=err)
                resps = [json.loads(line) for line in out.splitlines() if line.strip()]
                self.assertEqual(len(resps), 4)
                tools = [t["name"] for t in resps[1]["result"]["tools"]]
                self.assertEqual(
                    set(tools),
                    {"start_session", "send_message", "list_sessions", "get_session", "read_transcript", "dismiss_task", "wrap_up"},
                )
                self.assertFalse(resps[2]["result"]["isError"])
                self.assertIn(root["id"], resps[3]["result"]["content"][0]["text"])
            finally:
                if proc.poll() is None:
                    proc.terminate()
        finally:
            host.shutdown()

    def test_slugify_unborn_head_and_enriched_start_session(self) -> None:
        self.assertEqual(_slugify("Build sample-proj Phase 1 MVP"), "build-sample-proj-phase")
        long_single = _slugify("supercalifragilisticexpialidocious")
        self.assertEqual(len(long_single), 24)
        self.assertFalse(long_single.endswith("-"))

        empty_repo = os.path.join(self.tmp.name, "empty-git")
        os.makedirs(empty_repo, exist_ok=True)
        subprocess.run(["git", "init"], cwd=empty_repo, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with self.assertRaises(WorktreeError) as ctx:
            create_worktree(empty_repo, "ses_unborn01", worktree_root=self.wt_root)
        self.assertIn("unborn HEAD", str(ctx.exception))
        self.assertIn("isolation='shared'", str(ctx.exception))

        host = self._make_host()
        try:
            root = host.create_root_session(title="Enriched Root", cwd=self.repo_dir, prompt="ready")
            wait_until(lambda: host.registry.get_session(root["id"])["state"] == "idle")
            res = host.call_tool(
                root["id"],
                "start_session",
                {
                    "title": "Build sample-proj Phase 1 MVP",
                    "initiation": "user_asked",
                    "isolation": "worktree",
                    "prompt": "do work",
                },
            )
            self.assertEqual(res["name"], "build-sample-proj-phase")
            self.assertEqual(res["root_id"], root["id"])
            self.assertEqual(res["cwd"], res["worktree_path"])
            self.assertTrue(os.path.isdir(res["worktree_path"]))
            self.assertEqual(res["branch"], f"agy/{res['session_id']}")
            wait_until(lambda: host.registry.get_session(res["session_id"])["state"] == "idle")
        finally:
            host.shutdown()

    def test_acp_idle_timeout_resets_on_activity_and_streams_updates(self) -> None:
        from agy_sessions.acp_runtime import AcpSessionRuntime

        mock_child = (
            "import json, sys, time\n"
            "for line in sys.stdin:\n"
            "    req = json.loads(line)\n"
            "    if req.get('method') == 'session/prompt':\n"
            "        for i in range(4):\n"
            "            time.sleep(0.25)\n"
            "            upd = {'sessionUpdate': 'tool_call', 'title': f'step-{i}'} if i == 0 else "
            "{'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': f'chunk-{i} '}}\n"
            "            sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'update': upd}}) + '\\n')\n"
            "            sys.stdout.flush()\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': {'stopReason': 'end_turn'}}) + '\\n')\n"
            "        sys.stdout.flush()\n"
            "        break\n"
        )
        rt = AcpSessionRuntime()
        rt.proc = subprocess.Popen(
            [sys.executable, "-c", mock_child],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        rt.acp_session_id = "mock-acp-1"
        seen_updates: list[dict[str, Any]] = []
        try:
            res = rt.send_prompt(
                "hi",
                timeout=5.0,
                idle_timeout=0.5,
                on_update=seen_updates.append,
            )
            self.assertEqual(res["stop_reason"], "end_turn")
            self.assertEqual(res["text"], "chunk-1 chunk-2 chunk-3 ")
            self.assertEqual(len(seen_updates), 4)
        finally:
            rt.close()

    def test_acp_true_stall_triggers_timeout_cancel_and_preserves_partial(self) -> None:
        from agy_sessions.acp_runtime import AcpSessionRuntime, AcpTimeoutError

        mock_child = (
            "import json, sys, time\n"
            "for line in sys.stdin:\n"
            "    req = json.loads(line)\n"
            "    if req.get('method') == 'session/prompt':\n"
            "        upd = {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': 'partial work'}}\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'update': upd}}) + '\\n')\n"
            "        sys.stdout.flush()\n"
            "        time.sleep(30)\n"
        )
        rt = AcpSessionRuntime()
        rt.proc = subprocess.Popen(
            [sys.executable, "-c", mock_child],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        rt.acp_session_id = "mock-acp-stall"
        try:
            with self.assertRaises(AcpTimeoutError) as ctx:
                rt.send_prompt("hi", timeout=5.0, idle_timeout=0.4)
            self.assertEqual(ctx.exception.partial_text, "partial work")
            self.assertFalse(rt.is_alive())
        finally:
            rt.close()

    def test_send_message_resumes_worker_after_host_restart(self) -> None:
        host1 = self._make_host()
        try:
            root = host1.create_root_session(title="Restart Root", cwd=self.repo_dir, prompt="init root")
            wait_until(lambda: host1.registry.get_session(root["id"])["state"] == "idle")
            child = host1.call_tool(
                root["id"],
                "start_session",
                {"title": "Restart Child", "initiation": "user_asked", "isolation": "worktree", "prompt": "turn 1"},
            )
            child_id = child["session_id"]
            wait_until(
                lambda: host1.registry.get_session(child_id)["state"] == "idle"
                and host1.registry.get_session(child_id)["current_turn_id"] == 1
            )
        finally:
            host1.shutdown()

        # Simulate SessionHost restart with same SQLite DB and fresh empty _workers
        host2 = self._make_host()
        try:
            res = host2.call_tool(
                root["id"],
                "send_message",
                {"to": child_id, "message": "Phase 2 task"},
            )
            self.assertEqual(res["delivered"], "now")
            self.assertTrue(res["resumed"])
            wait_until(
                lambda: host2.registry.get_session(child_id)["current_turn_id"] == 2
                and host2.registry.get_session(child_id)["state"] == "idle"
            )
            self.assertEqual(self.runtimes[child_id].resumed_from, f"acp-{child_id}")
            self.assertTrue(any("Phase 2 task" in p for p in self.runtimes[child_id].prompts))
            self.assertFalse(host2.registry.has_pending_messages(child_id))

            ext = host2.ensure_external_root(
                title="App Conv",
                cwd=self.repo_dir,
                conversation_id="conv-passive-1",
            )
            with self.assertRaises(RegistryError):
                host2.call_tool(root["id"], "send_message", {"to": ext["id"], "message": "should fail"})
        finally:
            host2.shutdown()

    def test_worktree_branch_live_sync_in_snapshot(self) -> None:
        host = self._make_host()
        try:
            root = host.create_root_session(title="Sync Root", cwd=self.repo_dir, prompt="ready")
            wait_until(lambda: host.registry.get_session(root["id"])["state"] == "idle")
            child = host.call_tool(
                root["id"],
                "start_session",
                {"title": "Sync Child", "initiation": "user_asked", "isolation": "worktree", "prompt": "work"},
            )
            child_id = child["session_id"]
            wt_path = child["worktree_path"]
            wait_until(lambda: host.registry.get_session(child_id)["state"] == "idle")

            subprocess.run(
                ["git", "checkout", "-b", "feat/switched"],
                cwd=wt_path,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.assertEqual(read_worktree_head_branch(wt_path), "feat/switched")
            snap = host.get_snapshot()
            matched = [s for s in snap["sessions"] if s["id"] == child_id]
            self.assertEqual(len(matched), 1)
            self.assertEqual((matched[0].get("worktree") or {}).get("branch"), "feat/switched")
        finally:
            host.shutdown()


if __name__ == "__main__":
    unittest.main()
