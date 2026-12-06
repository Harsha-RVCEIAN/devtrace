"""
integrations/mcp/tools.py

Controlled, project-scoped tool implementations for the DevTrace MCP server.

Safety invariants:
1. No arbitrary SQL execution — all operations use validated SQLAlchemy service calls.
2. Every call verifies ProjectMember(project_id, user_id) before reading or writing.
3. Writes are limited to the user's own projects: `record_decision` (tagged
   source="agent"), `update_decision`, `link_files` / `unlink_file`, and
   `sync_commits`, which only imports commits that exist in the user's checkout.
4. Missing provenance/rationale explicitly returns "UNKNOWN" instead of fabricating.
"""

from datetime import datetime, timezone
import os
import re
from typing import Any
from uuid import UUID

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models.entities import (
    Alternative,
    CodeChange,
    CodeChangeDecision,
    Decision,
    Evidence,
    Project,
    ProjectMember,
    User,
)
from app.schemas.decision import DecisionCreate, DecisionUpdate
from app.schemas.interaction import InteractionCreate
from app.services.alternative_service import create_alternative, list_decision_alternatives
from app.services.decision_service import (
    create_decision,
    get_decision,
    list_project_decisions,
    update_decision as update_decision_record,
)
from app.services.decision_link_service import link_change_to_decision, unlink_change_from_decision
from app.services.interaction_service import create_interaction
from app.services.local_git_sync_service import (
    github_slug_from_remote,
    path_status,
    repo_root,
    slug_from_repository_url,
    sync_local_repo_commits,
)
from app.services.provenance_service import get_code_change_provenance


_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "when", "what",
    "should", "could", "would", "have", "been", "were", "will", "use", "using",
    "change", "update", "add", "remove", "file", "files", "code", "make",
}


def _extract_keywords(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9_.-]{3,}", text.lower())
    return {t for t in tokens if t not in _STOPWORDS}


def _resolve_user(db: Session, user_id: str | None) -> User:
    raw_user = (user_id or os.getenv("DEVTRACE_USER_ID") or "").strip()
    user: User | None = None
    if raw_user:
        try:
            uid = UUID(raw_user)
        except ValueError as exc:
            raise PermissionError("Invalid user_id UUID.") from exc
        user = db.scalar(select(User).where(User.user_id == uid))
    else:
        raw_email = (os.getenv("DEVTRACE_USER_EMAIL") or "").strip().lower()
        if raw_email:
            user = db.scalar(select(User).where(User.email == raw_email))
    if user is None:
        raise PermissionError(
            "Unauthenticated MCP context. Set DEVTRACE_USER_ID (or DEVTRACE_USER_EMAIL) or pass user_id."
        )
    return user


def _project_for_repo(db: Session, user: User, repo_path: str) -> UUID | None:
    """Find the user's project whose GitHub repository matches the checkout's origin remote."""
    slug = github_slug_from_remote(repo_path)
    if slug is None:
        return None
    projects = db.scalars(
        select(Project)
        .join(ProjectMember, ProjectMember.project_id == Project.project_id)
        .where(ProjectMember.user_id == user.user_id)
    ).all()
    for project in projects:
        if slug_from_repository_url(project.repository_url) == slug:
            return project.project_id
    return None


