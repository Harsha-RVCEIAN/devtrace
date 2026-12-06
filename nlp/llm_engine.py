"""
nlp/llm_engine.py

Step 6: Optional LLM-assisted decision extraction engine.

Design principles:
    - Uses standard library `urllib.request` (zero third-party dependencies).
    - Talks to Ollama at `http://localhost:11434/api/chat`.
    - Strict deterministic validation: the LLM is treated as an untrusted
      proposer. Python validates every sentence ID, verifies that cited options
      actually appear in the transcript, recomputes rationale confidence, and
      formats all CandidateDecision objects.
    - An injectable `chat_fn` allows unit testing without a live Ollama daemon.
"""

from dataclasses import dataclass
import json
import os
import re
import time
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import UUID

import httpx

from nlp.models import (
    Alternative,
    CandidateDecision,
    Evidence,
    Sentence,
)
from nlp.rationale_extractor import HEDGED_WORDS
from nlp.text_utils import GENERIC_WORDS, clean_option_phrase, display_name, mentions, same_option, tokens


class LLMUnavailable(Exception):
    """Raised when the local LLM cannot be reached, times out, or returns invalid JSON."""


DECISION_TYPES = ("architecture", "security", "implementation", "infrastructure", "refactor", "ui", "data")

DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "decisions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "summary": {"type": "string"},
                    "chosen_option": {"type": "string"},
                    "decision_type": {"type": "string", "enum": list(DECISION_TYPES)},
                    "decision_sentence_ids": {"type": "array", "items": {"type": "integer"}},
                    "rationale_sentence_ids": {"type": "array", "items": {"type": "integer"}},
                    "alternatives": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "option": {"type": "string"},
                                "status": {"type": "string", "enum": ["selected", "rejected", "considered"]},
                                "sentence_id": {"type": "integer"},
                            },
                            "required": ["option", "status", "sentence_id"],
                        },
                    },
                    "file_ids": {"type": "array", "items": {"type": "integer"}},
                },
                "required": [
                    "title", "chosen_option", "decision_type", "decision_sentence_ids",
                    "rationale_sentence_ids", "alternatives",
                ],
            },
        },
    },
    "required": ["decisions"],
}

SYSTEM_PROMPT = """You read a numbered transcript of a developer working with an AI coding assistant and extract the ENGINEERING DECISIONS that were actually made.

Transcript lines:
  [S12 D] text  -> sentence 12, said by the Developer
  [S13 A] text  -> sentence 13, said by the Assistant
  [F4] edited src/hooks/useTyping.js  -> at this point the assistant wrote/edited that file

A decision is a choice that shapes the code or product, the kind someone later asks "why is it done this way?" about:
technology/library/service choices, architecture, data model, APIs, security, deployment/infrastructure,
and feature or behaviour rules (for example "typing mode defaults to lenient").

Rules:
- Only include choices that were MADE: the developer stated or accepted it, or the assistant implemented it without objection. Skip open questions, ignored suggestions and plans never acted on.
- Skip trivial cosmetic tweaks (spacing, colours, wording, removing an icon) unless a reason was given or they change behaviour.
- One entry per distinct choice. Merge restatements of the same choice into one entry.
- title: at most 8 words, says WHAT was decided and is specific ("Sync progress through Vercel KV (Upstash Redis)", not "Adopt Sync").
- chosen_option: short name of the chosen approach, using words that appear in the transcript.
- summary: one sentence describing the decision in context.
- decision_sentence_ids: sentences where the choice is stated or accepted (at least one).
- rationale_sentence_ids: sentences that say WHY. Leave empty when no reason is stated; never invent one.
- alternatives: options that were weighed, each with status selected|rejected|considered and the sentence that mentions it.
- file_ids: the [F#] edits that implement THIS decision. Only cite an edit that clearly serves this decision; leave empty when unsure.
- decision_type: architecture | security | implementation | infrastructure | refactor | ui | data"""

OPENAI_JSON_SYSTEM_SUFFIX = """Return ONLY JSON shaped like {"decisions":[{"title":"...","summary":"...","chosen_option":"...","decision_type":"implementation","decision_sentence_ids":[2],"rationale_sentence_ids":[1],"alternatives":[{"option":"...","status":"rejected","sentence_id":0}],"file_ids":[3]}]}. Use the integer ids from [S<id>] and [F<id>]. Return {"decisions":[]} when nothing was decided."""

