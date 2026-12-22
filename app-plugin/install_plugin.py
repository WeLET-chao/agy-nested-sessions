#!/usr/bin/env python3
"""Install agy-nested-sessions plugin into ~/.gemini/config/plugins/agy-nested-sessions/ or Windows via --wsl."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys

PLUGIN_SRC = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(PLUGIN_SRC)
DEFAULT_DEST = os.path.expanduser("~/.gemini/config/plugins/agy-nested-sessions")


def build_wsl_mcp_config(
    repo_root: str,
    *,
    state_dir: str = "~/.agy-sessions",
    distro: str = "",
) -> dict:
    """Build mcp_config.json launching the WSL MCP server from Windows Antigravity Desktop."""
    server_py = os.path.join(repo_root, "app-plugin", "server", "app_mcp_server.py")
    app_html = os.path.join(repo_root, "app-plugin", "ui", "dist", "app.html")
    args: list[str] = []
    if distro.strip():
        args.extend(["-d", distro.strip()])
    args.extend(
        [
            "--",
            "python3",
            server_py,
            "--state-dir",
            state_dir,
            "--repo-path",
            repo_root,
            "--app-html",
            app_html,
        ]
    )
    return {
        "mcpServers": {
            "nested_sessions": {
                "command": "wsl.exe",
                "args": args,
            }
        }
    }


def detect_windows_plugin_dest() -> str:
    """Detect the Windows Antigravity plugin destination path from inside WSL."""
    try:
        win_profile = subprocess.run(
            ["cmd.exe", "/c", "echo", "%USERPROFILE%"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=5,
            check=True,
        ).stdout.strip()
    except Exception as exc:
        raise RuntimeError(
            "Unable to query Windows %USERPROFILE% via cmd.exe; pass an explicit destination path instead."
        ) from exc
    if not win_profile or win_profile == "%USERPROFILE%":
        raise RuntimeError("Windows %USERPROFILE% resolved empty; pass an explicit destination path instead.")
    try:
        wsl_home = subprocess.run(
            ["wslpath", "-u", win_profile],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=5,
            check=True,
        ).stdout.strip()
    except Exception as exc:
        raise RuntimeError(f"Failed to convert Windows path {win_profile!r} via wslpath: {exc}") from exc
    return os.path.join(wsl_home, ".gemini", "config", "plugins", "agy-nested-sessions")


def install_plugin(
    dest: str = DEFAULT_DEST,
    *,
    wsl_bridge: bool = False,
    wsl_distro: str = "",
) -> str:
    app_html = os.path.join(PLUGIN_SRC, "ui", "dist", "app.html")
    if not os.path.exists(app_html):
        raise FileNotFoundError(
            f"Missing built UI bundle {app_html}. Run 'npm run build' in app-plugin/ui first."
        )

    dest = os.path.abspath(os.path.expanduser(dest))
    if os.path.exists(dest):
        shutil.rmtree(dest)
    os.makedirs(dest, exist_ok=True)

    for rel in ("plugin.json", "README.md"):
        shutil.copy2(os.path.join(PLUGIN_SRC, rel), os.path.join(dest, rel))

    if wsl_bridge:
        mcp_cfg = build_wsl_mcp_config(REPO_ROOT, distro=wsl_distro)
    else:
        with open(os.path.join(PLUGIN_SRC, "mcp_config.json"), "r", encoding="utf-8") as f:
            mcp_cfg = json.load(f)
        args = mcp_cfg.get("mcpServers", {}).get("nested_sessions", {}).get("args")
        if isinstance(args, list) and "--repo-path" not in args:
            args.extend(["--repo-path", REPO_ROOT])
    with open(os.path.join(dest, "mcp_config.json"), "w", encoding="utf-8") as f:
        json.dump(mcp_cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")

    for sub in ("assets", "rules", "skills"):
        shutil.copytree(os.path.join(PLUGIN_SRC, sub), os.path.join(dest, sub))

    os.makedirs(os.path.join(dest, "server"), exist_ok=True)
    shutil.copy2(
        os.path.join(PLUGIN_SRC, "server", "app_mcp_server.py"),
        os.path.join(dest, "server", "app_mcp_server.py"),
    )

    os.makedirs(os.path.join(dest, "ui", "dist"), exist_ok=True)
    shutil.copy2(app_html, os.path.join(dest, "ui", "dist", "app.html"))
    card_html = os.path.join(PLUGIN_SRC, "ui", "dist", "card.html")
    if os.path.exists(card_html):
        shutil.copy2(card_html, os.path.join(dest, "ui", "dist", "card.html"))
    return dest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install agy-nested-sessions Antigravity plugin")
    parser.add_argument("dest", nargs="?", default=None, help="Optional destination plugin directory")
    parser.add_argument(
        "--wsl",
        action="store_true",
        help="Install to Windows Antigravity plugin dir and launch MCP server inside WSL via wsl.exe",
    )
    parser.add_argument(
        "--wsl-distro",
        default=os.environ.get("WSL_DISTRO_NAME", ""),
        help="WSL distro name for wsl.exe -d (defaults to $WSL_DISTRO_NAME)",
    )
    args = parser.parse_args(argv)
    if args.wsl:
        dest = args.dest or detect_windows_plugin_dest()
        out = install_plugin(dest, wsl_bridge=True, wsl_distro=args.wsl_distro)
    else:
        out = install_plugin(args.dest or DEFAULT_DEST)
    print(f"Installed agy-nested-sessions plugin to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
