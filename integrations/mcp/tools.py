"""
integrations/mcp/tools.py

Controlled, project-scoped tool implementations for the DevTrace MCP server.

Safety invariants:
1. No arbitrary SQL execution — all operations use validated SQLAlchemy service calls.
2. Every call verifies ProjectMember(project_id, user_id) before reading or writing.
3. Read-only by default; the only write tool (`record_decision`) always forces
   `status="proposed"` so AI assistants can never self-approve decisions.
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
    Decision,
    Evidence,
    Project,
    ProjectMember,
    User,
)
from app.schemas.decision import DecisionCreate
from app.schemas.interaction import InteractionCreate
from app.services.alternative_service import create_alternative, list_decision_alternatives
from app.services.decision_service import create_decision, list_project_decisions
from app.services.interaction_service import create_interaction
from app.services.provenance_service import get_code_change_provenance


_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "when", "what",
    "should", "could", "would", "have", "been", "were", "will", "use", "using",
    "change", "update", "add", "remove", "file", "files", "code", "make",
}


def _extract_keywords(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9_.-]{3,}", text.lower())
    return {t for t in tokens if t not in _STOPWORDS}


def resolve_authorized_context(
    db: Session,
    *,
    project_id: str | None = None,
    user_id: str | None = None,
) -> tuple[UUID, UUID]:
    """
    Resolve (project_uuid, user_uuid) and enforce ProjectMember authorization.

    Falls back to DEVTRACE_USER_ID / DEVTRACE_USER_EMAIL and DEVTRACE_PROJECT_ID /
    DEVTRACE_PROJECT_NAME environment variables when omitted by the MCP caller.
    """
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

    raw_proj = (project_id or os.getenv("DEVTRACE_PROJECT_ID") or "").strip()
    project_uuid: UUID | None = None
    if raw_proj:
        try:
            project_uuid = UUID(raw_proj)
        except ValueError as exc:
            raise PermissionError("Invalid project_id UUID.") from exc
    else:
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
        raise PermissionError(
            "No target project specified. Set DEVTRACE_PROJECT_ID (or DEVTRACE_PROJECT_NAME) or pass project_id."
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
) -> dict[str, Any]:
    """Trace why a file or line range exists via its commits, decisions, and AI interactions."""
    pid, _uid = resolve_authorized_context(db, project_id=project_id, user_id=user_id)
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


def get_active_decisions(
    db: Session,
    *,
    project_id: str | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    """Return all active engineering decisions in the project with alternatives and evidence."""
    pid, _uid = resolve_authorized_context(db, project_id=project_id, user_id=user_id)
    decisions = [
        d for d in list_project_decisions(db, pid) if d.status == "active"
    ]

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

    return {"project_id": str(pid), "active_decisions": output}


def get_rejected_alternatives(
    db: Session,
    *,
    topic: str,
    project_id: str | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    """Search for rejected alternatives matching a topic along with the decision rationale."""
    pid, _uid = resolve_authorized_context(db, project_id=project_id, user_id=user_id)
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
                        "decision_status": d.status,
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
) -> dict[str, Any]:
    """Check a proposed code change against active decisions, rejected options, and file history."""
    pid, _uid = resolve_authorized_context(db, project_id=project_id, user_id=user_id)
    keywords = _extract_keywords(description)

    decisions = list_project_decisions(db, pid)
    relevant_active = []
    matching_rejected = []

    for d in decisions:
        dec_tokens = _extract_keywords(f"{d.title} {d.description} {d.reason_text or ''}")
        overlap = sorted(keywords & dec_tokens)

        if d.status == "active" and overlap:
            relevant_active.append(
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
                            "decision_status": prov.decision.status,
                            "reason_text": prov.decision.reason_text,
                        }
                    )

    return {
        "project_id": str(pid),
        "relevant_active_decisions": relevant_active,
        "matching_rejected_alternatives": matching_rejected,
        "file_decisions": file_decisions,
    }


def record_decision(
    db: Session,
    *,
    title: str,
    description: str,
    decision_type: str = "architecture",
    reason_text: str | None = None,
    reason_source_type: str = "INFERRED",
    alternatives: list[dict[str, str]] | None = None,
    prompt: str | None = None,
    response: str | None = None,
    tool_name: str = "MCP Assistant",
    model_name: str = "mcp-agent",
    project_id: str | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    """
    Stage a candidate decision from an AI coding assistant for developer approval.

    Strictly forces `status="proposed"` regardless of input.
    """
    pid, uid = resolve_authorized_context(db, project_id=project_id, user_id=user_id)

    interaction_id: UUID | None = None
    if prompt and response:
        interaction = create_interaction(
            db,
            InteractionCreate(
                project_id=pid,
                tool_name=tool_name,
                model_name=model_name,
                prompt=prompt,
                response=response,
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
            status="proposed",  # Hardcoded invariant: MCP cannot auto-approve decisions
            reason_text=clean_reason,
            reason_source_type=source_type,
            reason_confidence=0.75 if clean_reason else None,
            interaction_id=interaction_id,
            decided_at=datetime.now(timezone.utc),
        ),
    )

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

    return {
        "decision_id": str(decision.decision_id),
        "project_id": str(pid),
        "status": decision.status,
        "interaction_id": str(interaction_id) if interaction_id else None,
        "alternatives": saved_alts,
        "message": "Decision staged as 'proposed' awaiting developer approval.",
    }
