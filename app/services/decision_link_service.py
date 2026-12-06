"""
app/services/decision_link_service.py

Purpose:
    The one place that creates and removes code_change <-> decision links.

Rules (kept deliberately simple):
    - Every link is a row in code_change_decision.
    - code_change.decision_id is the change's *primary* decision. The first link a
      change receives becomes primary; a manual PATCH can replace it.
    - Removing the primary link promotes the next most confident remaining link,
      or clears decision_id when none remain.
    - Callers commit the transaction; these helpers only stage changes.
"""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import CodeChange, CodeChangeDecision


def link_change_to_decision(
    db: Session,
    change: CodeChange,
    decision_id: UUID,
    *,
    origin: str,
    confidence: float | None,
    interaction_id: UUID | None = None,
) -> bool:
    """
    Link a change to a decision. Returns True if a new link was created.

    If the link already exists, its confidence is raised to the new value when higher.
    """
    existing = db.get(CodeChangeDecision, (change.change_id, decision_id))
    if existing is not None:
        if confidence is not None and (existing.confidence is None or confidence > existing.confidence):
            existing.confidence = confidence
        return False

    db.add(
        CodeChangeDecision(
            change_id=change.change_id,
            decision_id=decision_id,
            project_id=change.project_id,
            origin=origin,
            confidence=confidence,
        )
    )
    if change.decision_id is None:
        change.decision_id = decision_id
        change.origin = origin
        change.confidence = confidence
    if interaction_id is not None and change.interaction_id is None:
        change.interaction_id = interaction_id
    return True


def unlink_change_from_decision(db: Session, change: CodeChange, decision_id: UUID) -> None:
    """Remove one link; if it was the primary link, promote the best remaining one."""
    row = db.get(CodeChangeDecision, (change.change_id, decision_id))
    if row is not None:
        db.delete(row)
        db.flush()

    if change.decision_id != decision_id:
        return

    remaining = list(
        db.scalars(
            select(CodeChangeDecision).where(CodeChangeDecision.change_id == change.change_id)
        ).all()
    )
    remaining.sort(key=lambda link: (-(link.confidence or 0.0), link.linked_at))
    if remaining:
        change.decision_id = remaining[0].decision_id
        change.origin = remaining[0].origin
        change.confidence = remaining[0].confidence
    else:
        change.decision_id = None
        change.confidence = None


def links_by_change(db: Session, change_ids: set[UUID]) -> dict[UUID, list[CodeChangeDecision]]:
    """Load all links for a set of changes in one query."""
    if not change_ids:
        return {}
    result: dict[UUID, list[CodeChangeDecision]] = {}
    for link in db.scalars(
        select(CodeChangeDecision).where(CodeChangeDecision.change_id.in_(change_ids))
    ).all():
        result.setdefault(link.change_id, []).append(link)
    return result
