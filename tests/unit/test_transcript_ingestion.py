"""Unit tests for transcript parsing, drop-and-use NLP rule, and /interactions/ingest staging + auto-linking."""

from datetime import datetime, timezone
import json

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models.entities  # noqa: F401
from app.api.dependencies import get_db
from app.db.base import Base
from app.main import app
from integrations.ai.adapters.transcript_parser import parse_transcript, parse_transcript_batch
from nlp.pipeline import extract_decisions


def test_parse_chatgpt_export_json():
    export = {
        "id": "conv-123",
        "current_node": "n4",
        "mapping": {
            "n1": {"parent": None, "message": {"author": {"role": "system"}, "content": {"parts": ["sys"]}}},
            "n2": {"parent": "n1", "message": {"author": {"role": "user"}, "content": {"parts": ["Use Redis or JWT?"]}}},
            "n3": {"parent": "n2", "message": {"author": {"role": "assistant"}, "metadata": {"model_slug": "gpt-4o"}, "content": {"parts": ["Redis sessions are revocable."]}}},
            "n4": {"parent": "n3", "message": {"author": {"role": "user"}, "content": {"parts": ["Let's drop JWT and use Redis sessions because logout must revoke tokens."]}}},
        },
    }
    parsed = parse_transcript(json.dumps(export))
    assert parsed.tool_name == "ChatGPT"
    assert parsed.model_name == "gpt-4o"
    assert parsed.external_session_ref == "conv-123"
    assert len(parsed.turns) == 2
    assert parsed.turns[0][0] == "Use Redis or JWT?"


def test_parse_markdown_transcript():
    md = """
    User: Should we use PostgreSQL or MongoDB?
    Assistant: PostgreSQL gives ACID guarantees.
    Developer: Agreed, let's go with PostgreSQL.
    AI: Sounds good!
    """
    parsed = parse_transcript(md, tool_name="Claude")
    assert len(parsed.turns) == 2
    assert "PostgreSQL" in parsed.turns[1][0]


def test_parse_antigravity_jsonl_and_heading_markdown():
    jsonl = "\n".join([
        json.dumps({"type": "USER_INPUT", "content": "<USER_REQUEST>\nUse Redis or JWT?\n</USER_REQUEST>\n<ADDITIONAL_METADATA>x</ADDITIONAL_METADATA>"}),
        json.dumps({"type": "GENERIC", "content": "tool output ignored"}),
        json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-hydrogen-medium", "content": "Redis sessions are safer."}),
    ])
    parsed = parse_transcript(jsonl)
    assert parsed.tool_name == "Antigravity"
    assert parsed.model_name == "gemini-4-hydrogen-medium"
    assert parsed.turns == [("Use Redis or JWT?", "Redis sessions are safer.")]

    # Heading-based Markdown with --- between individual turns stays one conversation
    heading_md = "## User\n\nUse Redis or JWT?\n\n---\n\n## Assistant\n\nRedis sessions are safer.\n"
    batch = parse_transcript_batch(heading_md)
    assert len(batch) == 1
    assert batch[0].turns == [("Use Redis or JWT?", "Redis sessions are safer.")]


def test_drop_and_use_decision_extraction():
    res = extract_decisions(
        turns=[
            (
                "Should we use JWT or Redis server sessions?",
                "Redis server sessions are safer for logout.",
            ),
            (
                "Yeah true, let's drop JWT and use Redis server sessions instead because users must be logged out immediately.",
                "Done.",
            ),
        ],
        engine="rules",
    )
    assert len(res.candidates) == 1
    assert "Redis Server Sessions" in res.candidates[0].title
    rejected = [a.description for a in res.candidates[0].alternatives if a.selection_status == "rejected"]
    assert any("JWT" in r for r in rejected)


