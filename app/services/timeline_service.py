"""
app/services/timeline_service.py

Purpose:
    Aggregate, normalize, and sort heterogeneous development activity
    (AI interactions, engineering decisions, Git commits) into a unified
    chronological activity timeline.

Ordering contract:
    1. Dated events (timestamp is not None) appear first, sorted chronologically
       descending (newest first).
    2. Undated events (e.g., proposed decisions with decided_at=None) are NEVER
       assigned a fabricated current timestamp; they have timestamp=None and
       timestamp_is_known=False, and appear deterministically after dated events.
    3. Equal timestamps and undated events use (event_type, str(event_id))
       ascending as a stable deterministic tie-breaker.
"""

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models.entities import AIInteraction, Decision, GitCommit
from app.schemas.project import TimelineEventResponse


def _normalize_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def get_project_timeline(
    db: Session,
    project_id: UUID,
    limit: int = 100,
) -> list[TimelineEventResponse]:
    """
    Construct a unified, deterministic chronological timeline for a project.

    Fetches:
      1. AI interactions (ordered by created_at DESC, interaction_id ASC)
      2. Engineering decisions (ordered by decided_at DESC NULLS LAST, decision_id ASC)
      3. Git commits (ordered by commit_time DESC, commit_id ASC)

    Returns:
        list[TimelineEventResponse]: Dated events newest-first, followed by
        undated events in deterministic order.
    """
    events: list[TimelineEventResponse] = []

    # 1. Fetch AI interactions
    interactions = db.scalars(
        select(AIInteraction)
        .where(AIInteraction.project_id == project_id)
        .order_by(desc(AIInteraction.created_at), AIInteraction.interaction_id.asc())
        .limit(limit)
    ).all()

    for item in interactions:
        prompt_snippet = item.prompt.strip().split("\n")[0][:100]
        events.append(
            TimelineEventResponse(
                event_id=item.interaction_id,
                event_type="interaction",
                timestamp=item.created_at,
                timestamp_is_known=item.created_at is not None,
                title=f"AI Interaction ({item.tool_name})",
                actor_id=item.user_id,
                details={
                    "tool_name": item.tool_name,
                    "model_name": item.model_name,
                    "prompt_preview": prompt_snippet,
                    "external_session_ref": item.external_session_ref,
                },
            )
        )

    # 2. Fetch engineering decisions (dated decisions first; never fabricate timestamps)
    decisions = db.scalars(
        select(Decision)
        .where(Decision.project_id == project_id)
        .order_by(desc(Decision.decided_at).nulls_last(), Decision.decision_id.asc())
        .limit(limit)
    ).all()

    for item in decisions:
        events.append(
            TimelineEventResponse(
                event_id=item.decision_id,
                event_type="decision",
                timestamp=item.decided_at,
                timestamp_is_known=item.decided_at is not None,
                title=f"Decision: {item.title}",
                actor_id=None,
                details={
                    "decision_type": item.decision_type,
                    "status": item.status,
                    "reason_source_type": item.reason_source_type,
                    "reason_text": item.reason_text,
                    "replaced_by_decision_id": str(item.replaced_by_decision_id)
                    if item.replaced_by_decision_id
                    else None,
                },
            )
        )

    # 3. Fetch Git commits
    commits = db.scalars(
        select(GitCommit)
        .where(GitCommit.project_id == project_id)
        .order_by(desc(GitCommit.commit_time), GitCommit.commit_id.asc())
        .limit(limit)
    ).all()

    for item in commits:
        message_subject = item.message.strip().split("\n")[0][:100]
        events.append(
            TimelineEventResponse(
                event_id=item.commit_id,
                event_type="commit",
                timestamp=item.commit_time,
                timestamp_is_known=item.commit_time is not None,
                title=f"Commit: {message_subject}",
                actor_id=item.user_id,
                details={
                    "commit_hash": item.commit_hash,
                    "message": item.message,
                },
            )
        )

    # Deterministic two-pass stable sort:
    # 1. Secondary key ascending for equal timestamps and undated events.
    events.sort(key=lambda ev: (ev.event_type, str(ev.event_id)))
    # 2. Partition dated vs undated so dated events sort newest-first and
    #    undated events follow deterministically without invented timestamps.
    dated = [ev for ev in events if ev.timestamp is not None]
    undated = [ev for ev in events if ev.timestamp is None]
    dated.sort(key=lambda ev: _normalize_utc(ev.timestamp), reverse=True)
    return (dated + undated)[:limit]
