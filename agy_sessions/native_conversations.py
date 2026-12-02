"""Read-only helpers for listing and summarizing Antigravity native conversations."""

from __future__ import annotations

import glob
import json
import os
import re
import sqlite3
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,128}$")
_META_BLOCK_RE = re.compile(r"<ADDITIONAL_METADATA>[\s\S]*?</ADDITIONAL_METADATA>", re.MULTILINE)
_USER_TAG_RE = re.compile(r"</?USER_REQUEST>")
_PBTXT_TITLE_RE = re.compile(r'title:"((?:[^"\\]|\\.)*)"')
_PBTXT_OCT_RE = re.compile(r"(?:\\[0-7]{3})+")


def default_app_data_dir() -> str:
    return os.path.abspath(
        os.path.expanduser(os.environ.get("ANTIGRAVITY_APP_DATA_DIR") or "~/.gemini/antigravity")
    )


def default_projects_dir() -> str:
    return os.path.abspath(
        os.path.expanduser(os.environ.get("ANTIGRAVITY_PROJECTS_DIR") or "~/.gemini/config/projects")
    )


def _file_uri_to_path(uri: str) -> str:
    if not uri.startswith("file://"):
        return ""
    parsed = urllib.parse.urlparse(uri)
    return urllib.parse.unquote(parsed.path or "")


def list_projects(
    *,
    projects_dir: str | None = None,
    include_empty: bool = False,
) -> list[dict[str, Any]]:
    """Read-only list of configured Antigravity projects and their existing local folders."""
    base = os.path.abspath(os.path.expanduser(projects_dir or default_projects_dir()))
    if not os.path.isdir(base):
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(glob.glob(os.path.join(base, "*.json"))):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue
        pid = str(data.get("id") or "").strip()
        name = str(data.get("name") or pid).strip()
        if not pid:
            continue
        resources = ((data.get("projectResources") or {}).get("resources")) or []
        folders: list[str] = []
        seen: set[str] = set()
        for res in resources:
            uri = res.get("folderUri") or (res.get("gitFolder") or {}).get("folderUri") or ""
            folder = _file_uri_to_path(str(uri))
            if not folder:
                continue
            abs_folder = os.path.abspath(folder)
            if abs_folder not in seen and os.path.isdir(abs_folder):
                seen.add(abs_folder)
                folders.append(abs_folder)
        if not folders and not include_empty:
            continue
        out.append({"id": pid, "name": name, "folders": folders})
    out.sort(key=lambda item: item["name"].lower())
    return out


def browse_directory(
    path: str | None = None,
    *,
    include_hidden: bool = False,
    max_entries: int = 200,
) -> dict[str, Any]:
    """Read-only directory browser returning subdirectories with .git detection."""
    home_dir = os.path.expanduser("~")
    raw = str(path or "").strip()
    target = os.path.abspath(os.path.expanduser(raw)) if raw else home_dir
    if not os.path.isdir(target):
        target = home_dir if os.path.isdir(home_dir) else "/"

    entries: list[dict[str, Any]] = []
    try:
        with os.scandir(target) as it:
            for entry in it:
                name = entry.name
                if not include_hidden and name.startswith("."):
                    continue
                try:
                    if not entry.is_dir(follow_symlinks=True):
                        continue
                except OSError:
                    continue
                is_git = os.path.exists(os.path.join(entry.path, ".git"))
                entries.append({"name": name, "path": entry.path, "is_git": is_git})
    except OSError:
        entries = []

    entries.sort(key=lambda item: (not item["is_git"], item["name"].lower()))
    parent_dir = os.path.dirname(target)
    return {
        "path": target,
        "parent": parent_dir if parent_dir != target else None,
        "is_git": os.path.exists(os.path.join(target, ".git")),
        "entries": entries[:max_entries],
    }


def _clean_user_text(raw: str) -> str:
    s = _META_BLOCK_RE.sub("", raw or "")
    s = _USER_TAG_RE.sub("", s)
    return s.strip()