def resolve_authorized_context(
    db: Session,
    *,
    project_id: str | None = None,
    user_id: str | None = None,
    repo_path: str | None = None,
) -> tuple[UUID, UUID]:
    """
    Resolve (project_uuid, user_uuid) and enforce ProjectMember authorization.

    The user comes from user_id or DEVTRACE_USER_ID / DEVTRACE_USER_EMAIL.
    The project is resolved in this order:
        1. explicit project_id
        2. repo_path (the agent's workspace): its GitHub origin remote is matched
           against the repository_url of the user's projects
        3. DEVTRACE_PROJECT_ID / DEVTRACE_PROJECT_NAME environment variables
        4. the MCP server's current working directory, treated like repo_path
    Membership is checked last, whichever way the project was found.
    """
    user = _resolve_user(db, user_id)

    project_uuid: UUID | None = None
    raw_proj = (project_id or "").strip()
    if raw_proj:
        try:
            project_uuid = UUID(raw_proj)
        except ValueError as exc:
            raise PermissionError("Invalid project_id UUID.") from exc

    if project_uuid is None and repo_path:
        project_uuid = _project_for_repo(db, user, repo_path)
        if project_uuid is None:
            raise PermissionError(
                f"No DevTrace project of this user matches the git remote of {repo_path}. "
                "Import the GitHub repository in DevTrace first, or pass project_id."
            )

    if project_uuid is None:
        raw_env = (os.getenv("DEVTRACE_PROJECT_ID") or "").strip()
        if raw_env:
            try:
                project_uuid = UUID(raw_env)
            except ValueError as exc:
                raise PermissionError("Invalid DEVTRACE_PROJECT_ID UUID.") from exc

    if project_uuid is None:
        raw_name = (os.getenv("DEVTRACE_PROJECT_NAME") or "").strip()
        if raw_name:
            proj = db.scalar(
                select(Project)
                .join(ProjectMember, ProjectMember.project_id == Project.project_id)
                .where(
                    ProjectMember.user_id == user.user_id,
                    Project.project_name == raw_name,
                )
            )
            if proj:
                project_uuid = proj.project_id

    if project_uuid is None:
        project_uuid = _project_for_repo(db, user, os.getcwd())

    if project_uuid is None:
        raise PermissionError(
            "No target project. Pass repo_path (absolute path of the workspace), "
            "or project_id, or set DEVTRACE_PROJECT_ID."
        )

    membership = db.scalar(
        select(ProjectMember).where(
            ProjectMember.project_id == project_uuid,
            ProjectMember.user_id == user.user_id,
        )
    )
    if membership is None:
        raise PermissionError("Project not found or user is not a member.")

    return project_uuid, user.user_id


def why_does_this_exist(
    db: Session,
    *,
    file_path: str,
    line: int | None = None,
    project_id: str | None = None,
    user_id: str | None = None,
    repo_path: str | None = None,
) -> dict[str, Any]:
    """Trace why a file or line range exists via its commits, decisions, and AI interactions."""
    pid, _uid = resolve_authorized_context(db, project_id=project_id, user_id=user_id, repo_path=repo_path)
    cleaned_path = file_path.strip().lstrip("./")

    changes = list(
        db.scalars(
            select(CodeChange)
            .where(CodeChange.project_id == pid, CodeChange.file_path == cleaned_path)
            .order_by(desc(CodeChange.changed_at))
        ).all()
    )

    if not changes:
        all_changes = list(
            db.scalars(
                select(CodeChange)
                .where(CodeChange.project_id == pid)
                .order_by(desc(CodeChange.changed_at))
            ).all()
        )
        changes = [
            c
            for c in all_changes
            if c.file_path.endswith(f"/{cleaned_path}") or c.file_path == cleaned_path
        ]

    if line is not None and changes:
        line_matches = [
            c
            for c in changes
            if c.line_start is not None
            and c.line_end is not None
            and c.line_start <= line <= c.line_end
        ]
        if line_matches:
            changes = line_matches

    if not changes:
        return {
            "file_path": cleaned_path,
            "line": line,
            "provenance_status": "UNKNOWN",
            "message": "No recorded code changes found for this file in DevTrace.",
            "records": [],
        }

    records = []
    has_decision = False
    for ch in changes[:10]:
        prov = get_code_change_provenance(db, ch.change_id)
        if prov is None:
            continue
        if prov.decision is not None:
            has_decision = True
        records.append(prov.model_dump(mode="json"))

    return {
        "file_path": cleaned_path,
        "line": line,
        "provenance_status": "KNOWN" if has_decision else "UNKNOWN",
        "records": records,
    }


