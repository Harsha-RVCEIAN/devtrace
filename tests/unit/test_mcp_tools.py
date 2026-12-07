"""Unit tests for Supabase DATABASE_URL normalization and controlled MCP tools."""

from datetime import datetime, timezone
from uuid import UUID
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


def test_mcp_server_registers_all_tools():
    tool_names = {t.name for t in mcp_server._tool_manager.list_tools()}
    assert {
        "why_does_this_exist",
        "list_decisions",
        "update_decision",
        "link_files",
        "unlink_file",
        "get_rejected_alternatives",
        "check_change",
        "record_decision",
        "search_decisions",
        "delete_decision",
    }.issubset(tool_names)


def test_mcp_tools_enforce_membership_and_agent_source_and_unknown_provenance():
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
            mcp_tools.list_decisions(db, project_id=pid, user_id=str(outsider.user_id))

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

        # 3. record_decision tags source="agent" and stores alternatives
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
        assert recorded["source"] == "agent"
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

        # 6. The agent can correct an already-recorded decision, but not one in another project.
        updated = mcp_tools.update_decision(
            db,
            decision_id=recorded["decision_id"],
            title="Use PostgreSQL for order storage",
            project_id=pid,
            user_id=uid,
        )
        assert updated["title"] == "Use PostgreSQL for order storage"
        assert updated["source"] == "agent"
        with pytest.raises(ValueError):
            mcp_tools.update_decision(db, decision_id=recorded["decision_id"], project_id=pid, user_id=uid)
    finally:
        db.close()


def test_mcp_record_decision_links_committed_and_pending_files_then_sync_attaches(tmp_path, monkeypatch):
    """Workspace -> project via git remote; pending files attach to their commit on sync."""
    import subprocess

    from sqlalchemy import select

    from app.models.entities import CodeChange, CodeChangeDecision, Decision

    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "dev@example.com")
    git("config", "user.name", "Dev")
    git("remote", "add", "origin", "git@github.com:Owner/Repo.git")
    (tmp_path / "a.py").write_text("print('a')\n")
    git("add", "a.py")
    git("commit", "-q", "-m", "feat: add a")

    db = _make_db()
    try:
        user = User(name="Dev", email="dev@example.com")
        proj = Project(project_name="Owner/Repo", repository_url="https://github.com/Owner/Repo")
        db.add_all([user, proj])
        db.flush()
        db.add(ProjectMember(project_id=proj.project_id, user_id=user.user_id, role="owner"))
        db.commit()
        monkeypatch.setenv("DEVTRACE_USER_ID", str(user.user_id))
        monkeypatch.delenv("DEVTRACE_PROJECT_ID", raising=False)

        # Project resolves from the workspace's git remote (SSH form).
        status = mcp_tools.project_status(db, repo_path=str(tmp_path))
        assert status["project_id"] == str(proj.project_id)

        (tmp_path / "b.py").write_text("print('b')\n")  # created by the agent, not committed yet
        res = mcp_tools.record_decision(
            db,
            title="Split printing into two modules",
            description="Keep a and b separate.",
            file_paths=[str(tmp_path / "a.py"), "b.py"],
            prompt="split it up please",
            repo_path=str(tmp_path),
        )
        assert res["source"] == "agent"
        assert res["commits_synced"]["synced_commits"] == 1
        assert {f["file_path"]: f["status"] for f in res["files"]} == {
            "a.py": "linked_committed",
            "b.py": "linked_pending_commit",
        }

        git("add", "b.py")
        git("commit", "-q", "-m", "feat: add b")
        sync = mcp_tools.sync_commits(db, repo_path=str(tmp_path))
        assert sync["synced_commits"] == 1
        assert sync["files_still_pending_commit"] == []

        b_rows = db.scalars(select(CodeChange).where(CodeChange.file_path == "b.py")).all()
        assert len(b_rows) == 1 and b_rows[0].commit_id is not None  # pending row was attached, not duplicated
        decision = db.scalar(select(Decision).where(Decision.decision_id == UUID(res["decision_id"])))
        links = db.scalars(select(CodeChangeDecision).where(CodeChangeDecision.decision_id == decision.decision_id)).all()
        assert len(links) == 2
    finally:
        db.close()


def _seed_project(db):
    user = User(name="Dev", email="dev2@example.com")
    proj = Project(project_name="typing", description="Test")
    db.add_all([user, proj])
    db.flush()
    db.add(ProjectMember(project_id=proj.project_id, user_id=user.user_id, role="owner"))
    db.commit()
    return str(proj.project_id), str(user.user_id)


