"""Add code_change_decision many-to-many link table.

A committed file change can implement several decisions and a decision spans
many files. code_change.decision_id stays as the primary link; this table
stores every link. Existing primary links are copied in so nothing is lost.
"""

import sqlalchemy as sa
from alembic import op

revision = "c3f1d2e4a5b6"
down_revision = "d1e4b7a2c9f0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Composite FK target: (project_id, change_id) is trivially unique because change_id is the PK.
    op.create_unique_constraint(
        "uq_code_change_project_change", "code_change", ["project_id", "change_id"]
    )

    op.create_table(
        "code_change_decision",
        sa.Column("change_id", sa.Uuid(), nullable=False),
        sa.Column("decision_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("origin", sa.String(length=20), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column(
            "linked_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("change_id", "decision_id"),
        sa.ForeignKeyConstraint(
            ["project_id", "change_id"],
            ["code_change.project_id", "code_change.change_id"],
            name="fk_ccd_project_change",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "decision_id"],
            ["decision.project_id", "decision.decision_id"],
            name="fk_ccd_project_decision",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("origin IN ('ai_exact', 'ai_inferred', 'human')", name="ck_ccd_origin"),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="ck_ccd_confidence",
        ),
    )
    op.create_index("idx_ccd_decision_id", "code_change_decision", ["decision_id"])

    # Backfill: every existing primary link becomes a row in the link table.
    op.execute(
        """
        INSERT INTO code_change_decision (change_id, decision_id, project_id, origin, confidence)
        SELECT change_id, decision_id, project_id, origin, confidence
        FROM code_change
        WHERE decision_id IS NOT NULL
        """
    )


def downgrade() -> None:
    op.drop_index("idx_ccd_decision_id", table_name="code_change_decision")
    op.drop_table("code_change_decision")
    op.drop_constraint("uq_code_change_project_change", "code_change", type_="unique")
