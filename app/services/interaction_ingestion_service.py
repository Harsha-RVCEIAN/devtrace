"""
app/services/interaction_ingestion_service.py

End-to-end transcript ingestion pipeline:
1. Parse raw chat logs (JSON/ChatGPT/Antigravity JSONL/Markdown) or structured turns.
2. Persist the AIInteraction row in PostgreSQL.
3. Run the NLP extraction pipeline (rules, llm, or auto).
4. Persist extracted decisions (active for explicit UI upload, proposed for MCP),
   alternatives, and evidence.
5. Link decisions to the committed changes that implement them:
   - agent transcripts with tool-call edits -> app/services/file_linking_service.py
   - plain chat exports -> turn-scoped file mentions + BM25/IDF text fallback below.
"""

from collections import Counter
from datetime import datetime, timezone
import math
from pathlib import PurePosixPath
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import (
    Alternative,
    CodeChange,
    Decision,
    Evidence,
    GitCommit,
)
from app.schemas.ingestion import BatchIngestTranscriptRequest, IngestTranscriptRequest
from app.schemas.interaction import InteractionCreate
from app.schemas.nlp import TurnInput
from app.services.decision_link_service import link_change_to_decision
from app.services.file_linking_service import (
    apply_link_proposals,
    change_in_window,
    conversation_time_window,
    link_commits_made_during_turns,
    load_change_index,
    propose_links_from_edits,
)
from app.services.interaction_service import create_interaction
from app.services.provenance_service import get_code_changes_provenance_bulk
from integrations.ai.adapters.base import ParsedConversation
from integrations.ai.adapters.transcript_parser import (
    extract_paths_from_text,
    parse_transcript,
    parse_transcript_batch,
)
from nlp.models import CandidateDecision
from nlp.pipeline import extract_decisions
from nlp.text_utils import GENERIC_WORDS, bm25_overlap_score, code_tokens, tokens


_GENERIC_BASENAMES = {
    "main.py", "app.py", "index.js", "index.jsx", "index.ts", "index.tsx",
    "__init__.py", "config.py", "readme.md", "package.json", "setup.py",
    "base.py", "models.py", "routes.py", "utils.py", "helpers.py", "test.py",
}
_ASSET_OR_LOCK_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".webp", ".lock", ".woff", ".woff2"}


def _format_turns_for_storage(turns: list[tuple[str, str]]) -> tuple[str, str]:
    """Combine multi-turn prompts and responses cleanly into AIInteraction columns."""
    if len(turns) == 1:
        p, r = turns[0]
        return (p or "(uploaded transcript)"), (r or "(no response)")

    prompts = []
    responses = []
    for idx, (p, r) in enumerate(turns, start=1):
        if p:
            prompts.append(f"[Turn {idx}] {p}")
        if r:
            responses.append(f"[Turn {idx}] {r}")
    return "\n\n".join(prompts) or "(uploaded transcript)", "\n\n".join(responses) or "(no response)"


def _build_turn_files_map(
    turns: list[tuple[str, str]],
    parser_turn_files: dict[int, list[str]] | None = None,
) -> dict[int, list[str]]:
    """Combine parser tool-call paths with prose/backtick paths extracted per turn."""
    result: dict[int, list[str]] = {}
    base_map = parser_turn_files or {}
    for idx, (prompt, response) in enumerate(turns, start=1):
        combined: list[str] = []
        seen: set[str] = set()
        for path in base_map.get(idx, []) + extract_paths_from_text(f"{prompt}\n{response}"):
            norm = path.strip().lstrip("./").lower()
            if norm and norm not in seen:
                seen.add(norm)
                combined.append(norm)
        if combined:
            result[idx] = combined
    return result


