"""
app/services/decision_search_service.py

Ranked search over a project's decisions for coding agents (MCP) and the API.

Why not substring/keyword overlap:
    The old matcher flagged any decision that shared one token with the query,
    so "key sounds" matched "passwords or keys" and "Tab key inserts four spaces".
    Here every decision is scored with BM25 (field-weighted): rare words count
    more than common ones, title words and linked file names count more than
    description words, and only results close to the best score are returned.

Cost:
    Three queries per call, whatever the project size (decisions, alternatives,
    file links). Ranking runs in memory; a project has hundreds of decisions at
    most, so this is sub-millisecond after the queries.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import math
import re
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import Alternative, CodeChange, CodeChangeDecision, Decision


_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "can", "could",
    "do", "does", "for", "from", "has", "have", "how", "i", "if", "in", "into", "is",
    "it", "its", "me", "my", "no", "not", "of", "on", "or", "our", "should", "so",
    "that", "the", "their", "them", "then", "there", "these", "this", "to", "too",
    "was", "we", "were", "what", "when", "which", "while", "will", "with", "would",
    "you", "your", "want", "dont", "just", "also", "all", "any", "some", "more",
    "use", "using", "used", "make", "add", "added", "adding", "change", "changes",
    "update", "updated", "new", "file", "files", "code", "instead", "now", "like",
    "js", "jsx", "ts", "tsx", "py", "src", "app", "lib", "index",
    # Filler verbs the extractor puts in front of titles ("Adopt X", "Enable X").
    "adopt", "enable", "implement", "introduce",
}

_NUMBER_WORDS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
}

# Field weights: a word in the title or in a linked file's name says more about
# the decision than the same word in a long description.
_W_TITLE = 3.0
_W_FILES = 2.0
_W_ALTS = 1.5
_W_BODY = 1.0

_K1 = 1.2
_B = 0.75


def _stem(token: str) -> str:
    """Very light English stemming, applied identically to query and documents."""
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 5 and token.endswith("ing"):
        return token[:-3]
    if len(token) > 4 and token.endswith("ed") and not token.endswith("eed"):
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        return token[:-1]
    return token


def _keep(word: str) -> str | None:
    word = _NUMBER_WORDS.get(word, word)
    if word in _STOPWORDS or (len(word) < 2 and not word.isdigit()):
        return None
    return _stem(word)


def tokenize(text: str | None, *, split_camel: bool = True) -> list[str]:
    """
    Lowercase word tokens. camelCase words give both the whole word and its parts
    (LeetCode -> leetcode, leet; useTyping -> usetyping, typing), so either spelling matches.
    Number words become digits (four -> 4).
    """
    if not text:
        return []
    out = []
    for word in re.findall(r"[A-Za-z0-9]+", text):
        whole = _keep(word.lower())
        if whole:
            out.append(whole)
        parts = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+", word)
        if split_camel and len(parts) > 1:
            for part in parts:
                kept = _keep(part.lower())
                if kept and kept != whole:
                    out.append(kept)
    return out


@dataclass
class DecisionDoc:
    decision: Decision
    alternatives: list[Alternative] = field(default_factory=list)
    file_paths: list[str] = field(default_factory=list)
    tf: Counter = field(default_factory=Counter)
    length: float = 0.0


@dataclass
class SearchHit:
    doc: DecisionDoc
    score: float
    matched_terms: list[str]
    matched_files: list[str]


def load_docs(db: Session, project_id: UUID) -> list[DecisionDoc]:
    """Load every decision with its alternatives and linked file paths (3 queries)."""
    decisions = list(
        db.scalars(
            select(Decision)
            .where(Decision.project_id == project_id)
            .order_by(Decision.decided_at.desc().nulls_last(), Decision.decision_id.desc())
        ).all()
    )
    docs = {d.decision_id: DecisionDoc(decision=d) for d in decisions}
    if not docs:
        return []

    for alt in db.scalars(
        select(Alternative).where(Alternative.decision_id.in_(docs.keys()))
    ).all():
        docs[alt.decision_id].alternatives.append(alt)

    rows = db.execute(
        select(CodeChangeDecision.decision_id, CodeChange.file_path)
        .join(CodeChange, CodeChange.change_id == CodeChangeDecision.change_id)
        .where(CodeChangeDecision.project_id == project_id)
        .distinct()
    ).all()
    for decision_id, path in rows:
        if decision_id in docs:
            docs[decision_id].file_paths.append(path)

    for doc in docs.values():
        d = doc.decision
        weighted: Counter = Counter()
        for tok in tokenize(d.title):
            weighted[tok] += _W_TITLE
        for tok in tokenize(f"{d.description} {d.reason_text or ''}"):
            weighted[tok] += _W_BODY
        for alt in doc.alternatives:
            for tok in tokenize(alt.description):
                weighted[tok] += _W_ALTS
        for path in doc.file_paths:
            for tok in tokenize(path.rsplit("/", 1)[-1]):
                weighted[tok] += _W_FILES
        doc.tf = weighted
        doc.length = sum(weighted.values())
    return list(docs.values())


def _norm_path(path: str) -> str:
    cleaned = path.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def rank(
    docs: list[DecisionDoc],
    query: str,
    *,
    file_paths: list[str] | None = None,
    limit: int = 5,
    min_relative_score: float = 0.35,
) -> list[SearchHit]:
    """
    Score docs against a free-text query (and optionally the files about to change).

    A decision already linked to one of `file_paths` always ranks, above text-only
    matches. Text matches must reach `min_relative_score` of the best text score,
    and a single-word match on a query of several words needs that word to be rare.
    """
    if not docs:
        return []
    q_terms = list(dict.fromkeys(tokenize(query)))
    wanted_files = {_norm_path(p) for p in (file_paths or []) if p.strip()}

    n = len(docs)
    avg_len = sum(d.length for d in docs) / n or 1.0
    idf = {}
    for term in q_terms:
        df = sum(1 for d in docs if term in d.tf)
        idf[term] = math.log(1 + (n - df + 0.5) / (df + 0.5))
    total_idf = sum(idf.values()) or 1.0

    scored: list[SearchHit] = []
    for doc in docs:
        score = 0.0
        matched = []
        for term in q_terms:
            tf = doc.tf.get(term)
            if not tf:
                continue
            matched.append(term)
            denom = tf + _K1 * (1 - _B + _B * doc.length / avg_len)
            score += idf[term] * tf * (_K1 + 1) / denom
        # Coverage: a doc matching most of the query beats one repeating one word.
        if matched and len(q_terms) > 1:
            coverage = sum(idf[t] for t in matched) / total_idf
            if len(matched) == 1 and coverage < 0.5:
                score *= 0.5
            score *= 0.5 + coverage
        hit_files = []
        if wanted_files:
            for path in doc.file_paths:
                if path in wanted_files or any(
                    path.endswith("/" + w) or w.endswith("/" + path) for w in wanted_files
                ):
                    hit_files.append(path)
        if score > 0 or hit_files:
            scored.append(SearchHit(doc=doc, score=score, matched_terms=matched, matched_files=hit_files))

    if not scored:
        return []
    best_text = max((h.score for h in scored), default=0.0)
    cutoff = best_text * min_relative_score
    kept = [h for h in scored if h.matched_files or (h.score > 0 and h.score >= cutoff)]
    kept.sort(key=lambda h: (bool(h.matched_files), h.score), reverse=True)
    return kept[: max(1, limit)] if limit else kept


def title_similarity(a: str, b: str) -> float:
    """Jaccard overlap of stemmed title words, used to catch duplicate decisions."""
    ta, tb = set(tokenize(a, split_camel=False)), set(tokenize(b, split_camel=False))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def find_duplicates(
    docs: list[DecisionDoc], title: str, description: str = "", *, threshold: float = 0.6
) -> list[tuple[DecisionDoc, float]]:
    """Existing decisions that look like the same decision as (title, description)."""
    out = []
    for doc in docs:
        sim = title_similarity(title, doc.decision.title)
        if sim < threshold and description:
            # Different wording of the same title: compare title+description too.
            sim = max(
                sim,
                0.9 * title_similarity(
                    f"{title} {description}", f"{doc.decision.title} {doc.decision.description}"
                ),
            )
        if sim >= threshold:
            out.append((doc, round(sim, 2)))
    out.sort(key=lambda pair: pair[1], reverse=True)
    return out
