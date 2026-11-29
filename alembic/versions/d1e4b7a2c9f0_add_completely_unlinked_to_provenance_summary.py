"""Expose completely_unlinked alongside missing_provenance in get_project_provenance_summary."""

from typing import Sequence, Union

from alembic import op

revision: str = "d1e4b7a2c9f0"
down_revision: Union[str, Sequence[str], None] = "c4f8a2d9e1b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS get_project_provenance_summary(uuid);")
    op.execute("""
        CREATE FUNCTION get_project_provenance_summary(
            p_project_id uuid
        )
        RETURNS TABLE (
            total_changes bigint,
            ai_exact_changes bigint,
            ai_inferred_changes bigint,
            human_changes bigint,
            missing_provenance bigint,
            completely_unlinked bigint,
            uncommitted_changes bigint
        )
        LANGUAGE sql
        STABLE
        AS $$
            SELECT
                COUNT(*),
                COUNT(*) FILTER (WHERE origin = 'ai_exact'),
                COUNT(*) FILTER (WHERE origin = 'ai_inferred'),
                COUNT(*) FILTER (WHERE origin = 'human'),
                COUNT(*) FILTER (
                    WHERE interaction_id IS NULL
                       OR decision_id IS NULL
                ),
                COUNT(*) FILTER (
                    WHERE interaction_id IS NULL
                      AND decision_id IS NULL
                ),
                COUNT(*) FILTER (WHERE commit_id IS NULL)
            FROM code_change
            WHERE project_id = p_project_id
        $$;
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS get_project_provenance_summary(uuid);")
    op.execute("""
        CREATE FUNCTION get_project_provenance_summary(
            p_project_id uuid
        )
        RETURNS TABLE (
            total_changes bigint,
            ai_exact_changes bigint,
            ai_inferred_changes bigint,
            human_changes bigint,
            missing_provenance bigint,
            uncommitted_changes bigint
        )
        LANGUAGE sql
        STABLE
        AS $$
            SELECT
                COUNT(*),
                COUNT(*) FILTER (WHERE origin = 'ai_exact'),
                COUNT(*) FILTER (WHERE origin = 'ai_inferred'),
                COUNT(*) FILTER (WHERE origin = 'human'),
                COUNT(*) FILTER (
                    WHERE interaction_id IS NULL
                       OR decision_id IS NULL
                ),
                COUNT(*) FILTER (WHERE commit_id IS NULL)
            FROM code_change
            WHERE project_id = p_project_id
        $$;
    """)