def list_decisions(
    db: Session,
    *,
    project_id: str | None = None,
    user_id: str | None = None,
    repo_path: str | None = None,
) -> dict[str, Any]:
    """Return all engineering decisions in the project with alternatives and evidence."""
    pid, _uid = resolve_authorized_context(db, project_id=project_id, user_id=user_id, repo_path=repo_path)
    decisions = list_project_decisions(db, pid)

    output = []
    for d in decisions:
        alts = list_decision_alternatives(db, d.decision_id)
        ev_rows = list(
            db.scalars(select(Evidence).where(Evidence.decision_id == d.decision_id)).all()
        )
        output.append(
            {
                "decision_id": str(d.decision_id),
                "title": d.title,
                "description": d.description,
                "decision_type": d.decision_type,
                "source": d.source,
                "reason_text": d.reason_text,
                "reason_source_type": d.reason_source_type,
                "reason_confidence": d.reason_confidence,
                "decided_at": d.decided_at.isoformat() if d.decided_at else None,
                "alternatives": [
                    {"description": a.description, "selection_status": a.selection_status}
                    for a in alts
                ],
                "evidence": [
                    {"evidence_type": e.evidence_type, "source_reference": e.source_reference}
                    for e in ev_rows
                ],
            }
        )

    return {"project_id": str(pid), "decisions": output}


def get_rejected_alternatives(
    db: Session,
    *,
    topic: str,
    project_id: str | None = None,
    user_id: str | None = None,
    repo_path: str | None = None,
) -> dict[str, Any]:
    """Search for rejected alternatives matching a topic along with the decision rationale."""
    pid, _uid = resolve_authorized_context(db, project_id=project_id, user_id=user_id, repo_path=repo_path)
    keywords = _extract_keywords(topic) or {topic.strip().lower()}

    decisions = list_project_decisions(db, pid)
    matches = []

    for d in decisions:
        alts = list_decision_alternatives(db, d.decision_id)
        rejected = [a for a in alts if a.selection_status == "rejected"]
        if not rejected:
            continue

        dec_text = f"{d.title} {d.description} {d.reason_text or ''}".lower()
        for alt in rejected:
            alt_text = alt.description.lower()
            if any(kw in alt_text or kw in dec_text for kw in keywords):
                matches.append(
                    {
                        "rejected_alternative": alt.description,
                        "decision_id": str(d.decision_id),
                        "decision_title": d.title,
                        "decision_source": d.source,
                        "reason_text": d.reason_text,
                        "reason_source_type": d.reason_source_type,
                    }
                )

    return {"project_id": str(pid), "topic": topic, "rejected_alternatives": matches}


def check_change(
    db: Session,
    *,
    description: str,
    file_paths: list[str] | None = None,
    project_id: str | None = None,
    user_id: str | None = None,
    repo_path: str | None = None,
) -> dict[str, Any]:
    """Check a planned code change against existing decisions, rejected options, and file history."""
    pid, _uid = resolve_authorized_context(db, project_id=project_id, user_id=user_id, repo_path=repo_path)
    keywords = _extract_keywords(description)

    decisions = list_project_decisions(db, pid)
    relevant = []
    matching_rejected = []

    for d in decisions:
        dec_tokens = _extract_keywords(f"{d.title} {d.description} {d.reason_text or ''}")
        overlap = sorted(keywords & dec_tokens)

        if overlap:
            relevant.append(
                {
                    "decision_id": str(d.decision_id),
                    "title": d.title,
                    "reason_text": d.reason_text,
                    "matched_keywords": overlap,
                }
            )

        alts = list_decision_alternatives(db, d.decision_id)
        for alt in alts:
            if alt.selection_status == "rejected":
                alt_tokens = _extract_keywords(alt.description)
                alt_overlap = sorted(keywords & alt_tokens)
                if alt_overlap:
                    matching_rejected.append(
                        {
                            "rejected_alternative": alt.description,
                            "decision_title": d.title,
                            "reason_text": d.reason_text,
                            "matched_keywords": alt_overlap,
                        }
                    )

    file_decisions = []
    if file_paths:
        cleaned_paths = {p.strip().lstrip("./") for p in file_paths if p.strip()}
        changes = list(
            db.scalars(select(CodeChange).where(CodeChange.project_id == pid)).all()
        )
        seen_pairs: set[tuple[str, str]] = set()
        for ch in changes:
            if ch.file_path in cleaned_paths and ch.decision_id is not None:
                pair = (ch.file_path, str(ch.decision_id))
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                prov = get_code_change_provenance(db, ch.change_id)
                if prov and prov.decision:
                    file_decisions.append(
                        {
                            "file_path": ch.file_path,
                            "decision_id": str(prov.decision.decision_id),
                            "decision_title": prov.decision.title,
                            "decision_source": prov.decision.source,
                            "reason_text": prov.decision.reason_text,
                        }
                    )

    return {
        "project_id": str(pid),
        "relevant_decisions": relevant,
        "matching_rejected_alternatives": matching_rejected,
        "file_decisions": file_decisions,
    }


