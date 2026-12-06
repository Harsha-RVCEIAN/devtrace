"""
app/services/local_git_sync_service.py

Imports commits from a local git checkout (the coding agent's workspace) and
helps map that checkout to a DevTrace project.

Why a local path in addition to GitHub sync:
    - the MCP server runs next to the agent, so commits show up in DevTrace the
      moment they are made, before any push;
    - it needs no GitHub OAuth token.

Commits already in the project (by hash) are skipped, so this is idempotent and
safe to combine with GitHub sync. Ingestion goes through
commit_service.ingest_commit_with_changes, which also attaches any pending
(uncommitted) changes that MCP recorded for the committed files.
"""

from datetime import datetime
import subprocess
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import GitCommit
from app.schemas.commit import CodeChangeItem, CommitCreate
from app.services.commit_service import ingest_commit_with_changes
from integrations.git.collector import collect_commit_metadata


def run_git(repo_path: str, *args: str) -> str:
    """Run a git command in repo_path and return stdout ('' on failure)."""
    try:
        result = subprocess.run(
            ["git", "-C", repo_path, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=True,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError):
        return ""
    return result.stdout.strip()


def repo_root(path: str) -> str | None:
    """Absolute root of the git checkout containing `path`, or None."""
    return run_git(path, "rev-parse", "--show-toplevel") or None


def github_slug_from_remote(repo_path: str) -> str | None:
    """'owner/repo' (lower-case) from the checkout's origin remote, for HTTPS or SSH remotes."""
    url = run_git(repo_path, "remote", "get-url", "origin")
    if "github.com" not in url:
        return None
    tail = url.replace("git@github.com:", "github.com/").split("github.com/", 1)[1]
    tail = tail.strip().rstrip("/")
    if tail.endswith(".git"):
        tail = tail[:-4]
    parts = [p for p in tail.split("/") if p]
    return f"{parts[0]}/{parts[1]}".lower() if len(parts) >= 2 else None


def slug_from_repository_url(url: str | None) -> str | None:
    if not url or "github.com/" not in url:
        return None
    tail = url.split("github.com/", 1)[1].strip().rstrip("/")
    if tail.endswith(".git"):
        tail = tail[:-4]
    parts = [p for p in tail.split("/") if p]
    return f"{parts[0]}/{parts[1]}".lower() if len(parts) >= 2 else None


def path_status(repo_path: str, relative_path: str) -> str:
    """'clean', 'modified' or 'untracked' for one file in the working tree."""
    out = run_git(repo_path, "status", "--porcelain", "--", relative_path)
    if not out:
        return "clean"
    return "untracked" if out.startswith("??") else "modified"


def sync_local_repo_commits(
    db: Session,
    *,
    project_id: UUID,
    user_id: UUID,
    repo_path: str,
    limit: int = 30,
) -> dict:
    """Import the most recent `limit` commits of HEAD that the project does not have yet."""
    hashes = run_git(repo_path, "log", f"-n{max(1, limit)}", "--format=%H").splitlines()
    if not hashes:
        return {"synced_commits": 0, "skipped_commits": 0, "total_changes": 0}

    existing = set(
        db.scalars(select(GitCommit.commit_hash).where(GitCommit.project_id == project_id)).all()
    )
    synced = skipped = total_changes = 0
    for sha in reversed(hashes):  # oldest first, so pending changes attach to the right commit
        if sha in existing:
            skipped += 1
            continue
        meta = collect_commit_metadata(repo_path, sha)
        changes = [
            CodeChangeItem(
                file_path=c["file_path"],
                change_type=c["change_type"],
                origin="human",
                lines_added=c.get("lines_added"),
                lines_deleted=c.get("lines_deleted"),
            )
            for c in meta["changes"]
        ]
        ingest_commit_with_changes(
            db,
            CommitCreate(
                project_id=project_id,
                commit_hash=meta["commit_hash"],
                message=meta["message"],
                commit_time=datetime.fromisoformat(meta["commit_time"]),
                changes=changes,
            ),
            user_id=user_id,
        )
        existing.add(sha)
        synced += 1
        total_changes += len(changes)

    return {"synced_commits": synced, "skipped_commits": skipped, "total_changes": total_changes}
