"""
tests/integration/test_ai_nlp_e2e_workflow.py

Full end-to-end PostgreSQL-backed HTTP integration verification of the
AI Interaction -> NLP Extraction -> Proposed Decision -> Alternatives & Evidence
-> Human Review (Approve/Reject) -> Code Change Provenance Link -> Timeline
-> SQL Reporting pipeline.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.dependencies import get_db
from app.main import app
from app.models.entities import User


def _create_user(db_session) -> User:
    suffix = uuid4().hex[:8]
    user = User(
        name=f"E2E Workflow User {suffix}",
        email=f"e2e_nlp_{suffix}@example.com",
        role="developer",
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def test_complete_ai_interaction_nlp_review_provenance_e2e_workflow(db_session):
    """
    Verify the complete DevTrace provenance lifecycle via real FastAPI HTTP routes:
      1. Create project (POST /projects)
      2. Store AI interaction (POST /interactions)
      3. Extract NLP candidate decision (POST /interactions/{id}/extract-candidates)
         - Verify status='proposed' invariant and zero auto-persisted decisions
      4. Persist proposed decision (POST /projects/{id}/decisions)
      5. Persist extracted alternatives (POST /decisions/{id}/alternatives)
      6. Persist supporting evidence (POST /decisions/{id}/evidence)
      7. Ingest Git commit + unlinked code change (POST /commits)
      8. Human review approves decision (PATCH /decisions/{id} -> status='active')
         - Verify active_decisions SQL view includes it
      9. Link active decision + interaction to code change (PATCH /changes/{id})
         - Verify GET /changes/{id}/provenance returns full nested chain
         - Verify get_project_provenance_summary reports 0 unlinked / 0 missing
     10. Verify unified chronological timeline (GET /projects/{id}/timeline)
     11. Verify human rejection flow on a second proposed decision
    """
    user = _create_user(db_session)
    headers = {"X-User-ID": str(user.user_id)}

    app.dependency_overrides[get_db] = lambda: db_session
    try:
        with TestClient(app) as client:
            # 1. Create Project
            proj_res = client.post(
                "/projects",
                headers=headers,
                json={
                    "project_name": "E2E NLP Provenance Project",
                    "description": "Verifying full AI interaction to code provenance flow",
                },
            )
            assert proj_res.status_code == 201, proj_res.text
            project_id = proj_res.json()["project_id"]

            # 2. Store AI Interaction
            inter_res = client.post(
                "/interactions",
                headers=headers,
                json={
                    "project_id": project_id,
                    "tool_name": "Cursor",
                    "model_name": "claude-3.5-sonnet",
                    "prompt": "Should we use MongoDB or PostgreSQL for DevTrace provenance?",
                    "response": (
                        "We decided on PostgreSQL instead of MongoDB because native composite "
                        "foreign keys enforce cross-project isolation at the database level. "
                        "We also considered MySQL."
                    ),
                },
            )
            assert inter_res.status_code == 201, inter_res.text
            interaction_id = inter_res.json()["interaction_id"]

            # 3. Extract NLP Candidate Decisions (rules engine)
            ext_res = client.post(
                f"/interactions/{interaction_id}/extract-candidates",
                headers=headers,
            )
            assert ext_res.status_code == 200, ext_res.text
            ext_data = ext_res.json()
            assert ext_data["engine_used"] == "rules"
            assert len(ext_data["candidates"]) >= 1

            candidate = ext_data["candidates"][0]
            assert candidate["status"] == "proposed"
            assert candidate["reason_source_type"] == "EXPLICIT"
            assert len(candidate["alternatives"]) >= 2

            # Verify extraction did NOT auto-create or auto-approve any decision in DB
            existing_decs = client.get(f"/projects/{project_id}/decisions", headers=headers).json()
            assert len(existing_decs) == 0

            # 4. Persist extracted candidate as a proposed decision
            dec_res = client.post(
                f"/projects/{project_id}/decisions",
                headers=headers,
                json={
                    "interaction_id": interaction_id,
                    "title": candidate["title"],
                    "description": candidate["description"],
                    "decision_type": candidate["decision_type"],
                    "status": "proposed",
                    "reason_text": candidate["reason_text"],
                    "reason_source_type": candidate["reason_source_type"],
                    "reason_confidence": candidate["reason_confidence"],
                },
            )
            assert dec_res.status_code == 201, dec_res.text
            decision_id = dec_res.json()["decision_id"]
            assert dec_res.json()["status"] == "proposed"

            # 5. Persist extracted alternatives
            for alt in candidate["alternatives"]:
                alt_res = client.post(
                    f"/decisions/{decision_id}/alternatives",
                    headers=headers,
                    json={
                        "description": alt["description"],
                        "selection_status": alt["selection_status"],
                    },
                )
                assert alt_res.status_code == 201, alt_res.text

            # 6. Persist supporting evidence
            ev_res = client.post(
                f"/decisions/{decision_id}/evidence",
                headers=headers,
                json={
                    "evidence_type": "ai_transcript",
                    "source_reference": f"interaction:{interaction_id}",
                },
            )
            assert ev_res.status_code == 201, ev_res.text

            # 7. Ingest Git commit with an initially unlinked code change
            commit_time = datetime.now(timezone.utc) + timedelta(minutes=1)
            commit_res = client.post(
                "/commits",
                headers=headers,
                json={
                    "project_id": project_id,
                    "commit_hash": uuid4().hex + "abcd1234",
                    "message": "feat(db): add composite foreign keys in PostgreSQL schema",
                    "commit_time": commit_time.isoformat(),
                    "changes": [
                        {
                            "file_path": "app/models/entities.py",
                            "change_type": "modified",
                            "origin": "ai_exact",
                            "confidence": 0.93,
                            "lines_added": 32,
                            "lines_deleted": 4,
                            "line_start": 100,
                            "line_end": 132,
                        }
                    ],
                },
            )
            assert commit_res.status_code == 201, commit_res.text
            change_id = commit_res.json()["changes"][0]["change_id"]

            # Before linking: verify unlinked in SQL summary
            summary_before = db_session.execute(
                text("SELECT * FROM get_project_provenance_summary(:pid)"),
                {"pid": project_id},
            ).mappings().one()
            assert summary_before["completely_unlinked"] == 1
            assert summary_before["missing_provenance"] == 1

            # 8. Human Review: Approve proposed decision -> active
            decided_at = datetime.now(timezone.utc) + timedelta(seconds=30)
            approve_res = client.patch(
                f"/decisions/{decision_id}",
                headers=headers,
                json={"status": "active", "decided_at": decided_at.isoformat()},
            )
            assert approve_res.status_code == 200, approve_res.text
            assert approve_res.json()["status"] == "active"

            active_ids = db_session.execute(
                text("SELECT decision_id FROM active_decisions WHERE project_id = :pid"),
                {"pid": project_id},
            ).scalars().all()
            assert str(decision_id) in [str(x) for x in active_ids]

            # 9. Link approved decision + AI interaction to code change
            link_res = client.patch(
                f"/changes/{change_id}",
                headers=headers,
                json={"decision_id": decision_id, "interaction_id": interaction_id},
            )
            assert link_res.status_code == 200, link_res.text

            # Verify full nested provenance graph retrieval
            prov_res = client.get(f"/changes/{change_id}/provenance", headers=headers)
            assert prov_res.status_code == 200, prov_res.text
            prov = prov_res.json()
            assert prov["commit"]["message"].startswith("feat(db):")
            assert prov["interaction"]["interaction_id"] == interaction_id
            assert prov["decision"]["decision_id"] == decision_id
            assert prov["decision"]["status"] == "active"
            assert len(prov["decision"]["alternatives"]) == len(candidate["alternatives"])
            assert len(prov["decision"]["evidence"]) == 1
            assert prov["decision"]["evidence"][0]["source_reference"] == f"interaction:{interaction_id}"

            # After linking: SQL summary shows 0 unlinked and 0 missing_provenance
            summary_after = db_session.execute(
                text("SELECT * FROM get_project_provenance_summary(:pid)"),
                {"pid": project_id},
            ).mappings().one()
            assert summary_after["total_changes"] == 1
            assert summary_after["ai_exact_changes"] == 1
            assert summary_after["completely_unlinked"] == 0
            assert summary_after["missing_provenance"] == 0

            # 10. Unified Timeline contains commit, decision, and interaction
            tl_res = client.get(f"/projects/{project_id}/timeline", headers=headers)
            assert tl_res.status_code == 200, tl_res.text
            tl_events = tl_res.json()
            assert {e["event_type"] for e in tl_events} == {"commit", "decision", "interaction"}
            assert all(e["timestamp_is_known"] is True for e in tl_events)

            # 11. Human Review: Reject a second proposed decision
            prop_rej = client.post(
                f"/projects/{project_id}/decisions",
                headers=headers,
                json={
                    "title": "Store Provenance in Flat JSON Files",
                    "description": "Rejected non-relational storage proposal",
                    "decision_type": "architecture",
                    "status": "proposed",
                },
            )
            assert prop_rej.status_code == 201
            rej_id = prop_rej.json()["decision_id"]
            rej_patch = client.patch(
                f"/decisions/{rej_id}",
                headers=headers,
                json={"status": "rejected"},
            )
            assert rej_patch.status_code == 200 and rej_patch.json()["status"] == "rejected"

            active_ids_after = db_session.execute(
                text("SELECT decision_id FROM active_decisions WHERE project_id = :pid"),
                {"pid": project_id},
            ).scalars().all()
            assert str(rej_id) not in [str(x) for x in active_ids_after]
    finally:
        app.dependency_overrides.clear()