# Titles from the LLM are summaries; keep them short and single-line.
_MAX_TITLE_CHARS = 120
_MAX_OPTION_CHARS = 80


def default_ollama_chat(
    url: str,
    payload: dict[str, Any],
    timeout_seconds: int = 120,
) -> dict[str, Any]:
    """Execute chat request to Ollama HTTP API using stdlib urllib."""
    endpoint = f"{url.rstrip('/')}/api/chat"
    req_data = json.dumps(payload).encode("utf-8")
    req = Request(endpoint, data=req_data, headers={"Content-Type": "application/json"})

    try:
        with urlopen(req, timeout=timeout_seconds) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body)
    except (URLError, HTTPError, TimeoutError, OSError) as exc:
        raise LLMUnavailable(f"Failed to communicate with Ollama at {endpoint}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise LLMUnavailable(f"Ollama returned invalid JSON: {exc}") from exc




def _parse_sentence_id(val: Any) -> int | None:
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    if isinstance(val, str):
        m = re.fullmatch(r"\s*S?(\d+)\s*", val, re.IGNORECASE)
        if m:
            return int(m.group(1))
    return None


def _extract_retry_delay_seconds(resp: httpx.Response, attempt: int) -> float:
    """Compute conservative sleep delay from Groq/OpenAI 429 body or Retry-After header."""
    m = re.search(r"try again in\s+([\d.]+)\s*(ms|s)", resp.text, re.IGNORECASE)
    if m:
        val = float(m.group(1))
        if m.group(2).lower() == "ms":
            val /= 1000.0
        return min(max(val + 0.6, 0.5), 35.0)
    retry_after = resp.headers.get("retry-after")
    if retry_after:
        try:
            return min(max(float(retry_after) + 0.6, 0.5), 35.0)
        except ValueError:
            pass
    return min(2.5 * (attempt + 1), 20.0)


def default_openai_compatible_chat(
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout_seconds: int = 120,
) -> str:
    """Execute a JSON-mode /chat/completions request against Groq, Grok, Gemini, or OpenAI."""
    endpoint = f"{base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt.strip() + "\n" + OPENAI_JSON_SYSTEM_SUFFIX.strip()},
            {"role": "user", "content": user_prompt},
        ],
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    for attempt in range(6):
        try:
            resp = httpx.post(endpoint, headers=headers, json=payload, timeout=float(timeout_seconds))
        except (httpx.HTTPError, OSError) as exc:
            raise LLMUnavailable(f"Failed to communicate with LLM API at {endpoint}: {exc}") from exc

        if resp.status_code == 429 and attempt < 5:
            time.sleep(_extract_retry_delay_seconds(resp, attempt))
            continue

        if resp.status_code >= 400:
            raise LLMUnavailable(
                f"LLM API {endpoint} returned HTTP {resp.status_code}: {resp.text[:300]}"
            )

        try:
            body = resp.json()
        except ValueError as exc:
            raise LLMUnavailable(f"LLM API returned invalid JSON: {exc}") from exc

        choices = body.get("choices") or []
        if not choices:
            raise LLMUnavailable("OpenAI-compatible LLM returned no choices.")
        return str((choices[0].get("message") or {}).get("content") or "")

    raise LLMUnavailable(f"LLM API {endpoint} rate-limited (HTTP 429) after retries.")


def _short_paths(paths: list[str]) -> list[str]:
    """Strip the shared absolute directory (e.g. /home/me/repo/) so the LLM sees repo-like paths."""
    absolute = [p for p in paths if p.startswith("/")]
    prefix = ""
    if len(absolute) >= 2:
        prefix = os.path.commonpath([os.path.dirname(p) for p in absolute]).rstrip("/") + "/"
    elif len(absolute) == 1:
        prefix = os.path.dirname(absolute[0]).rstrip("/") + "/"
    return [p[len(prefix):] if prefix and p.startswith(prefix) else p for p in paths]