def _match_changes_for_decision(
    cand: CandidateDecision,
    *,
    latest_unlinked: list[CodeChange],
    commits_by_id: dict[UUID, GitCommit],
    turn_files: dict[int, list[str]],
    idf: dict[str, float],
    already_claimed_ids: set[UUID],
) -> list[CodeChange]:
    """
    Match unlinked CodeChange rows specifically relevant to ONE candidate decision.

    1. Turn-scoped match: files touched/mentioned in the decision's evidence turns (+/- 1).
    2. BM25/IDF fallback: if no explicit file matched, score file_path + commit message
       against decision title/description/rationale (requires >= 2 shared tokens & score >= 0.35).
    """
    available = [c for c in latest_unlinked if c.change_id not in already_claimed_ids]
    if not available:
        return []

    ev_turns = sorted({ev.turn for ev in cand.evidence})
    exact_paths: list[str] = []
    for t in ev_turns:
        exact_paths.extend(turn_files.get(t, []))

    neighbor_turns = sorted({nt for t in ev_turns for nt in (t - 1, t + 1) if nt not in ev_turns})
    neighbor_paths: list[str] = []
    for t in neighbor_turns:
        neighbor_paths.extend(turn_files.get(t, []))

    query_text = f"{cand.title} {cand.description} {cand.chosen_option} {cand.reason_text or ''}"

    # Signal 1: Exact evidence turns first, plus +/- 1 neighbor turns when needed for code files.
    # Tool-edited paths appear earlier in path_pool than prose mentions; demote pure docs (.md/.txt).
    def _rank_pool(pool: list[str], tier_offset: int) -> list[tuple[int, int, float, CodeChange]]:
        matches: list[tuple[int, int, float, CodeChange]] = []
        for change in available:
            full_path = change.file_path.strip().lstrip("./").lower()
            basename = PurePosixPath(full_path).name.lower()
            matched_pos: int | None = None
            for pos, p in enumerate(pool):
                if p == full_path or p.endswith(f"/{full_path}") or full_path.endswith(f"/{p}"):
                    matched_pos = pos
                    break
            if matched_pos is None and basename not in _GENERIC_BASENAMES and len(basename) >= 6:
                for pos, p in enumerate(pool):
                    if PurePosixPath(p).name.lower() == basename:
                        matched_pos = pos + len(pool)
                        break
            if matched_pos is not None:
                doc_penalty = 1 if PurePosixPath(full_path).suffix in {".md", ".txt", ".rst"} else 0
                commit_msg = commits_by_id[change.commit_id].message if change.commit_id in commits_by_id else ""
                sim, _ = bm25_overlap_score(query_text, f"{change.file_path} {commit_msg}", idf)
                matches.append((doc_penalty, tier_offset + matched_pos, -sim, change))
        return matches

    exact_matches = _rank_pool(exact_paths, 0) if exact_paths else []
    non_doc_exact = [m for m in exact_matches if m[0] == 0]
    combined_matches = list(exact_matches)
    if not non_doc_exact and neighbor_paths:
        seen_ids = {m[3].change_id for m in combined_matches}
        for m in _rank_pool(neighbor_paths, 1000):
            if m[3].change_id not in seen_ids:
                combined_matches.append(m)
                seen_ids.add(m[3].change_id)
    if combined_matches:
        combined_matches.sort(key=lambda item: (item[0], item[1], item[2]))
        return [item[3] for item in combined_matches[:8]]

    # Signal 2: CamelCase-aware BM25/IDF + direct filename stem fallback
    evidence_quotes = " ".join(
        ev.quote for ev in cand.evidence if ev.role in ("decision", "rationale")
    )
    rich_query = f"{query_text} {evidence_quotes}"
    core_query_tokens = code_tokens(f"{cand.chosen_option} {cand.title}") - GENERIC_WORDS
    full_query_tokens = code_tokens(rich_query) - GENERIC_WORDS

    scored: list[tuple[int, int, float, CodeChange]] = []
    for change in available:
        path_obj = PurePosixPath(change.file_path.strip().lstrip("./"))
        suffix = path_obj.suffix.lower()
        name_lower = path_obj.name.lower()
        is_asset = 1 if (suffix in _ASSET_OR_LOCK_SUFFIXES or name_lower == "package-lock.json") else 0
        is_doc = 1 if suffix in {".md", ".txt", ".rst"} else 0

        stem_tokens = code_tokens(path_obj.stem) - GENERIC_WORDS
        # Also include parent folder name when meaningful (e.g. "api/progress.js" -> {"api", "progre"})
        parent_name = path_obj.parent.name if path_obj.parent.name not in (".", "") else ""
        path_tokens = stem_tokens | (code_tokens(parent_name) - GENERIC_WORDS)

        commit_msg = commits_by_id[change.commit_id].message if change.commit_id in commits_by_id else ""
        doc_text = f"{change.file_path} {commit_msg}"
        score, shared_count = bm25_overlap_score(rich_query, doc_text, idf=idf)

        # Direct filename match: e.g. Adopt Vite -> vite.config.js, Adopt Settings Modal -> SettingsModal.jsx
        direct_core_stem = stem_tokens & core_query_tokens
        direct_rich_stem = stem_tokens & full_query_tokens
        stem_cov = (len(direct_rich_stem) / len(stem_tokens)) if stem_tokens else 0.0

        strong_direct_stem = (
            any(len(t) >= 4 or idf.get(t, 0.0) >= 1.2 for t in direct_core_stem)
            or (len(direct_rich_stem) >= 2 and stem_cov >= 0.5)
            or (
                bool(path_tokens)
                and bool(path_tokens & core_query_tokens)
                and len(path_tokens & core_query_tokens) >= len(path_tokens) * 0.5
                and any(len(t) >= 3 for t in (path_tokens & core_query_tokens))
            )
        )
        doc_tokens = code_tokens(doc_text) - GENERIC_WORDS
        shared_doc = doc_tokens & full_query_tokens
        strong_doc_overlap = (
            len(doc_tokens) >= 2
            and len(shared_doc) >= 2
            and ((bool(direct_rich_stem) and score >= 0.38) or (len(shared_doc) >= 3 and len(doc_tokens) >= 4 and score >= 0.45))
        )

        if strong_direct_stem or strong_doc_overlap:
            stem_score = sum(idf.get(t, 1.5) for t in direct_core_stem) + 0.5 * sum(idf.get(t, 1.0) for t in direct_rich_stem)
            tier_penalty = is_asset * 2 + is_doc
            scored.append((tier_penalty, 0 if direct_core_stem else 1, -(stem_score + score), change))

    if not scored:
        return []
    # Prefer real source/config files over images/lockfiles when both matched
    has_code_match = any(item[0] == 0 for item in scored)
    if has_code_match:
        scored = [item for item in scored if item[0] < 2]
    scored.sort(key=lambda item: (item[0], item[1], item[2]))
    return [item[3] for item in scored[:5]]


