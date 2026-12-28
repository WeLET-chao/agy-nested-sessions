#!/usr/bin/env python3
"""Tests for external App root sessions, unread notifications, and app_mcp_server stdio protocol."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from unittest import mock
from typing import Any, Callable

PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PKG_ROOT)

from agy_sessions.host import SessionHost
from agy_sessions.registry import RegistryError


class FakeRuntime:
    def __init__(self, session_id: str, handler: Callable[[str, str], dict[str, Any]] | None = None) -> None:
        self.session_id = session_id
        self.handler = handler
        self.prompts: list[str] = []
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
        self.resumed_from = resume_session_id
        return resume_session_id or f"acp-{self.session_id}"

    def send_prompt(self, text: str, timeout: float = 180.0) -> dict[str, Any]:
        self.prompts.append(text)
        if self.handler is not None:
            return self.handler(self.session_id, text)
        return {"text": "child report ready", "stop_reason": "end_turn"}

    def cancel(self) -> None:
        return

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


def rpc_call(proc: subprocess.Popen[str], req_id: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}) + "\n")
    proc.stdin.flush()
    line = proc.stdout.readline()
    assert line, "MCP server closed stdout unexpectedly"
    return json.loads(line)


class TestAntigravityAppPlugin(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = os.path.join(self.tmp.name, "state")
        os.makedirs(self.state_dir, exist_ok=True)
        self.repo_dir = os.path.join(self.tmp.name, "repo")
        self.wt_root = os.path.join(self.state_dir, "worktrees")
        self.db_path = os.path.join(self.state_dir, "registry.db")
        init_temp_git_repo(self.repo_dir)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_external_root_child_flow_and_notifications(self) -> None:
        host_box: list[SessionHost] = []

        def child_handler(sid: str, _prompt: str) -> dict[str, Any]:
            host_box[0].call_tool(sid, "wrap_up", {"recap": "子会话完成，等待确认"})
            return {"text": "done", "stop_reason": "end_turn"}

        host = SessionHost(
            db_path=self.db_path,
            worktree_root=self.wt_root,
            runtime_factory=lambda sess: FakeRuntime(sess["id"], handler=child_handler),
            expose_mcp=False,
        )
        host_box.append(host)
        host.start_http_server()
        try:
            r1 = http_post(host.port, host.token, "/user/ensure_external_root", {"cwd": self.repo_dir})
            r2 = http_post(host.port, host.token, "/user/ensure_external_root", {"cwd": self.repo_dir})
            self.assertEqual(r1["id"], r2["id"])
            self.assertEqual(r1["acp_session_id"], "external")
            self.assertEqual(r1["state"], "idle")

            started = host.call_tool(
                r1["id"],
                "start_session",
                {"title": "External Child", "initiation": "user_asked", "isolation": "worktree", "prompt": "go"},
            )
            child_id = started["session_id"]
            wait_until(
                lambda: host.registry.get_session(child_id)["state"] == "idle"
                and len(host.registry.list_pending_notifications()) == 1
            )

            # Depth limit enforced for children of external root
            with self.assertRaises(RegistryError):
                host.call_tool(child_id, "start_session", {"title": "Grandchild", "initiation": "user_asked"})

            # External parent notifications stay unread until explicitly acked
            snap = http_post(host.port, host.token, "/user/snapshot", {})
            self.assertEqual(len(snap["pending_notifications"]), 1)
            ntf = snap["pending_notifications"][0]
            self.assertEqual(ntf["child_id"], child_id)
            self.assertEqual(ntf["report"], "子会话完成，等待确认")

            ack = http_post(
                host.port,
                host.token,
                "/user/ack_notifications",
                {"parent_id": r1["id"], "notification_ids": [ntf["id"]]},
            )
            self.assertEqual(ack["acked"], 1)
            snap2 = http_post(host.port, host.token, "/user/snapshot", {})
            self.assertEqual(len(snap2["pending_notifications"]), 0)
        finally:
            host.shutdown()

    def test_adopt_acp_root_resumes_and_auto_wakes(self) -> None:
        runtimes: dict[str, FakeRuntime] = {}
        host_box: list[SessionHost] = []

        def handler(sid: str, prompt: str) -> dict[str, Any]:
            host = host_box[0]
            sess = host.registry.get_session(sid)
            assert sess is not None
            if sess["parent_id"] is None:
                if "spawn child" in prompt:
                    host.call_tool(
                        sid,
                        "start_session",
                        {"title": "Adopted Child", "initiation": "user_asked", "prompt": "work"},
                    )
                    return {"text": "spawned", "stop_reason": "end_turn"}
                return {"text": "parent woke", "stop_reason": "end_turn"}
            host.call_tool(sid, "wrap_up", {"recap": "child recap for adopted root"})
            return {"text": "child done", "stop_reason": "end_turn"}

        def factory(sess: dict[str, Any]) -> FakeRuntime:
            rt = FakeRuntime(sess["id"], handler=handler)
            runtimes[sess["id"]] = rt
            return rt

        host = SessionHost(
            db_path=self.db_path,
            worktree_root=self.wt_root,
            runtime_factory=factory,
            expose_mcp=False,
        )
        host_box.append(host)
        host.start_http_server()
        try:
            adopted = http_post(
                host.port,
                host.token,
                "/user/adopt_acp_root",
                {
                    "acp_session_id": "acp-prior-999",
                    "title": "Existing CLI",
                    "cwd": self.repo_dir,
                    "prompt": "spawn child",
                },
            )
            root_id = adopted["id"]
            wait_until(lambda: len(host.registry.list_children(root_id)) == 1)
            child_id = host.registry.list_children(root_id)[0]["id"]
            wait_until(
                lambda: host.registry.get_session(root_id)["current_turn_id"] >= 2
                and host.registry.get_session(root_id)["state"] == "idle"
                and host.registry.get_session(child_id)["state"] == "idle"
            )
            self.assertEqual(runtimes[root_id].resumed_from, "acp-prior-999")
            self.assertTrue(any("<side-sessions-event>" in p for p in runtimes[root_id].prompts))

            # Adopting same ACP session again reuses the existing root instead of duplicating
            adopted_again = http_post(
                host.port,
                host.token,
                "/user/adopt_acp_root",
                {"acp_session_id": "acp-prior-999", "cwd": self.repo_dir},
            )
            self.assertEqual(adopted_again["id"], root_id)
        finally:
            host.shutdown()

    def test_bind_specific_native_conversation_and_fork_native_root(self) -> None:
        from agy_sessions.native_conversations import list_native_conversations

        fake_app_dir = os.path.join(self.tmp.name, "fake-antigravity")
        conv_logs = os.path.join(fake_app_dir, "brain", "conv-demo-01", ".system_generated", "logs")
        os.makedirs(conv_logs, exist_ok=True)
        tx_path = os.path.join(conv_logs, "transcript.jsonl")
        tx_lines = [
            json.dumps(
                {
                    "type": "USER_INPUT",
                    "content": "<USER_REQUEST>\nRefactor DRAM benchmark runner\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nignore\n</ADDITIONAL_METADATA>",
                }
            ),
            json.dumps({"type": "PLANNER_RESPONSE", "content": "Found 3 bottleneck functions in runner.py."}),
        ]
        with open(tx_path, "w", encoding="utf-8") as f:
            f.write("\n".join(tx_lines) + "\n")
        with open(tx_path, "rb") as f:
            before_bytes = f.read()

        discovered = list_native_conversations(limit=10, app_data_dir=fake_app_dir, ls_address="", csrf_token="")
        self.assertEqual(len(discovered), 1)
        self.assertEqual(discovered[0]["id"], "conv-demo-01")
        self.assertEqual(discovered[0]["title"], "Refactor DRAM benchmark runner")

        runtimes: dict[str, FakeRuntime] = {}
        host_box: list[SessionHost] = []

        def handler(sid: str, prompt: str) -> dict[str, Any]:
            sess = host_box[0].registry.get_session(sid)
            assert sess is not None
            if sess["parent_id"] is None:
                if "parent-fork" in prompt:
                    host_box[0].call_tool(
                        sid,
                        "start_session",
                        {"title": "Fork Child", "initiation": "user_asked", "prompt": "check child"},
                    )
                    return {"text": "fork root ready", "stop_reason": "end_turn"}
                return {"text": "fork root woke", "stop_reason": "end_turn"}
            host_box[0].call_tool(sid, "wrap_up", {"recap": "fork child finished"})
            return {"text": "child ok", "stop_reason": "end_turn"}

        def factory(sess: dict[str, Any]) -> FakeRuntime:
            rt = FakeRuntime(sess["id"], handler=handler)
            runtimes[sess["id"]] = rt
            return rt

        host = SessionHost(
            db_path=self.db_path,
            worktree_root=self.wt_root,
            runtime_factory=factory,
            expose_mcp=False,
        )
        host_box.append(host)
        host.start_http_server()
        try:
            b1 = http_post(
                host.port,
                host.token,
                "/user/ensure_external_root",
                {"conversation_id": "conv-demo-01", "title": "Conv 01", "cwd": self.repo_dir},
            )
            b2 = http_post(
                host.port,
                host.token,
                "/user/ensure_external_root",
                {"conversation_id": "conv-demo-02", "title": "Conv 02", "cwd": self.repo_dir},
            )
            self.assertNotEqual(b1["id"], b2["id"])
            self.assertEqual(b1["acp_session_id"], "external:conv-demo-01")
            self.assertEqual(b2["acp_session_id"], "external:conv-demo-02")

            forked = http_post(
                host.port,
                host.token,
                "/user/fork_native_root",
                {
                    "conversation_id": "conv-demo-01",
                    "title": "Forked Root",
                    "cwd": self.repo_dir,
                    "app_data_dir": fake_app_dir,
                },
            )
            fork_id = forked["id"]
            wait_until(
                lambda: host.registry.get_session(fork_id)["current_turn_id"] >= 2
                and host.registry.get_session(fork_id)["state"] == "idle"
            )
            turn1_prompt = runtimes[fork_id].prompts[0]
            self.assertIn('<quoted-session id="parent-fork" kind="fork-context">', turn1_prompt)
            self.assertIn("Refactor DRAM benchmark runner", turn1_prompt)
            self.assertIn("Found 3 bottleneck functions in runner.py.", turn1_prompt)
            self.assertNotIn("ADDITIONAL_METADATA", turn1_prompt)
            self.assertTrue(any("<side-sessions-event>" in p for p in runtimes[fork_id].prompts[1:]))

            # Original native transcript was strictly read-only
            with open(tx_path, "rb") as f:
                self.assertEqual(f.read(), before_bytes)
        finally:
            host.shutdown()

    def test_app_mcp_server_stdio_protocol(self) -> None:
        host_box: list[SessionHost] = []

        def child_handler(sid: str, _prompt: str) -> dict[str, Any]:
            host_box[0].call_tool(sid, "wrap_up", {"recap": "MCP App 实测汇报"})
            return {"text": "child finished", "stop_reason": "end_turn"}

        fake_app_dir = os.path.join(self.tmp.name, "mcp-native-app")
        conv_logs = os.path.join(fake_app_dir, "brain", "native-conv-42", ".system_generated", "logs")
        os.makedirs(conv_logs, exist_ok=True)
        with open(os.path.join(conv_logs, "transcript.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "USER_INPUT", "content": "Native topic X"}) + "\n")
            f.write(json.dumps({"type": "PLANNER_RESPONSE", "content": "Native answer Y"}) + "\n")

        fake_proj_dir = os.path.join(self.tmp.name, "mcp-projects")
        os.makedirs(fake_proj_dir, exist_ok=True)
        with open(os.path.join(fake_proj_dir, "proj-x.json"), "w", encoding="utf-8") as pf:
            json.dump(
                {
                    "id": "proj-x",
                    "name": "ProjX",
                    "projectResources": {"resources": [{"folderUri": f"file://{self.repo_dir}"}]},
                },
                pf,
            )

        patcher = mock.patch.dict(
            os.environ,
            {
                "ANTIGRAVITY_APP_DATA_DIR": fake_app_dir,
                "ANTIGRAVITY_PROJECTS_DIR": fake_proj_dir,
                "ANTIGRAVITY_LS_ADDRESS": "",
                "ANTIGRAVITY_CSRF_TOKEN": "",
                "ANTIGRAVITY_CONVERSATION_ID": "",
            },
        )
        patcher.start()
        host = SessionHost(
            db_path=self.db_path,
            worktree_root=self.wt_root,
            runtime_factory=lambda sess: FakeRuntime(sess["id"], handler=child_handler),
            acp_list_fn=lambda: [{"sessionId": "acp-demo-1", "title": "Prior ACP", "cwd": self.repo_dir}],
            expose_mcp=False,
        )
        host_box.append(host)
        port = host.start_http_server()
        with open(os.path.join(self.state_dir, "host.json"), "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "port": port, "token": host.token, "db": self.db_path}, f)

        server_py = os.path.join(PKG_ROOT, "app-plugin", "server", "app_mcp_server.py")
        app_html = os.path.join(PKG_ROOT, "app-plugin", "ui", "dist", "app.html")
        proc = subprocess.Popen(
            [sys.executable, server_py, "--state-dir", self.state_dir, "--repo-path", PKG_ROOT, "--app-html", app_html],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            init_resp = rpc_call(proc, 1, "initialize", {"protocolVersion": "2024-11-05"})
            caps = init_resp["result"]["capabilities"]
            self.assertIn("tools", caps)
            self.assertIn("resources", caps)

            res_list = rpc_call(proc, 2, "resources/list", {})
            resources = res_list["result"]["resources"]
            self.assertEqual(len(resources), 2)
            self.assertEqual(resources[0]["uri"], "ui://agy-nested-sessions/app.html")
            self.assertEqual(resources[0]["mimeType"], "text/html;profile=mcp-app")
            self.assertEqual(resources[1]["uri"], "ui://agy-nested-sessions/card.html")
            self.assertEqual(resources[1]["mimeType"], "text/html;profile=mcp-app")

            res_read = rpc_call(proc, 3, "resources/read", {"uri": "ui://agy-nested-sessions/app.html"})
            content0 = res_read["result"]["contents"][0]
            self.assertEqual(content0["mimeType"], "text/html;profile=mcp-app")
            self.assertGreater(len(content0["text"]), 1000)
            self.assertLess(len(content0["text"].encode("utf-8")), 10 * 1024 * 1024)

            tools_resp = rpc_call(proc, 4, "tools/list", {})
            tools_by_name = {t["name"]: t for t in tools_resp["result"]["tools"]}
            panel_tool = tools_by_name["open_sessions_panel"]
            self.assertEqual(panel_tool["_meta"]["ui"]["resourceUri"], "ui://agy-nested-sessions/app.html")
            entrypoints = panel_tool["_meta"]["com.google.antigravity/ui"]["entrypoints"]
            self.assertEqual({e["type"] for e in entrypoints}, {"aux_pane", "global"})
            self.assertEqual(tools_by_name["app_get_snapshot"]["_meta"]["ui"]["visibility"], ["app"])

            open_call = rpc_call(proc, 5, "tools/call", {"name": "open_sessions_panel", "arguments": {}})
            self.assertFalse(open_call["result"]["isError"])
            self.assertTrue(open_call["result"]["structuredContent"]["online"])

            start_call = rpc_call(
                proc,
                6,
                "tools/call",
                {
                    "name": "start_session",
                    "arguments": {
                        "title": "App Proposed Child",
                        "initiation": "own_initiative",
                        "isolation": "worktree",
                        "cwd": self.repo_dir,
                        "prompt": "run check",
                    },
                },
            )
            self.assertFalse(start_call["result"]["isError"])
            prop_id = start_call["result"]["structuredContent"]["created"]["proposal_id"]

            resolve_call = rpc_call(
                proc,
                7,
                "tools/call",
                {"name": "app_resolve_proposal", "arguments": {"proposal_id": prop_id, "choice": "new"}},
            )
            self.assertFalse(resolve_call["result"]["isError"])
            wait_until(
                lambda: host.registry.get_session(prop_id)["state"] == "idle"
                and len(host.registry.list_pending_notifications()) == 1
            )

            snap_call = rpc_call(proc, 8, "tools/call", {"name": "app_get_snapshot", "arguments": {}})
            notifs = snap_call["result"]["structuredContent"]["pending_notifications"]
            self.assertEqual(len(notifs), 1)
            self.assertEqual(notifs[0]["child_id"], prop_id)

            tx_call = rpc_call(proc, 9, "tools/call", {"name": "app_get_transcript", "arguments": {"session_id": prop_id}})
            self.assertGreaterEqual(len(tx_call["result"]["structuredContent"]["events"]), 2)

            ack_call = rpc_call(
                proc,
                10,
                "tools/call",
                {
                    "name": "app_ack_notifications",
                    "arguments": {"parent_id": notifs[0]["parent_id"], "notification_ids": [notifs[0]["id"]]},
                },
            )
            self.assertEqual(ack_call["result"]["structuredContent"]["acked"], 1)

            sources_call = rpc_call(proc, 11, "tools/call", {"name": "app_list_existing_sources", "arguments": {}})
            self.assertFalse(sources_call["result"]["isError"])
            sc = sources_call["result"]["structuredContent"]
            self.assertEqual(sc["acp_sessions"][0]["sessionId"], "acp-demo-1")
            self.assertEqual(sc["native_conversations"][0]["id"], "native-conv-42")

            adopt_call = rpc_call(
                proc,
                12,
                "tools/call",
                {
                    "name": "app_adopt_acp_root",
                    "arguments": {"acp_session_id": "acp-demo-1", "title": "Prior ACP", "cwd": self.repo_dir},
                },
            )
            self.assertFalse(adopt_call["result"]["isError"])
            adopt_id = adopt_call["result"]["structuredContent"]["focus_session_id"]
            wait_until(lambda: host.registry.get_session(adopt_id)["state"] == "idle")

            bind_call = rpc_call(
                proc,
                13,
                "tools/call",
                {
                    "name": "app_bind_native_root",
                    "arguments": {"conversation_id": "native-conv-42", "title": "Native X", "cwd": self.repo_dir},
                },
            )
            self.assertFalse(bind_call["result"]["isError"])
            bind_id = bind_call["result"]["structuredContent"]["focus_session_id"]
            self.assertEqual(host.registry.get_session(bind_id)["acp_session_id"], "external:native-conv-42")

            fork_call = rpc_call(
                proc,
                14,
                "tools/call",
                {
                    "name": "app_fork_native_root",
                    "arguments": {"conversation_id": "native-conv-42", "title": "Forked X", "cwd": self.repo_dir},
                },
            )
            self.assertFalse(fork_call["result"]["isError"])
            fork_id = fork_call["result"]["structuredContent"]["focus_session_id"]
            wait_until(lambda: host.registry.get_session(fork_id)["state"] == "idle")
            self.assertEqual(host.registry.get_session(fork_id)["context_mode"], "fork")

            proj_call = rpc_call(proc, 15, "tools/call", {"name": "app_list_projects", "arguments": {}})
            self.assertFalse(proj_call["result"]["isError"])
            proj_sc = proj_call["result"]["structuredContent"]
            self.assertEqual(proj_sc["projects"][0]["name"], "ProjX")
            self.assertEqual(proj_sc["default_cwd"], self.repo_dir)

            browse_call = rpc_call(
                proc,
                16,
                "tools/call",
                {"name": "app_browse_directory", "arguments": {"path": self.tmp.name}},
            )
            self.assertFalse(browse_call["result"]["isError"])
            entries = browse_call["result"]["structuredContent"]["entries"]
            repo_entry = next(e for e in entries if e["name"] == "repo")
            self.assertTrue(repo_entry["is_git"])

            prefs_call = rpc_call(
                proc,
                17,
                "tools/call",
                {"name": "app_save_prefs", "arguments": {"last_model": "gemini-4-hydrogen-low"}},
            )
            self.assertEqual(prefs_call["result"]["structuredContent"]["prefs"]["last_model"], "gemini-4-hydrogen-low")

            nat_call = rpc_call(
                proc,
                18,
                "tools/call",
                {"name": "app_list_native_sources", "arguments": {"query": "topic"}},
            )
            self.assertEqual(nat_call["result"]["structuredContent"]["native_conversations"][0]["id"], "native-conv-42")

            acp_call = rpc_call(proc, 19, "tools/call", {"name": "app_list_acp_sources", "arguments": {}})
            self.assertEqual(acp_call["result"]["structuredContent"]["acp_sessions"][0]["sessionId"], "acp-demo-1")

            wt_call = rpc_call(
                proc,
                20,
                "tools/call",
                {"name": "app_get_worktree_status", "arguments": {"session_id": prop_id}},
            )
            self.assertTrue(wt_call["result"]["structuredContent"]["is_git"])

            arch_call = rpc_call(
                proc,
                21,
                "tools/call",
                {"name": "app_archive_session", "arguments": {"session_id": fork_id, "archived": True}},
            )
            self.assertEqual(host.registry.get_session(fork_id)["state"], "archived")
            self.assertFalse(arch_call["result"]["isError"])

            log_file = os.path.join(self.state_dir, "mcp_server.log")
            self.assertTrue(os.path.exists(log_file))
            with open(log_file, "r", encoding="utf-8") as lf:
                log_txt = lf.read()
            self.assertIn("ls_available=False", log_txt)
            self.assertIn("open_sessions_panel", log_txt)
            self.assertIn("app_list_native_sources", log_txt)
            self.assertNotIn("name=app_get_snapshot ok", log_txt)
        finally:
            if proc.stdin:
                proc.stdin.close()
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
            proc.wait(timeout=5)
            host.shutdown()
            patcher.stop()

    def test_projects_dir_browser_prefs_and_archive_worktree(self) -> None:
        from agy_sessions.native_conversations import browse_directory, list_projects

        srv_dir = os.path.join(PKG_ROOT, "app-plugin", "server")
        sys.path.insert(0, srv_dir)
        from app_mcp_server import resolve_default_cwd, save_ui_prefs

        fake_proj = os.path.join(self.tmp.name, "projects")
        os.makedirs(fake_proj, exist_ok=True)
        with open(os.path.join(fake_proj, "p1.json"), "w", encoding="utf-8") as f:
            json.dump(
                {
                    "id": "p1",
                    "name": "Alpha",
                    "projectResources": {"resources": [{"gitFolder": {"folderUri": f"file://{self.repo_dir}"}}]},
                },
                f,
            )
        projs = list_projects(projects_dir=fake_proj)
        self.assertEqual(len(projs), 1)
        self.assertEqual(projs[0]["folders"], [self.repo_dir])

        # Fallback never uses arbitrary os.getcwd()
        with mock.patch("os.getcwd", return_value="/tmp"):
            resolved = resolve_default_cwd(self.state_dir, None, projects_dir=fake_proj)
        self.assertEqual(resolved, self.repo_dir)

        save_ui_prefs(self.state_dir, last_cwd=self.tmp.name)
        self.assertEqual(resolve_default_cwd(self.state_dir, None, projects_dir=fake_proj), self.tmp.name)

        os.makedirs(os.path.join(self.tmp.name, ".hidden-dir"), exist_ok=True)
        browse = browse_directory(self.tmp.name, include_hidden=False)
        names = [e["name"] for e in browse["entries"]]
        self.assertIn("repo", names)
        self.assertNotIn(".hidden-dir", names)

        host = SessionHost(
            db_path=self.db_path,
            worktree_root=self.wt_root,
            runtime_factory=lambda sess: FakeRuntime(sess["id"]),
            expose_mcp=False,
        )
        host.start_http_server()
        try:
            root = host.create_root_session(title="WT Check", cwd=self.repo_dir, prompt="hi")
            wait_until(lambda: host.registry.get_session(root["id"])["state"] == "idle")
            with open(os.path.join(self.repo_dir, "dirty.txt"), "w", encoding="utf-8") as df:
                df.write("untracked\n")
            wt_st = http_post(host.port, host.token, "/user/worktree_status", {"session_id": root["id"]})
            self.assertTrue(wt_st["is_git"])
            self.assertIn("dirty.txt", wt_st["status"])

            arch = http_post(host.port, host.token, "/user/archive", {"session_id": root["id"], "archived": True})
            self.assertEqual(arch["state"], "archived")
            unarch = http_post(host.port, host.token, "/user/archive", {"session_id": root["id"], "archived": False})
            self.assertEqual(unarch["state"], "idle")
        finally:
            host.shutdown()

    def test_native_conversations_summaries_db_and_project_filter(self) -> None:
        from agy_sessions.native_conversations import list_native_conversations

        fake_app = os.path.join(self.tmp.name, "sum-app")
        fake_proj = os.path.join(self.tmp.name, "sum-proj")
        os.makedirs(os.path.join(fake_app, "annotations"), exist_ok=True)
        os.makedirs(fake_proj, exist_ok=True)

        with open(os.path.join(fake_proj, "p-alpha.json"), "w", encoding="utf-8") as f:
            json.dump({"id": "proj-alpha", "name": "workspace-alpha", "projectResources": {"resources": [{"folderUri": f"file://{self.repo_dir}"}]}}, f)
        with open(os.path.join(fake_proj, "p-beta.json"), "w", encoding="utf-8") as f:
            json.dump({"id": "proj-beta", "name": "project-beta", "projectResources": {"resources": [{"folderUri": f"file://{self.repo_dir}"}]}}, f)

        db_path = os.path.join(fake_app, "conversation_summaries.db")
        conn = sqlite3.connect(db_path)
        try:
            conn.execute(
                """
                CREATE TABLE conversation_summaries (
                    conversation_id TEXT PRIMARY KEY,
                    title TEXT,
                    preview TEXT,
                    step_count INTEGER,
                    last_modified_time TEXT,
                    status TEXT,
                    source TEXT,
                    project_id TEXT,
                    parent_conversation_id TEXT,
                    nesting_depth INTEGER
                )
                """
            )
            rows = [
                ("conv-alpha-01", "Anti IDE Plugin", "summary 1", 883, "2026-12-01 15:21:00+00:00", "CASCADE_RUN_STATUS_IDLE", "", "proj-alpha", "", 0),
                ("conv-beta-01", "Old Raw Title", "beta preview", 90, "2026-12-01 14:00:00+00:00", "CASCADE_RUN_STATUS_IDLE", "", "proj-beta", "", 0),
                ("conv-arch-01", "Archived One", "", 10, "2026-12-01 16:00:00+00:00", "CASCADE_RUN_STATUS_IDLE", "", "proj-alpha", "", 0),
                ("conv-cli-01", "", "", 5, "2026-12-01 17:00:00+00:00", "CASCADE_RUN_STATUS_IDLE", "CORTEX_TRAJECTORY_SOURCE_CLI", "default-cli-project", "", 0),
                ("conv-child-01", "Subagent", "", 4, "2026-12-01 18:00:00+00:00", "CASCADE_RUN_STATUS_IDLE", "", "proj-alpha", "conv-alpha-01", 1),
            ]
            conn.executemany("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
            conn.commit()
        finally:
            conn.close()

        with open(os.path.join(fake_app, "annotations", "conv-beta-01.pbtxt"), "w", encoding="utf-8") as f:
            f.write('title:"Review-Beta \\344\\270\\255\\346\\226\\207"  last_user_view_time:{seconds:1}')
        with open(os.path.join(fake_app, "annotations", "conv-arch-01.pbtxt"), "w", encoding="utf-8") as f:
            f.write('title:"Archived One"  archived:true')

        all_items = list_native_conversations(
            limit=20,
            app_data_dir=fake_app,
            ls_address="",
            csrf_token="",
            projects_dir=fake_proj,
        )
        self.assertEqual([i["id"] for i in all_items], ["conv-alpha-01", "conv-beta-01"])
        self.assertEqual(all_items[0]["project_name"], "workspace-alpha")
        self.assertEqual(all_items[0]["step_count"], 883)
        self.assertEqual(all_items[1]["title"], "Review-Beta 中文")
        self.assertEqual(all_items[1]["source"], "summaries_db")

        alpha_only = list_native_conversations(
            limit=20,
            project_id="proj-alpha",
            app_data_dir=fake_app,
            ls_address="",
            csrf_token="",
            projects_dir=fake_proj,
        )
        self.assertEqual([i["id"] for i in alpha_only], ["conv-alpha-01"])

        q_items = list_native_conversations(
            limit=20,
            query="review-beta",
            app_data_dir=fake_app,
            ls_address="",
            csrf_token="",
            projects_dir=fake_proj,
        )
        self.assertEqual([i["id"] for i in q_items], ["conv-beta-01"])

    def test_parse_agy_models_and_cache(self) -> None:
        from agy_sessions.acp_runtime import list_available_models, parse_agy_models_output

        raw_out = (
            "\r⠋ Fetching available models...\r⠙ Fetching available models...\r"
            "gemini-4-neon-high\tGemini 4 Neon (High)\n"
            "gemini-4-hydrogen-low          Gemini 4 Hydrogen (Low)\n"
            "claude-opus-5-5-high           Claude Opus 5.5 (High)\n"
        )
        parsed = parse_agy_models_output(raw_out)
        self.assertEqual(len(parsed), 3)
        self.assertEqual(parsed[0]["group"], "Gemini 4 Neon")
        self.assertEqual(parsed[1]["group"], "Gemini 4 Hydrogen")
        self.assertEqual(parsed[2]["group"], "Claude Opus")

        cache_file = os.path.join(self.state_dir, "models_cache.json")
        with mock.patch("subprocess.run") as mock_run:
            mock_run.return_value = mock.Mock(returncode=0, stdout=raw_out, stderr="")
            models1 = list_available_models(cache_path=cache_file, ttl_seconds=3600)
            self.assertEqual(len(models1), 3)
            self.assertEqual(mock_run.call_count, 1)

            # Second call reads fresh cache without invoking `agy models`
            models2 = list_available_models(cache_path=cache_file, ttl_seconds=3600)
            self.assertEqual(len(models2), 3)
            self.assertEqual(mock_run.call_count, 1)

    def test_resolve_native_title_and_upgrade_external_root(self) -> None:
        import sqlite3
        from agy_sessions.native_conversations import resolve_native_conversation_title

        fake_app = os.path.join(self.tmp.name, "title-app")
        os.makedirs(fake_app, exist_ok=True)
        db_path = os.path.join(fake_app, "conversation_summaries.db")
        conn = sqlite3.connect(db_path)
        conn.execute(
            "CREATE TABLE conversation_summaries ("
            "conversation_id TEXT PRIMARY KEY, title TEXT, preview TEXT, "
            "step_count INTEGER, last_modified_time TEXT, status TEXT, "
            "project_id TEXT, parent_conversation_id TEXT, nesting_depth INTEGER, source TEXT)"
        )
        conn.execute(
            "INSERT INTO conversation_summaries VALUES "
            "('2209cf26-1970-4b29-8712-2576cc344e3c', 'Sample Project Discussion', '', 2880, "
            "'2026-12-01 14:16:00+00:00', 'CASCADE_RUN_STATUS_IDLE', 'proj-beta', '', 0, 'CORTEX_TRAJECTORY_SOURCE_DESKTOP')"
        )
        conn.commit()
        conn.close()

        self.assertEqual(
            resolve_native_conversation_title("2209cf26-1970-4b29-8712-2576cc344e3c", app_data_dir=fake_app),
            "Sample Project Discussion",
        )

        host = SessionHost(
            db_path=self.db_path,
            worktree_root=self.wt_root,
            runtime_factory=lambda sess: FakeRuntime(sess["id"]),
            expose_mcp=False,
        )
        try:
            ext = host.ensure_external_root(
                title="Antigravity App",
                cwd=self.repo_dir,
                conversation_id="2209cf26-1970-4b29-8712-2576cc344e3c",
                native_app_data_dir=fake_app,
            )
            self.assertEqual(ext["title"], "Sample Project Discussion")
        finally:
            host.shutdown()

    def test_send_message_infers_parent_without_orphan_root(self) -> None:
        host = SessionHost(
            db_path=self.db_path,
            worktree_root=self.wt_root,
            runtime_factory=lambda sess: FakeRuntime(sess["id"]),
            expose_mcp=False,
        )
        port = host.start_http_server()
        with open(os.path.join(self.state_dir, "host.json"), "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "port": port, "token": host.token, "db": self.db_path}, f)

        server_py = os.path.join(PKG_ROOT, "app-plugin", "server", "app_mcp_server.py")
        app_html = os.path.join(PKG_ROOT, "app-plugin", "ui", "dist", "app.html")
        env = dict(os.environ)
        env["ANTIGRAVITY_CONVERSATION_ID"] = ""
        proc = subprocess.Popen(
            [sys.executable, server_py, "--state-dir", self.state_dir, "--repo-path", PKG_ROOT, "--app-html", app_html],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        try:
            rpc_call(proc, 1, "initialize", {"protocolVersion": "2024-11-05"})
            start_call = rpc_call(
                proc,
                2,
                "tools/call",
                {
                    "name": "start_session",
                    "arguments": {
                        "title": "Grouped Child",
                        "initiation": "user_asked",
                        "isolation": "shared",
                        "cwd": self.repo_dir,
                        "prompt": "turn 1",
                        "conversation_id": "conv-grouped-99",
                    },
                },
            )
            self.assertFalse(start_call["result"]["isError"])
            self.assertEqual(
                start_call["result"]["structuredContent"].get("active_conversation_id"),
                "conv-grouped-99",
            )
            child_id = start_call["result"]["structuredContent"]["created"]["session_id"]
            wait_until(lambda: host.registry.get_session(child_id)["state"] == "idle")

            # Send follow-up without caller_id or conversation_id: should infer target's parent_id
            send_call = rpc_call(
                proc,
                3,
                "tools/call",
                {"name": "send_message", "arguments": {"to": child_id, "message": "turn 2 follow-up"}},
            )
            self.assertFalse(send_call["result"]["isError"])
            wait_until(
                lambda: host.registry.get_session(child_id)["current_turn_id"] == 2
                and host.registry.get_session(child_id)["state"] == "idle"
            )
            all_sessions = host.registry.list_sessions()
            self.assertFalse(any(s.get("acp_session_id") == "external" for s in all_sessions))
        finally:
            if proc.stdin:
                proc.stdin.close()
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
            proc.wait(timeout=5)
            host.shutdown()

    def test_register_native_child_wrap_up_and_native_transcript(self) -> None:
        fake_app = os.path.join(self.tmp.name, "native-child-app")
        child_logs = os.path.join(fake_app, "brain", "conv-child-77", ".system_generated", "logs")
        os.makedirs(child_logs, exist_ok=True)
        with open(os.path.join(child_logs, "transcript.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "USER_INPUT", "content": "Native child instruction"}) + "\n")
            f.write(json.dumps({"type": "PLANNER_RESPONSE", "content": "Working on Phase 1 in left sidebar."}) + "\n")

        db_path = os.path.join(fake_app, "conversation_summaries.db")
        conn = sqlite3.connect(db_path)
        conn.execute(
            "CREATE TABLE conversation_summaries ("
            "conversation_id TEXT PRIMARY KEY, title TEXT, preview TEXT, "
            "step_count INTEGER, last_modified_time TEXT, status TEXT, "
            "project_id TEXT, parent_conversation_id TEXT, nesting_depth INTEGER, source TEXT)"
        )
        conn.execute(
            "INSERT INTO conversation_summaries VALUES "
            "('conv-parent-77', 'Main Thesis Coord', '', 10, '2026-12-02 08:00:00+00:00', "
            "'CASCADE_RUN_STATUS_IDLE', 'p1', '', 0, 'CORTEX_TRAJECTORY_SOURCE_DESKTOP')"
        )
        conn.execute(
            "INSERT INTO conversation_summaries VALUES "
            "('conv-child-77', 'Native Child UI', '', 3, '2026-12-02 08:01:00+00:00', "
            "'CASCADE_RUN_STATUS_RUNNING', 'p1', '', 0, 'CORTEX_TRAJECTORY_SOURCE_DESKTOP')"
        )
        conn.commit()
        conn.close()

        patcher = mock.patch.dict(
            os.environ,
            {
                "ANTIGRAVITY_APP_DATA_DIR": fake_app,
                "ANTIGRAVITY_CONVERSATION_ID": "",
            },
        )
        patcher.start()
        host = SessionHost(
            db_path=self.db_path,
            worktree_root=self.wt_root,
            runtime_factory=lambda sess: FakeRuntime(sess["id"]),
            expose_mcp=False,
        )
        port = host.start_http_server()
        with open(os.path.join(self.state_dir, "host.json"), "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "port": port, "token": host.token, "db": self.db_path}, f)

        server_py = os.path.join(PKG_ROOT, "app-plugin", "server", "app_mcp_server.py")
        app_html = os.path.join(PKG_ROOT, "app-plugin", "ui", "dist", "app.html")
        proc = subprocess.Popen(
            [sys.executable, server_py, "--state-dir", self.state_dir, "--repo-path", PKG_ROOT, "--app-html", app_html],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            reg_child = http_post(
                host.port,
                host.token,
                "/user/register_native_child",
                {
                    "parent_conversation_id": "conv-parent-77",
                    "child_conversation_id": "conv-child-77",
                    "title": "Native Child UI",
                    "cwd": self.repo_dir,
                    "worktree": {"path": self.repo_dir, "branch": "feat/native-child", "base": "main"},
                },
            )
            child_id = reg_child["id"]
            self.assertEqual(reg_child["acp_session_id"], "external:conv-child-77")
            self.assertEqual(reg_child["state"], "running")

            rpc_call(proc, 1, "initialize", {"protocolVersion": "2024-11-05"})
            panel_call = rpc_call(
                proc,
                2,
                "tools/call",
                {"name": "open_sessions_panel", "arguments": {"conversation_id": "conv-parent-77"}},
            )
            sc = panel_call["result"]["structuredContent"]
            self.assertEqual(sc["active_conversation_id"], "conv-parent-77")
            child_snap = next(s for s in sc["sessions"] if s["id"] == child_id)
            self.assertEqual(child_snap["native_run_state"], "RUNNING")
            self.assertEqual(child_snap["state"], "running")

            # Read-only transcript fallback for registered native child
            tx_call = rpc_call(proc, 3, "tools/call", {"name": "app_get_transcript", "arguments": {"session_id": child_id}})
            tx_events = tx_call["result"]["structuredContent"]["events"]
            self.assertEqual(len(tx_events), 2)
            self.assertIn("Working on Phase 1", tx_events[1]["text"])

            # Child wraps up with conversation_id -> resolves to child_id and notifies parent
            wrap_call = rpc_call(
                proc,
                4,
                "tools/call",
                {
                    "name": "wrap_up",
                    "arguments": {
                        "conversation_id": "conv-child-77",
                        "recap": "Native sidebar child completed",
                        "actions": ["Committed feat/native-child"],
                    },
                },
            )
            self.assertFalse(wrap_call["result"]["isError"])
            notifs = host.registry.list_pending_notifications(reg_child["parent_id"])
            self.assertEqual(len(notifs), 1)
            self.assertEqual(notifs[0]["child_id"], child_id)
            self.assertIn("Native sidebar child completed", notifs[0]["report"])
        finally:
            if proc.stdin:
                proc.stdin.close()
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
            proc.wait(timeout=5)
            host.shutdown()
            patcher.stop()

    def test_cli_spawn_native_child_with_mock_conversation_service(self) -> None:
        from agy_sessions import cli

        host = SessionHost(
            db_path=self.db_path,
            worktree_root=self.wt_root,
            runtime_factory=lambda sess: FakeRuntime(sess["id"]),
            expose_mcp=False,
        )
        port = host.start_http_server()
        with open(os.path.join(self.state_dir, "host.json"), "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "port": port, "token": host.token, "db": self.db_path}, f)

        captured: dict[str, Any] = {}

        def fake_create_conv(**kwargs: Any) -> dict[str, Any]:
            captured.update(kwargs)
            return {"id": "conv-created-88", "title": kwargs["title"]}

        try:
            with mock.patch("agy_sessions.cli.create_native_conversation", side_effect=fake_create_conv):
                rc = cli.main(
                    [
                        "--state-dir",
                        self.state_dir,
                        "spawn-native-child",
                        "--title",
                        "Sidebar Child",
                        "--cwd",
                        self.repo_dir,
                        "--parent-conversation-id",
                        "conv-root-88",
                        "--project-id",
                        "proj-88",
                        "--prompt",
                        "Implement module X",
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertEqual(captured["project_id"], "proj-88")
            self.assertIn("wrap_up", captured["prompt"])
            self.assertIn("Implement module X", captured["prompt"])
            child_sess = host.registry.find_by_acp_session_id("external:conv-created-88")
            self.assertIsNotNone(child_sess)
            self.assertTrue(os.path.isdir(child_sess["cwd"]))
            self.assertEqual(child_sess["worktree"]["branch"], f"agy/{os.path.basename(child_sess['cwd'])}")
        finally:
            host.shutdown()

    def test_restart_host_blocks_active_and_allows_force_and_cli_parse(self) -> None:
        import importlib.util
        from agy_sessions import cli

        server_py = os.path.join(PKG_ROOT, "app-plugin", "server", "app_mcp_server.py")
        spec = importlib.util.spec_from_file_location("app_mcp_server_test", server_py)
        assert spec is not None and spec.loader is not None
        app_mcp_server = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(app_mcp_server)

        tools = app_mcp_server.build_tools()
        restart_tool = [t for t in tools if t["name"] == "app_restart_host"]
        self.assertEqual(len(restart_tool), 1)
        self.assertEqual(restart_tool[0]["_meta"], app_mcp_server.APP_ONLY_META)

        parsed = cli.build_parser().parse_args(["restart", "--force"])
        self.assertEqual(parsed.command, "restart")
        self.assertTrue(parsed.force)

        with open(os.path.join(self.state_dir, "host.json"), "w", encoding="utf-8") as f:
            json.dump({"pid": 999999, "port": 18888, "token": "tok-1"}, f)

        snap_active = {
            "online": True,
            "host": {"pid": 999999, "port": 18888},
            "sessions": [
                {"id": "ses_run1", "state": "running", "acp_session_id": "acp-1"},
                {"id": "ses_ext1", "state": "running", "acp_session_id": "external:conv-1"},
            ],
            "pending_permissions": [],
            "pending_notifications": [],
        }
        snap_idle = {
            **snap_active,
            "host": {"pid": 888888, "port": 18889},
            "sessions": [{"id": "ses_run1", "state": "idle", "acp_session_id": "acp-1"}],
        }

        with mock.patch.object(app_mcp_server, "try_get_snapshot", return_value=snap_active), \
             mock.patch("os.kill") as mock_kill, \
             mock.patch.object(app_mcp_server, "_spawn_host_locked") as mock_spawn:
            blocked = app_mcp_server.restart_host(self.state_dir, self.repo_dir, force=False)
            self.assertFalse(blocked["restarted"])
            self.assertTrue(blocked["blocked"])
            self.assertEqual(blocked["active_count"], 1)
            mock_kill.assert_not_called()
            mock_spawn.assert_not_called()

        with mock.patch.object(app_mcp_server, "try_get_snapshot", side_effect=[snap_active, snap_idle]), \
             mock.patch("os.kill", side_effect=[None, ProcessLookupError()]) as mock_kill, \
             mock.patch.object(app_mcp_server, "_spawn_host_locked", return_value={"pid": 888888, "port": 18889}) as mock_spawn:
            forced = app_mcp_server.restart_host(self.state_dir, self.repo_dir, force=True)
            self.assertTrue(forced["restarted"])
            self.assertFalse(forced["blocked"])
            self.assertEqual(forced["old_pid"], 999999)
            self.assertEqual(forced["host"]["pid"], 888888)
            mock_kill.assert_any_call(999999, app_mcp_server.signal.SIGTERM)
            mock_spawn.assert_called_once()

    def test_session_resource_read_returns_quoted_markdown(self) -> None:
        import importlib.util

        host = SessionHost(
            db_path=self.db_path,
            worktree_root=self.wt_root,
            runtime_factory=lambda sess: FakeRuntime(sess["id"]),
            expose_mcp=False,
        )
        port = host.start_http_server()
        with open(os.path.join(self.state_dir, "host.json"), "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "port": port, "token": host.token, "db": self.db_path}, f)

        try:
            root = host.create_root_session(title="Root Ref", cwd=self.repo_dir, prompt="ready")
            wait_until(lambda: host.registry.get_session(root["id"])["state"] == "idle")
            child = host.call_tool(
                root["id"],
                "start_session",
                {"title": "Ref Target", "initiation": "user_asked", "isolation": "worktree", "prompt": "do task"},
            )
            child_id = child["session_id"]
            wait_until(lambda: host.registry.get_session(child_id)["state"] == "idle")

            server_py = os.path.join(PKG_ROOT, "app-plugin", "server", "app_mcp_server.py")
            spec = importlib.util.spec_from_file_location("app_mcp_server_res_test", server_py)
            assert spec is not None and spec.loader is not None
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)

            app_html = os.path.join(PKG_ROOT, "app-plugin", "ui", "dist", "app.html")
            srv = mod.AppMcpServer(state_dir=self.state_dir, repo_path=PKG_ROOT, app_html_path=app_html)
            resp = srv.handle_request({"jsonrpc": "2.0", "id": 9, "method": "resources/read", "params": {"uri": f"session://{child_id}"}})
            assert resp is not None
            contents = resp["result"]["contents"]
            self.assertEqual(contents[0]["uri"], f"session://{child_id}")
            self.assertEqual(contents[0]["mimeType"], "text/markdown")
            text = contents[0]["text"]
            self.assertIn(child_id, text)
            self.assertIn("Ref Target", text)
            self.assertIn(f'<quoted-session id="{child_id}" kind="resource">', text)
        finally:
            host.shutdown()


class MultiHostAndWslBridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="agy_multihost_test_")
        self.state_dir = os.path.join(self.tmp, "state")
        os.makedirs(self.state_dir, exist_ok=True)
        self.repo_dir = os.path.join(self.tmp, "repo")
        os.makedirs(self.repo_dir, exist_ok=True)

    def tearDown(self) -> None:
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    @staticmethod
    def _load_module(name: str, rel_path: str) -> Any:
        import importlib.util

        path = os.path.join(PKG_ROOT, rel_path)
        spec = importlib.util.spec_from_file_location(name, path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_load_remotes_and_mocked_snapshot_fetch(self) -> None:
        from agy_sessions import remote_bridge

        cfg_path = remote_bridge.remotes_config_path(self.state_dir)
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "remotes": [
                        {"id": "local", "ssh_target": "ignored-local"},
                        {"id": "disabled", "ssh_target": "host-d", "enabled": False},
                        {"id": "gpu-1", "label": "GPU Box", "ssh_target": "gpu-box-ssh", "state_dir": "~/.agy-sessions"},
                    ]
                },
                f,
            )

        remotes = remote_bridge.load_remotes(self.state_dir)
        self.assertEqual(len(remotes), 1)
        self.assertEqual(remotes[0]["id"], "gpu-1")
        self.assertEqual(remotes[0]["label"], "GPU Box")
        self.assertEqual(remotes[0]["ssh_target"], "gpu-box-ssh")

        fake_stdout = json.dumps(
            {
                "ok": True,
                "result": {
                    "host": {"pid": 42, "port": 19999},
                    "sessions": [{"id": "ses_rem1", "title": "Remote Task"}],
                    "pending_permissions": [],
                    "pending_notifications": [],
                },
            }
        )
        completed = subprocess.CompletedProcess(args=["ssh"], returncode=0, stdout=fake_stdout, stderr="")
        with mock.patch("agy_sessions.remote_bridge.subprocess.run", return_value=completed) as m_run:
            snaps = remote_bridge.fetch_remote_snapshots(remotes, timeout=3.0)
        self.assertEqual(len(snaps), 1)
        self.assertTrue(snaps[0]["online"])
        self.assertEqual(snaps[0]["id"], "gpu-1")
        self.assertEqual(snaps[0]["sessions"][0]["id"], "ses_rem1")
        self.assertIn("gpu-box-ssh", m_run.call_args[0][0])

        ssh_cmd = remote_bridge._build_ssh_command(remotes[0])
        self.assertTrue(all("\n" not in arg for arg in ssh_cmd))
        self.assertIn("base64.b64decode", ssh_cmd[-1])
        self.assertIn("ProxyHandler({})", remote_bridge._REMOTE_PROXY_PY)

    def test_aggregated_snapshot_and_remote_tool_routing(self) -> None:
        from agy_sessions import remote_bridge

        with open(remote_bridge.remotes_config_path(self.state_dir), "w", encoding="utf-8") as f:
            json.dump({"remotes": [{"id": "gpu-1", "label": "GPU Box", "ssh_target": "gpu-box"}]}, f)

        mod = self._load_module("app_mcp_server_mh_test", os.path.join("app-plugin", "server", "app_mcp_server.py"))
        local_snap = {
            "host": {"pid": 111, "port": 18881},
            "sessions": [{"id": "ses_loc1", "title": "Local Task"}],
            "pending_permissions": [],
            "pending_notifications": [{"id": "n_loc", "parent_id": "ses_loc1", "report": "ok"}],
        }
        remote_snaps = [
            {
                "id": "gpu-1",
                "label": "GPU Box",
                "online": True,
                "is_remote": True,
                "error": None,
                "host": {"pid": 222, "port": 18882},
                "sessions": [{"id": "ses_rem1", "title": "Remote Task"}],
                "pending_permissions": [{"id": "perm_r", "session_id": "ses_rem1"}],
                "pending_notifications": [{"id": "n_rem", "parent_id": "ses_rem1", "report": "done"}],
            }
        ]
        with mock.patch.object(mod, "try_get_snapshot", return_value=local_snap), \
             mock.patch("agy_sessions.remote_bridge.fetch_remote_snapshots", return_value=remote_snaps):
            agg = mod.try_get_aggregated_snapshot(self.state_dir)

        self.assertEqual(len(agg["hosts"]), 2)
        self.assertEqual([s["host_id"] for s in agg["sessions"]], ["local", "gpu-1"])
        self.assertEqual([s["is_remote"] for s in agg["sessions"]], [False, True])
        self.assertEqual(agg["pending_permissions"][0]["host_id"], "gpu-1")
        self.assertEqual([n["host_id"] for n in agg["pending_notifications"]], ["local", "gpu-1"])

        app_html = os.path.join(PKG_ROOT, "app-plugin", "ui", "dist", "app.html")
        srv = mod.AppMcpServer(state_dir=self.state_dir, repo_path=PKG_ROOT, app_html_path=app_html)
        with mock.patch("agy_sessions.remote_bridge.post_remote_host", return_value={"events": [{"id": 1, "text": "hi"}], "next_cursor": None}) as m_post:
            res = srv._handle_tool_call("app_get_transcript", {"session_id": "ses_rem1", "host_id": "gpu-1", "limit": 50})
        self.assertEqual(res["structuredContent"]["events"][0]["text"], "hi")
        self.assertEqual(m_post.call_args[0][0]["id"], "gpu-1")
        self.assertEqual(m_post.call_args[0][1], "/user/transcript")

        with mock.patch("agy_sessions.remote_bridge.post_remote_host", return_value={"queued": False}) as m_send, \
             mock.patch.object(mod, "try_get_aggregated_snapshot", return_value=agg):
            res_send = srv._handle_tool_call("app_send_message", {"session_id": "ses_rem1", "host_id": "gpu-1", "message": "hello"})
        self.assertIn('"queued": false', res_send["content"][0]["text"])
        self.assertEqual(m_send.call_args[0][1], "/user/send")
        self.assertEqual(m_send.call_args[0][2]["message"], "hello")

    def test_build_wsl_mcp_config(self) -> None:
        inst = self._load_module("install_plugin_wsl_test", os.path.join("app-plugin", "install_plugin.py"))
        cfg = inst.build_wsl_mcp_config("/home/dev/agy-nested-sessions", state_dir="~/.agy-sessions", distro="Ubuntu-22.04")
        srv = cfg["mcpServers"]["nested_sessions"]
        self.assertEqual(srv["command"], "wsl.exe")
        self.assertIn("-d", srv["args"])
        self.assertIn("Ubuntu-22.04", srv["args"])
        self.assertIn("--repo-path", srv["args"])
        self.assertIn("/home/dev/agy-nested-sessions", srv["args"])
        self.assertIn("--state-dir", srv["args"])
        self.assertIn("~/.agy-sessions", srv["args"])

        default_cfg = inst.build_wsl_mcp_config("/home/dev/agy-nested-sessions")
        default_args = default_cfg["mcpServers"]["nested_sessions"]["args"]
        self.assertNotIn("-d", default_args)

    def test_max_concurrent_children_default_and_precedence(self) -> None:
        from agy_sessions import cli
        from agy_sessions.registry import MAX_CONCURRENT_CHILDREN, resolve_max_concurrent_children

        self.assertEqual(MAX_CONCURRENT_CHILDREN, 8)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGY_MAX_CONCURRENT_CHILDREN", None)
            self.assertEqual(resolve_max_concurrent_children(None, self.state_dir), 8)

            cfg_path = os.path.join(self.state_dir, "config.json")
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump({"max_concurrent_children": 10}, f)
            self.assertEqual(resolve_max_concurrent_children(None, self.state_dir), 10)

            with mock.patch.dict(os.environ, {"AGY_MAX_CONCURRENT_CHILDREN": "12"}):
                self.assertEqual(resolve_max_concurrent_children(None, self.state_dir), 12)
                self.assertEqual(resolve_max_concurrent_children(16, self.state_dir), 16)

        with self.assertRaises(ValueError):
            resolve_max_concurrent_children(0, self.state_dir)

        parsed = cli.build_parser().parse_args(["host", "--max-concurrent-children", "12"])
        self.assertEqual(parsed.max_concurrent_children, 12)

    def test_inline_card_resource_and_start_session_binding(self) -> None:
        mod = self._load_module("app_mcp_server_card_test", os.path.join("app-plugin", "server", "app_mcp_server.py"))
        app_html = os.path.join(PKG_ROOT, "app-plugin", "ui", "dist", "app.html")
        srv = mod.AppMcpServer(state_dir=self.state_dir, repo_path=PKG_ROOT, app_html_path=app_html)

        tools_resp = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
        assert tools_resp is not None
        tools_by_name = {t["name"]: t for t in tools_resp["result"]["tools"]}
        self.assertEqual(tools_by_name["start_session"]["_meta"]["ui"]["resourceUri"], mod.CARD_URI)
        self.assertEqual(tools_by_name["open_sessions_panel"]["_meta"]["ui"]["resourceUri"], mod.APP_URI)

        res_list = srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "resources/list", "params": {}})
        assert res_list is not None
        uris = [r["uri"] for r in res_list["result"]["resources"]]
        self.assertIn(mod.APP_URI, uris)
        self.assertIn(mod.CARD_URI, uris)

        card_read = srv.handle_request({"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": mod.CARD_URI}})
        assert card_read is not None
        content = card_read["result"]["contents"][0]
        self.assertEqual(content["uri"], mod.CARD_URI)
        self.assertEqual(content["_meta"]["com.google.antigravity/ui"]["scrollable"], False)
        self.assertIn("inline-card", content["text"])

    def test_worker_idle_hibernation_and_resume_on_next_message(self) -> None:
        from agy_sessions import cli
        from agy_sessions.registry import DEFAULT_WORKER_IDLE_TTL_SECONDS, resolve_worker_idle_ttl_seconds

        self.assertEqual(DEFAULT_WORKER_IDLE_TTL_SECONDS, 1800.0)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGY_WORKER_IDLE_TTL_SECONDS", None)
            self.assertEqual(resolve_worker_idle_ttl_seconds(None, self.state_dir), 1800.0)
            with open(os.path.join(self.state_dir, "config.json"), "w", encoding="utf-8") as f:
                json.dump({"worker_idle_ttl_seconds": 600}, f)
            self.assertEqual(resolve_worker_idle_ttl_seconds(None, self.state_dir), 600.0)
            with mock.patch.dict(os.environ, {"AGY_WORKER_IDLE_TTL_SECONDS": "0"}):
                self.assertEqual(resolve_worker_idle_ttl_seconds(None, self.state_dir), 0.0)
                self.assertEqual(resolve_worker_idle_ttl_seconds(90, self.state_dir), 90.0)

        with self.assertRaises(ValueError):
            resolve_worker_idle_ttl_seconds(-1, self.state_dir)

        parsed = cli.build_parser().parse_args(["host", "--worker-idle-ttl", "300"])
        self.assertEqual(parsed.worker_idle_ttl, 300.0)

        created_runtimes: list[FakeRuntime] = []

        def rt_factory(sess: dict[str, Any]) -> FakeRuntime:
            rt = FakeRuntime(sess["id"])
            created_runtimes.append(rt)
            return rt

        host = SessionHost(
            db_path=os.path.join(self.state_dir, "hibernate.db"),
            worktree_root=os.path.join(self.state_dir, "wt"),
            runtime_factory=rt_factory,
            expose_mcp=False,
            worker_idle_ttl_seconds=0.15,
        )
        try:
            root = host.create_root_session(title="Hibernate Test", cwd=self.repo_dir, prompt="first turn")
            sid = root["id"]
            wait_until(lambda: host.registry.get_session(sid)["state"] == "idle", timeout=5.0)
            self.assertEqual(len(created_runtimes), 1)
            first_acp_sid = host.registry.get_session(sid)["acp_session_id"]

            # Wait for idle TTL hibernation to close the runtime
            wait_until(lambda: created_runtimes[0].closed, timeout=5.0)

            # Follow-up message must respawn a new runtime using session/resume
            host.send_user_message(sid, "second turn")
            wait_until(lambda: len(created_runtimes) == 2 and len(created_runtimes[1].prompts) == 1, timeout=5.0)
            wait_until(lambda: host.registry.get_session(sid)["state"] == "idle", timeout=5.0)
            self.assertEqual(created_runtimes[1].resumed_from, first_acp_sid)
        finally:
            host.shutdown()

    def test_model_archive_session_tool_and_running_guard(self) -> None:
        created_runtimes: list[FakeRuntime] = []

        def rt_factory(sess: dict[str, Any]) -> FakeRuntime:
            rt = FakeRuntime(sess["id"])
            created_runtimes.append(rt)
            return rt

        host = SessionHost(
            db_path=os.path.join(self.state_dir, "archive_tool.db"),
            worktree_root=os.path.join(self.state_dir, "wt"),
            runtime_factory=rt_factory,
            expose_mcp=False,
        )
        try:
            root = host.create_root_session(title="Coord Root", cwd=self.repo_dir, prompt="ready")
            wait_until(lambda: host.registry.get_session(root["id"])["state"] == "idle", timeout=5.0)
            child = host.call_tool(
                root["id"],
                "start_session",
                {"title": "Merged Worker", "initiation": "user_asked", "isolation": "shared", "prompt": "done"},
            )
            cid = child["session_id"]
            wait_until(lambda: host.registry.get_session(cid)["state"] == "idle", timeout=5.0)

            # Cannot archive self
            with self.assertRaises(RegistryError):
                host.call_tool(root["id"], "archive_session", {"id": root["id"]})

            # Cannot archive a running session
            host.registry.update_session(cid, state="running")
            with self.assertRaises(RegistryError):
                host.call_tool(root["id"], "archive_session", {"id": cid})

            # Idle session archives cleanly and hibernates its runtime
            host.registry.update_session(cid, state="idle")
            res = host.call_tool(root["id"], "archive_session", {"id": cid, "reason": "merged into main"})
            self.assertTrue(res["archived"])
            self.assertEqual(res["state"], "archived")
            child_rt = [rt for rt in created_runtimes if rt.session_id == cid][0]
            self.assertTrue(child_rt.closed)

            # Restore works
            restored = host.call_tool(root["id"], "archive_session", {"id": cid, "archived": False})
            self.assertFalse(restored["archived"])
            self.assertEqual(restored["state"], "idle")

            # Exposed in MCP tools/list
            mod = self._load_module("app_mcp_server_arch_test", os.path.join("app-plugin", "server", "app_mcp_server.py"))
            app_html = os.path.join(PKG_ROOT, "app-plugin", "ui", "dist", "app.html")
            srv = mod.AppMcpServer(state_dir=self.state_dir, repo_path=PKG_ROOT, app_html_path=app_html)
            tools_resp = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
            assert tools_resp is not None
            names = {t["name"] for t in tools_resp["result"]["tools"]}
            self.assertIn("archive_session", names)

            # Read-only / management tools from a brand-new conversation must NOT create empty external roots
            port = host.start_http_server()
            with open(os.path.join(self.state_dir, "host.json"), "w", encoding="utf-8") as f:
                json.dump({"pid": os.getpid(), "port": port, "token": host.token, "db": os.path.join(self.state_dir, "archive_tool.db")}, f)
            before_ids = {s["id"] for s in host.registry.list_sessions()}
            with mock.patch.dict(os.environ, {"ANTIGRAVITY_CONVERSATION_ID": "conv-readonly-probe-999"}):
                srv._handle_tool_call("list_sessions", {"linked": False})
                srv._handle_tool_call("get_session", {"id": cid})
                srv._handle_tool_call("read_transcript", {"id": cid})
                srv._handle_tool_call("archive_session", {"id": cid, "archived": True})
            after_ids = {s["id"] for s in host.registry.list_sessions()}
            self.assertEqual(before_ids, after_ids)

            # Explicit conversation_id on one window must NOT leak to another window's open_sessions_panel({}) or app_get_snapshot
            explicit_panel = srv._handle_tool_call("open_sessions_panel", {"conversation_id": "conv-active-123"})
            self.assertEqual(explicit_panel["structuredContent"].get("active_conversation_id"), "conv-active-123")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("ANTIGRAVITY_CONVERSATION_ID", None)
                panel_empty = srv._handle_tool_call("open_sessions_panel", {})
                snap_res = srv._handle_tool_call("app_get_snapshot", {})
            self.assertIsNone(panel_empty["structuredContent"].get("active_conversation_id"))
            self.assertIsNone(snap_res["structuredContent"].get("active_conversation_id"))
        finally:
            host.shutdown()

    def test_start_session_per_session_turn_idle_timeout(self) -> None:
        observed_idle_timeouts: list[float | None] = []

        class TimeoutSpyRuntime(FakeRuntime):
            accepts_idle_timeout = True

            def send_prompt(self, text: str, timeout: float = 180.0, *, idle_timeout: float | None = None) -> dict[str, Any]:
                observed_idle_timeouts.append(idle_timeout)
                return super().send_prompt(text, timeout=timeout)

        # Verify schema migration on a legacy DB missing turn_idle_timeout_seconds
        legacy_db = os.path.join(self.state_dir, "legacy_timeout.db")
        conn = sqlite3.connect(legacy_db)
        conn.execute(
            """
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                acp_session_id TEXT NOT NULL DEFAULT '',
                name TEXT NOT NULL,
                title TEXT NOT NULL,
                parent_id TEXT,
                depth INTEGER NOT NULL DEFAULT 0,
                state TEXT NOT NULL,
                cwd TEXT NOT NULL,
                worktree_json TEXT,
                context_mode TEXT NOT NULL DEFAULT 'fresh',
                initiation TEXT NOT NULL DEFAULT 'user_asked',
                model TEXT,
                pending_prompt TEXT NOT NULL DEFAULT '',
                last_report TEXT,
                forked_by_user INTEGER NOT NULL DEFAULT 0,
                auto_wake_count INTEGER NOT NULL DEFAULT 0,
                current_turn_id INTEGER NOT NULL DEFAULT 0,
                proposal_turn_id INTEGER NOT NULL DEFAULT 0,
                proposal_expires_at REAL,
                user_choice TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.commit()
        conn.close()

        host = SessionHost(
            db_path=legacy_db,
            worktree_root=os.path.join(self.state_dir, "wt"),
            runtime_factory=lambda sess: TimeoutSpyRuntime(sess["id"]),
            expose_mcp=False,
        )
        try:
            root = host.create_root_session(title="Sim Coord", cwd=self.repo_dir, prompt="ready")
            wait_until(lambda: host.registry.get_session(root["id"])["state"] == "idle", timeout=5.0)
            child = host.call_tool(
                root["id"],
                "start_session",
                {
                    "title": "Long Spectre Sim",
                    "initiation": "user_asked",
                    "isolation": "shared",
                    "prompt": "run sim",
                    "turn_idle_timeout_seconds": 2400,
                },
            )
            cid = child["session_id"]
            wait_until(lambda: host.registry.get_session(cid)["state"] == "idle", timeout=5.0)
            sess_row = host.registry.get_session(cid)
            assert sess_row is not None
            self.assertEqual(sess_row["turn_idle_timeout_seconds"], 2400.0)
            self.assertIn(2400.0, observed_idle_timeouts)

            with self.assertRaises(RegistryError):
                host.call_tool(
                    root["id"],
                    "start_session",
                    {
                        "title": "Bad Timeout",
                        "initiation": "user_asked",
                        "isolation": "shared",
                        "prompt": "x",
                        "turn_idle_timeout_seconds": 0,
                    },
                )

            mod = self._load_module("app_mcp_server_to_test", os.path.join("app-plugin", "server", "app_mcp_server.py"))
            app_html = os.path.join(PKG_ROOT, "app-plugin", "ui", "dist", "app.html")
            srv = mod.AppMcpServer(state_dir=self.state_dir, repo_path=PKG_ROOT, app_html_path=app_html)
            tools_resp = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
            assert tools_resp is not None
            start_tool = [t for t in tools_resp["result"]["tools"] if t["name"] == "start_session"][0]
            self.assertIn("turn_idle_timeout_seconds", start_tool["inputSchema"]["properties"])

            # Managed ACP child calling wrap_up via global app_mcp_server resolves to itself, not an external ghost root
            port = host.start_http_server()
            with open(os.path.join(self.state_dir, "host.json"), "w", encoding="utf-8") as f:
                json.dump({"pid": os.getpid(), "port": port, "token": host.token, "db": legacy_db}, f)
            child_acp_sid = sess_row["acp_session_id"]
            before_ids = {s["id"] for s in host.registry.list_sessions()}
            with mock.patch.dict(os.environ, {"ANTIGRAVITY_CONVERSATION_ID": child_acp_sid}):
                wrap_res = srv._handle_tool_call("wrap_up", {"recap": "sim done via global plugin"})
            self.assertFalse(wrap_res["isError"])
            after_ids = {s["id"] for s in host.registry.list_sessions()}
            self.assertEqual(before_ids, after_ids)
            rep = host.registry.get_turn_report(cid, host.registry.get_session(cid)["current_turn_id"])
            self.assertIsNotNone(rep)
            self.assertEqual(rep["recap"], "sim done via global plugin")

            # Reparent child under a second root, migrating pending notifications
            root2 = host.create_root_session(title="Target Root", cwd=self.repo_dir, prompt="ready2")
            wait_until(lambda: host.registry.get_session(root2["id"])["state"] == "idle", timeout=5.0)
            host.registry.create_notification(parent_id=root["id"], child_id=cid, turn_id=1, report="pending move")
            moved = srv._handle_tool_call(
                "app_reparent_session",
                {"session_id": cid, "new_parent_id": root2["id"], "host_id": "local"},
            )
            self.assertFalse(moved["isError"])
            updated_child = host.registry.get_session(cid)
            assert updated_child is not None
            self.assertEqual(updated_child["parent_id"], root2["id"])
            self.assertEqual(host.registry.list_pending_notifications(root["id"]), [])
            moved_notifs = host.registry.list_pending_notifications(root2["id"])
            self.assertEqual(len(moved_notifs), 1)
            self.assertEqual(moved_notifs[0]["child_id"], cid)

            # Cannot move under a non-root child
            with self.assertRaises(RegistryError):
                host.reparent_session(cid, cid)
        finally:
            host.shutdown()


if __name__ == "__main__":
    unittest.main()
