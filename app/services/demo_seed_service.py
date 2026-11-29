"""
app/services/demo_seed_service.py

Seeds the realistic 'CampusCart (Test)' demo project (4 commits + 5 unlinked code changes)
for newly created users so anyone logging in via GitHub/Google/email can immediately
test transcript ingestion and provenance linking (e.g. via scripts/campuscart_demo_chat.md).
"""

from datetime import datetime, timedelta, timezone
import logging
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import CodeChange, GitCommit, Project, ProjectMember

logger = logging.getLogger(__name__)

CAMPUSCART_PROJECT_NAME = "CampusCart (Test)"

CAMPUSCART_COMMITS = [
    {
        "commit_hash": "1111111111111111111111111111111111111111",
        "message": "feat(auth): replace localStorage JWT with Redis server sessions",
        "days_ago": 5,
        "changes": [
            ("app/auth/session_store.py", "added", 84, 0),
            ("app/auth/jwt_middleware.py", "deleted", 0, 52),
        ],
    },
    {
        "commit_hash": "2222222222222222222222222222222222222222",
        "message": "feat(db): model orders and listings in PostgreSQL",
        "days_ago": 4,
        "changes": [
            ("app/db/order_models.py", "added", 112, 0),
        ],
    },
    {
        "commit_hash": "3333333333333333333333333333333333333333",
        "message": "perf(listings): switch feed endpoint to cursor pagination",
        "days_ago": 2,
        "changes": [
            ("app/api/listings.py", "modified", 29, 14),
        ],
    },
    {
        "commit_hash": "4444444444444444444444444444444444444444",
        "message": "docs: clarify local dev port in README.md",
        "days_ago": 1,
        "changes": [
            ("README.md", "modified", 3, 2),
        ],
    },
]


def ensure_campuscart_demo_for_user(db: Session, user_id: UUID) -> Project:
    """
    Idempotently create 'CampusCart (Test)' with 4 unlinked commits for `user_id`
    using a single transaction so remote Postgres latency stays minimal.
    """
    existing = db.scalar(
        select(Project)
        .join(ProjectMember, ProjectMember.project_id == Project.project_id)
        .where(
            ProjectMember.user_id == user_id,
            Project.project_name == CAMPUSCART_PROJECT_NAME,
        )
    )
    if existing is not None:
        return existing

    project = Project(
        project_id=uuid4(),
        project_name=CAMPUSCART_PROJECT_NAME,
        description="Realistic demo commits for testing AI chat upload (scripts/campuscart_demo_chat.md) and provenance linking.",
        repository_url=None,
    )
    db.add(project)
    db.flush()
    db.add(ProjectMember(project_id=project.project_id, user_id=user_id, role="owner"))
    db.flush()

    now = datetime.now(timezone.utc)
    for item in CAMPUSCART_COMMITS:
        commit_time = now - timedelta(days=item["days_ago"])
        commit = GitCommit(
            commit_id=uuid4(),
            project_id=project.project_id,
            user_id=user_id,
            commit_hash=item["commit_hash"],
            message=item["message"],
            commit_time=commit_time,
        )
        db.add(commit)
        db.flush()
        for file_path, change_type, lines_added, lines_deleted in item["changes"]:
            db.add(
                CodeChange(
                    change_id=uuid4(),
                    project_id=project.project_id,
                    commit_id=commit.commit_id,
                    file_path=file_path,
                    change_type=change_type,
                    origin="human",
                    lines_added=lines_added,
                    lines_deleted=lines_deleted,
                    changed_at=commit_time,
                )
            )

    db.commit()
    db.refresh(project)
    return project


def safe_seed_demo_for_new_user(db: Session, user_id: UUID) -> None:
    """Best-effort wrapper so demo seeding never blocks signup or OAuth login."""
    try:
        ensure_campuscart_demo_for_user(db, user_id)
    except Exception as exc:  # pragma: no cover - defensive guard
        logger.warning("Failed to seed CampusCart demo project for user %s: %s", user_id, exc)
        db.rollback()
