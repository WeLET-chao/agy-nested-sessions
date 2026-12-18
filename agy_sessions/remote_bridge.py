"""SSH ControlMaster bridge for aggregating remote SessionHost instances."""

from __future__ import annotations

import base64
import json
import os
import shlex
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from typing import Any

_REMOTE_PROXY_PY = (
    "import json, os, sys, urllib.error, urllib.request\n"
    "req = json.load(sys.stdin)\n"
    "sd = os.path.abspath(os.path.expanduser(req.get('state_dir') or '~/.agy-sessions'))\n"
    "info_p = os.path.join(sd, 'host.json')\n"
    "if not os.path.exists(info_p):\n"
    "    print(json.dumps({'ok': False, 'offline': True, 'error': 'SessionHost offline'}))\n"
    "    sys.exit(0)\n"
    "try:\n"
    "    info = json.load(open(info_p, 'r', encoding='utf-8'))\n"
    "    url = f\"http://127.0.0.1:{int(info['port'])}{req['endpoint']}\"\n"
    "    r = urllib.request.Request(\n"
    "        url,\n"
    "        data=json.dumps(req.get('body') or {}, ensure_ascii=False).encode('utf-8'),\n"
    "        headers={'Content-Type': 'application/json', 'X-Agy-Token': str(info['token'])},\n"
    "        method='POST',\n"
    "    )\n"
    "    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(r, timeout=float(req.get('timeout') or 10.0)) as resp:\n"
    "        sys.stdout.write(resp.read().decode('utf-8'))\n"
    "except urllib.error.HTTPError as exc:\n"
    "    err = exc.read().decode('utf-8', errors='ignore') or str(exc)\n"
    "    print(json.dumps({'ok': False, 'error': err}))\n"
    "except Exception as exc:\n"
    "    print(json.dumps({'ok': False, 'offline': True, 'error': str(exc)}))\n"
)


def remotes_config_path(state_dir: str) -> str:
    return os.path.join(os.path.abspath(os.path.expanduser(state_dir)), "remotes.json")


def load_remotes(state_dir: str) -> list[dict[str, Any]]:
    path = remotes_config_path(state_dir)
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return []

    entries = raw.get("remotes") if isinstance(raw, dict) else raw
    if not isinstance(entries, list):
        return []

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in entries:
        if not isinstance(item, dict):
            continue
        if item.get("enabled", True) is False:
            continue
        rid = str(item.get("id") or "").strip()
        ssh_target = str(item.get("ssh_target") or "").strip()
        if not rid or rid == "local" or not ssh_target or rid in seen:
            continue
        seen.add(rid)
        ssh_args_raw = item.get("ssh_args")
        ssh_args = (
            [str(a) for a in ssh_args_raw if str(a).strip()]
            if isinstance(ssh_args_raw, list)
            else []
        )
        out.append(
            {
                "id": rid,
                "label": str(item.get("label") or rid).strip() or rid,
                "ssh_target": ssh_target,
                "state_dir": str(item.get("state_dir") or "~/.agy-sessions").strip() or "~/.agy-sessions",
                "ssh_args": ssh_args,
                "python": str(item.get("python") or "python3").strip() or "python3",
            }
        )
    return out


def _build_ssh_command(remote: dict[str, Any], *, connect_timeout: int = 5) -> list[str]:
    ctrl_path = os.path.join(tempfile.gettempdir(), "agy-ssh-%C.sock")
    python_bin = str(remote.get("python") or "python3")
    b64 = base64.b64encode(_REMOTE_PROXY_PY.encode("utf-8")).decode("ascii")
    remote_cmd = f"{shlex.quote(python_bin)} -c 'import base64;exec(base64.b64decode(\"{b64}\"))'"
    return [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        f"ConnectTimeout={int(connect_timeout)}",
        "-o",
        "ControlMaster=auto",
        "-o",
        "ControlPersist=300",
        "-o",
        f"ControlPath={ctrl_path}",
        *(remote.get("ssh_args") or []),
        str(remote["ssh_target"]),
        remote_cmd,
    ]


def _run_remote_proxy(
    remote: dict[str, Any],
    endpoint: str,
    body: dict[str, Any],
    *,
    timeout: float = 12.0,
) -> dict[str, Any]:
    cmd = _build_ssh_command(remote)
    req_json = json.dumps(
        {
            "state_dir": remote.get("state_dir") or "~/.agy-sessions",
            "endpoint": endpoint,
            "body": body,
            "timeout": max(2.0, float(timeout) - 1.5),
        },
        ensure_ascii=False,
    )
    proc = subprocess.run(
        cmd,
        input=req_json,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip() or f"ssh exited with code {proc.returncode}"
        raise RuntimeError(err)
    stdout = (proc.stdout or "").strip()
    if not stdout:
        raise RuntimeError("Empty response from remote SSH proxy")
    try:
        return json.loads(stdout)
    except json.JSONDecodeError as exc:
        lines = [ln.strip() for ln in stdout.splitlines() if ln.strip()]
        if len(lines) > 1:
            try:
                return json.loads(lines[-1])
            except json.JSONDecodeError:
                pass
        raise RuntimeError(f"Invalid JSON from remote SSH proxy: {stdout[:160]}") from exc


def post_remote_host(
    remote: dict[str, Any],
    endpoint: str,
    body: dict[str, Any],
    *,
    timeout: float = 12.0,
) -> Any:
    payload = _run_remote_proxy(remote, endpoint, body, timeout=timeout)
    if not payload.get("ok"):
        raise RuntimeError(str(payload.get("error") or "Remote host error"))
    return payload.get("result")


def try_get_remote_snapshot(remote: dict[str, Any], *, timeout: float = 6.0) -> dict[str, Any]:
    rid = str(remote["id"])
    label = str(remote["label"])
    try:
        payload = _run_remote_proxy(remote, "/user/snapshot", {}, timeout=timeout)
        if not payload.get("ok"):
            return {
                "id": rid,
                "label": label,
                "online": False,
                "is_remote": True,
                "host": None,
                "sessions": [],
                "pending_permissions": [],
                "pending_notifications": [],
                "error": str(payload.get("error") or "Remote SessionHost offline"),
            }
        snap = payload.get("result") or {}
        return {
            "id": rid,
            "label": label,
            "online": True,
            "is_remote": True,
            "host": snap.get("host"),
            "sessions": snap.get("sessions") or [],
            "pending_permissions": snap.get("pending_permissions") or [],
            "pending_notifications": snap.get("pending_notifications") or [],
            "error": None,
        }
    except Exception as exc:
        return {
            "id": rid,
            "label": label,
            "online": False,
            "is_remote": True,
            "host": None,
            "sessions": [],
            "pending_permissions": [],
            "pending_notifications": [],
            "error": str(exc),
        }


def fetch_remote_snapshots(remotes: list[dict[str, Any]], *, timeout: float = 6.0) -> list[dict[str, Any]]:
    if not remotes:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(remotes))) as pool:
        futures = [pool.submit(try_get_remote_snapshot, r, timeout=timeout) for r in remotes]
        return [f.result() for f in futures]