def _relative_path(file_path: str, root: str | None) -> str:
    """Repo-relative, forward-slash path. Absolute paths inside `root` are made relative."""
    cleaned = file_path.strip().strip('"').replace("\\", "/")
    if root and os.path.isabs(cleaned):
        try:
            rel = os.path.relpath(cleaned, root).replace("\\", "/")
        except ValueError:
            rel = cleaned
        if not rel.startswith(".."):
            cleaned = rel
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def _link_files_to_decision(
    db: Session,
    *,
    project_id: UUID,
    decision_id: UUID,
    interaction_id: UUID | None,
    file_paths: list[str],
    root: str | None,
) -> list[dict[str, Any]]:
    """
    Link the files the agent changed to the decision.

    - File already committed (clean in the working tree): link its latest
      committed change.
    - File still uncommitted (or no checkout available): link a *pending*
      change (commit_id NULL). When the commit is synced later, commit
      ingestion attaches that pending row to the commit.
    """
    results: list[dict[str, Any]] = []
    for raw in file_paths:
        path = _relative_path(raw, root)
        if not path or path.startswith(".."):
            results.append({"file_path": raw, "status": "skipped_outside_repo"})
            continue

        status = path_status(root, path) if root else "modified"
        change: CodeChange | None = None
        if status == "clean":
            change = db.scalar(
                select(CodeChange)
                .where(
                    CodeChange.project_id == project_id,
                    CodeChange.file_path == path,
                    CodeChange.commit_id.is_not(None),
                )
                .order_by(desc(CodeChange.changed_at))
            )
        if change is None:
            change = db.scalar(
                select(CodeChange).where(
                    CodeChange.project_id == project_id,
                    CodeChange.file_path == path,
                    CodeChange.commit_id.is_(None),
                )
            )
        if change is None:
            change = CodeChange(
                project_id=project_id,
                commit_id=None,
                file_path=path,
                change_type="added" if status == "untracked" else "modified",
                origin="ai_exact",
                changed_at=datetime.now(timezone.utc),
            )
            db.add(change)
            db.flush()

        link_change_to_decision(
            db,
            change,
            decision_id,
            origin="ai_exact",
            confidence=0.95,
            interaction_id=interaction_id,
        )
        results.append(
            {
                "file_path": path,
                "status": "linked_committed" if change.commit_id else "linked_pending_commit",
            }
        )
    return results