def test_ingest_transcript_endpoint_stages_proposed_and_autolinks():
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
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    try:
        r = client.post(
            "/auth/register",
            json={"name": "Adithya", "email": "adi@example.com", "password": "password123"},
        )
        assert r.status_code == 201

        proj = client.post(
            "/projects",
            json={"project_name": "CampusCart", "description": "Test"},
        ).json()
        pid = proj["project_id"]

        client.post(
            "/commits",
            json={
                "project_id": pid,
                "commit_hash": "a" * 40,
                "message": "feat(auth): add session store",
                "commit_time": datetime.now(timezone.utc).isoformat(),
                "changes": [
                    {
                        "file_path": "app/auth/session_store.py",
                        "change_type": "added",
                        "origin": "human",
                        "lines_added": 50,
                        "lines_deleted": 0,
                    },
                    {
                        "file_path": "README.md",
                        "change_type": "modified",
                        "origin": "human",
                        "lines_added": 2,
                        "lines_deleted": 1,
                    },
                ],
            },
        )

        md_chat = (
            "User: In app/auth/session_store.py should we use JWT or Redis server sessions?\n"
            "Assistant: Redis server sessions support immediate logout revocation.\n"
            "User: Let's drop JWT and use Redis server sessions instead because logout must revoke immediately.\n"
            "Assistant: Implementing session_store.py now."
        )
        ingest = client.post(
            "/interactions/ingest",
            json={
                "project_id": pid,
                "tool_name": "ChatGPT",
                "engine": "rules",
                "raw_text": md_chat,
                "auto_link": True,
            },
        )
        assert ingest.status_code == 201, ingest.text
        data = ingest.json()
        assert data["turns_count"] == 2
        assert len(data["staged_decisions"]) == 1
        assert data["staged_decisions"][0]["status"] == "active"
        # Auto-linked only session_store.py (mentioned in chat), not README.md
        assert len(data["auto_linked_changes"]) == 1
        assert data["auto_linked_changes"][0]["file_path"] == "app/auth/session_store.py"
        assert data["auto_linked_changes"][0]["origin"] == "ai_inferred"

        # Batch multi-conversation Markdown separated by `---`
        batch = client.post(
            "/interactions/ingest-batch",
            json={
                "project_id": pid,
                "engine": "rules",
                "auto_approve": False,
                "raw_text": (
                    "User: Should we use PostgreSQL or MongoDB?\n"
                    "Assistant: PostgreSQL gives ACID transactions.\n"
                    "User: Let's go with PostgreSQL.\n"
                    "---\n"
                    "User: Why is uvicorn throwing address already in use?\n"
                    "Assistant: Another process is already listening on that port.\n"
                ),
            },
        )
        assert batch.status_code == 201, batch.text
        bdata = batch.json()
        assert bdata["interactions_count"] == 2
        assert len(bdata["staged_decisions"]) == 1
        assert bdata["staged_decisions"][0]["status"] == "proposed"

        # Turn-scoped linking + tool_calls: Turn 1 edits auth.py (no decision),
        # Turn 2 decides PostgreSQL and edits db.py -> ONLY db.py links to PostgreSQL!
        jsonl_scoped = "\n".join([
            json.dumps({"type": "USER_INPUT", "content": "<USER_REQUEST>\nFix typo in README\n</USER_REQUEST>"}),
            json.dumps({
                "type": "PLANNER_RESPONSE",
                "content": "Fixed typo in README.",
                "tool_calls": [{"name": "edit_file", "args": {"Path": "README.md"}}],
            }),
            json.dumps({"type": "USER_INPUT", "content": "<USER_REQUEST>\nShould we use MySQL or PostgreSQL? Let's go with PostgreSQL because we need JSONB.\n</USER_REQUEST>"}),
            json.dumps({
                "type": "PLANNER_RESPONSE",
                "content": "Configured relational schema.",
                "tool_calls": [{"name": "write_file", "args": {"Path": "app/db/order_models.py"}}],
            }),
        ])
        client.post(
            "/commits",
            json={
                "project_id": pid,
                "commit_hash": "b" * 40,
                "message": "feat(db): add order models",
                "commit_time": datetime.now(timezone.utc).isoformat(),
                "changes": [
                    {
                        "file_path": "app/db/order_models.py",
                        "change_type": "added",
                        "origin": "human",
                        "lines_added": 40,
                        "lines_deleted": 0,
                    }
                ],
            },
        )
        scoped_res = client.post(
            "/interactions/ingest",
            json={"project_id": pid, "engine": "rules", "raw_text": jsonl_scoped, "auto_link": True},
        )
        assert scoped_res.status_code == 201, scoped_res.text
        sdata = scoped_res.json()
        assert len(sdata["staged_decisions"]) == 1
        assert [c["file_path"] for c in sdata["auto_linked_changes"]] == ["app/db/order_models.py"]
    finally:
        app.dependency_overrides.clear()


def test_clean_option_phrase_rejects_noisy_fragments():
    from nlp.text_utils import clean_option_phrase

    for junk in ("2019", "What They", "DVC Thinks", "Automatically Rewrites PostgreSQL", "Production", "X", "go"):
        assert clean_option_phrase(junk) is None
    assert clean_option_phrase("PostgreSQL") == "PostgreSQL"
    assert clean_option_phrase("Redis server sessions") == "Redis server sessions"


