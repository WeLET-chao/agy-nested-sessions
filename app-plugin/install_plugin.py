#!/usr/bin/env python3
"""Install agy-nested-sessions plugin into ~/.gemini/config/plugins/agy-nested-sessions/."""

from __future__ import annotations

import json
import os
import shutil
import sys

PLUGIN_SRC = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(PLUGIN_SRC)
DEFAULT_DEST = os.path.expanduser("~/.gemini/config/plugins/agy-nested-sessions")


def install_plugin(dest: str = DEFAULT_DEST) -> str:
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
    return dest


def main() -> int:
    dest = install_plugin(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_DEST)
    print(f"Installed agy-nested-sessions plugin to {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
