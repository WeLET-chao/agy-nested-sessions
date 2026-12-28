"""SQLite registry for nested sessions, message queues, notifications, and transcripts."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
import uuid
from typing import Any

MAX_DEPTH = 1
MAX_CONCURRENT_CHILDREN = 8
MAX_OWN_INITIATIVE_PER_TURN = 3
MAX_AUTO_WAKES = 5
PROPOSAL_TTL_SECONDS = 7 * 24 * 3600
DEFAULT_WORKER_IDLE_TTL_SECONDS = 1800.0


def resolve_worker_idle_ttl_seconds(
    explicit: float | None = None,
    state_dir: str | None = None,
) -> float:
    """Resolve idle worker hibernation TTL in seconds (0 disables): explicit > env > config.json > default (1800s)."""
    if explicit is not None:
        val = float(explicit)
        if val < 0:
            raise ValueError("worker_idle_ttl_seconds must be >= 0")
        return val

    env_raw = os.environ.get("AGY_WORKER_IDLE_TTL_SECONDS", "").strip()
    if env_raw:
        try:
            val = float(env_raw)
            if val >= 0:
                return val
        except ValueError:
            pass

    if state_dir:
        cfg_path = os.path.join(os.path.abspath(os.path.expanduser(state_dir)), "config.json")
        if os.path.exists(cfg_path):
            try:
                with open(cfg_path, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                if isinstance(cfg, dict) and cfg.get("worker_idle_ttl_seconds") is not None:
                    val = float(cfg["worker_idle_ttl_seconds"])
                    if val >= 0:
                        return val
            except Exception:
                pass

    return DEFAULT_WORKER_IDLE_TTL_SECONDS


def resolve_max_concurrent_children(
    explicit: int | None = None,
    state_dir: str | None = None,
) -> int:
    """Resolve max concurrent children: explicit arg > env > <state_dir>/config.json > default (8)."""
    if explicit is not None:
        val = int(explicit)
        if val < 1:
            raise ValueError("max_concurrent_children must be >= 1")
        return val

    env_raw = os.environ.get("AGY_MAX_CONCURRENT_CHILDREN", "").strip()
    if env_raw:
        try:
            val = int(env_raw)
            if val >= 1:
                return val
        except ValueError:
            pass

    if state_dir:
        cfg_path = os.path.join(os.path.abspath(os.path.expanduser(state_dir)), "config.json")
        if os.path.exists(cfg_path):
            try:
                with open(cfg_path, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                if isinstance(cfg, dict) and cfg.get("max_concurrent_children") is not None:
                    val = int(cfg["max_concurrent_children"])
                    if val >= 1:
                        return val
            except Exception:
                pass

    return MAX_CONCURRENT_CHILDREN

VALID_STATES = {
    "proposed",
    "starting",
    "running",
    "idle",
    "archived",
    "failed",
    "dismissed",
}


def now_ts() -> float:
    return time.time()


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", text.strip().lower()).strip("-_")
    if len(s) > 24:
        cut = s[:24]
        if "-" in cut and s[24:25] not in ("", "-"):
            word_cut = cut.rsplit("-", 1)[0]
            if len(word_cut) >= 8:
                cut = word_cut
        s = cut.rstrip("-_")
    return s or "session"


def new_session_id() -> str:
    return "ses_" + uuid.uuid4().hex[:8]


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class RegistryError(Exception):
    """Raised when a state transition or hard rule is violated."""


class Registry:
    """Thread-safe SQLite registry backing sessions, messages, notifications, and transcripts."""

    def __init__(self, db_path: str | None = None) -> None:
        if db_path is None:
            db_path = os.path.expanduser("~/.agy-sessions/registry.db")
        self.db_path = os.path.abspath(os.path.expanduser(db_path))
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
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
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    from_id TEXT NOT NULL,
                    to_id TEXT NOT NULL,
                    body TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    delivered_at REAL
                );

                CREATE TABLE IF NOT EXISTS notifications (
                    id TEXT PRIMARY KEY,
                    parent_id TEXT NOT NULL,
                    child_id TEXT NOT NULL,
                    turn_id INTEGER NOT NULL,
                    report TEXT NOT NULL,
                    full_report_ref TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    delivered_at REAL
                );

                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    turn_id INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS turn_reports (
                    session_id TEXT NOT NULL,
                    turn_id INTEGER NOT NULL,
                    recap TEXT NOT NULL,
                    ask TEXT,
                    actions_json TEXT,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (session_id, turn_id)
                );

                CREATE INDEX IF NOT EXISTS idx_messages_to_undelivered
                    ON messages(to_id, delivered_at, created_at);
                CREATE INDEX IF NOT EXISTS idx_notifications_parent_undelivered
                    ON notifications(parent_id, delivered_at, created_at);
                CREATE INDEX IF NOT EXISTS idx_events_session
                    ON events(session_id, id);
                """
            )
            cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(sessions)").fetchall()}
            if "turn_idle_timeout_seconds" not in cols:
                self._conn.execute("ALTER TABLE sessions ADD COLUMN turn_idle_timeout_seconds REAL")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _row_to_session(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        d = dict(row)
        d["worktree"] = json.loads(d["worktree_json"]) if d.get("worktree_json") else None
        del d["worktree_json"]
        d["forked_by_user"] = bool(d["forked_by_user"])
        return d

    def create_session(
        self,
        *,
        title: str,
        cwd: str,
        parent_id: str | None = None,
        initiation: str = "user_asked",
        context_mode: str = "fresh",
        model: str | None = None,
        pending_prompt: str = "",
        worktree: dict[str, Any] | None = None,
        forked_by_user: bool = False,
        initial_state: str = "starting",
        max_concurrent_children: int = MAX_CONCURRENT_CHILDREN,
        max_own_initiative_per_turn: int = MAX_OWN_INITIATIVE_PER_TURN,
        turn_idle_timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        if initial_state not in VALID_STATES:
            raise RegistryError(f"Invalid initial_state: {initial_state}")
        if context_mode not in ("fork", "fresh"):
            raise RegistryError(f"Invalid context_mode: {context_mode}")
        if initiation not in ("offer", "user_asked", "own_initiative"):
            raise RegistryError(f"Invalid initiation: {initiation}")
        if turn_idle_timeout_seconds is not None:
            turn_idle_timeout_seconds = float(turn_idle_timeout_seconds)
            if turn_idle_timeout_seconds <= 0 or turn_idle_timeout_seconds > 86400:
                raise RegistryError("turn_idle_timeout_seconds must be between 1 and 86400")
        if len(title) > 60:
            title = title[:60]

        with self._lock:
            depth = 0
            proposal_turn_id = 0
            if parent_id is not None:
                parent = self.get_session(parent_id)
                if parent is None:
                    raise RegistryError(f"Parent session not found: {parent_id}")
                if int(parent["depth"]) >= MAX_DEPTH:
                    raise RegistryError(f"Nesting depth > {MAX_DEPTH} is disallowed in v1")
                depth = int(parent["depth"]) + 1
                proposal_turn_id = int(parent["current_turn_id"])

                if initiation == "own_initiative":
                    cnt = self._conn.execute(
                        "SELECT COUNT(*) FROM sessions WHERE parent_id = ? AND initiation = 'own_initiative' "
                        "AND proposal_turn_id = ? AND state != 'dismissed'",
                        (parent_id, proposal_turn_id),
                    ).fetchone()[0]
                    if cnt >= max_own_initiative_per_turn:
                        raise RegistryError(
                            f"Max {max_own_initiative_per_turn} own_initiative proposals per turn exceeded"
                        )

                if initial_state in ("starting", "running"):
                    active_cnt = self._conn.execute(
                        "SELECT COUNT(*) FROM sessions WHERE parent_id = ? AND state IN ('starting', 'running')",
                        (parent_id,),
                    ).fetchone()[0]
                    if active_cnt >= max_concurrent_children:
                        raise RegistryError(
                            f"Max {max_concurrent_children} concurrent running children exceeded"
                        )

            sid = new_session_id()
            base_name = _slugify(title)
            existing_name = self._conn.execute(
                "SELECT COUNT(*) FROM sessions WHERE name = ?", (base_name,)
            ).fetchone()[0]
            name = base_name if existing_name == 0 else f"{base_name}-{sid[4:8]}"

            ts = now_ts()
            expires_at = (ts + PROPOSAL_TTL_SECONDS) if initiation == "own_initiative" else None
            self._conn.execute(
                """
                INSERT INTO sessions (
                    id, acp_session_id, name, title, parent_id, depth, state, cwd, worktree_json,
                    context_mode, initiation, model, pending_prompt, last_report, forked_by_user,
                    auto_wake_count, current_turn_id, proposal_turn_id, proposal_expires_at,
                    user_choice, turn_idle_timeout_seconds, created_at, updated_at
                ) VALUES (?, '', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, 0, 0, ?, ?, NULL, ?, ?, ?)
                """,
                (
                    sid,
                    name,
                    title,
                    parent_id,
                    depth,
                    initial_state,
                    os.path.abspath(cwd),
                    json.dumps(worktree) if worktree else None,
                    context_mode,
                    initiation,
                    model,
                    pending_prompt,
                    1 if forked_by_user else 0,
                    proposal_turn_id,
                    expires_at,
                    turn_idle_timeout_seconds,
                    ts,
                    ts,
                ),
            )
            self._conn.commit()
            return self.get_session(sid)  # type: ignore[return-value]

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            return self._row_to_session(row)

    def resolve_session_ref(self, ref: str) -> dict[str, Any] | None:
        with self._lock:
            s = self.get_session(ref)
            if s is not None:
                return s
            rows = self._conn.execute("SELECT * FROM sessions WHERE name = ?", (ref,)).fetchall()
            if len(rows) == 1:
                return self._row_to_session(rows[0])
            return None

    def list_sessions(
        self,
        *,
        caller_id: str | None = None,
        linked_only: bool = False,
    ) -> list[dict[str, Any]]:
        with self._lock:
            if not linked_only or not caller_id:
                rows = self._conn.execute("SELECT * FROM sessions ORDER BY created_at ASC").fetchall()
                return [self._row_to_session(r) for r in rows if r is not None]

            caller = self.get_session(caller_id)
            if caller is None:
                return []
            root_id = caller["parent_id"] or caller["id"]
            rows = self._conn.execute(
                "SELECT * FROM sessions WHERE id = ? OR parent_id = ? ORDER BY created_at ASC",
                (root_id, root_id),
            ).fetchall()
            return [self._row_to_session(r) for r in rows if r is not None]

    def list_children(self, parent_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM sessions WHERE parent_id = ? ORDER BY created_at ASC",
                (parent_id,),
            ).fetchall()
            return [self._row_to_session(r) for r in rows if r is not None]

    def update_session(self, session_id: str, **fields: Any) -> dict[str, Any]:
        if not fields:
            s = self.get_session(session_id)
            if s is None:
                raise RegistryError(f"Session not found: {session_id}")
            return s
        if "state" in fields and fields["state"] not in VALID_STATES:
            raise RegistryError(f"Invalid state: {fields['state']}")

        with self._lock:
            cols: list[str] = []
            vals: list[Any] = []
            for k, v in fields.items():
                if k == "worktree":
                    cols.append("worktree_json = ?")
                    vals.append(json.dumps(v) if v is not None else None)
                elif k == "forked_by_user":
                    cols.append("forked_by_user = ?")
                    vals.append(1 if v else 0)
                else:
                    cols.append(f"{k} = ?")
                    vals.append(v)
            cols.append("updated_at = ?")
            vals.append(now_ts())
            vals.append(session_id)
            cur = self._conn.execute(
                f"UPDATE sessions SET {', '.join(cols)} WHERE id = ?",
                tuple(vals),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                raise RegistryError(f"Session not found: {session_id}")
            return self.get_session(session_id)  # type: ignore[return-value]

    def count_active_children(self, parent_id: str) -> int:
        with self._lock:
            return int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM sessions WHERE parent_id = ? AND state IN ('starting', 'running')",
                    (parent_id,),
                ).fetchone()[0]
            )

    def dismiss_proposal(self, proposal_id: str) -> tuple[bool, str]:
        with self._lock:
            s = self.get_session(proposal_id)
            if s is None:
                return False, f"proposal not found: {proposal_id}"
            if s["state"] != "proposed":
                return False, f"cannot dismiss session in state '{s['state']}'"
            self.update_session(proposal_id, state="dismissed")
            return True, ""

    def expire_proposals(self, now: float | None = None) -> int:
        t = now if now is not None else now_ts()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE sessions SET state = 'dismissed', updated_at = ? "
                "WHERE state = 'proposed' AND proposal_expires_at IS NOT NULL AND proposal_expires_at <= ?",
                (t, t),
            )
            self._conn.commit()
            return cur.rowcount

    def begin_turn(self, session_id: str) -> int:
        with self._lock:
            s = self.get_session(session_id)
            if s is None:
                raise RegistryError(f"Session not found: {session_id}")
            next_turn = int(s["current_turn_id"]) + 1
            self.update_session(session_id, state="running", current_turn_id=next_turn)
            return next_turn

    def end_turn(self, session_id: str, new_state: str = "idle", last_report: str | None = None) -> dict[str, Any]:
        updates: dict[str, Any] = {"state": new_state}
        if last_report is not None:
            updates["last_report"] = last_report
        return self.update_session(session_id, **updates)

    def reparent_session(self, session_id: str, new_parent_id: str) -> dict[str, Any]:
        """Move a session under another root session (depth 0), migrating pending notifications."""
        with self._lock:
            child = self.get_session(session_id)
            if child is None:
                raise RegistryError(f"Session not found: {session_id}")
            new_parent = self.get_session(new_parent_id)
            if new_parent is None:
                raise RegistryError(f"Target parent session not found: {new_parent_id}")
            if child["id"] == new_parent["id"]:
                raise RegistryError("Cannot move a session under itself")
            if new_parent.get("parent_id") is not None or int(new_parent.get("depth") or 0) != 0:
                raise RegistryError(f"Target parent {new_parent['id']} must be a root session (depth 0)")
            if new_parent["state"] in ("archived", "dismissed"):
                raise RegistryError(f"Cannot move under {new_parent['state']} parent {new_parent['id']}")
            grandkids = self._conn.execute(
                "SELECT COUNT(*) FROM sessions WHERE parent_id = ?",
                (child["id"],),
            ).fetchone()[0]
            if grandkids > 0:
                raise RegistryError(f"Cannot move root session {child['id']} that has {grandkids} child session(s)")
            if child.get("parent_id") == new_parent["id"]:
                return child

            ts = now_ts()
            self._conn.execute(
                "UPDATE sessions SET parent_id = ?, depth = 1, updated_at = ? WHERE id = ?",
                (new_parent["id"], ts, child["id"]),
            )
            self._conn.execute(
                "UPDATE notifications SET parent_id = ? WHERE child_id = ? AND delivered_at IS NULL",
                (new_parent["id"], child["id"]),
            )
            self._conn.commit()
            return self.get_session(child["id"])  # type: ignore[return-value]

    # --- Messages ---

    def enqueue_message(self, *, from_id: str, to_id: str, body: str, kind: str) -> dict[str, Any]:
        if kind not in ("user", "agent", "system"):
            raise RegistryError(f"Invalid message kind: {kind}")
        mid = new_id("msg")
        ts = now_ts()
        with self._lock:
            if kind == "user":
                self._conn.execute(
                    "UPDATE sessions SET auto_wake_count = 0, updated_at = ? WHERE id = ?",
                    (ts, to_id),
                )
            self._conn.execute(
                "INSERT INTO messages (id, from_id, to_id, body, kind, created_at, delivered_at) "
                "VALUES (?, ?, ?, ?, ?, ?, NULL)",
                (mid, from_id, to_id, body, kind, ts),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM messages WHERE id = ?", (mid,)).fetchone()
            return dict(row)

    def pop_next_message(self, to_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM messages WHERE to_id = ? AND delivered_at IS NULL ORDER BY created_at ASC, rowid ASC LIMIT 1",
                (to_id,),
            ).fetchone()
            if row is None:
                return None
            ts = now_ts()
            self._conn.execute("UPDATE messages SET delivered_at = ? WHERE id = ?", (ts, row["id"]))
            self._conn.commit()
            d = dict(row)
            d["delivered_at"] = ts
            return d

    def has_pending_messages(self, to_id: str) -> bool:
        with self._lock:
            cnt = self._conn.execute(
                "SELECT COUNT(*) FROM messages WHERE to_id = ? AND delivered_at IS NULL",
                (to_id,),
            ).fetchone()[0]
            return cnt > 0

    # --- Notifications & turn reports ---

    def record_turn_report(
        self,
        *,
        session_id: str,
        turn_id: int,
        recap: str,
        ask: str | None = None,
        actions: list[str] | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO turn_reports (session_id, turn_id, recap, ask, actions_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    session_id,
                    turn_id,
                    recap,
                    ask,
                    json.dumps(actions) if actions is not None else None,
                    now_ts(),
                ),
            )
            self._conn.commit()

    def get_turn_report(self, session_id: str, turn_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM turn_reports WHERE session_id = ? AND turn_id = ?",
                (session_id, turn_id),
            ).fetchone()
            if row is None:
                return None
            d = dict(row)
            d["actions"] = json.loads(d["actions_json"]) if d.get("actions_json") else []
            del d["actions_json"]
            return d

    def create_notification(
        self,
        *,
        parent_id: str,
        child_id: str,
        turn_id: int,
        report: str,
        full_report_ref: str = "",
    ) -> dict[str, Any]:
        nid = new_id("ntf")
        ts = now_ts()
        with self._lock:
            self._conn.execute(
                "INSERT INTO notifications (id, parent_id, child_id, turn_id, report, full_report_ref, created_at, delivered_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                (nid, parent_id, child_id, turn_id, report, full_report_ref, ts),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM notifications WHERE id = ?", (nid,)).fetchone()
            return dict(row)

    def drain_notifications(self, parent_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM notifications WHERE parent_id = ? AND delivered_at IS NULL ORDER BY created_at ASC, rowid ASC",
                (parent_id,),
            ).fetchall()
            if not rows:
                return []
            ts = now_ts()
            ids = [(ts, r["id"]) for r in rows]
            self._conn.executemany("UPDATE notifications SET delivered_at = ? WHERE id = ?", ids)
            self._conn.commit()
            return [dict(r) for r in rows]

    def increment_auto_wake(self, session_id: str) -> int:
        with self._lock:
            s = self.get_session(session_id)
            if s is None:
                raise RegistryError(f"Session not found: {session_id}")
            new_cnt = int(s["auto_wake_count"]) + 1
            self.update_session(session_id, auto_wake_count=new_cnt)
            return new_cnt

    def find_external_root(self, conversation_id: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            marker = f"external:{conversation_id}" if conversation_id else "external"
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE acp_session_id = ? AND parent_id IS NULL "
                "ORDER BY created_at ASC LIMIT 1",
                (marker,),
            ).fetchone()
            return self._row_to_session(row)

    def find_by_acp_session_id(self, acp_session_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE acp_session_id = ? AND state NOT IN ('dismissed', 'archived') "
                "ORDER BY created_at DESC LIMIT 1",
                (acp_session_id,),
            ).fetchone()
            return self._row_to_session(row)

    def list_pending_notifications(self, parent_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if parent_id is not None:
                rows = self._conn.execute(
                    "SELECT * FROM notifications WHERE parent_id = ? AND delivered_at IS NULL "
                    "ORDER BY created_at ASC, rowid ASC",
                    (parent_id,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM notifications WHERE delivered_at IS NULL "
                    "ORDER BY created_at ASC, rowid ASC"
                ).fetchall()
            return [dict(r) for r in rows]

    def ack_notifications(self, parent_id: str, notification_ids: list[str] | None = None) -> int:
        ts = now_ts()
        with self._lock:
            if notification_ids:
                placeholders = ",".join("?" for _ in notification_ids)
                cur = self._conn.execute(
                    f"UPDATE notifications SET delivered_at = ? "
                    f"WHERE parent_id = ? AND delivered_at IS NULL AND id IN ({placeholders})",
                    [ts, parent_id, *notification_ids],
                )
            else:
                cur = self._conn.execute(
                    "UPDATE notifications SET delivered_at = ? WHERE parent_id = ? AND delivered_at IS NULL",
                    (ts, parent_id),
                )
            self._conn.commit()
            return int(cur.rowcount)

    # --- Transcript events ---

    def append_event(self, *, session_id: str, turn_id: int, role: str, text: str) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO events (session_id, turn_id, role, text, created_at) VALUES (?, ?, ?, ?, ?)",
                (session_id, turn_id, role, text, now_ts()),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def update_event_text(self, event_id: int, text: str) -> None:
        with self._lock:
            self._conn.execute("UPDATE events SET text = ? WHERE id = ?", (text, int(event_id)))
            self._conn.commit()

    def read_transcript(
        self,
        session_id: str,
        *,
        before: int | None = None,
        limit: int = 40,
    ) -> tuple[list[dict[str, Any]], int | None]:
        limit = max(1, min(limit, 200))
        with self._lock:
            if before is not None:
                rows = self._conn.execute(
                    "SELECT * FROM events WHERE session_id = ? AND id < ? ORDER BY id DESC LIMIT ?",
                    (session_id, before, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM events WHERE session_id = ? ORDER BY id DESC LIMIT ?",
                    (session_id, limit),
                ).fetchall()
            items = [dict(r) for r in reversed(rows)]
            next_cursor: int | None = None
            if items:
                oldest_id = items[0]["id"]
                older = self._conn.execute(
                    "SELECT 1 FROM events WHERE session_id = ? AND id < ? LIMIT 1",
                    (session_id, oldest_id),
                ).fetchone()
                if older is not None:
                    next_cursor = int(oldest_id)
            return items, next_cursor
