"""
app/api/routes/code_changes.py

Purpose:
    FastAPI routes for code change provenance inspection and updates.

Endpoints:
    GET /changes/{change_id}/provenance
        Retrieve the full provenance graph for a code change.

    PATCH /changes/{change_id}
        Update provenance links on an existing code change (decision_id = primary link).

    POST /changes/{change_id}/decisions
        Add one more decision link (many-to-many, origin 'human').

    DELETE /changes/{change_id}/decisions/{decision_id}
        Remove one decision link.

    GET /projects/{project_id}/code-changes
        List code changes in a project, optionally filtered to unattributed changes.

Security:
    Project membership is required for all operations. Missing records and
    inaccessible records return 404 to prevent UUID enumeration.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.api.dependencies import CurrentUser, DatabaseSession
from app.models.entities import Decision, ProjectMember
from app.schemas.code_change import (
    CodeChangeProvenanceResponse,
    CodeChangeUpdate,
    DecisionLinkCreate,
)
from app.services.decision_link_service import (
    link_change_to_decision,
    unlink_change_from_decision,
)
from app.services.provenance_service import (
    get_code_change,
    get_code_change_provenance,
    get_code_changes_provenance_bulk,
    list_project_code_changes,
    update_code_change_provenance,
)

router = APIRouter(tags=["Code Changes & Provenance"])


def _require_project_membership(
    db: DatabaseSession,
    project_id: UUID,
    user_id: UUID,
) -> None:
    """Raise 404 unless the user belongs to the requested project."""
    membership = db.scalar(
        select(ProjectMember).where(
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == user_id,
        )
    )
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        )


@router.get(
    "/changes/{change_id}/provenance",
    response_model=CodeChangeProvenanceResponse,
    summary="Get full provenance graph of a code change",
)
def get_change_provenance(
    change_id: UUID,
    db: DatabaseSession,
    current_user: CurrentUser,
) -> CodeChangeProvenanceResponse:
    """
    Trace a code change to its associated commit, AI interaction, and decision.

    Missing relationships remain explicitly null without inventing rationale.
    """
    change = get_code_change(db, change_id)
    if change is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Code change not found.",
        )

    _require_project_membership(db, change.project_id, current_user.user_id)

    provenance = get_code_change_provenance(db, change_id)
    if provenance is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Code change not found.",
        )

    return provenance


@router.patch(
    "/changes/{change_id}",
    response_model=CodeChangeProvenanceResponse,
    summary="Update code change provenance links",
)
def patch_code_change(
    change_id: UUID,
    payload: CodeChangeUpdate,
    db: DatabaseSession,
    current_user: CurrentUser,
) -> CodeChangeProvenanceResponse:
    """
    Update provenance links on an existing code change.

    Can be used to attach an AI interaction or engineering decision
    to an unlinked code change.
    """
    if not payload.model_fields_set:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="At least one field must be supplied.",
        )

    change = get_code_change(db, change_id)
    if change is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Code change not found.",
        )

    _require_project_membership(db, change.project_id, current_user.user_id)

    try:
        update_code_change_provenance(db, change, payload)
        return get_code_change_provenance(db, change_id)

    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Provenance update conflicts with a database constraint.",
        ) from exc

    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update code change provenance.",
        ) from exc


def _load_change_for_member(db: DatabaseSession, change_id: UUID, user_id: UUID):
    change = get_code_change(db, change_id)
    if change is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Code change not found.")
    _require_project_membership(db, change.project_id, user_id)
    return change


@router.post(
    "/changes/{change_id}/decisions",
    response_model=CodeChangeProvenanceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Link a code change to one more decision",
)
def add_change_decision_link(
    change_id: UUID,
    payload: DecisionLinkCreate,
    db: DatabaseSession,
    current_user: CurrentUser,
) -> CodeChangeProvenanceResponse:
    change = _load_change_for_member(db, change_id, current_user.user_id)
    decision = db.scalar(
        select(Decision).where(
            Decision.decision_id == payload.decision_id,
            Decision.project_id == change.project_id,
        )
    )
    if decision is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Referenced decision does not exist in this project.",
        )
    try:
        link_change_to_decision(db, change, decision.decision_id, origin="human", confidence=1.0)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to link the decision.",
        ) from exc
    return get_code_change_provenance(db, change_id)


@router.delete(
    "/changes/{change_id}/decisions/{decision_id}",
    response_model=CodeChangeProvenanceResponse,
    summary="Remove one decision link from a code change",
)
def remove_change_decision_link(
    change_id: UUID,
    decision_id: UUID,
    db: DatabaseSession,
    current_user: CurrentUser,
) -> CodeChangeProvenanceResponse:
    change = _load_change_for_member(db, change_id, current_user.user_id)
    try:
        unlink_change_from_decision(db, change, decision_id)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to unlink the decision.",
        ) from exc
    return get_code_change_provenance(db, change_id)


@router.get(
    "/projects/{project_id}/code-changes",
    response_model=list[CodeChangeProvenanceResponse],
    summary="List code changes for a project",
)
def get_project_code_changes(
    project_id: UUID,
    db: DatabaseSession,
    current_user: CurrentUser,
    missing_provenance_only: Annotated[
        bool,
        Query(
            description=(
                "Filter to completely unlinked changes "
                "(both interaction_id IS NULL and decision_id IS NULL)"
            )
        ),
    ] = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[CodeChangeProvenanceResponse]:
    """
    List code changes in a project, optionally filtered to completely unlinked changes.

    When missing_provenance_only=true, returns changes where BOTH interaction_id
    and decision_id are NULL (matching the changes_missing_provenance view and
    partial index idx_code_change_missing_provenance).
    """
    _require_project_membership(db, project_id, current_user.user_id)

    changes = list_project_code_changes(
        db=db,
        project_id=project_id,
        missing_provenance_only=missing_provenance_only,
        limit=limit,
        offset=offset,
    )

    return get_code_changes_provenance_bulk(db, changes)