def _parsed_from_payload(payload: IngestTranscriptRequest) -> ParsedConversation:
    """Normalize either structured turns or raw text into a ParsedConversation."""
    if payload.turns:
        turns = [(t.prompt.strip(), t.response.strip()) for t in payload.turns]
        return ParsedConversation(
            tool_name=payload.tool_name,
            model_name=payload.model_name,
            turns=turns,
            external_session_ref=payload.external_session_ref,
        )
    parsed = parse_transcript(
        payload.raw_text or "",
        tool_name=payload.tool_name,
        model_name=payload.model_name,
    )
    if not parsed.external_session_ref:
        parsed.external_session_ref = payload.external_session_ref
    return parsed


def _decided_at(cand: CandidateDecision, turn_times: dict, fallback: datetime) -> datetime:
    """When the decision was made: the time of its first evidence turn, if the export has times."""
    turns = sorted(ev.turn for ev in cand.evidence if ev.turn in turn_times)
    return turn_times[turns[0]] if turns else fallback


def _link_by_text_fallback(
    db: Session,
    *,
    project_id: UUID,
    interaction_id: UUID,
    staged_pairs: list[tuple[Decision, CandidateDecision]],
    parsed: ParsedConversation,
) -> list[CodeChange]:
    """
    Link files for conversations without agent edit logs (ChatGPT / Markdown).

    Uses prose file mentions per turn, then BM25 over file path + commit message,
    restricted to changes committed during/after the conversation when timestamps exist.
    """
    all_changes, commits_by_id, _index = load_change_index(db, project_id)
    window = conversation_time_window(parsed.turn_times)
    unlinked = [
        c for c in all_changes
        if c.decision_id is None and change_in_window(c, commits_by_id, window)
    ]
    unlinked.sort(
        key=lambda c: (
            commits_by_id[c.commit_id].commit_time if c.commit_id in commits_by_id else c.changed_at
        ),
        reverse=True,
    )
    latest_by_path: dict[str, CodeChange] = {}
    for ch in unlinked:
        latest_by_path.setdefault(ch.file_path, ch)
    latest_unlinked = list(latest_by_path.values())
    if not latest_unlinked:
        return []

    df_counts: Counter[str] = Counter()
    for ch in latest_unlinked:
        cmsg = commits_by_id[ch.commit_id].message if ch.commit_id in commits_by_id else ""
        df_counts.update(code_tokens(f"{ch.file_path} {cmsg}") - GENERIC_WORDS)
    num_docs = max(len(latest_unlinked), 1)
    idf = {tok: math.log((num_docs + 1) / (df + 0.5)) for tok, df in df_counts.items()}

    turn_files = _build_turn_files_map(parsed.turns, parsed.turn_files)
    claimed_ids: set[UUID] = set()
    linked: list[CodeChange] = []
    for dec, cand in staged_pairs:
        matched = _match_changes_for_decision(
            cand,
            latest_unlinked=latest_unlinked,
            commits_by_id=commits_by_id,
            turn_files=turn_files,
            idf=idf,
            already_claimed_ids=claimed_ids,
        )
        conf = round(min(float(cand.confidence), 0.6), 2)
        for ch in matched:
            claimed_ids.add(ch.change_id)
            link_change_to_decision(
                db, ch, dec.decision_id,
                origin="ai_inferred", confidence=conf, interaction_id=interaction_id,
            )
            linked.append(ch)
    return linked


