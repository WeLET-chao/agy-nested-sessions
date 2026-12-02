"""Git worktree helpers for isolated child sessions (never auto-merges or pushes)."""

from __future__ import annotations

import os
import re
import subprocess
from typing import Any


class WorktreeError(Exception):
    """Raised when git worktree setup fails."""


def _run_git(cwd: str, args: list[str]) -> str:
    proc = subprocess.run(
        ["git"] + args,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if proc.returncode != 0:
        raise WorktreeError(f"git {' '.join(args)} failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc.stdout.strip()


def is_git_repo(cwd: str) -> bool:
    if not os.path.isdir(cwd):
        return False
    proc = subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    return proc.returncode == 0 and proc.stdout.strip() == "true"


def get_repo_root(cwd: str) -> str:
    return _run_git(cwd, ["rev-parse", "--show-toplevel"])


def get_current_branch_or_head(cwd: str) -> str:
    proc = subprocess.run(
        ["git", "symbolic-ref", "--short", "HEAD"],
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    return _run_git(cwd, ["rev-parse", "HEAD"])


def create_worktree(
    repo_cwd: str,
    session_id: str,
    *,
    branch_name: str | None = None,
    base_branch: str | None = None,
    worktree_root: str | None = None,
) -> dict[str, str]:
    """Create an isolated git worktree + new branch for a child session."""
    if not is_git_repo(repo_cwd):
        raise WorktreeError(f"Not a git repository: {repo_cwd} (pass isolation='shared' for non-git directories)")
    repo_root = get_repo_root(repo_cwd)
    if not base_branch:
        head_proc = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"],
            cwd=repo_root,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if head_proc.returncode != 0:
            raise WorktreeError(
                f"Git repository has no commits yet (unborn HEAD): {repo_root}. "
                "Create an initial commit first (e.g. git commit --allow-empty -m 'init') or pass isolation='shared'."
            )
    base = base_branch or get_current_branch_or_head(repo_root)

    safe_sid = re.sub(r"[^a-zA-Z0-9_-]", "-", session_id)
    branch = branch_name or f"agy/{safe_sid}"

    if worktree_root is None:
        worktree_root = os.path.expanduser("~/.agy-sessions/worktrees")
    os.makedirs(worktree_root, exist_ok=True)
    wt_path = os.path.join(worktree_root, safe_sid)

    _run_git(repo_root, ["worktree", "add", "-b", branch, wt_path, base])
    return {"path": wt_path, "branch": branch, "base": base, "repo_root": repo_root}


def remove_worktree(repo_cwd: str, worktree_path: str, *, force: bool = True) -> None:
    """Remove a worktree directory (does not merge or push)."""
    if not os.path.exists(worktree_path):
        return
    args = ["worktree", "remove"]
    if force:
        args.append("--force")
    args.append(worktree_path)
    _run_git(repo_cwd, args)


def get_worktree_status(
    cwd: str,
    *,
    base_branch: str | None = None,
    max_chars: int = 4000,
) -> dict[str, Any]:
    """Read-only git status and diff summary for a session workspace or worktree."""
    if not is_git_repo(cwd):
        return {"is_git": False, "cwd": cwd, "branch": "", "status": "", "diff_stat": ""}

    branch = get_current_branch_or_head(cwd)
    status_proc = subprocess.run(
        ["git", "status", "--short"],
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    diff_proc = subprocess.run(
        ["git", "diff", "--stat"],
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    diff_parts: list[str] = []
    wt_diff = diff_proc.stdout.strip()
    if wt_diff:
        diff_parts.append("[Working tree]\n" + wt_diff)

    if base_branch:
        verify = subprocess.run(
            ["git", "rev-parse", "--verify", base_branch],
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if verify.returncode == 0:
            branch_diff = subprocess.run(
                ["git", "diff", "--stat", f"{base_branch}...HEAD"],
                cwd=cwd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            ).stdout.strip()
            if branch_diff:
                diff_parts.append(f"[Commits vs {base_branch}]\n" + branch_diff)

    status_txt = status_proc.stdout.strip()
    diff_txt = "\n\n".join(diff_parts)
    if len(status_txt) > max_chars:
        status_txt = status_txt[: max_chars - 1] + "…"
    if len(diff_txt) > max_chars:
        diff_txt = diff_txt[: max_chars - 1] + "…"
    return {
        "is_git": True,
        "cwd": cwd,
        "branch": branch,
        "status": status_txt,
        "diff_stat": diff_txt,
    }


def read_worktree_head_branch(cwd: str) -> str:
    """Fast subprocess-free read of the current git branch or short HEAD SHA for a worktree."""
    if not cwd or not os.path.isdir(cwd):
        return ""
    dot_git = os.path.join(cwd, ".git")
    git_dir = ""
    try:
        if os.path.isdir(dot_git):
            git_dir = dot_git
        elif os.path.isfile(dot_git):
            with open(dot_git, "r", encoding="utf-8", errors="replace") as f:
                first_line = f.readline().strip()
            if first_line.startswith("gitdir:"):
                raw_dir = first_line[len("gitdir:") :].strip()
                git_dir = raw_dir if os.path.isabs(raw_dir) else os.path.abspath(os.path.join(cwd, raw_dir))
        if not git_dir:
            return ""
        head_file = os.path.join(git_dir, "HEAD")
        with open(head_file, "r", encoding="utf-8", errors="replace") as f:
            head = f.readline().strip()
        if head.startswith("ref: refs/heads/"):
            return head[len("ref: refs/heads/") :].strip()
        if head.startswith("ref: "):
            return head[len("ref: ") :].strip()
        if len(head) >= 7 and all(c in "0123456789abcdefABCDEF" for c in head):
            return head[:7]
    except OSError:
        return ""
    return ""
