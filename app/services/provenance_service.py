"""
app/services/provenance_service.py

Purpose:
    Service-layer operations for code change provenance tracing and updates.

Responsibilities:
    - Trace a code change to its linked commit, AI interaction, and decision graph.
    - Preserve explicit None for missing provenance links without guessing.
    - Update code change provenance while enforcing same-project isolation.
    - Query unattributed code changes using the PostgreSQL partial index.
"""

from uuid import UUID

from sqlalchemy import desc, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.entities import (
    AIInteraction,
    Alternative,
    CodeChange,
    Decision,
    Evidence,
    GitCommit,
)
from app.services.decision_link_service import (
    link_change_to_decision,
    links_by_change,
    unlink_change_from_decision,
)
from app.schemas.code_change import (
    AlternativeSummary,
    LinkedDecisionSummary,
    CodeChangeProvenanceResponse,
    CodeChangeUpdate,
    CommitSummary,
    DecisionSummary,
    EvidenceSummary,
    InteractionSummary,
)


def get_code_change(db: Session, change_id: UUID) -> CodeChange | None:
    """Retrieve one code change entity by primary key."""
    return db.get(CodeChange, change_id)


def _build_provenance_response(
    change: CodeChange,
    commits_by_id: dict[UUID, GitCommit],
    interactions_by_id: dict[UUID, AIInteraction],
    decisions_by_id: dict[UUID, Decision],
    alts_by_decision: dict[UUID, list[Alternative]],
    ev_by_decision: dict[UUID, list[Evidence]],
    links: list | None = None,
) -> CodeChangeProvenanceResponse:
    commit = commits_by_id.get(change.commit_id) if change.commit_id else None
    interaction = interactions_by_id.get(change.interaction_id) if change.interaction_id else None
    decision = decisions_by_id.get(change.decision_id) if change.decision_id else None

    decision_summary = None
    if decision is not None:
        alts = alts_by_decision.get(decision.decision_id, [])
        evidences = ev_by_decision.get(decision.decision_id, [])
        decision_summary = DecisionSummary(
            decision_id=decision.decision_id,
            title=decision.title,
            description=decision.description,
            decision_type=decision.decision_type,
            source=decision.source,
            reason_text=decision.reason_text,
            reason_source_type=decision.reason_source_type,
            reason_confidence=decision.reason_confidence,
            decided_at=decision.decided_at,
            alternatives=[AlternativeSummary.model_validate(a) for a in alts],
            evidence=[EvidenceSummary.model_validate(e) for e in evidences],
        )

    return CodeChangeProvenanceResponse(
        change_id=change.change_id,
        project_id=change.project_id,
        file_path=change.file_path,
        change_type=change.change_type,
        origin=change.origin,
        confidence=change.confidence,
        lines_added=change.lines_added,
        lines_deleted=change.lines_deleted,
        line_start=change.line_start,
        line_end=change.line_end,
        changed_at=change.changed_at,
        commit=CommitSummary.model_validate(commit) if commit is not None else None,
        interaction=InteractionSummary.model_validate(interaction) if interaction is not None else None,
        decision=decision_summary,
        linked_decisions=_linked_summaries(change, links or [], decisions_by_id),
    )


def _linked_summaries(
    change: CodeChange,
    links: list,
    decisions_by_id: dict[UUID, Decision],
) -> list[LinkedDecisionSummary]:
    summaries = [
        LinkedDecisionSummary(
            decision_id=link.decision_id,
            title=decisions_by_id[link.decision_id].title,
            source=decisions_by_id[link.decision_id].source,
            origin=link.origin,
            confidence=link.confidence,
            is_primary=link.decision_id == change.decision_id,
        )
        for link in links
        if link.decision_id in decisions_by_id
    ]
    summaries.sort(key=lambda s: (not s.is_primary, -(s.confidence or 0.0), s.title.lower()))
    return summaries


