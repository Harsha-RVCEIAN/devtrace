"""
tests/integration/test_reports.py

Integration tests verifying that the analytical SQL reports, views,
and stored functions execute cleanly against PostgreSQL.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.models.entities import (
    AIInteraction,
    CodeChange,
    Decision,
    Project,
    ProjectMember,
    User,
)
from app.services.provenance_service import list_project_code_changes


def test_views_exist_and_queryable(db_session):
    """Verify that both analytical views can be queried without error."""
    # 1. active_decisions view
    res = db_session.execute(text("SELECT * FROM active_decisions LIMIT 5;"))
    assert res is not None

    # 2. changes_missing_provenance view
    res = db_session.execute(text("SELECT * FROM changes_missing_provenance LIMIT 5;"))
    assert res is not None


def test_stored_function_provenance_summary(db_session):
    """Verify that get_project_provenance_summary executes cleanly and exposes both OR and AND counts."""
    dummy_pid = "d3b07384-d113-4c92-b0b2-320d9f4c3912"
    query = text(f"SELECT * FROM get_project_provenance_summary('{dummy_pid}'::uuid);")
    row = db_session.execute(query).mappings().one()

    assert "total_changes" in row
    assert "ai_exact_changes" in row
    assert "ai_inferred_changes" in row
    assert "human_changes" in row
    assert "missing_provenance" in row
    assert "completely_unlinked" in row
    assert "uncommitted_changes" in row


def test_report_7_ai_review_priority_scoped_by_project_id(db_session):
    """
    Regression test for Report 7:
    A human edit to the same file_path in Project B must NOT suppress
    an untouched ai_exact code change in Project A.
    """
    suffix = uuid4().hex[:8]
    user = User(name=f"Report7 User {suffix}", email=f"rep7_{suffix}@example.com")
    proj_a = Project(project_name=f"Report7 Project A {suffix}")
    proj_b = Project(project_name=f"Report7 Project B {suffix}")
    db_session.add_all([user, proj_a, proj_b])
    db_session.flush()

    db_session.add_all([
        ProjectMember(project_id=proj_a.project_id, user_id=user.user_id, role="owner"),
        ProjectMember(project_id=proj_b.project_id, user_id=user.user_id, role="owner"),
    ])
    db_session.flush()

    dec_a = Decision(
        project_id=proj_a.project_id,
        title="Project A Auth Design",
        description="Shared file in A",
        decision_type="architecture",
        status="active",
    )
    dec_b = Decision(
        project_id=proj_b.project_id,
        title="Project B Auth Design",
        description="Shared file in B",
        decision_type="architecture",
        status="active",
    )
    db_session.add_all([dec_a, dec_b])
    db_session.flush()

    t1 = datetime(2026, 8, 1, 10, 0, tzinfo=timezone.utc)
    t2 = t1 + timedelta(hours=2)

    # Project A: untouched ai_exact change on app/shared.py
    cc_a_ai = CodeChange(
        project_id=proj_a.project_id,
        decision_id=dec_a.decision_id,
        file_path="app/shared.py",
        change_type="added",
        origin="ai_exact",
        lines_added=40,
        line_start=1,
        line_end=40,
        changed_at=t1,
    )
    # Project B: ai_exact change on same file_path, later edited by a human in Project B
    cc_b_ai = CodeChange(
        project_id=proj_b.project_id,
        decision_id=dec_b.decision_id,
        file_path="app/shared.py",
        change_type="added",
        origin="ai_exact",
        lines_added=30,
        line_start=1,
        line_end=30,
        changed_at=t1,
    )
    cc_b_human = CodeChange(
        project_id=proj_b.project_id,
        decision_id=dec_b.decision_id,
        file_path="app/shared.py",
        change_type="modified",
        origin="human",
        lines_added=5,
        line_start=10,
        line_end=15,
        changed_at=t2,
    )
    db_session.add_all([cc_a_ai, cc_b_ai, cc_b_human])
    db_session.flush()

    report_7_sql = text("""
        SELECT
            cc.change_id,
            cc.project_id,
            p.project_name,
            cc.file_path,
            d.title AS linked_decision
        FROM code_change cc
        JOIN project p ON cc.project_id = p.project_id
        LEFT JOIN decision d ON cc.decision_id = d.decision_id
        WHERE cc.project_id IN (:pa, :pb)
          AND cc.origin = 'ai_exact'
          AND NOT EXISTS (
              SELECT 1
              FROM code_change human_edit
              WHERE human_edit.project_id = cc.project_id
                AND human_edit.file_path = cc.file_path
                AND human_edit.origin = 'human'
                AND human_edit.changed_at > cc.changed_at
          )
        ORDER BY cc.changed_at ASC
    """)
    rows = db_session.execute(
        report_7_sql, {"pa": proj_a.project_id, "pb": proj_b.project_id}
    ).mappings().all()

    assert len(rows) == 1
    assert rows[0]["change_id"] == cc_a_ai.change_id
    assert rows[0]["project_id"] == proj_a.project_id
    assert rows[0]["linked_decision"] == "Project A Auth Design"


def test_missing_provenance_or_vs_completely_unlinked_and_all_four_combinations(db_session):
    """
    Verify all 4 combinations of (decision_id, interaction_id) NULL/Present:
      - completely_unlinked (AND): decision_id IS NULL AND interaction_id IS NULL -> 1
      - missing_provenance  (OR):  decision_id IS NULL OR  interaction_id IS NULL -> 3
    Ensures stored function, changes_missing_provenance view, and provenance service agree.
    """
    suffix = uuid4().hex[:8]
    user = User(name=f"Combo User {suffix}", email=f"combo_{suffix}@example.com")
    proj = Project(project_name=f"Combo Project {suffix}")
    db_session.add_all([user, proj])
    db_session.flush()
    db_session.add(ProjectMember(project_id=proj.project_id, user_id=user.user_id, role="owner"))
    db_session.flush()

    inter = AIInteraction(
        project_id=proj.project_id,
        user_id=user.user_id,
        tool_name="Cursor",
        prompt="Test prompt",
        response="Test response",
    )
    dec = Decision(
        project_id=proj.project_id,
        title="Combo Decision",
        description="Test decision",
        decision_type="architecture",
        status="active",
    )
    db_session.add_all([inter, dec])
    db_session.flush()

    cc_none_none = CodeChange(
        project_id=proj.project_id,
        decision_id=None,
        interaction_id=None,
        file_path="a_none_none.py",
        change_type="added",
        origin="human",
    )
    cc_none_inter = CodeChange(
        project_id=proj.project_id,
        decision_id=None,
        interaction_id=inter.interaction_id,
        file_path="b_none_inter.py",
        change_type="added",
        origin="ai_exact",
    )
    cc_dec_none = CodeChange(
        project_id=proj.project_id,
        decision_id=dec.decision_id,
        interaction_id=None,
        file_path="c_dec_none.py",
        change_type="added",
        origin="human",
    )
    cc_both = CodeChange(
        project_id=proj.project_id,
        decision_id=dec.decision_id,
        interaction_id=inter.interaction_id,
        file_path="d_both.py",
        change_type="added",
        origin="ai_inferred",
    )
    db_session.add_all([cc_none_none, cc_none_inter, cc_dec_none, cc_both])
    db_session.flush()

    summary = db_session.execute(
        text("SELECT * FROM get_project_provenance_summary(:pid)"),
        {"pid": proj.project_id},
    ).mappings().one()

    assert summary["total_changes"] == 4
    assert summary["ai_exact_changes"] == 1
    assert summary["ai_inferred_changes"] == 1
    assert summary["human_changes"] == 2
    assert summary["missing_provenance"] == 3  # OR: NULL/NULL, NULL/Present, Present/NULL
    assert summary["completely_unlinked"] == 1  # AND: NULL/NULL only
    assert summary["uncommitted_changes"] == 4

    view_ids = db_session.execute(
        text("SELECT change_id FROM changes_missing_provenance WHERE project_id = :pid"),
        {"pid": proj.project_id},
    ).scalars().all()
    assert view_ids == [cc_none_none.change_id]

    svc_unlinked = list_project_code_changes(
        db_session, proj.project_id, missing_provenance_only=True
    )
    assert [c.change_id for c in svc_unlinked] == [cc_none_none.change_id]


def test_recursive_decision_lineage_query(db_session):
    """Verify that the recursive CTE query executes without syntax or recursion error."""
    cte = text("""
        WITH RECURSIVE decision_lineage AS (
            SELECT
                d.decision_id,
                d.title,
                d.status,
                d.replaced_by_decision_id,
                1 AS generation
            FROM decision d
            WHERE d.replaced_by_decision_id IS NOT NULL

            UNION ALL

            SELECT
                replacement.decision_id,
                replacement.title,
                replacement.status,
                replacement.replaced_by_decision_id,
                dl.generation + 1
            FROM decision replacement
            JOIN decision_lineage dl ON dl.replaced_by_decision_id = replacement.decision_id
        )
        SELECT * FROM decision_lineage;
    """)
    res = db_session.execute(cte).fetchall()
    assert res is not None