def record_decision(
    db: Session,
    *,
    title: str,
    description: str,
    decision_type: str = "architecture",
    reason_text: str | None = None,
    reason_source_type: str = "INFERRED",
    alternatives: list[dict[str, str]] | None = None,
    file_paths: list[str] | None = None,
    prompt: str | None = None,
    response: str | None = None,
    tool_name: str = "MCP Assistant",
    model_name: str = "mcp-agent",
    project_id: str | None = None,
    user_id: str | None = None,
    repo_path: str | None = None,
) -> dict[str, Any]:
    """
    Stage a decision made by an AI coding agent and link the files it changed.

    The decision is tagged source="agent" so the UI can tell it apart from imports.
    """
    pid, uid = resolve_authorized_context(db, project_id=project_id, user_id=user_id, repo_path=repo_path)
    root = repo_root(repo_path) if repo_path else None

    # Pull in commits the agent already made, so committed files link to real commits.
    sync_stats = (
        sync_local_repo_commits(db, project_id=pid, user_id=uid, repo_path=root)
        if root
        else None
    )

    interaction_id: UUID | None = None
    if prompt or response:
        interaction = create_interaction(
            db,
            InteractionCreate(
                project_id=pid,
                tool_name=tool_name,
                model_name=model_name,
                prompt=(prompt or "(not provided)").strip(),
                response=(response or "(not provided)").strip(),
            ),
            user_id=uid,
        )
        interaction_id = interaction.interaction_id

    clean_reason = reason_text.strip() if reason_text and reason_text.strip() else None
    source_type = (
        reason_source_type
        if clean_reason and reason_source_type in ("EXPLICIT", "INFERRED", "UNKNOWN")
        else ("UNKNOWN" if clean_reason is None else "INFERRED")
    )

    decision = create_decision(
        db,
        pid,
        DecisionCreate(
            title=title,
            description=description,
            decision_type=decision_type,
            source="agent",
            reason_text=clean_reason,
            reason_source_type=source_type,
            reason_confidence=0.75 if clean_reason else None,
            interaction_id=interaction_id,
            decided_at=datetime.now(timezone.utc),
        ),
    )

    if prompt:
        db.add(
            Evidence(
                decision_id=decision.decision_id,
                evidence_type="mcp_user_request",
                source_reference=prompt.strip()[:2000],
            )
        )
        db.commit()

    saved_alts = []
    for alt in alternatives or []:
        desc_text = str(alt.get("description") or "").strip()
        if not desc_text:
            continue
        sel_status = str(alt.get("selection_status") or "considered")
        if sel_status not in ("selected", "rejected", "considered"):
            sel_status = "considered"
        created_alt = create_alternative(
            db,
            decision.decision_id,
            desc_text,
            sel_status,
        )
        saved_alts.append(
            {
                "alternative_id": str(created_alt.alternative_id),
                "description": created_alt.description,
                "selection_status": created_alt.selection_status,
            }
        )

    files = _link_files_to_decision(
        db,
        project_id=pid,
        decision_id=decision.decision_id,
        interaction_id=interaction_id,
        file_paths=file_paths or [],
        root=root,
    )
    db.commit()

    return {
        "decision_id": str(decision.decision_id),
        "project_id": str(pid),
        "source": decision.source,
        "interaction_id": str(interaction_id) if interaction_id else None,
        "alternatives": saved_alts,
        "files": files,
        "commits_synced": sync_stats,
        "message": (
            "Decision recorded. Pending files attach to their commit after you commit and call sync_commits."
        ),
    }


def _decision_in_project(db: Session, pid: UUID, decision_id: str) -> Decision:
    """Load a decision and make sure it belongs to the resolved project."""
    decision = get_decision(db, UUID(decision_id))
    if decision is None or decision.project_id != pid:
        raise ValueError("Decision not found in this project.")
    return decision


def update_decision(
    db: Session,
    *,
    decision_id: str,
    title: str | None = None,
    description: str | None = None,
    decision_type: str | None = None,
    reason_text: str | None = None,
    project_id: str | None = None,
    user_id: str | None = None,
    repo_path: str | None = None,
) -> dict[str, Any]:
    """Correct a decision that was already recorded or imported (any source)."""
    pid, _uid = resolve_authorized_context(db, project_id=project_id, user_id=user_id, repo_path=repo_path)
    decision = _decision_in_project(db, pid, decision_id)
    fields = {
        "title": title,
        "description": description,
        "decision_type": decision_type,
        "reason_text": reason_text,
    }
    changes = {k: v for k, v in fields.items() if v is not None}
    if not changes:
        raise ValueError("Provide at least one field to update.")
    if "reason_text" in changes:
        changes["reason_source_type"] = "EXPLICIT"
    updated = update_decision_record(db, decision, DecisionUpdate(**changes))
    return {
        "decision_id": str(updated.decision_id),
        "title": updated.title,
        "description": updated.description,
        "decision_type": updated.decision_type,
        "reason_text": updated.reason_text,
        "source": updated.source,
    }