def get_code_changes_provenance_bulk(
    db: Session,
    changes: list[CodeChange],
) -> list[CodeChangeProvenanceResponse]:
    """
    Construct full provenance graphs for a list of CodeChange rows using at most
    5 bulk IN(...) queries instead of N+1 per-change queries.
    """
    if not changes:
        return []

    commit_ids = {c.commit_id for c in changes if c.commit_id is not None}
    interaction_ids = {c.interaction_id for c in changes if c.interaction_id is not None}
    link_map = links_by_change(db, {c.change_id for c in changes})
    decision_ids = {c.decision_id for c in changes if c.decision_id is not None}
    decision_ids |= {link.decision_id for links in link_map.values() for link in links}

    commits_by_id: dict[UUID, GitCommit] = (
        {
            row.commit_id: row
            for row in db.scalars(select(GitCommit).where(GitCommit.commit_id.in_(commit_ids))).all()
        }
        if commit_ids
        else {}
    )
    interactions_by_id: dict[UUID, AIInteraction] = (
        {
            row.interaction_id: row
            for row in db.scalars(
                select(AIInteraction).where(AIInteraction.interaction_id.in_(interaction_ids))
            ).all()
        }
        if interaction_ids
        else {}
    )
    decisions_by_id: dict[UUID, Decision] = (
        {
            row.decision_id: row
            for row in db.scalars(select(Decision).where(Decision.decision_id.in_(decision_ids))).all()
        }
        if decision_ids
        else {}
    )

    alts_by_decision: dict[UUID, list[Alternative]] = {}
    ev_by_decision: dict[UUID, list[Evidence]] = {}
    if decision_ids:
        for alt in db.scalars(
            select(Alternative)
            .where(Alternative.decision_id.in_(decision_ids))
            .order_by(Alternative.alternative_id.asc())
        ).all():
            alts_by_decision.setdefault(alt.decision_id, []).append(alt)

        for ev in db.scalars(
            select(Evidence)
            .where(Evidence.decision_id.in_(decision_ids))
            .order_by(Evidence.captured_at.asc())
        ).all():
            ev_by_decision.setdefault(ev.decision_id, []).append(ev)

    return [
        _build_provenance_response(
            ch,
            commits_by_id,
            interactions_by_id,
            decisions_by_id,
            alts_by_decision,
            ev_by_decision,
            link_map.get(ch.change_id),
        )
        for ch in changes
    ]


def get_code_change_provenance(
    db: Session,
    change_id: UUID,
) -> CodeChangeProvenanceResponse | None:
    """
    Construct the full provenance graph for a single code change.

    Missing links remain explicitly None.
    """
    change = db.get(CodeChange, change_id)
    if change is None:
        return None
    return get_code_changes_provenance_bulk(db, [change])[0]


def update_code_change_provenance(
    db: Session,
    change: CodeChange,
    update_data: CodeChangeUpdate,
) -> CodeChange:
    """
    Update provenance links on an existing code change.

    Enforces that referenced interaction or decision belongs to the same project.
    """
    changes = update_data.model_dump(exclude_unset=True)

    # Validate interaction belongs to same project
    if "interaction_id" in changes and changes["interaction_id"] is not None:
        interaction = db.scalar(
            select(AIInteraction).where(
                AIInteraction.interaction_id == changes["interaction_id"],
                AIInteraction.project_id == change.project_id,
            )
        )
        if interaction is None:
            raise ValueError(
                "Referenced AI interaction does not exist in this project."
            )

    # Validate decision belongs to same project
    if "decision_id" in changes and changes["decision_id"] is not None:
        decision = db.scalar(
            select(Decision).where(
                Decision.decision_id == changes["decision_id"],
                Decision.project_id == change.project_id,
            )
        )
        if decision is None:
            raise ValueError(
                "Referenced decision does not exist in this project."
            )

    try:
        new_primary = changes.pop("decision_id", change.decision_id)
        for field, value in changes.items():
            setattr(change, field, value)

        if new_primary != change.decision_id:
            # PATCH decision_id replaces the primary link (manual relink from the UI).
            old_primary = change.decision_id
            if old_primary is not None:
                unlink_change_from_decision(db, change, old_primary)
            if new_primary is not None:
                link_origin = changes.get("origin") or "human"
                link_confidence = changes.get("confidence", 1.0)
                link_change_to_decision(
                    db, change, new_primary, origin=link_origin, confidence=link_confidence
                )
                # The PATCHed decision is primary even if another link was promoted above.
                change.decision_id = new_primary
                change.origin = link_origin
                change.confidence = link_confidence

        db.flush()
        db.commit()
        db.refresh(change)
        return change

    except SQLAlchemyError:
        db.rollback()
        raise


def list_project_code_changes(
    db: Session,
    project_id: UUID,
    missing_provenance_only: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[CodeChange]:
    """
    List code changes in a project, optionally filtered to unattributed changes.

    When missing_provenance_only=True, this query utilizes the partial index
    'idx_code_change_missing_provenance' for fast reporting.
    """
    statement = (
        select(CodeChange)
        .where(CodeChange.project_id == project_id)
        .order_by(desc(CodeChange.changed_at), CodeChange.change_id)
        .limit(limit)
        .offset(offset)
    )

    if missing_provenance_only:
        statement = statement.where(
            CodeChange.interaction_id.is_(None),
            CodeChange.decision_id.is_(None),
        )

    return list(db.scalars(statement).all())