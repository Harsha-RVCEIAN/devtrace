"""Unit tests for agent-edit based file linking (app/services/file_linking_service.py)."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models.entities  # noqa: F401
from app.db.base import Base
from app.models.entities import CodeChangeDecision, Decision, Project, ProjectMember, User
from app.schemas.commit import CodeChangeItem, CommitCreate
from app.services.commit_service import ingest_commit_with_changes
from app.services.decision_link_service import unlink_change_from_decision
from app.services.file_linking_service import (
    apply_link_proposals,
    link_commits_made_during_turns,
    load_change_index,
    propose_links_from_edits,
)
from integrations.ai.adapters.base import FileEdit
from nlp.models import CandidateDecision, Evidence

T0 = datetime(2026, 10, 31, 14, 0, tzinfo=timezone.utc)


def _db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False)()


def _setup(db):
    user = User(name="Dev", email="dev@example.com")
    project = Project(project_name="typing")
    db.add_all([user, project])
    db.flush()
    db.add(ProjectMember(project_id=project.project_id, user_id=user.user_id, role="owner"))
    db.commit()

    def commit(sha, minutes, message, files):
        ingest_commit_with_changes(
            db,
            CommitCreate(
                project_id=project.project_id,
                commit_hash=sha * 40,
                message=message,
                commit_time=T0 + timedelta(minutes=minutes),
                changes=[CodeChangeItem(file_path=f, change_type="modified") for f in files],
            ),
            user_id=user.user_id,
        )

    # c1 is a big "initial" commit; c2 later touches useTyping.js again; c3 is made by a shell script.
    commit("a", 30, "feat: initial release", ["src/hooks/useTyping.js", "src/utils/sound.js", "vite.config.js"])
    commit("b", 90, "fix: end session early", ["src/hooks/useTyping.js"])
    commit("c", 125, "style: compact spacing in problem snippets", ["src/data/problems.js"])
    return project


def _cand(title, turn, file_ids=()):
    return CandidateDecision(
        title=title,
        description=title,
        decision_type="implementation",
        chosen_option=title,
        confidence=0.75,
        evidence=[Evidence(role="decision", turn=turn, speaker="developer", quote=title, sentence_id=turn)],
        file_edit_ids=list(file_ids),
    )


def _decisions(db, project, cands):
    rows = []
    for cand in cands:
        d = Decision(project_id=project.project_id, title=cand.title, description=cand.title,
                     decision_type="implementation", status="active")
        db.add(d)
        rows.append(d)
    db.commit()
    return rows


def _linked_paths(db, decision):
    links = db.scalars(select(CodeChangeDecision).where(CodeChangeDecision.decision_id == decision.decision_id)).all()
    from app.models.entities import CodeChange, GitCommit
    out = set()
    for link in links:
        change = db.get(CodeChange, link.change_id)
        commit = db.get(GitCommit, change.commit_id)
        out.add((change.file_path, commit.commit_hash[0]))
    return out


EDITS = [
    FileEdit(turn=1, path="/home/me/typing/src/hooks/useTyping.js", tool="write_file", at=T0 + timedelta(minutes=5)),
    FileEdit(turn=1, path="/home/me/typing/src/utils/sound.js", tool="write_file", at=T0 + timedelta(minutes=6)),
    FileEdit(turn=2, path="/home/me/typing/src/hooks/useTyping.js", tool="edit_file", at=T0 + timedelta(minutes=60)),
    # Edited but never committed afterwards: must not be linked anywhere.
    FileEdit(turn=3, path="/home/me/typing/src/utils/sound.js", tool="edit_file", at=T0 + timedelta(minutes=200)),
]


def test_llm_cited_edits_resolve_to_the_commit_after_the_edit_and_allow_many_to_many():
    db = _db()
    project = _setup(db)
    cands = [
        _cand("Lenient typing mode", 1, [0]),
        _cand("Synthesized keyboard sounds", 1, [1]),
        _cand("Auto indent like LeetCode", 1, [0]),
        _cand("End session early", 2, [2]),
        _cand("Quieter sounds", 3, [3]),
    ]
    decisions = _decisions(db, project, cands)
    _changes, _commits, index = load_change_index(db, project.project_id)

    apply_link_proposals(
        db,
        proposals=propose_links_from_edits(cands, EDITS),
        decisions=decisions,
        index=index,
        interaction_id=None,
    )
    db.commit()

    # Turn-1 edits landed in commit a; the turn-2 edit of the same file landed in commit b.
    assert _linked_paths(db, decisions[0]) == {("src/hooks/useTyping.js", "a")}
    assert _linked_paths(db, decisions[1]) == {("src/utils/sound.js", "a")}
    # Many-to-many: the same committed change implements two decisions.
    assert _linked_paths(db, decisions[2]) == {("src/hooks/useTyping.js", "a")}
    assert _linked_paths(db, decisions[3]) == {("src/hooks/useTyping.js", "b")}
    # Uncommitted edit: no link.
    assert _linked_paths(db, decisions[4]) == set()


def test_unlinking_primary_promotes_remaining_link():
    db = _db()
    project = _setup(db)
    cands = [_cand("Lenient typing mode", 1, [0]), _cand("Auto indent like LeetCode", 1, [0])]
    decisions = _decisions(db, project, cands)
    _changes, _commits, index = load_change_index(db, project.project_id)
    (change,) = apply_link_proposals(
        db, proposals=propose_links_from_edits(cands, EDITS), decisions=decisions, index=index, interaction_id=None
    )
    db.commit()
    primary = change.decision_id
    other = next(d.decision_id for d in decisions if d.decision_id != primary)

    unlink_change_from_decision(db, change, primary)
    db.commit()
    assert change.decision_id == other
    unlink_change_from_decision(db, change, other)
    db.commit()
    assert change.decision_id is None


def test_deterministic_assignment_needs_unambiguous_name_match():
    cands = [_cand("Lenient typing mode", 1), _cand("Synthesized keyboard sounds", 1)]
    edits = [
        FileEdit(turn=1, path="src/utils/sound.js", tool="write_file", summary="export function playKeyboardSound() { /* synthesized click */ }"),
        FileEdit(turn=1, path="vite.config.js", tool="write_file", summary="export default defineConfig({ plugins: [react()] })"),
    ]
    proposals = propose_links_from_edits(cands, edits)
    assert [(p.decision_index, p.path) for p in proposals] == [(1, "src/utils/sound.js")]


def test_commit_made_during_turn_links_only_unexplained_files():
    db = _db()
    project = _setup(db)
    cands = [_cand("Compact spacing in problem snippets", 4), _cand("Wipe personal info", 0)]
    decisions = _decisions(db, project, cands)
    all_changes, commits_by_id, index = load_change_index(db, project.project_id)
    turn_times = {
        0: T0 + timedelta(minutes=20),   # initial commit 'a' (minute 30) falls in turn 0
        4: T0 + timedelta(minutes=120),  # commit 'c' (minute 125) falls in turn 4
    }
    link_commits_made_during_turns(
        db,
        candidates=cands,
        decisions=decisions,
        turn_times=turn_times,
        all_changes=all_changes,
        commits_by_id=commits_by_id,
        already_linked=set(),
        file_edits=EDITS,
        index=index,
        interaction_id=None,
    )
    db.commit()
    assert _linked_paths(db, decisions[0]) == {("src/data/problems.js", "c")}
    # Commit 'a' message does not match "Wipe personal info", and its files were agent-edited earlier.
    assert _linked_paths(db, decisions[1]) == set()