def _grounded(option: str, transcript_tokens: set[str]) -> bool:
    """
    Is an option grounded in the transcript? At least half of its meaningful
    words must appear somewhere in the conversation. This drops hallucinated
    options ("Quantum Cryptography") while allowing light paraphrase.
    """
    option_tokens = tokens(option) - GENERIC_WORDS or tokens(option)
    if not option_tokens:
        return False
    return len(option_tokens & transcript_tokens) / len(option_tokens) >= 0.5


def _clean_title(raw: Any) -> str | None:
    title = " ".join(str(raw or "").split()).strip(" .")
    if len(title) < 3:
        return None
    return title[:_MAX_TITLE_CHARS]


class LLMEngine:
    """LLM-assisted decision extractor with sliding-window chunking and validation."""

    def __init__(
        self,
        ollama_url: str = "http://localhost:11434",
        model: str = "llama3:latest",
        timeout_seconds: int = 120,
        chat_fn: Callable[[str, dict[str, Any], int], dict[str, Any]] | None = None,
        api_url: str = "",
        api_key: str = "",
        chunk_sentences: int = 140,
        chunk_overlap: int = 10,
        max_window_chars: int = 9500,
    ) -> None:
        self.ollama_url = ollama_url
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.chat_fn = chat_fn or default_ollama_chat
        self.api_url = api_url.strip()
        self.api_key = api_key.strip()
        self.chunk_sentences = max(20, chunk_sentences)
        self.chunk_overlap = max(0, min(chunk_overlap, self.chunk_sentences // 2))
        self.max_window_chars = max(1500, max_window_chars)

    @staticmethod
    def _format_sentence_line(s: Sentence) -> str:
        snippet = s.text if len(s.text) <= 260 else s.text[:257].rstrip() + "..."
        spk = "D" if s.speaker == "developer" else "A"
        return f"[S{s.id} {spk}] {snippet}"

    def _chunk_windows(self, sentences: list[Sentence]) -> list[list[Sentence]]:
        windows: list[list[Sentence]] = []
        n = len(sentences)
        start = 0
        while start < n:
            char_sum = 0
            end = start
            while end < n and (end - start) < self.chunk_sentences:
                line_len = len(self._format_sentence_line(sentences[end])) + 1
                if end > start and char_sum + line_len > self.max_window_chars:
                    break
                char_sum += line_len
                end += 1
            window = sentences[start:end]
            if window:
                windows.append(window)
            if end >= n:
                break
            overlap = min(self.chunk_overlap, max(0, (end - start) // 3))
            start = max(start + 1, end - overlap)
        return windows

    @staticmethod
    def _window_lines(window: list[Sentence], edit_lines_by_turn: dict[int, list[str]]) -> list[str]:
        """Sentence lines, with each turn's [F#] edit lines placed after that turn's last sentence."""
        last_index_of_turn = {s.turn: i for i, s in enumerate(window)}
        lines: list[str] = []
        for i, s in enumerate(window):
            lines.append(LLMEngine._format_sentence_line(s))
            if last_index_of_turn[s.turn] == i:
                lines.extend(edit_lines_by_turn.get(s.turn, []))
        return lines

    def _call_window(self, lines: list[str]) -> list[dict[str, Any]]:
        user_prompt = "Transcript:\n" + "\n".join(lines)

        if self.api_key and self.api_url and self.chat_fn is default_ollama_chat:
            content_str = default_openai_compatible_chat(
                base_url=self.api_url,
                api_key=self.api_key,
                model=self.model,
                system_prompt=SYSTEM_PROMPT,
                user_prompt=user_prompt,
                timeout_seconds=self.timeout_seconds,
            )
        else:
            payload = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                "format": DECISION_SCHEMA,
                "options": {"temperature": 0},
                "stream": False,
                "keep_alive": "5m",
            }
            try:
                response_dict = self.chat_fn(self.ollama_url, payload, self.timeout_seconds)
            except (URLError, HTTPError, TimeoutError, OSError) as exc:
                raise LLMUnavailable(f"Failed to communicate with LLM: {exc}") from exc

            content_str = response_dict.get("message", {}).get("content", "")
            if not content_str:
                raise LLMUnavailable("Ollama returned empty response content.")

        try:
            parsed = json.loads(content_str)
        except json.JSONDecodeError as exc:
            raise LLMUnavailable(f"Failed to parse LLM structured JSON output: {exc}") from exc

        raw_decisions = parsed.get("decisions", []) if isinstance(parsed, dict) else []
        return raw_decisions if isinstance(raw_decisions, list) else []

    def extract(
        self,
        sentences: list[Sentence],
        project_id: UUID | None = None,
        interaction_id: UUID | None = None,
        file_edits: list[Any] | None = None,
    ) -> list[CandidateDecision]:
        """
        Send chunked transcript windows to the LLM, validate every citation, and
        deduplicate decisions found in overlapping windows.

        `file_edits` are objects with `.turn` and `.path` (agent tool-call edits).
        They are shown to the LLM as [F<index>] lines so it can say which edits
        implement which decision; cited indices end up in `file_edit_ids`.
        """
        if not sentences:
            return []

        edits = list(file_edits or [])
        edit_lines_by_turn: dict[int, list[str]] = {}
        for idx, (edit, short) in enumerate(zip(edits, _short_paths([e.path for e in edits]))):
            edit_lines_by_turn.setdefault(edit.turn, []).append(f"[F{idx}] edited {short}")

        raw_decisions: list[dict[str, Any]] = []
        for window in self._chunk_windows(sentences):
            raw_decisions.extend(self._call_window(self._window_lines(window, edit_lines_by_turn)))
        if not raw_decisions:
            return []

        sentence_map = {s.id: s for s in sentences}
        transcript_tokens: set[str] = set()
        for s in sentences:
            transcript_tokens |= tokens(s.text)
        candidates: list[CandidateDecision] = []

        for raw_dec in raw_decisions:
            candidate = self._validate_decision(
                raw_dec, sentences, sentence_map, transcript_tokens, edits,
                project_id=project_id, interaction_id=interaction_id,
            )
            if candidate is None:
                continue
            duplicate = next(
                (
                    c for c in candidates
                    if same_option(c.chosen_option, candidate.chosen_option)
                    or c.title.lower() == candidate.title.lower()
                ),
                None,
            )
            if duplicate is not None:
                # Same decision seen in an overlapping window: keep the first, merge its file citations.
                for fid in candidate.file_edit_ids:
                    if fid not in duplicate.file_edit_ids:
                        duplicate.file_edit_ids.append(fid)
                continue
            candidates.append(candidate)

        return candidates

    def _validate_decision(
        self,
        raw_dec: Any,
        sentences: list[Sentence],
        sentence_map: dict[int, Sentence],
        transcript_tokens: set[str],
        edits: list[Any],
        *,
        project_id: UUID | None,
        interaction_id: UUID | None,
    ) -> CandidateDecision | None:
        """Check one raw LLM decision against the transcript. Returns None if it is not grounded."""
        if not isinstance(raw_dec, dict):
            return None

        chosen_raw = str(raw_dec.get("chosen_option") or raw_dec.get("decision") or "").strip()
        chosen_opt = clean_option_phrase(chosen_raw) or " ".join(chosen_raw.split())[:_MAX_OPTION_CHARS]
        if not chosen_opt or not _grounded(chosen_opt, transcript_tokens):
            return None

        raw_dec_ids = raw_dec.get("decision_sentence_ids")
        if not isinstance(raw_dec_ids, list) and "decision_sentence_id" in raw_dec:
            raw_dec_ids = [raw_dec.get("decision_sentence_id")]
        dec_ids = [
            sid
            for item in (raw_dec_ids or [])
            if (sid := _parse_sentence_id(item)) is not None and sid in sentence_map
        ]
        if not dec_ids:
            return None

        dec_sentences = [sentence_map[i] for i in dec_ids]
        # A decision cannot rest only on questions.
        if all(s.is_question or "?" in s.text for s in dec_sentences):
            return None

        # Confidence that a decision was made: higher when the developer said it.
        has_dev_sentence = any(s.speaker == "developer" for s in dec_sentences)
        conf = 0.75 if has_dev_sentence else 0.60

        rat_ids = [
            sid
            for item in (raw_dec.get("rationale_sentence_ids") or [])
            if (sid := _parse_sentence_id(item)) is not None and sid in sentence_map
        ]
        rat_sentences = [sentence_map[i] for i in rat_ids]

        # Rationale is always quoted from the transcript, never written by the LLM.
        reason_text = " ".join(s.text for s in rat_sentences) if rat_sentences else None
        if reason_text:
            is_hedged = bool(HEDGED_WORDS.search(reason_text))
            reason_source_type = "INFERRED" if is_hedged else "EXPLICIT"
            reason_conf = 0.60 if is_hedged else 0.80
        else:
            reason_source_type = "UNKNOWN"
            reason_conf = 0.0

        alts_by_name: dict[str, Alternative] = {}
        seen_selected = False
        for raw_alt in raw_dec.get("alternatives") or []:
            if not isinstance(raw_alt, dict):
                continue
            alt_raw = str(raw_alt.get("option") or "").strip()
            alt_opt = clean_option_phrase(alt_raw) or " ".join(alt_raw.split())[:_MAX_OPTION_CHARS]
            if not alt_opt or not _grounded(alt_opt, transcript_tokens):
                continue
            alt_status = raw_alt.get("status", "considered")
            if alt_status not in ("selected", "rejected", "considered"):
                alt_status = "considered"
            s_id = _parse_sentence_id(raw_alt.get("sentence_id"))

            alt_sentence = sentence_map.get(s_id) if s_id is not None else None
            if alt_sentence is None or not mentions(alt_sentence.text, alt_opt):
                alt_sentence = next((s for s in sentences if mentions(s.text, alt_opt)), alt_sentence)

            if alt_status == "selected":
                if seen_selected or not same_option(alt_opt, chosen_opt):
                    alt_status = "considered"
                else:
                    seen_selected = True

            ev = Evidence.from_sentence(alt_sentence, "alternative") if alt_sentence else None
            alts_by_name[alt_opt.lower()] = Alternative(
                description=display_name(alt_opt),
                selection_status=alt_status,
                evidence=ev,
            )

        if not any(same_option(name, chosen_opt) for name in alts_by_name):
            alts_by_name[chosen_opt.lower()] = Alternative(
                description=display_name(chosen_opt),
                selection_status="selected",
                evidence=Evidence.from_sentence(dec_sentences[0], "decision"),
            )

        status_order = {"selected": 0, "rejected": 1, "considered": 2}
        sorted_alts = sorted(
            alts_by_name.values(),
            key=lambda a: (status_order.get(a.selection_status, 3), a.description.lower()),
        )

        all_evidence: list[Evidence] = [Evidence.from_sentence(s, "decision") for s in dec_sentences]
        all_evidence.extend(Evidence.from_sentence(s, "rationale") for s in rat_sentences)
        for a in sorted_alts:
            if a.evidence and a.evidence not in all_evidence:
                all_evidence.append(a.evidence)

        # File citations must point at real edits made no earlier than one turn
        # before the decision was first discussed.
        first_turn = min(s.turn for s in dec_sentences)
        file_ids: list[int] = []
        for item in raw_dec.get("file_ids") or []:
            fid = _parse_sentence_id(item)
            if fid is not None and 0 <= fid < len(edits) and edits[fid].turn >= first_turn - 1:
                if fid not in file_ids:
                    file_ids.append(fid)

        decision_type = raw_dec.get("decision_type", "architecture")
        if decision_type not in DECISION_TYPES:
            decision_type = "architecture"

        title = _clean_title(raw_dec.get("title")) or f"Adopt {display_name(chosen_opt)}"
        summary = " ".join(str(raw_dec.get("summary") or "").split())
        if not summary:
            rejected_names = [a.description for a in sorted_alts if a.selection_status == "rejected"]
            summary = (
                f"{display_name(chosen_opt)} was selected over {', '.join(rejected_names)}."
                if rejected_names
                else f"Selected {display_name(chosen_opt)}."
            )

        return CandidateDecision(
            title=title,
            description=summary,
            decision_type=decision_type,
            chosen_option=display_name(chosen_opt),
            confidence=conf,
            reason_text=reason_text,
            reason_source_type=reason_source_type,
            reason_confidence=reason_conf,
            alternatives=sorted_alts,
            evidence=all_evidence,
            status="proposed",
            project_id=project_id,
            interaction_id=interaction_id,
            file_edit_ids=file_ids,
        )
