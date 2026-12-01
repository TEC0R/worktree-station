#!/usr/bin/env zsh
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Terry Cornelusse
# `wts claude-close`: closes a session's Claude (terminal through the link, panel through its
# window) and fails loudly when it could not. Claudes are `sleep` processes with a session file,
# windows are registry entries, `open` is a fake that records the link. Nothing reaches VS Code.
#   zsh tests/wts-claude-close.zsh
emulate -L zsh
setopt pipefail

ROOT="${0:A:h:h}"
TMP="$(mktemp -d)"
PIDS=()
trap 'kill $PIDS 2>/dev/null; rm -rf "$TMP"' EXIT
mkdir -p "$TMP/bin" "$TMP/home" "$TMP/wt/dbt/models" "$TMP/wt/looker" "$TMP/other"
SID=20261127-151841
WT="$TMP/wt"

# Stands in for the extension's claude-close: kills FAKE_KILL_PID, the terminal it launched.
print -r -- '#!/bin/sh
printf "%s\n" "$1" >> "$OPEN_LOG"
case "$1" in *claude-close*) [ -n "$FAKE_KILL_PID" ] && kill "$FAKE_KILL_PID" ;; esac
exit 0' > "$TMP/bin/open"
chmod +x "$TMP/bin/open"
# Stands in for wts-api.py: one session, two worktrees on disk.
print -r -- "import json
print(json.dumps({'sessions': [{'id': '$SID', 'worktrees': [
  {'path': '$WT/dbt', 'exists': True}, {'path': '$WT/looker', 'exists': True}]}]}))" > "$TMP/api.py"

export OPEN_LOG="$TMP/open.log" WTS_CONFIG_DIR="$TMP/cfg" HOME="$TMP/home" \
  CLAUDE_CONFIG_DIR="$TMP/claude" WTS_API="$TMP/api.py"
WIN="$WTS_CONFIG_DIR/windows"
fails=0

wts() { PATH="$TMP/bin:$PATH" DOTFILES="$ROOT" zsh "$ROOT/bin/wts" "$@" >"$TMP/out" 2>"$TMP/err"; }
check() {  # label, condition (eval'd)
  if eval "$2"; then print -r -- "ok   $1"; else print -r -- "FAIL $1"; (( fails++ )); fi
}
reset() { rm -rf "$OPEN_LOG" "$WTS_CONFIG_DIR" "$CLAUDE_CONFIG_DIR"; mkdir -p "$WIN" "$CLAUDE_CONFIG_DIR/sessions"; }
# A live process reparented away from this shell, so a kill leaves no zombie that looks alive.
spawn() { local p; p=$(sleep 60 >/dev/null 2>&1 & print $!); PIDS+=$p; print $p; }
claude() {  # pid, cwd, entrypoint
  print -r -- "{\"pid\": $1, \"cwd\": \"$2\", \"entrypoint\": \"$3\"}" > "$CLAUDE_CONFIG_DIR/sessions/$1.json"
}
window() {  # pid, age in s, folders...
  local pid=$1 age=$2; shift 2
  local now=$(( $(date +%s) - age ))000 list=""
  for f in "$@"; do list+="${list:+, }\"$f\""; done
  print -r -- "{\"pid\": $pid, \"workspaceFile\": \"\", \"folders\": [$list], \"updatedAt\": $now}" > "$WIN/$pid.json"
}
# Plays a window honouring its close request: kills the Claude it holds.
honour() {  # window pid, claude pid
  ( for i in {1..50}; do [[ -f "$WIN/close-$1.request" ]] && { kill $2; exit 0; }; sleep 0.1; done ) &
}
alive() { kill -0 $1 2>/dev/null; }

reset; claude 999999 "$WT/dbt" claude-vscode; claude "$(spawn)" "$TMP/other" claude-vscode
wts claude-close "$SID"; rc=$?
check "no live Claude in the session: error, nothing sent" \
  '(( rc != 0 )) && grep -q "no Claude running in session $SID" "$TMP/err" && [[ ! -s "$OPEN_LOG" ]] && [[ -z "$(print -r -- $WIN/*.request(N))" ]]'

reset; p=$(spawn); claude $p "$WT/dbt/models" claude-vscode; window 501 0 "$WT/dbt" "$WT/looker"; honour 501 $p
wts claude-close "$SID"; rc=$?
check "panel, window alone on the session: window asked to close, success" \
  '(( rc == 0 )) && [[ -f "$WIN/close-501.request" ]] && ! alive $p && grep -q "1 window(s) closed" "$TMP/out"'
check "panel: no link sent" '[[ ! -s "$OPEN_LOG" ]]'

reset; p=$(spawn); claude $p "$WT/dbt" claude-vscode; window 502 0 "$WT/dbt" "$TMP/other"
wts claude-close "$SID"; rc=$?
check "window shared with other folders: refused, nothing closed" \
  '(( rc != 0 )) && [[ ! -f "$WIN/close-502.request" ]] && alive $p && grep -q "also holds: .*other" "$TMP/err"'

reset; p=$(spawn); claude $p "$WT/dbt" claude-vscode; window 503 200 "$WT/dbt" "$WT/looker"
wts claude-close "$SID"; rc=$?
check "only a stale window: error, no request" \
  '(( rc != 0 )) && [[ ! -f "$WIN/close-503.request" ]] && grep -q "no VS Code window holds the session" "$TMP/err"'

reset; p=$(spawn); claude $p "$WT/dbt" claude-vscode; window 504 0 "$WT/dbt" "$WT/looker"
WTS_CLOSE_WAIT=1 wts claude-close "$SID"; rc=$?
check "window does not close: error after the wait, with the pid" \
  '(( rc != 0 )) && [[ -f "$WIN/close-504.request" ]] && grep -q "still running after 1 s (pid $p" "$TMP/err"'

reset; p=$(spawn); claude $p "$WT/looker" cli; window 505 0 "$WT/dbt" "$WT/looker"
FAKE_KILL_PID=$p wts claude-close "$SID"; rc=$?
check "terminal: closed through the link, window left open" \
  '(( rc == 0 )) && [[ "$(tail -1 "$OPEN_LOG")" == "vscode://tec0r.worktree-station/claude-close?session=$SID" ]] && [[ ! -f "$WIN/close-505.request" ]]'

reset; wts claude-close not-a-session; rc=$?
check "bad session id: refused" '(( rc != 0 )) && grep -q "usage: wts claude-close" "$TMP/err"'

print -r -- "$(( fails )) failure(s)"
(( fails == 0 ))
