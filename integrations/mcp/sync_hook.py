"""
integrations/mcp/sync_hook.py

Run from a git post-commit hook so new commits reach DevTrace without the agent
calling sync_commits. Silent and never fails the commit: if the repo is not a
DevTrace project, or the database is unreachable, it just exits.

    DEVTRACE_USER_EMAIL=<you> PYTHONPATH=<devtrace repo> \
        <devtrace repo>/.venv/bin/python -m integrations.mcp.sync_hook <repo path>
"""

import sys

from app.db.session import SessionLocal
from integrations.mcp import tools as mcp_tools


def main() -> int:
    repo_path = sys.argv[1] if len(sys.argv) > 1 else "."
    try:
        with SessionLocal() as db:
            mcp_tools.sync_commits(db, repo_path=repo_path, limit=10)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
