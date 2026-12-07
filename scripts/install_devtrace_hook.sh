#!/usr/bin/env bash
# Install a git post-commit hook in a workspace repo that syncs each new commit
# to DevTrace in the background, so coding agents never need to call sync_commits.
#
# Usage: scripts/install_devtrace_hook.sh <workspace repo> <devtrace user email>
set -euo pipefail

target="${1:?usage: $0 <workspace repo> <devtrace user email>}"
email="${2:?usage: $0 <workspace repo> <devtrace user email>}"
devtrace="$(cd "$(dirname "$0")/.." && pwd)"
hooks="$(git -C "$target" rev-parse --absolute-git-dir)/hooks"
hook="$hooks/post-commit"

if [ -e "$hook" ] && ! grep -q "devtrace-sync" "$hook"; then
  echo "A post-commit hook already exists at $hook; add this line to it yourself:" >&2
  echo "  (DEVTRACE_USER_EMAIL='$email' PYTHONPATH='$devtrace' '$devtrace/.venv/bin/python' -m integrations.mcp.sync_hook \"\$(git rev-parse --show-toplevel)\" >/dev/null 2>&1 &) # devtrace-sync" >&2
  exit 1
fi

mkdir -p "$hooks"
cat > "$hook" <<HOOK
#!/bin/sh
# devtrace-sync: import this commit into DevTrace in the background (never blocks or fails the commit)
top="\$(git rev-parse --show-toplevel)"
(cd '$devtrace' && DEVTRACE_USER_EMAIL='$email' PYTHONPATH='$devtrace' '$devtrace/.venv/bin/python' -m integrations.mcp.sync_hook "\$top" >/dev/null 2>&1 &)
HOOK
chmod +x "$hook"
echo "Installed $hook"