def link_files(
    db: Session,
    *,
    decision_id: str,
    file_paths: list[str],
    project_id: str | None = None,
    user_id: str | None = None,
    repo_path: str | None = None,
) -> dict[str, Any]:
    """Attach more files to an existing decision (same rules as record_decision)."""
    pid, _uid = resolve_authorized_context(db, project_id=project_id, user_id=user_id, repo_path=repo_path)
    decision = _decision_in_project(db, pid, decision_id)
    root = repo_root(repo_path) if repo_path else None
    files = _link_files_to_decision(
        db,
        project_id=pid,
        decision_id=decision.decision_id,
        interaction_id=decision.interaction_id,
        file_paths=file_paths,
        root=root,
    )
    db.commit()
    return {"decision_id": str(decision.decision_id), "files": files}


def unlink_file(
    db: Session,
    *,
    decision_id: str,
    file_path: str,
    project_id: str | None = None,
    user_id: str | None = None,
    repo_path: str | None = None,
) -> dict[str, Any]:
    """Remove a wrong file link from a decision. The file's history is kept."""
    pid, _uid = resolve_authorized_context(db, project_id=project_id, user_id=user_id, repo_path=repo_path)
    decision = _decision_in_project(db, pid, decision_id)
    root = repo_root(repo_path) if repo_path else None
    cleaned = _relative_path(file_path, root)
    changes = db.scalars(
        select(CodeChange).where(CodeChange.project_id == pid, CodeChange.file_path == cleaned)
    ).all()
    unlinked = 0
    for change in changes:
        if db.get(CodeChangeDecision, (change.change_id, decision.decision_id)) is not None:
            unlink_change_from_decision(db, change, decision.decision_id)
            unlinked += 1
    db.commit()
    return {"decision_id": str(decision.decision_id), "file_path": cleaned, "changes_unlinked": unlinked}


def sync_commits(
    db: Session,
    *,
    repo_path: str,
    limit: int = 30,
    project_id: str | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    """Import recent local commits of the workspace into DevTrace (idempotent)."""
    pid, uid = resolve_authorized_context(db, project_id=project_id, user_id=user_id, repo_path=repo_path)
    root = repo_root(repo_path)
    if root is None:
        raise ValueError(f"{repo_path} is not inside a git repository.")
    stats = sync_local_repo_commits(db, project_id=pid, user_id=uid, repo_path=root, limit=limit)
    pending = db.scalars(
        select(CodeChange.file_path).where(CodeChange.project_id == pid, CodeChange.commit_id.is_(None))
    ).all()
    return {"project_id": str(pid), **stats, "files_still_pending_commit": sorted(set(pending))}


def project_status(
    db: Session,
    *,
    repo_path: str | None = None,
    project_id: str | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    """Which DevTrace project and user this workspace maps to, with basic counts."""
    pid, uid = resolve_authorized_context(db, project_id=project_id, user_id=user_id, repo_path=repo_path)
    project = db.get(Project, pid)
    user = db.get(User, uid)
    decisions = list_project_decisions(db, pid)
    by_source: dict[str, int] = {}
    for d in decisions:
        by_source[d.source] = by_source.get(d.source, 0) + 1
    return {
        "project_id": str(pid),
        "project_name": project.project_name if project else None,
        "repository_url": project.repository_url if project else None,
        "user": user.email if user else None,
        "decisions_by_source": by_source,
    }