def test_search_ranks_specific_matches_and_drops_single_common_word_noise():
    """The 'key sounds' false positives from the review: only the sound decisions come back."""
    db = _make_db()
    try:
        pid, uid = _seed_project(db)
        ctx = {"project_id": pid, "user_id": uid}

        def rec(title, desc, alts=None, files=None):
            return mcp_tools.record_decision(
                db, title=title, description=desc, alternatives=alts, file_paths=files, **ctx
            )["decision_id"]

        audio = rec("Adopt Web Audio API", "Synthesize key sounds with zero dependencies.",
                    [{"description": "Howler.js", "selection_status": "rejected"}], ["src/utils/sound.js"])
        rec("Sound effects on keypress", "Play a click sound when a key is typed.")
        rec("Adopt Upstash Redis KV", "Store progress; never store passwords or keys.")
        rec("Secret Key Sync", "Sync the secret key across environments.")
        rec("Tab key inserts four spaces", "Indentation uses four spaces.")
        for i in range(10):
            rec(f"Unrelated decision {i} about layout grid", "Dashboard layout uses CSS grid.")

        res = mcp_tools.search_decisions(db, query="change the key sounds", **ctx)
        titles = [r["title"] for r in res["results"]]
        assert titles[0] in {"Adopt Web Audio API", "Sound effects on keypress"}
        assert set(titles) <= {"Adopt Web Audio API", "Sound effects on keypress"}

        # File path match ranks first even with an unrelated description.
        res = mcp_tools.search_decisions(db, query="refactor", file_paths=["src/utils/sound.js"], **ctx)
        assert res["results"][0]["decision_id"] == audio
        assert res["results"][0]["matched_files"] == ["src/utils/sound.js"]

        chk = mcp_tools.check_change(db, description="use howler.js for key sounds", **ctx)
        assert chk["verdict"] == "conflict_risk"
        assert [m["rejected_alternative"] for m in chk["matching_rejected_alternatives"]] == ["Howler.js"]

        chk = mcp_tools.check_change(db, description="rename a variable in the stats page", **ctx)
        assert chk["verdict"] == "no_prior_decisions"
    finally:
        db.close()


def test_record_decision_merges_duplicates_and_delete_decision_merges_or_removes():
    from sqlalchemy import select

    from app.models.entities import Alternative, CodeChange, CodeChangeDecision, Decision

    db = _make_db()
    try:
        pid, uid = _seed_project(db)
        ctx = {"project_id": pid, "user_id": uid}

        first = mcp_tools.record_decision(
            db, title="Tab key inserts four spaces", description="Indent with spaces.",
            file_paths=["src/editor.js"], **ctx,
        )
        dup = mcp_tools.record_decision(
            db, title="Tab inserts four spaces", description="Indentation.",
            file_paths=["src/keys.js"],
            alternatives=[{"description": "Hard tabs", "selection_status": "rejected"}], **ctx,
        )
        assert dup["status"] == "merged_into_existing"
        assert dup["decision_id"] == first["decision_id"]
        assert len(db.scalars(select(Decision)).all()) == 1

        forced = mcp_tools.record_decision(
            db, title="Tab inserts four spaces", description="x", file_paths=["src/other.js"],
            allow_duplicate=True, **ctx,
        )
        assert forced["status"] == "created"

        # Merge the forced duplicate back: its file moves, the decision disappears.
        out = mcp_tools.delete_decision(
            db, decision_ids=[forced["decision_id"]], merge_into=first["decision_id"], **ctx
        )
        assert out["results"][0]["status"] == "deleted"
        target = UUID(first["decision_id"])
        linked = {
            ch.file_path
            for ch in db.scalars(
                select(CodeChange).join(CodeChangeDecision, CodeChangeDecision.change_id == CodeChange.change_id)
                .where(CodeChangeDecision.decision_id == target)
            ).all()
        }
        assert linked == {"src/editor.js", "src/keys.js", "src/other.js"}

        # Plain delete: links, pending changes, alternatives all go.
        out = mcp_tools.delete_decision(db, decision_ids=[first["decision_id"], "not-a-uuid"], **ctx)
        assert [r["status"] for r in out["results"]] == ["deleted", "error"]
        assert db.scalars(select(Decision)).all() == []
        assert db.scalars(select(Alternative)).all() == []
        assert db.scalars(select(CodeChangeDecision)).all() == []
        assert db.scalars(select(CodeChange)).all() == []  # all were pending (uncommitted) rows
    finally:
        db.close()
