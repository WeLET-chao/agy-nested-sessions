#!/usr/bin/env python3
"""T0 demo: test agy acp --stdio JSON-RPC 2.0 session creation and multi-turn prompt injection."""

from __future__ import annotations

import json
import os
import select
import subprocess
import sys
import threading
import time

WORKDIR = "/tmp/agy-t0-acp"
MODEL = "gemini-4-hydrogen-low"


class AcpClient:
    def __init__(self, cwd: str) -> None:
        self.proc = subprocess.Popen(
            ["agy", "acp", "--stdio"],
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self.next_id = 1
        self.stderr_lines: list[str] = []
        self._err_thread = threading.Thread(target=self._drain_stderr, daemon=True)
        self._err_thread.start()

    def _drain_stderr(self) -> None:
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self.stderr_lines.append(line.rstrip())

    def request(self, method: str, params: dict, timeout: float = 60.0) -> tuple[dict, list[dict]]:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        req_id = self.next_id
        self.next_id += 1
        payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

        notifications: list[dict] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            rlist, _, _ = select.select([self.proc.stdout], [], [], 1.0)
            if not rlist:
                if self.proc.poll() is not None:
                    raise RuntimeError(f"ACP exited unexpectedly rc={self.proc.returncode}")
                continue
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("ACP stdout closed before response")
            line = line.strip()
            if not line:
                continue
            msg = json.loads(line)
            if msg.get("id") == req_id:
                return msg, notifications
            # Handle server->client permission requests if any unexpectedly arrive
            if "id" in msg and "method" in msg:
                notifications.append(msg)
                err_resp = {
                    "jsonrpc": "2.0",
                    "id": msg["id"],
                    "error": {"code": -32601, "message": "Method not handled in T0 demo"},
                }
                self.proc.stdin.write(json.dumps(err_resp) + "\n")
                self.proc.stdin.flush()
            else:
                notifications.append(msg)
        raise TimeoutError(f"Timed out waiting for ACP response to {method}")

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self._err_thread.join(timeout=2)


def extract_chunks(notifications: list[dict]) -> str:
    parts: list[str] = []
    for n in notifications:
        if n.get("method") != "session/update":
            continue
        upd = n.get("params", {}).get("update", {})
        if upd.get("sessionUpdate") == "agent_message_chunk":
            content = upd.get("content", {})
            if content.get("type") == "text":
                parts.append(content.get("text", ""))
    return "".join(parts)


def main() -> int:
    os.makedirs(WORKDIR, exist_ok=True)
    client = AcpClient(WORKDIR)
    try:
        t0 = time.monotonic()
        init_resp, _ = client.request(
            "initialize",
            {"protocolVersion": 1, "clientCapabilities": {}},
            timeout=30.0,
        )
        print("initialize resp:", json.dumps(init_resp, ensure_ascii=False))
        if "error" in init_resp:
            return 1

        new_resp, _ = client.request(
            "session/new",
            {"cwd": WORKDIR, "mcpServers": []},
            timeout=30.0,
        )
        print("session/new resp:", json.dumps(new_resp, ensure_ascii=False))
        sid = new_resp.get("result", {}).get("sessionId")
        if not sid:
            return 1

        # Optional: set model to faster/cheaper model if supported
        try:
            setm_resp, _ = client.request(
                "session/set_model",
                {"sessionId": sid, "modelId": MODEL},
                timeout=15.0,
            )
            print("session/set_model resp:", json.dumps(setm_resp, ensure_ascii=False))
        except Exception as exc:
            print("session/set_model note:", exc)

        t1 = time.monotonic()
        p1_resp, p1_notifs = client.request(
            "session/prompt",
            {"sessionId": sid, "prompt": [{"type": "text", "text": "Remember code word PULSE-99. Reply only OK."}]},
            timeout=60.0,
        )
        p1_text = extract_chunks(p1_notifs)
        print(f"Turn 1 ({round(time.monotonic()-t1, 2)}s): stopReason={p1_resp.get('result', {}).get('stopReason')} notifs={len(p1_notifs)} text={p1_text!r}")

        t2 = time.monotonic()
        p2_resp, p2_notifs = client.request(
            "session/prompt",
            {"sessionId": sid, "prompt": [{"type": "text", "text": "What was the code word? Reply with only the code word."}]},
            timeout=60.0,
        )
        p2_text = extract_chunks(p2_notifs)
        print(f"Turn 2 ({round(time.monotonic()-t2, 2)}s): stopReason={p2_resp.get('result', {}).get('stopReason')} notifs={len(p2_notifs)} text={p2_text!r}")

        ok = "PULSE-99" in p2_text
        print(f"ACP_T0_OK={ok} total_s={round(time.monotonic()-t0, 2)}")
        return 0 if ok else 1
    finally:
        client.close()
        if client.stderr_lines:
            print("ACP stderr (first 10):", "\n".join(client.stderr_lines[:10]))


if __name__ == "__main__":
    sys.exit(main())