def _transcript_path(conversation_id: str, app_data_dir: str | None = None) -> str:
    if not SAFE_ID_RE.match(conversation_id):
        raise ValueError(f"Invalid conversation_id: {conversation_id!r}")
    base = os.path.abspath(os.path.expanduser(app_data_dir or default_app_data_dir()))
    return os.path.join(base, "brain", conversation_id, ".system_generated", "logs", "transcript.jsonl")


def _read_first_user_title(tx_path: str) -> str:
    try:
        with open(tx_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if obj.get("type") == "USER_INPUT":
                    txt = _clean_user_text(str(obj.get("content") or ""))
                    first_line = txt.splitlines()[0].strip() if txt else ""
                    if first_line:
                        return first_line[:60]
    except Exception:
        pass
    return ""


def _scan_transcripts(limit: int, app_data_dir: str | None = None) -> list[dict[str, Any]]:
    base = os.path.abspath(os.path.expanduser(app_data_dir or default_app_data_dir()))
    brain_dir = os.path.join(base, "brain")
    if not os.path.isdir(brain_dir):
        return []
    candidates: list[tuple[float, str, str]] = []
    for entry in os.scandir(brain_dir):
        if not entry.is_dir() or not SAFE_ID_RE.match(entry.name):
            continue
        tx_path = os.path.join(entry.path, ".system_generated", "logs", "transcript.jsonl")
        if not os.path.exists(tx_path):
            continue
        try:
            mtime = os.path.getmtime(tx_path)
        except OSError:
            continue
        candidates.append((mtime, entry.name, tx_path))

    candidates.sort(key=lambda item: item[0], reverse=True)
    out: list[dict[str, Any]] = []
    for mtime, cid, tx_path in candidates[:limit]:
        title = _read_first_user_title(tx_path) or cid[:8]
        updated_at = datetime.fromtimestamp(mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        out.append(
            {
                "id": cid,
                "title": title,
                "summary": "",
                "run_state": "",
                "updated_at": updated_at,
                "project_id": "",
                "project_name": "",
                "has_transcript": True,
                "source": "transcript_scan",
            }
        )
    return out


def _matches_query(item: dict[str, Any], q: str) -> bool:
    if not q:
        return True
    hay = " ".join(
        [
            str(item.get("title") or ""),
            str(item.get("summary") or ""),
            str(item.get("id") or ""),
            str(item.get("project_name") or ""),
        ]
    ).lower()
    return q in hay


def _decode_pbtxt_str(raw: str) -> str:
    if "\\" not in raw:
        return raw
    s = _PBTXT_OCT_RE.sub(
        lambda m: bytes(int(o, 8) for o in m.group(0).split("\\")[1:]).decode("utf-8", errors="replace"),
        raw,
    )
    return s.replace('\\"', '"').replace("\\n", "\n").replace("\\t", "\t").replace("\\\\", "\\")


def _load_annotations(app_data_dir: str) -> tuple[dict[str, str], set[str]]:
    ann_dir = os.path.join(app_data_dir, "annotations")
    titles: dict[str, str] = {}
    archived: set[str] = set()
    if not os.path.isdir(ann_dir):
        return titles, archived
    for path in glob.glob(os.path.join(ann_dir, "*.pbtxt")):
        cid = os.path.basename(path)[:-6]
        if not SAFE_ID_RE.match(cid):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                txt = f.read()
        except OSError:
            continue
        if "archived:true" in txt or "archived: true" in txt:
            archived.add(cid)
        m = _PBTXT_TITLE_RE.search(txt)
        if m:
            decoded = _decode_pbtxt_str(m.group(1)).strip()
            if decoded:
                titles[cid] = decoded[:80]
    return titles, archived


def resolve_native_conversation_title(
    conversation_id: str,
    *,
    app_data_dir: str | None = None,
) -> str:
    """Resolve an Antigravity native conversation title (read-only) by conversation ID."""
    cid = str(conversation_id or "").strip()
    if not SAFE_ID_RE.match(cid):
        return ""
    base_dir = os.path.abspath(os.path.expanduser(app_data_dir or default_app_data_dir()))

    ann_titles, _ = _load_annotations(base_dir)
    if ann_titles.get(cid):
        return ann_titles[cid][:80]

    db_path = os.path.join(base_dir, "conversation_summaries.db")
    if os.path.exists(db_path):
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
            row = conn.execute(
                "SELECT title FROM conversation_summaries WHERE conversation_id = ? LIMIT 1",
                (cid,),
            ).fetchone()
            if row and row[0]:
                cleaned = str(row[0]).strip()
                if cleaned:
                    return cleaned[:80]
        except Exception:
            pass
        finally:
            if conn is not None:
                conn.close()

    return _read_first_user_title(_transcript_path(cid, base_dir))[:80]


def _query_summaries_db(
    *,
    limit: int,
    project_id: str | None,
    query: str,
    app_data_dir: str,
    proj_names: dict[str, str],
) -> list[dict[str, Any]] | None:
    db_path = os.path.join(app_data_dir, "conversation_summaries.db")
    if not os.path.exists(db_path):
        return None
    ann_titles, archived_ids = _load_annotations(app_data_dir)
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        sql = (
            "SELECT conversation_id, title, preview, step_count, last_modified_time, status, project_id "
            "FROM conversation_summaries "
            "WHERE (parent_conversation_id IS NULL OR parent_conversation_id = '') "
            "AND (nesting_depth IS NULL OR nesting_depth = 0) "
            "AND (source IS NULL OR source != 'CORTEX_TRAJECTORY_SOURCE_CLI') "
            "AND (project_id IS NULL OR project_id != 'default-cli-project') "
        )
        params: list[Any] = []
        if project_id:
            sql += "AND project_id = ? "
            params.append(project_id)
        sql += "ORDER BY last_modified_time DESC LIMIT ?"
        params.append(max(limit * 3, 100))
        rows = conn.execute(sql, params).fetchall()
    except Exception:
        return None
    finally:
        if conn is not None:
            conn.close()

    out: list[dict[str, Any]] = []
    for row in rows:
        cid = str(row["conversation_id"] or "")
        if not SAFE_ID_RE.match(cid) or cid in archived_ids:
            continue
        pid = str(row["project_id"] or "")
        title = ann_titles.get(cid) or str(row["title"] or "").strip() or cid[:8]
        status_raw = str(row["status"] or "")
        run_state = status_raw[len("CASCADE_RUN_STATUS_") :] if status_raw.startswith("CASCADE_RUN_STATUS_") else status_raw
        tx_path = os.path.join(app_data_dir, "brain", cid, ".system_generated", "logs", "transcript.jsonl")
        item = {
            "id": cid,
            "title": title[:80],
            "summary": str(row["preview"] or ""),
            "step_count": int(row["step_count"] or 0),
            "run_state": run_state,
            "updated_at": str(row["last_modified_time"] or ""),
            "project_id": pid,
            "project_name": proj_names.get(pid, ""),
            "has_transcript": os.path.exists(tx_path),
            "source": "summaries_db",
        }
        if _matches_query(item, query):
            out.append(item)
            if len(out) >= limit:
                break
    return out


def list_native_conversations(
    *,
    limit: int = 30,
    project_id: str | None = None,
    query: str = "",
    app_data_dir: str | None = None,
    ls_address: str | None = None,
    csrf_token: str | None = None,
    projects_dir: str | None = None,
) -> list[dict[str, Any]]:
    """List recent Antigravity native conversations (ConversationService -> summaries DB -> transcript scan)."""
    limit = max(1, min(int(limit), 100))
    proj_filter = str(project_id or "").strip() or None
    q = str(query or "").strip().lower()
    addr = ls_address if ls_address is not None else (os.environ.get("ANTIGRAVITY_LS_ADDRESS") or "")
    token = csrf_token if csrf_token is not None else (os.environ.get("ANTIGRAVITY_CSRF_TOKEN") or "")
    base_dir = os.path.abspath(os.path.expanduser(app_data_dir or default_app_data_dir()))
    proj_names = {p["id"]: p["name"] for p in list_projects(projects_dir=projects_dir, include_empty=True)}

    if addr and token:
        url = f"http://{addr}/product.v1.ConversationService/ListConversations"
        req_body: dict[str, Any] = {
            "pageSize": max(limit, 50) if q else limit,
            "includeArchived": False,
        }
        if proj_filter:
            req_body["projectId"] = proj_filter
        req = urllib.request.Request(
            url,
            data=json.dumps(req_body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": token,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            convs = data.get("conversations") or []
            out: list[dict[str, Any]] = []
            for conv in convs:
                cid = str(conv.get("id") or "")
                if not SAFE_ID_RE.match(cid):
                    continue
                ann = conv.get("annotations") or {}
                st = conv.get("state") or {}
                meta = conv.get("metadata") or {}
                conv_pid = str(meta.get("projectId") or proj_filter or "")
                tx_path = os.path.join(base_dir, "brain", cid, ".system_generated", "logs", "transcript.jsonl")
                title = str(ann.get("title") or st.get("summary") or cid[:8]).strip()
                item = {
                    "id": cid,
                    "title": title[:80],
                    "summary": str(st.get("summary") or ""),
                    "step_count": 0,
                    "run_state": str(st.get("runState") or ""),
                    "updated_at": str(st.get("updateTime") or ""),
                    "project_id": conv_pid,
                    "project_name": proj_names.get(conv_pid, ""),
                    "has_transcript": os.path.exists(tx_path),
                    "source": "conversation_service",
                }
                if _matches_query(item, q):
                    out.append(item)
                    if len(out) >= limit:
                        break
            return out
        except Exception:
            pass

    db_items = _query_summaries_db(
        limit=limit,
        project_id=proj_filter,
        query=q,
        app_data_dir=base_dir,
        proj_names=proj_names,
    )
    if db_items is not None:
        return db_items

    if proj_filter:
        return []
    scanned = _scan_transcripts(max(limit, 80) if q else limit, app_data_dir=base_dir)
    if not q:
        return scanned[:limit]
    return [item for item in scanned if _matches_query(item, q)][:limit]


def extract_native_conversation_brief(
    conversation_id: str,
    *,
    max_turns: int = 16,
    max_chars: int = 6000,
    app_data_dir: str | None = None,
) -> dict[str, Any]:
    """Read-only extraction of recent user/assistant turns from native transcript.jsonl."""
    tx_path = _transcript_path(conversation_id, app_data_dir=app_data_dir)
    if not os.path.exists(tx_path):
        raise FileNotFoundError(f"Native transcript not found: {tx_path}")

    entries: list[str] = []
    with open(tx_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            typ = obj.get("type")
            if typ == "USER_INPUT":
                txt = _clean_user_text(str(obj.get("content") or ""))
                if txt:
                    if len(txt) > 600:
                        txt = txt[:600] + "…"
                    entries.append(f"[user] {txt}")
            elif typ == "PLANNER_RESPONSE":
                txt = str(obj.get("content") or "").strip()
                if txt:
                    if len(txt) > 600:
                        txt = txt[:600] + "…"
                    entries.append(f"[assistant] {txt}")

    selected = entries[-max_turns:] if max_turns > 0 else entries
    brief = "\n".join(selected) if selected else "(原生对话暂无文本记录)"
    if len(brief) > max_chars:
        brief = "…\n" + brief[-(max_chars - 2) :]
    return {
        "conversation_id": conversation_id,
        "turn_count": len(selected),
        "brief": brief,
    }


def get_native_conversation_states(
    conversation_ids: list[str],
    *,
    app_data_dir: str | None = None,
) -> dict[str, str]:
    """Read-only batch lookup of CASCADE_RUN_STATUS_* for native conversations."""
    clean_ids = [cid.strip() for cid in conversation_ids if isinstance(cid, str) and SAFE_ID_RE.match(cid.strip())]
    if not clean_ids:
        return {}
    base_dir = os.path.abspath(os.path.expanduser(app_data_dir or default_app_data_dir()))
    db_path = os.path.join(base_dir, "conversation_summaries.db")
    if not os.path.exists(db_path):
        return {}
    conn: sqlite3.Connection | None = None
    out: dict[str, str] = {}
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
        placeholders = ",".join("?" for _ in clean_ids)
        rows = conn.execute(
            f"SELECT conversation_id, status FROM conversation_summaries WHERE conversation_id IN ({placeholders})",
            tuple(clean_ids),
        ).fetchall()
        for cid, status in rows:
            raw = str(status or "")
            if raw.startswith("CASCADE_RUN_STATUS_"):
                raw = raw[len("CASCADE_RUN_STATUS_") :]
            out[str(cid)] = raw
    except Exception:
        return {}
    finally:
        if conn is not None:
            conn.close()
    return out


def read_native_transcript_events(
    conversation_id: str,
    *,
    limit: int = 40,
    app_data_dir: str | None = None,
) -> list[dict[str, Any]]:
    """Read-only transcript event extraction matching SessionHost UI/tool format."""
    cid = str(conversation_id or "").strip()
    if not SAFE_ID_RE.match(cid):
        return []
    tx_path = _transcript_path(cid, app_data_dir=app_data_dir)
    if not os.path.exists(tx_path):
        return []
    events: list[dict[str, Any]] = []
    turn_num = 0
    idx = 0
    try:
        with open(tx_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                typ = obj.get("type")
                if typ == "USER_INPUT":
                    txt = _clean_user_text(str(obj.get("content") or ""))
                    if txt:
                        turn_num += 1
                        idx += 1
                        events.append({"id": idx, "turn_id": turn_num, "role": "user", "text": txt})
                elif typ == "PLANNER_RESPONSE":
                    txt = str(obj.get("content") or "").strip()
                    if txt:
                        if turn_num == 0:
                            turn_num = 1
                        idx += 1
                        events.append({"id": idx, "turn_id": turn_num, "role": "assistant", "text": txt})
    except OSError:
        return []
    if limit > 0 and len(events) > limit:
        return events[-limit:]
    return events


def create_native_conversation(
    *,
    title: str,
    prompt: str,
    project_id: str | None = None,
    model: str | None = None,
    tags: list[str] | None = None,
    ls_address: str | None = None,
    csrf_token: str | None = None,
) -> dict[str, Any]:
    """Create a top-level native conversation via Antigravity ConversationService."""
    addr = str(ls_address if ls_address is not None else (os.environ.get("ANTIGRAVITY_LS_ADDRESS") or "")).strip()
    token = str(csrf_token if csrf_token is not None else (os.environ.get("ANTIGRAVITY_CSRF_TOKEN") or "")).strip()
    if not addr or not token:
        raise RuntimeError(
            "Missing ANTIGRAVITY_LS_ADDRESS or ANTIGRAVITY_CSRF_TOKEN (run from an Antigravity conversation shell)"
        )
    body: dict[str, Any] = {
        "title": str(title).strip()[:80],
        "prompt": [{"text": str(prompt)}],
    }
    if project_id:
        body["projectId"] = str(project_id).strip()
    if model:
        body["model"] = str(model).strip()
    if tags:
        body["tags"] = [str(t) for t in tags if str(t).strip()]

    req = urllib.request.Request(
        f"http://{addr}/product.v1.ConversationService/CreateConversation",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": token,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15.0) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if isinstance(data, dict) and isinstance(data.get("conversation"), dict):
        return data["conversation"]
    return data if isinstance(data, dict) else {"result": data}
