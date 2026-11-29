"""Unit tests for Supabase DATABASE_URL normalization and controlled MCP tools."""

from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models.entities  # noqa: F401
from app.core.config import settings
from app.db.base import Base
from app.db.session import build_database_url
from app.models.entities import Project, ProjectMember, User
from app.schemas.commit import CodeChangeItem, CommitCreate
from app.services.commit_service import ingest_commit_with_changes
from integrations.mcp import tools as mcp_tools
from integrations.mcp.server import mcp as mcp_server


def _make_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)()


def test_build_database_url_normalizes_supabase_uri_and_adds_sslmode():
    with (
        patch.object(
            settings,
            "database_url",
            type(settings.database_url)("postgresql://postgres.abc:pw@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"),
        ),
        patch.object(settings, "db_sslmode", ""),
    ):
        url = build_database_url()
    assert url.drivername == "postgresql+psycopg"
    assert url.host == "aws-0-ap-south-1.pooler.supabase.com"
    assert url.query.get("sslmode") == "require"


def test_mcp_server_registers_all_five_tools():
    tool_names = {t.name for t in mcp_server._tool_manager.list_tools()}
    assert {
        "why_does_this_exist",
        "get_active_decisions",
        "get_rejected_alternatives",
        "check_change",
        "record_decision",
    }.issubset(tool_names)


def test_mcp_tools_enforce_membership_and_proposed_status_and_unknown_provenance():
    db = _make_db()
    try:
        owner = User(name="Owner", email="owner@example.com")
        outsider = User(name="Outsider", email="outsider@example.com")
        proj = Project(project_name="CampusCart", description="Test")
        db.add_all([owner, outsider, proj])
        db.flush()
        db.add(ProjectMember(project_id=proj.project_id, user_id=owner.user_id, role="owner"))
        db.commit()

        pid = str(proj.project_id)
        uid = str(owner.user_id)

        # 1. Outsider is blocked on every tool
        with pytest.raises(PermissionError):
            mcp_tools.get_active_decisions(db, project_id=pid, user_id=str(outsider.user_id))

        # 2. Unlinked commit returns provenance_status == "UNKNOWN"
        ingest_commit_with_changes(
            db,
            CommitCreate(
                project_id=proj.project_id,
                commit_hash="a" * 40,
                message="chore: add unlinked helper",
                commit_time=datetime.now(timezone.utc),
                changes=[
                    CodeChangeItem(
                        file_path="app/utils/helper.py",
                        change_type="added",
                        origin="human",
                        lines_added=10,
                        lines_deleted=0,
                    )
                ],
            ),
            user_id=owner.user_id,
        )
        unknown_res = mcp_tools.why_does_this_exist(
            db, file_path="app/utils/helper.py", project_id=pid, user_id=uid
        )
        assert unknown_res["provenance_status"] == "UNKNOWN"

        # 3. record_decision forces status="proposed" and stores alternatives
        recorded = mcp_tools.record_decision(
            db,
            title="Use PostgreSQL for orders",
            description="Relational store for marketplace transactions.",
            reason_text="Need ACID guarantees.",
            reason_source_type="EXPLICIT",
            alternatives=[
                {"description": "PostgreSQL", "selection_status": "selected"},
                {"description": "MongoDB", "selection_status": "rejected"},
            ],
            prompt="MongoDB or PostgreSQL?",
            response="Use PostgreSQL for ACID.",
            project_id=pid,
            user_id=uid,
        )
        assert recorded["status"] == "proposed"
        assert recorded["interaction_id"] is not None

        # 4. get_rejected_alternatives finds MongoDB + rationale
        rej = mcp_tools.get_rejected_alternatives(
            db, topic="MongoDB", project_id=pid, user_id=uid
        )
        assert len(rej["rejected_alternatives"]) == 1
        assert rej["rejected_alternatives"][0]["rejected_alternative"] == "MongoDB"

        # 5. check_change flags rejected MongoDB if agent proposes switching to MongoDB
        chk = mcp_tools.check_change(
            db,
            description="Migrate orders storage to MongoDB",
            project_id=pid,
            user_id=uid,
        )
        assert len(chk["matching_rejected_alternatives"]) == 1
    finally:
        db.close()