def ingest_and_stage_transcript(
    db: Session,
    *,
    project_id: UUID,
    user_id: UUID,
    payload: IngestTranscriptRequest,
    parsed: ParsedConversation | None = None,
) -> dict:
    """Parse, persist interaction, run NLP extraction, stage decisions, and auto-link changes."""
    parsed = parsed or _parsed_from_payload(payload)
    turns = parsed.turns

    prompt_text, response_text = _format_turns_for_storage(turns)
    interaction = create_interaction(
        db=db,
        interaction_data=InteractionCreate(
            project_id=project_id,
            tool_name=parsed.tool_name or payload.tool_name,
            model_name=parsed.model_name or payload.model_name or "unknown",
            external_session_ref=parsed.external_session_ref,
            prompt=prompt_text,
            response=response_text,
        ),
        user_id=user_id,
    )

    extraction = extract_decisions(
        turns=turns,
        engine=payload.engine,
        project_id=project_id,
        interaction_id=interaction.interaction_id,
        file_edits=parsed.file_edits,
    )

    staged_pairs: list[tuple[Decision, CandidateDecision]] = []
    now = datetime.now(timezone.utc)
    decision_status = "active" if payload.auto_approve else "proposed"

    for cand in extraction.candidates:
        decision = Decision(
            project_id=project_id,
            interaction_id=interaction.interaction_id,
            title=cand.title[:250],
            description=cand.description,
            decision_type=cand.decision_type[:80],
            status=decision_status,
            reason_text=cand.reason_text,
            reason_source_type=cand.reason_source_type,
            reason_confidence=cand.reason_confidence,
            decided_at=_decided_at(cand, parsed.turn_times, now),
        )
        db.add(decision)
        db.flush()

        for alt in cand.alternatives:
            db.add(
                Alternative(
                    decision_id=decision.decision_id,
                    description=alt.description,
                    selection_status=alt.selection_status,
                )
            )

        for ev in cand.evidence:
            db.add(
                Evidence(
                    decision_id=decision.decision_id,
                    evidence_type=f"transcript_{ev.role}",
                    source_reference=f"[Turn {ev.turn} | {ev.speaker}] {ev.quote}"[:2000],
                )
            )

        staged_pairs.append((decision, cand))

    db.commit()

    linked_changes: list[CodeChange] = []
    if payload.auto_link and staged_pairs:
        if payload.commit_id is not None:
            commit_exists = db.scalar(
                select(GitCommit).where(
                    GitCommit.commit_id == payload.commit_id,
                    GitCommit.project_id == project_id,
                )
            )
            if commit_exists is None:
                raise ValueError("Selected commit does not exist in this project.")
            first_dec, first_cand = staged_pairs[0]
            conf = round(min(float(first_cand.confidence), 0.85), 2)
            for ch in db.scalars(
                select(CodeChange).where(
                    CodeChange.project_id == project_id,
                    CodeChange.commit_id == payload.commit_id,
                )
            ).all():
                link_change_to_decision(
                    db, ch, first_dec.decision_id,
                    origin="ai_inferred", confidence=conf,
                    interaction_id=interaction.interaction_id,
                )
                linked_changes.append(ch)
        elif parsed.file_edits:
            candidates = [c for _, c in staged_pairs]
            decisions = [d for d, _ in staged_pairs]
            all_changes, commits_by_id, index = load_change_index(db, project_id)
            proposals = propose_links_from_edits(candidates, parsed.file_edits)
            linked_changes = apply_link_proposals(
                db,
                proposals=proposals,
                decisions=decisions,
                index=index,
                interaction_id=interaction.interaction_id,
            )
            linked_changes += link_commits_made_during_turns(
                db,
                candidates=candidates,
                decisions=decisions,
                turn_times=parsed.turn_times,
                all_changes=all_changes,
                commits_by_id=commits_by_id,
                already_linked={p.decision_index for p in proposals},
                file_edits=parsed.file_edits,
                index=index,
                interaction_id=interaction.interaction_id,
            )
        else:
            linked_changes = _link_by_text_fallback(
                db,
                project_id=project_id,
                interaction_id=interaction.interaction_id,
                staged_pairs=staged_pairs,
                parsed=parsed,
            )
        # A change linked to several decisions appears once in the response.
        linked_changes = list({c.change_id: c for c in linked_changes}.values())
        if linked_changes:
            db.commit()

    staged_ids = [d.decision_id for d, _ in staged_pairs]
    staged_decisions = (
        list(db.scalars(select(Decision).where(Decision.decision_id.in_(staged_ids))).all())
        if staged_ids
        else []
    )
    order = {decision_id: i for i, decision_id in enumerate(staged_ids)}
    staged_decisions.sort(key=lambda d: order[d.decision_id])

    return {
        "interaction_id": interaction.interaction_id,
        "turns_count": len(turns),
        "engine_used": extraction.engine_used,
        "warnings": extraction.warnings,
        "staged_decisions": staged_decisions,
        "auto_linked_changes": get_code_changes_provenance_bulk(db, linked_changes),
    }


