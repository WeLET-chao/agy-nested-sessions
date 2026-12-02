#!/usr/bin/env python3
"""T0 demo: test agy --print stream-json + --resume and persistent --input-format stream-json."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

WORKDIR = "/tmp/agy-t0-cli"
MODEL = "gemini-4-hydrogen-low"


def run_single_print(cmd: list[str], cwd: str, timeout: float = 60.0) -> dict:
    t0 = time.monotonic()
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        raise
    elapsed = round(time.monotonic() - t0, 2)
    events = []
    raw_non_json = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            raw_non_json.append(line)
    return {
        "returncode": proc.returncode,
        "elapsed_s": elapsed,
        "events": events,
        "raw_non_json": raw_non_json,
        "stderr": stderr.strip(),
    }


def extract_session_id(events: list[dict]) -> str | None:
    for ev in events:
        for k in ("session_id", "conversation_id", "conversationId", "sessionId"):
            if ev.get(k):
                return str(ev[k])
    return None


def test_mode_1a() -> dict:
    print("=== Mode 1A: agy -p --output-format stream-json + --resume ===")
    turn1 = run_single_print(
        [
            "agy", "-p", "Remember code word ORBIT-42. Reply only OK.",
            "--model", MODEL,
            "--disable-slash-commands",
            "--output-format", "stream-json",
        ],
        cwd=WORKDIR,
    )
    sid = extract_session_id(turn1["events"])
    print(f"Turn 1: rc={turn1['returncode']} elapsed={turn1['elapsed_s']}s sid={sid}")
    print("Turn 1 event types:", [e.get("event") or e.get("type") for e in turn1["events"]])
    if turn1["events"]:
        print("Turn 1 last event:", json.dumps(turn1["events"][-1], ensure_ascii=False))
    if turn1["stderr"]:
        print("Turn 1 stderr:", turn1["stderr"][:300])

    if not sid:
        return {"ok": False, "reason": "No session_id found in Turn 1 stream-json output", "turn1": turn1}

    turn2 = run_single_print(
        [
            "agy", "--resume", sid,
            "-p", "What was the code word? Reply with only the code word.",
            "--model", MODEL,
            "--disable-slash-commands",
            "--output-format", "stream-json",
        ],
        cwd=WORKDIR,
    )
    print(f"Turn 2: rc={turn2['returncode']} elapsed={turn2['elapsed_s']}s")
    print("Turn 2 event types:", [e.get("event") or e.get("type") for e in turn2["events"]])
    if turn2["events"]:
        print("Turn 2 last event:", json.dumps(turn2["events"][-1], ensure_ascii=False))
    if turn2["stderr"]:
        print("Turn 2 stderr:", turn2["stderr"][:300])

    full_text = json.dumps(turn2["events"], ensure_ascii=False)
    ok = turn1["returncode"] == 0 and turn2["returncode"] == 0 and "ORBIT-42" in full_text
    return {"ok": ok, "session_id": sid, "turn1_s": turn1["elapsed_s"], "turn2_s": turn2["elapsed_s"]}


def probe_mode_1b(payload_builder, label: str) -> dict:
    print(f"\n=== Mode 1B ({label}): persistent --input-format stream-json --output-format stream-json ===")
    t0 = time.monotonic()
    proc = subprocess.Popen(
        [
            "agy",
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--model", MODEL,
            "--disable-slash-commands",
            "-p=",
        ],
        cwd=WORKDIR,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    stderr_lines: list[str] = []

    def drain_stderr() -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            stderr_lines.append(line.rstrip())

    t_err = threading.Thread(target=drain_stderr, daemon=True)
    t_err.start()

    results = []
    try:
        assert proc.stdin is not None and proc.stdout is not None
        prompts = [
            "Remember code word COMET-77. Reply only OK.",
            "What was the code word? Reply with only the code word.",
        ]
        for idx, ptext in enumerate(prompts, start=1):
            msg = payload_builder(ptext)
            proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            proc.stdin.flush()

            turn_events = []
            deadline = time.monotonic() + 60.0
            while time.monotonic() < deadline:
                # Poll stdout with a short thread/select wait
                import select
                rlist, _, _ = select.select([proc.stdout], [], [], 1.0)
                if not rlist:
                    if proc.poll() is not None:
                        break
                    continue
                line = proc.stdout.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                    turn_events.append(ev)
                    ev_name = ev.get("event") or ev.get("type")
                    if ev_name in ("result", "error"):
                        break
                except json.JSONDecodeError:
                    turn_events.append({"raw": line})
            results.append(turn_events)
            print(f"Turn {idx} events:", [e.get("event") or e.get("type", "raw") for e in turn_events])
            if turn_events:
                print(f"Turn {idx} last:", json.dumps(turn_events[-1], ensure_ascii=False)[:300])
            if proc.poll() is not None:
                break

        proc.stdin.close()
        proc.wait(timeout=10)
    except Exception as exc:
        print(f"Mode 1B ({label}) exception: {exc}")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        t_err.join(timeout=2)

    elapsed = round(time.monotonic() - t0, 2)
    if stderr_lines:
        print(f"Mode 1B ({label}) stderr:", "\n".join(stderr_lines[:10]))
    combined = json.dumps(results, ensure_ascii=False)
    ok = len(results) == 2 and "COMET-77" in combined and proc.returncode == 0
    return {"ok": ok, "returncode": proc.returncode, "elapsed_s": elapsed, "stderr": stderr_lines[:10]}


def main() -> int:
    os.makedirs(WORKDIR, exist_ok=True)
    res_1a = test_mode_1a()
    print("Mode 1A summary:", json.dumps(res_1a, ensure_ascii=False))

    res_1b = probe_mode_1b(
        lambda text: {"type": "user", "message": {"role": "user", "content": text}},
        "claude-ndjson",
    )
    print("Mode 1B (claude-ndjson) summary:", json.dumps(res_1b, ensure_ascii=False))
    if not res_1b["ok"]:
        res_1b_alt = probe_mode_1b(lambda text: {"text": text}, "simple-text")
        print("Mode 1B (simple-text) summary:", json.dumps(res_1b_alt, ensure_ascii=False))

    return 0 if res_1a["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
