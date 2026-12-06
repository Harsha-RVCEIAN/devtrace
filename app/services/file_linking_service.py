"""
app/services/file_linking_service.py

Links the decisions extracted from one AI conversation to the committed file
changes (CodeChange rows) that implement them.

How it works, strongest evidence first:

1. Agent edits (Antigravity tool calls). The transcript records "file F was
   edited in turn t at time T". We decide WHICH decision each edit serves:
     a. the LLM cited the edit ([F#]) for a decision -> that decision, or
     b. otherwise, the decisions discussed in turn t (or t-1, when the edit
        implements what was agreed in the previous turn). With one decision in
        scope it wins; with several, the edit goes to the decision whose text
        best matches the file path and what was written. No match -> no link.
   Then we decide WHICH committed change of F the edit ended up in: the
   earliest commit of F at or after T. An edit that was never committed (or
   not synced yet) is not linked.

2. Commits made during a turn. Agents also change files through shell commands
   and run `git commit` themselves. A commit timestamped inside a turn goes to
   a decision of that turn that has no file links yet.

3. No agent edits (ChatGPT / Markdown exports). Fall back to the text matcher
   in interaction_ingestion_service, but only against changes committed during
   or after the conversation when the export has timestamps.

Links are many-to-many (code_change_decision), so one change can implement
several decisions and one decision can span many files.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import CodeChange, Decision, GitCommit
from app.services.decision_link_service import link_change_to_decision
from integrations.ai.adapters.base import FileEdit
from nlp.models import CandidateDecision
from nlp.text_utils import GENERIC_WORDS, bm25_overlap_score, code_tokens


# Clocks of the chat tool and git can differ slightly.
_CLOCK_SKEW = timedelta(minutes=10)
# Commits more than this long after a chat ended are not attributed to it.
_MAX_COMMIT_DELAY = timedelta(days=3)

# Words that appear in almost any source file (often via camelCase splitting such as
# padStart -> "start"), so they cannot identify which decision a file implements.
_CODE_NOISE = {
    "start", "end", "get", "set", "data", "value", "item", "list", "type", "name",
    "index", "state", "event", "handle", "update", "render", "return", "const",
    "function", "true", "false", "null", "error", "result", "string", "number",
}

CONF_LLM_CITED = 0.9
CONF_ONLY_DECISION_IN_TURN = 0.75
CONF_BEST_TEXT_MATCH = 0.7
CONF_COMMIT_IN_TURN = 0.7


@dataclass(frozen=True)
class LinkProposal:
    """'Decision #i is implemented by file `path` as it was edited at `at`.'"""

    decision_index: int
    path: str
    at: datetime | None
    origin: str
    confidence: float


def normalize_path(path: str) -> str:
    cleaned = path.strip().strip('"').replace("\\", "/").lower()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def _as_aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _decision_text(cand: CandidateDecision) -> str:
    quotes = " ".join(ev.quote for ev in cand.evidence if ev.role in ("decision", "rationale"))
    return f"{cand.title} {cand.chosen_option} {cand.description} {cand.reason_text or ''} {quotes}"


def _edit_text(edit: FileEdit) -> str:
    return f"{edit.path} {edit.summary}"


# ---------------------------------------------------------------------------
# Step 1: which decision does each agent edit serve?
# ---------------------------------------------------------------------------

def propose_links_from_edits(
    candidates: list[CandidateDecision],
    file_edits: list[FileEdit],
) -> list[LinkProposal]:
    """Turn agent file edits into (decision, file, time) link proposals."""
    if not candidates or not file_edits:
        return []

    proposals: list[LinkProposal] = []
    llm_cited_anything = any(c.file_edit_ids for c in candidates)

    if llm_cited_anything:
        for idx, cand in enumerate(candidates):
            for fid in cand.file_edit_ids:
                if 0 <= fid < len(file_edits):
                    edit = file_edits[fid]
                    proposals.append(LinkProposal(idx, edit.path, edit.at, "ai_exact", CONF_LLM_CITED))
        return proposals

    # Deterministic assignment (rule engine, or an LLM that cited no files).
    turns_by_decision = [{ev.turn for ev in cand.evidence} for cand in candidates]

    df: Counter[str] = Counter()
    for edit in file_edits:
        df.update(code_tokens(_edit_text(edit)) - GENERIC_WORDS)
    n_docs = len(file_edits)
    idf = {tok: math.log((n_docs + 1) / (count + 0.5)) for tok, count in df.items()}

    for edit in file_edits:
        in_scope = [i for i, turns in enumerate(turns_by_decision) if edit.turn in turns]
        if not in_scope:
            in_scope = [i for i, turns in enumerate(turns_by_decision) if edit.turn - 1 in turns]
        if not in_scope:
            continue

        if len(in_scope) == 1:
            proposals.append(
                LinkProposal(in_scope[0], edit.path, edit.at, "ai_exact", CONF_ONLY_DECISION_IN_TURN)
            )
            continue

        edit_tokens = code_tokens(_edit_text(edit)) - GENERIC_WORDS
        scored = []
        for i in in_scope:
            score, shared = bm25_overlap_score(_decision_text(candidates[i]), _edit_text(edit), idf)
            # The decision's own name must match a distinctive word of the edit;
            # quoted evidence alone ("if", "start", "problem") is too noisy.
            core = code_tokens(f"{candidates[i].title} {candidates[i].chosen_option}") - GENERIC_WORDS - _CODE_NOISE
            core_hit = any(len(tok) >= 4 and df[tok] <= max(1, n_docs // 4) for tok in core & edit_tokens)
            scored.append((score if shared >= 2 and core_hit else 0.0, i))
        scored.sort(reverse=True)
        best_score, best_idx = scored[0]
        runner_up = scored[1][0] if len(scored) > 1 else 0.0
        # Require a real, unambiguous text match; otherwise leave the file unlinked.
        if best_score >= 0.15 and best_score > runner_up:
            proposals.append(
                LinkProposal(best_idx, edit.path, edit.at, "ai_exact", CONF_BEST_TEXT_MATCH)
            )

    return proposals


# ---------------------------------------------------------------------------
# Step 2: which committed change did the edit end up in?
# ---------------------------------------------------------------------------

class ChangeIndex:
    """Project code changes indexed by path and ordered by commit time."""

    def __init__(self, changes: list[CodeChange], commits_by_id: dict[UUID, GitCommit]):
        self._by_path: dict[str, list[tuple[datetime, CodeChange]]] = {}
        for change in changes:
            commit = commits_by_id.get(change.commit_id) if change.commit_id else None
            when = _as_aware(commit.commit_time if commit else change.changed_at)
            self._by_path.setdefault(normalize_path(change.file_path), []).append((when, change))
        for rows in self._by_path.values():
            rows.sort(key=lambda row: row[0])

    def repo_path_for(self, observed_path: str) -> str | None:
        """
        Map a path as the agent logged it (often absolute) to a repo-relative path
        that exists in this project. The longest matching suffix wins, so
        `/home/me/app/src/utils.js` maps to `src/utils.js`, not `utils.js`.
        """
        observed = normalize_path(observed_path)
        if observed in self._by_path:
            return observed
        best: str | None = None
        for repo_path in self._by_path:
            if observed.endswith("/" + repo_path) and (best is None or len(repo_path) > len(best)):
                best = repo_path
        return best

    def rows_for(self, repo_path: str) -> list[tuple[datetime, CodeChange]]:
        return self._by_path.get(repo_path, [])

    def change_for(self, observed_path: str, at: datetime | None) -> CodeChange | None:
        repo_path = self.repo_path_for(observed_path)
        if repo_path is None:
            return None
        rows = self._by_path[repo_path]
        at = _as_aware(at)
        if at is None:
            return rows[-1][1]
        # The first commit of this file after the edit is where the edit landed.
        for when, change in rows:
            if at <= when <= at + _MAX_COMMIT_DELAY:
                return change
        # Tolerate small clock differences only when nothing was committed after the edit.
        for when, change in reversed(rows):
            if at - _CLOCK_SKEW <= when < at:
                return change
        return None


def load_change_index(db: Session, project_id: UUID) -> tuple[list[CodeChange], dict[UUID, GitCommit], ChangeIndex]:
    changes = list(db.scalars(select(CodeChange).where(CodeChange.project_id == project_id)).all())
    commit_ids = {c.commit_id for c in changes if c.commit_id is not None}
    commits_by_id = (
        {
            row.commit_id: row
            for row in db.scalars(select(GitCommit).where(GitCommit.commit_id.in_(commit_ids))).all()
        }
        if commit_ids
        else {}
    )
    return changes, commits_by_id, ChangeIndex(changes, commits_by_id)


def apply_link_proposals(
    db: Session,
    *,
    proposals: list[LinkProposal],
    decisions: list[Decision],
    index: ChangeIndex,
    interaction_id: UUID | None,
) -> list[CodeChange]:
    """Resolve proposals to CodeChange rows and create the links. Returns linked changes."""
    best: dict[tuple[UUID, int], tuple[float, str, CodeChange]] = {}
    for proposal in proposals:
        change = index.change_for(proposal.path, proposal.at)
        if change is None:
            continue
        key = (change.change_id, proposal.decision_index)
        if key not in best or proposal.confidence > best[key][0]:
            best[key] = (proposal.confidence, proposal.origin, change)

    linked: dict[UUID, CodeChange] = {}
    for (_change_id, decision_index), (confidence, origin, change) in best.items():
        link_change_to_decision(
            db,
            change,
            decisions[decision_index].decision_id,
            origin=origin,
            confidence=confidence,
            interaction_id=interaction_id,
        )
        linked[change.change_id] = change
    return list(linked.values())


def link_commits_made_during_turns(
    db: Session,
    *,
    candidates: list[CandidateDecision],
    decisions: list[Decision],
    turn_times: dict[int, datetime],
    all_changes: list[CodeChange],
    commits_by_id: dict[UUID, GitCommit],
    already_linked: set[int],
    file_edits: list[FileEdit],
    index: ChangeIndex,
    interaction_id: UUID | None,
) -> list[CodeChange]:
    """
    Agents often change files through shell commands and then run `git commit`
    themselves, so no edit tool call exists. A commit whose time falls inside a
    turn (between that turn's start and the next turn's start) was made during
    that turn, so it implements a decision discussed in that turn.

    Only decisions that got no file links from agent edits are considered, and
    the commit message must share words with the decision. A changed file is
    skipped when the agent edited it (tool call) after its previous commit: that
    edit already explains the change, e.g. a first "initial release" commit made
    late in the chat contains files written many turns earlier.
    """
    if not turn_times:
        return []
    ordered_turns = sorted(turn_times)
    windows: dict[int, tuple[datetime, datetime]] = {}
    for pos, turn in enumerate(ordered_turns):
        start = _as_aware(turn_times[turn])
        end = (
            _as_aware(turn_times[ordered_turns[pos + 1]])
            if pos + 1 < len(ordered_turns)
            else start + timedelta(hours=2)
        )
        windows[turn] = (start, end)

    changes_by_commit: dict[UUID, list[CodeChange]] = {}
    for change in all_changes:
        if change.commit_id is not None:
            changes_by_commit.setdefault(change.commit_id, []).append(change)

    linked: list[CodeChange] = []
    for commit_id, commit_changes in changes_by_commit.items():
        commit = commits_by_id.get(commit_id)
        if commit is None:
            continue
        when = _as_aware(commit.commit_time)
        turn = next((t for t, (lo, hi) in windows.items() if lo <= when < hi), None)
        if turn is None:
            continue
        in_scope = [
            i for i, cand in enumerate(candidates)
            if i not in already_linked and turn in {ev.turn for ev in cand.evidence}
        ]
        if not in_scope:
            continue
        commit_text = f"{commit.message} {' '.join(c.file_path for c in commit_changes)}"
        scored = sorted(
            ((bm25_overlap_score(_decision_text(candidates[i]), commit_text)[0], i) for i in in_scope),
            reverse=True,
        )
        if scored[0][0] < 0.1 or (len(scored) > 1 and scored[0][0] == scored[1][0]):
            continue
        chosen = scored[0][1]
        unexplained = [
            change for change in commit_changes
            if not _edited_since_previous_commit(change, when, file_edits, index)
        ]
        for change in unexplained:
            link_change_to_decision(
                db,
                change,
                decisions[chosen].decision_id,
                origin="ai_inferred",
                confidence=CONF_COMMIT_IN_TURN,
                interaction_id=interaction_id,
            )
            linked.append(change)
    return linked


def _edited_since_previous_commit(
    change: CodeChange,
    commit_time: datetime,
    file_edits: list[FileEdit],
    index: ChangeIndex,
) -> bool:
    """Did an agent edit this file after the file's previous commit (and before this one)?"""
    repo_path = normalize_path(change.file_path)
    previous = [
        when for when, other in index.rows_for(repo_path)
        if when < commit_time and other.change_id != change.change_id
    ]
    since = max(previous) if previous else None
    for edit in file_edits:
        if index.repo_path_for(edit.path) != repo_path:
            continue
        at = _as_aware(edit.at)
        if at is None or ((since is None or at > since) and at <= commit_time + _CLOCK_SKEW):
            return True
    return False


def conversation_time_window(turn_times: dict[int, datetime]) -> tuple[datetime, datetime] | None:
    """(start - skew, end + max delay) of a conversation, when its export has timestamps."""
    if not turn_times:
        return None
    times = [_as_aware(t) for t in turn_times.values()]
    return min(times) - _CLOCK_SKEW, max(times) + _MAX_COMMIT_DELAY


def change_in_window(
    change: CodeChange,
    commits_by_id: dict[UUID, GitCommit],
    window: tuple[datetime, datetime] | None,
) -> bool:
    if window is None:
        return True
    commit = commits_by_id.get(change.commit_id) if change.commit_id else None
    when = _as_aware(commit.commit_time if commit else change.changed_at)
    return window[0] <= when <= window[1]