def ingest_transcript_batch(
    db: Session,
    *,
    user_id: UUID,
    payload: BatchIngestTranscriptRequest,
) -> dict:
    """Ingest multiple AI conversations (from raw export or structured list) in one request."""
    items: list[tuple[IngestTranscriptRequest, ParsedConversation | None]] = []

    if payload.conversations:
        for conv in payload.conversations:
            items.append(
                (
                    IngestTranscriptRequest(
                        tool_name=conv.tool_name,
                        model_name=conv.model_name,
                        engine=payload.engine,
                        turns=conv.turns,
                        commit_id=conv.commit_id,
                        auto_link=payload.auto_link,
                        auto_approve=payload.auto_approve,
                    ),
                    None,
                )
            )
    else:
        parsed_list = parse_transcript_batch(
            payload.raw_text or "",
            tool_name=payload.tool_name,
            model_name=payload.model_name,
        )
        for parsed in parsed_list:
            items.append(
                (
                    IngestTranscriptRequest(
                        tool_name=parsed.tool_name,
                        model_name=parsed.model_name,
                        external_session_ref=parsed.external_session_ref,
                        engine=payload.engine,
                        turns=[TurnInput(prompt=p, response=r) for p, r in parsed.turns],
                        auto_link=payload.auto_link,
                        auto_approve=payload.auto_approve,
                    ),
                    parsed,
                )
            )

    all_decisions: list[Decision] = []
    all_linked: dict[UUID, object] = {}
    all_warnings: list[str] = []
    engine_used = payload.engine

    for item, parsed in items:
        res = ingest_and_stage_transcript(
            db,
            project_id=payload.project_id,
            user_id=user_id,
            payload=item,
            parsed=parsed,
        )
        engine_used = res["engine_used"]
        all_warnings.extend(res["warnings"])
        all_decisions.extend(res["staged_decisions"])
        for ch in res["auto_linked_changes"]:
            all_linked[ch.change_id] = ch

    return {
        "interactions_count": len(items),
        "engine_used": engine_used,
        "warnings": list(dict.fromkeys(all_warnings)),
        "staged_decisions": all_decisions,
        "auto_linked_changes": list(all_linked.values()),
    }
