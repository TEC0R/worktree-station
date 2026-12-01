#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Terry Cornelusse
"""Close the Claude Code of a session, wherever VS Code runs it, and say whether it worked.

Usage:
    wts-claude-close.py <session timestamp>

A Claude started by the extension in a terminal is disposed by the extension, through the
`claude-close` link. A Claude in the Claude Code panel has no handle the extension can reach:
it lives as long as its window, so that window is asked to close through the window registry,
the way `wts rm` does. A window that also holds folders of another session is never closed.

The result is read, never assumed: every running Claude writes <config>/sessions/<pid>.json
with its pid and cwd. No Claude in the session's worktrees before is an error, one still
alive after the wait is an error too.
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

BIN = Path(__file__).resolve().parent
CONFIG_DIR = Path(os.environ.get("WTS_CONFIG_DIR", Path.home() / ".config" / "wts"))
WINDOWS_DIR = CONFIG_DIR / "windows"
CLAUDE_DIR = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
STALE_S = 90  # same as windows.ts: a window not seen for 90 s is gone
PANEL = "claude-vscode"  # entrypoint written by a Claude running in the Claude Code panel
TERMINAL_WAIT_S = 3


def fail(msg: str) -> int:
    """Print an error on stderr.

    Args:
        msg: the reason, shown after the command name.

    Returns:
        The exit code to return: 1.
    """
    print(f"wts claude-close: {msg}", file=sys.stderr)
    return 1


def pid_alive(pid: int) -> bool:
    """True while a process with this pid exists, whoever owns it."""
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (ProcessLookupError, OverflowError):
        return False
    return True


def under(path: str, roots: set) -> bool:
    """True when `path` is one of `roots` or sits below one of them."""
    p = os.path.realpath(path)
    return any(p == r or p.startswith(r + os.sep) for r in roots)


def live_claudes(roots: set) -> list:
    """Running Claudes whose cwd is in one of these folders.

    A session file can outlive a crashed process, so a pid is trusted only while it is alive.

    Args:
        roots: real paths of the session's worktrees.

    Returns:
        One dict per Claude: pid, cwd, entrypoint ("" when the file has none).
    """
    found = []
    for f in (CLAUDE_DIR / "sessions").glob("*.json"):
        try:
            data = json.loads(f.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        pid, cwd = data.get("pid"), data.get("cwd")
        if isinstance(pid, int) and isinstance(cwd, str) and under(cwd, roots) and pid_alive(pid):
            found.append({"pid": pid, "cwd": cwd, "entrypoint": data.get("entrypoint", "")})
    return found


def windows_holding(roots: set) -> list:
    """Live VS Code windows with one of these folders open.

    Args:
        roots: real paths of the session's worktrees.

    Returns:
        One dict per window: pid, and `foreign`, the folders it holds outside the session.
    """
    out = []
    if not WINDOWS_DIR.is_dir():
        return out
    now = time.time()
    for f in WINDOWS_DIR.glob("*.json"):
        try:
            info = json.loads(f.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if now - info.get("updatedAt", 0) / 1000 > STALE_S:
            continue
        folders = [os.path.realpath(x) for x in info.get("folders", [])]
        if roots & set(folders):
            out.append({"pid": info["pid"], "foreign": [x for x in folders if x not in roots]})
    return out


def wait_closed(roots: set, seconds: float) -> list:
    """Poll until no Claude runs in the session or the time is up.

    Returns:
        The Claudes still running at the end (empty when all closed).
    """
    deadline = time.time() + seconds
    while True:
        left = live_claudes(roots)
        if not left or time.time() >= deadline:
            return left
        time.sleep(0.2)


def open_uri(uri: str) -> bool:
    """Hand a vscode:// link to the OS, like wts_open_uri in bin/wts."""
    cmd = ["open", uri] if sys.platform == "darwin" else ["xdg-open", uri]
    try:
        return subprocess.run(cmd, capture_output=True, check=False).returncode == 0
    except OSError:
        return False


def main() -> int:
    """Close the Claude of the session named on the command line; 0 only when it is gone."""
    args = sys.argv[1:]
    for a in args:
        if a in ("--brief", "--background"):
            return fail(f"{a} only applies to wts claude")
        if a.startswith("-"):
            return fail(f"unknown option: {a}")
    if len(args) != 1 or not re.fullmatch(r"\d{8}-\d{6}", args[0]):
        return fail("usage: wts claude-close <session timestamp, e.g. 20261125-110907>")
    sid = args[0]

    api_script = os.environ.get("WTS_API", str(BIN / "wts-api.py"))
    api = subprocess.run([sys.executable, api_script, "sessions"], capture_output=True, text=True, check=False)
    if api.returncode != 0:
        return fail(f"cannot list sessions: {api.stderr.strip()}")
    session = next((s for s in json.loads(api.stdout)["sessions"] if s["id"] == sid), None)
    if not session:
        return fail(f"no session {sid}")
    roots = {os.path.realpath(w["path"]) for w in session["worktrees"] if w.get("exists")}

    running = live_claudes(roots)
    if not running:
        return fail(f"no Claude running in session {sid}: nothing to close")

    # A Claude outside the panel may be a terminal of the extension: only it can dispose it.
    if any(c["entrypoint"] != PANEL for c in running):
        scheme = os.environ.get("WTS_VSCODE_SCHEME", "vscode")
        if open_uri(f"{scheme}://tec0r.worktree-station/claude-close?session={sid}"):
            running = wait_closed(roots, TERMINAL_WAIT_S)
        if not running:
            print(f"Claude closed in session {sid}")
            return 0

    windows = windows_holding(roots)
    if not windows:
        pids = ", ".join(f"{c['pid']} ({c['entrypoint'] or 'unknown entrypoint'})" for c in running)
        return fail(
            f"Claude still running in session {sid} (pid {pids}) and no VS Code window holds the session:"
            " it runs outside VS Code, or its window was opened before the last install (reload it)"
        )
    shared = [w for w in windows if w["foreign"]]
    if shared:
        lines = [f"window {w['pid']} also holds: {', '.join(w['foreign'])}" for w in shared]
        return fail(
            "the session's window also holds other folders, nothing closed:\n  "
            + "\n  ".join(lines)
            + f"\nopen the session alone (wts open {sid}) or close its Claude by hand"
        )
    for w in windows:
        (WINDOWS_DIR / f"close-{w['pid']}.request").write_text(str(int(time.time() * 1000)))

    wait = float(os.environ.get("WTS_CLOSE_WAIT", "10"))
    left = wait_closed(roots, wait)
    if left:
        pids = ", ".join(f"{c['pid']} ({c['entrypoint'] or 'unknown entrypoint'})" for c in left)
        return fail(
            f"asked {len(windows)} window(s) to close, Claude still running after {wait:g} s (pid {pids}):"
            " VS Code may be asking to save a file, or the window predates the last install (reload it)"
        )
    print(f"Claude closed in session {sid} ({len(windows)} window(s) closed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