def test_llm_engine_chunks_large_transcripts_and_deduplicates():
    from nlp.llm_engine import LLMEngine
    from nlp.transcript import build_transcript

    turns = [
        (f"Turn {i}: Should we use PostgreSQL or MongoDB?", f"Use PostgreSQL for turn {i} because ACID.")
        for i in range(1, 25)
    ]
    sentences = build_transcript(turns)
    calls = []

    def fake_chat(_url, payload, _timeout):
        calls.append(payload)
        # Cite first non-question sentence in this chunk
        user_msg = payload["messages"][1]["content"]
        import re as _re
        ids = [int(m) for m in _re.findall(r"\[S(\d+)\b", user_msg)]
        target_id = ids[1] if len(ids) > 1 else ids[0]
        return {
            "message": {
                "content": json.dumps({
                    "decisions": [{
                        "chosen_option": "PostgreSQL",
                        "decision_type": "architecture",
                        "decision_sentence_ids": [target_id],
                        "rationale_sentence_ids": [target_id],
                        "alternatives": [],
                    }]
                })
            }
        }

    engine = LLMEngine(chat_fn=fake_chat, chunk_sentences=20, chunk_overlap=5)
    cands = engine.extract(sentences)
    assert len(calls) > 1  # Actually chunked!
    assert len(cands) == 1  # Deduplicated across overlapping chunks!


def test_rules_engine_filters_quoted_examples_and_extracts_contrastive_rationales():
    from nlp.pipeline import extract_decisions

    turns = [
        (
            "How should we connect Alembic to Supabase PostgreSQL?",
            (
                "| Mode | Note |\n"
                "| --- | --- |\n"
                "| Direct | IPv6 only |\n"
                "Use Supabase's Session Pooler (IPv4 compatible with alembic + SQLAlchemy pooling; avoids PgBouncer transaction-mode prepared-statement issues).\n"
                "Why toy rules fail: *\"let's drop JWT and use Redis\"* shouldn't trigger on examples, Scenario 1 -> Adopt 2019."
            ),
        ),
        (
            "Sounds good, go ahead and migrate to Supabase.",
            "Migrated cleanly.",
        ),
    ]
    res = extract_decisions(turns, engine="rules")
    titles = [c.title for c in res.candidates]
    assert "Adopt Supabase Session Pooler" in titles
    assert not any("Redis" in t or "2019" in t or "JWT" in t for t in titles)
    session_cand = next(c for c in res.candidates if c.title == "Adopt Supabase Session Pooler")
    assert session_cand.reason_source_type == "EXPLICIT"
    assert any("PgBouncer" in a.description and a.selection_status == "rejected" for a in session_cand.alternatives)


def test_file_linker_matches_camel_case_and_single_token_config_files():
    from collections import Counter
    import math
    import uuid
    from app.models.entities import CodeChange, GitCommit
    from app.services.interaction_ingestion_service import _match_changes_for_decision
    from nlp.models import CandidateDecision
    from nlp.text_utils import GENERIC_WORDS, code_tokens

    commit_id = uuid.uuid4()
    commits_by_id = {commit_id: GitCommit(commit_id=commit_id, project_id=uuid.uuid4(), commit_hash="a" * 40, message="feat: initial release")}
    changes = [
        CodeChange(change_id=uuid.uuid4(), project_id=commits_by_id[commit_id].project_id, commit_id=commit_id, file_path="vite.config.js", change_type="added", origin="human"),
        CodeChange(change_id=uuid.uuid4(), project_id=commits_by_id[commit_id].project_id, commit_id=commit_id, file_path="src/assets/vite.svg", change_type="added", origin="human"),
        CodeChange(change_id=uuid.uuid4(), project_id=commits_by_id[commit_id].project_id, commit_id=commit_id, file_path="src/components/SettingsModal.jsx", change_type="added", origin="human"),
        CodeChange(change_id=uuid.uuid4(), project_id=commits_by_id[commit_id].project_id, commit_id=commit_id, file_path="api/progress.js", change_type="added", origin="human"),
    ]
    df = Counter()
    for ch in changes:
        df.update(code_tokens(f"{ch.file_path} feat: initial release") - GENERIC_WORDS)
    idf = {t: math.log((len(changes) + 1) / (c + 0.5)) for t, c in df.items()}

    vite_cand = CandidateDecision(title="Adopt Vite", description="Selected Vite.", decision_type="architecture", chosen_option="Vite", confidence=0.75)
    assert [c.file_path for c in _match_changes_for_decision(vite_cand, latest_unlinked=changes, commits_by_id=commits_by_id, turn_files={}, idf=idf, already_claimed_ids=set())] == ["vite.config.js"]

    modal_cand = CandidateDecision(title="Adopt Settings Modal", description="Selected Settings Modal.", decision_type="implementation", chosen_option="Settings Modal", confidence=0.75)
    assert [c.file_path for c in _match_changes_for_decision(modal_cand, latest_unlinked=changes, commits_by_id=commits_by_id, turn_files={}, idf=idf, already_claimed_ids=set())] == ["src/components/SettingsModal.jsx"]

    audio_cand = CandidateDecision(title="Adopt Web Audio API", description="Selected Web Audio API.", decision_type="implementation", chosen_option="Web Audio API", confidence=0.75)
    assert _match_changes_for_decision(audio_cand, latest_unlinked=changes, commits_by_id=commits_by_id, turn_files={}, idf=idf, already_claimed_ids=set()) == []
