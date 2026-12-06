"""replace decision status with source

Decisions are only ever read from imports or recorded by a coding agent; nobody
approves or rejects them, so the lifecycle `status` column carried no meaning.
What is useful is *where* a decision came from, so `status` is replaced by
`source` ('rules', 'ai' or 'agent'). The `active_decisions` view depended on
`status` and is dropped.

Revision ID: e5a7c1b3d9f2
Revises: c3f1d2e4a5b6
"""
from alembic import op
import sqlalchemy as sa

revision = "e5a7c1b3d9f2"
down_revision = "c3f1d2e4a5b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP VIEW IF EXISTS active_decisions")
    op.add_column(
        "decision",
        sa.Column("source", sa.String(length=10), nullable=False, server_default="ai"),
    )
    op.create_check_constraint(
        "ck_decision_source", "decision", "source IN ('rules', 'ai', 'agent')"
    )
    op.drop_constraint("ck_decision_status", "decision", type_="check")
    op.drop_column("decision", "status")


def downgrade() -> None:
    op.add_column(
        "decision",
        sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
    )
    op.create_check_constraint(
        "ck_decision_status", "decision",
        "status IN ('proposed', 'active', 'replaced', 'rejected')",
    )
    op.drop_constraint("ck_decision_source", "decision", type_="check")
    op.drop_column("decision", "source")
    op.execute("""
        CREATE VIEW active_decisions AS
        SELECT decision_id, project_id, title, decision_type, decided_at
        FROM decision
        WHERE status = 'active'
    """)
