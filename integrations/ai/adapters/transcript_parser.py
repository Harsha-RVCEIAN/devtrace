"""
integrations/ai/adapters/transcript_parser.py

Parses uploaded or pasted AI chat exports (JSON arrays, ChatGPT conversations.json,
Markdown/plain-text User:/Assistant: logs) into (prompt, response) turns.
"""

from datetime import datetime, timezone
import json
import re
from typing import Any

from integrations.ai.adapters.base import FileEdit, ParsedConversation


_ROLE_LINE_RE = re.compile(
    r"^\s*(?:(?:#{1,4}\s+)(?:\*\*)?(user|developer|human|prompt|you|assistant|ai|chatgpt|claude|gemini|model|response)(?:\*\*)?(?:\s*:)?\s*(.*)|(?:\*\*)?(user|developer|human|prompt|you|assistant|ai|chatgpt|claude|gemini|model|response)(?:\*\*)?\s*:\s*(.*))$",
    re.IGNORECASE,
)

_USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
_FILE_PATH_RE = re.compile(r"/?(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,8}")
# Antigravity tool calls that write to a file (read_file/view_file/run_command are ignored).
_EDIT_TOOL_NAMES = {
    "write_file",
    "write_to_file",
    "edit_file",
    "replace_file_content",
    "multi_replace_file_content",
}
_EDIT_SUMMARY_CHARS = 600
_LEADING_TS_RE = re.compile(r"^\s*\((\d{4}-\d{2}-\d{2}T[\d:.]+(?:Z|[+-]\d{2}:?\d{2})?)\)\s*")

_USER_ROLES = {"user", "developer", "human", "prompt", "you"}
_ASSISTANT_ROLES = {"assistant", "ai", "chatgpt", "claude", "gemini", "model", "response"}


def extract_paths_from_text(text: str) -> list[str]:
    """Extract normalized repo-like relative or absolute file paths from prose or tool args."""
    found: list[str] = []
    seen: set[str] = set()
    cleaned_input = re.sub(r"file://+", "/", text)
    for match in _FILE_PATH_RE.findall(cleaned_input):
        cleaned = match.strip()
        if cleaned.startswith("./"):
            cleaned = cleaned[2:]
        if cleaned.startswith(("http", "www.")) or "//" in cleaned:
            continue
        if cleaned not in seen:
            seen.add(cleaned)
            found.append(cleaned)
    return found


def _match_role_line(line: str) -> tuple[str, str] | None:
    match = _ROLE_LINE_RE.match(line)
    if not match:
        return None
    label = (match.group(1) or match.group(3) or "").lower()
    rest = (match.group(2) if match.group(1) else match.group(4)) or ""
    role = "user" if label in _USER_ROLES else "assistant"
    return role, rest.strip()


def _parse_timestamp(value: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp (``2026-10-31T13:50:06Z``) into an aware datetime."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _strip_leading_timestamp(text: str) -> tuple[str, datetime | None]:
    """Remove a leading ``(2026-10-31T13:50:06Z)`` stamp that Markdown exports put on each message."""
    match = _LEADING_TS_RE.match(text)
    if not match:
        return text, None
    return text[match.end():].lstrip(), _parse_timestamp(match.group(1))


def _edit_from_tool_call(tool_call: dict[str, Any], turn: int, at: datetime | None) -> FileEdit | None:
    """Turn one Antigravity edit tool call into a FileEdit (None for non-edit tools)."""
    name = tool_call.get("name")
    if name not in _EDIT_TOOL_NAMES:
        return None
    args = tool_call.get("args") or {}
    if not isinstance(args, dict):
        return None
    raw_path = str(args.get("Path") or args.get("TargetFile") or args.get("AbsolutePath") or "")
    raw_path = raw_path.strip().strip('"')
    if not raw_path:
        return None

    # What the agent said it was doing, followed by the start of what it wrote.
    described = " ".join(
        str(args[key]).strip()
        for key in ("Description", "Instruction", "toolSummary")
        if args.get(key)
    )
    written = " ".join(
        str(args[key])
        for key in ("Content", "CodeContent", "Replacement", "ReplacementContent", "ReplacementChunks")
        if args.get(key)
    )
    summary = f"{described} {written[:_EDIT_SUMMARY_CHARS]}".strip()
    return FileEdit(turn=turn, path=raw_path, tool=str(name), at=at, summary=summary)


def _try_parse_antigravity_jsonl(raw_text: str, model_name: str | None) -> ParsedConversation | None:
    """
    Parse Antigravity transcript.jsonl / transcript_full.jsonl logs directly.

    Turns are built here (not via _pair_role_messages) so that the turn index used
    for file edits always equals the turn index of the text: a new turn starts at
    each USER_INPUT, and consecutive USER_INPUTs with no reply in between are
    merged into one turn.
    """
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    if not lines or not lines[0].startswith("{"):
        return None

    prompts: list[list[str]] = []
    responses: list[list[str]] = []
    turn_times: dict[int, datetime] = {}
    file_edits: list[FileEdit] = []
    detected_model = model_name
    saw_antigravity_row = False

    def start_turn(at: datetime | None) -> None:
        prompts.append([])
        responses.append([])
        if at is not None:
            turn_times[len(prompts)] = at

    for ln in lines:
        try:
            row = json.loads(ln)
        except json.JSONDecodeError:
            return None
        if not isinstance(row, dict):
            return None

        row_type = row.get("type")
        if row_type in ("USER_INPUT", "PLANNER_RESPONSE", "GENERIC"):
            saw_antigravity_row = True
        content = str(row.get("content") or "").strip()
        at = _parse_timestamp(row.get("created_at"))

        if row_type == "USER_INPUT":
            m = _USER_REQ_RE.search(content)
            user_text = m.group(1).strip() if m else content
            if not user_text:
                continue
            # A second user message before any reply belongs to the same turn.
            if not prompts or responses[-1]:
                start_turn(at)
            prompts[-1].append(user_text)

        elif row_type == "PLANNER_RESPONSE":
            if not detected_model and row.get("model"):
                detected_model = str(row["model"])
            if not prompts:
                start_turn(at)
            if content:
                responses[-1].append(content)
            for tool_call in row.get("tool_calls") or []:
                if isinstance(tool_call, dict):
                    edit = _edit_from_tool_call(tool_call, len(prompts), at)
                    if edit is not None:
                        file_edits.append(edit)

    if not saw_antigravity_row or not prompts:
        return None

    turns = [
        ("\n\n".join(p).strip(), "\n\n".join(r).strip())
        for p, r in zip(prompts, responses)
    ]
    if not any(p or r for p, r in turns):
        return None

    turn_files: dict[int, list[str]] = {}
    for edit in file_edits:
        bucket = turn_files.setdefault(edit.turn, [])
        if edit.path not in bucket:
            bucket.append(edit.path)
    for idx, (p, r) in enumerate(turns, start=1):
        for path in extract_paths_from_text(f"{p}\n{r}"):
            bucket = turn_files.setdefault(idx, [])
            if path not in bucket:
                bucket.append(path)

    return ParsedConversation(
        tool_name="Antigravity",
        model_name=detected_model,
        turns=turns,
        turn_files=turn_files,
        file_edits=file_edits,
        turn_times=turn_times,
    )


def _pair_role_messages(messages: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Collapse consecutive same-speaker messages and pair into (prompt, response) turns."""
    merged: list[tuple[str, str]] = []
    for role, text in messages:
        clean = text.strip()
        if not clean:
            continue
        if merged and merged[-1][0] == role:
            prev_role, prev_text = merged[-1]
            merged[-1] = (prev_role, f"{prev_text}\n\n{clean}")
        else:
            merged.append((role, clean))

    turns: list[tuple[str, str]] = []
    idx = 0
    while idx < len(merged):
        role, text = merged[idx]
        if role == "user":
            if idx + 1 < len(merged) and merged[idx + 1][0] == "assistant":
                turns.append((text, merged[idx + 1][1]))
                idx += 2
            else:
                turns.append((text, ""))
                idx += 1
        else:
            turns.append(("", text))
            idx += 1

    return [(p, r) for p, r in turns if p or r]


def _extract_chatgpt_mapping(conv: dict[str, Any]) -> ParsedConversation | None:
    """Extract ordered messages from a ChatGPT conversations.json entry."""
    mapping = conv.get("mapping")
    if not isinstance(mapping, dict):
        return None

    chain: list[dict[str, Any]] = []
    node_id = conv.get("current_node")
    visited: set[str] = set()

    if node_id and node_id in mapping:
        while node_id and node_id not in visited:
            visited.add(node_id)
            node = mapping.get(node_id)
            if not node:
                break
            chain.append(node)
            node_id = node.get("parent")
        chain.reverse()
    else:
        chain = list(mapping.values())

    messages: list[tuple[str, str]] = []
    model_name: str | None = None
    for node in chain:
        msg = node.get("message")
        if not isinstance(msg, dict):
            continue
        author = (msg.get("author") or {}).get("role", "").lower()
        if author not in ("user", "assistant"):
            continue
        meta = msg.get("metadata") or {}
        if not model_name and meta.get("model_slug"):
            model_name = str(meta["model_slug"])
        content = msg.get("content") or {}
        parts = content.get("parts") or []
        text_parts = [p for p in parts if isinstance(p, str)]
        text = "\n".join(text_parts).strip()
        if text:
            messages.append((author, text))

    turns = _pair_role_messages(messages)
    if not turns:
        return None
    return ParsedConversation(
        tool_name="ChatGPT",
        model_name=model_name,
        turns=turns,
        external_session_ref=str(conv.get("id") or "") or None,
    )


def _try_parse_json(raw_text: str, tool_name: str, model_name: str | None) -> ParsedConversation | None:
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError:
        return None

    # 1. ChatGPT conversations.json (list of conversation objects or single object with mapping)
    if isinstance(data, dict) and "mapping" in data:
        parsed = _extract_chatgpt_mapping(data)
        if parsed:
            return parsed

    if isinstance(data, list) and data and isinstance(data[0], dict):
        if "mapping" in data[0]:
            for item in data:
                parsed = _extract_chatgpt_mapping(item)
                if parsed:
                    return parsed

        # 2. List of {prompt, response} objects
        if "prompt" in data[0] or "response" in data[0]:
            turns = [
                (str(item.get("prompt") or "").strip(), str(item.get("response") or "").strip())
                for item in data
                if (str(item.get("prompt") or "").strip() or str(item.get("response") or "").strip())
            ]
            if turns:
                return ParsedConversation(tool_name=tool_name, model_name=model_name, turns=turns)

        # 3. List of {role, content} objects (OpenAI/Anthropic messages array)
        if "role" in data[0] and ("content" in data[0] or "text" in data[0]):
            messages: list[tuple[str, str]] = []
            for item in data:
                role_raw = str(item.get("role") or "").lower()
                role = "user" if role_raw in _USER_ROLES else "assistant" if role_raw in _ASSISTANT_ROLES else ""
                content = item.get("content") if "content" in item else item.get("text")
                if isinstance(content, list):
                    content = "\n".join(
                        p.get("text", "") if isinstance(p, dict) else str(p) for p in content
                    )
                if role and content:
                    messages.append((role, str(content)))
            turns = _pair_role_messages(messages)
            if turns:
                return ParsedConversation(tool_name=tool_name, model_name=model_name, turns=turns)

    if isinstance(data, dict) and isinstance(data.get("turns"), list):
        turns = [
            (str(t.get("prompt") or "").strip(), str(t.get("response") or "").strip())
            for t in data["turns"]
            if isinstance(t, dict)
        ]
        turns = [(p, r) for p, r in turns if p or r]
        if turns:
            return ParsedConversation(
                tool_name=str(data.get("tool_name") or tool_name),
                model_name=data.get("model_name") or model_name,
                turns=turns,
            )

    return None


def parse_transcript(
    raw_text: str,
    *,
    tool_name: str = "AI Chat",
    model_name: str | None = None,
) -> ParsedConversation:
    """
    Parse JSON, ChatGPT export, or Markdown/plain-text chat logs into turns.
    """
    stripped = raw_text.strip()
    if not stripped:
        raise ValueError("Transcript text is empty.")

    if stripped.startswith("{") or stripped.startswith("["):
        jsonl_parsed = _try_parse_antigravity_jsonl(stripped, model_name)
        if jsonl_parsed is not None:
            return jsonl_parsed

        json_parsed = _try_parse_json(stripped, tool_name, model_name)
        if json_parsed is not None:
            return json_parsed

    # Markdown / plain-text role-prefixed transcript
    messages: list[tuple[str, str]] = []
    current_role: str | None = None
    buffer: list[str] = []

    for line in stripped.splitlines():
        if re.match(r"^\s*---\s*$", line):
            continue
        matched = _match_role_line(line)
        if matched:
            if current_role and buffer:
                messages.append((current_role, "\n".join(buffer)))
            current_role, first_rest = matched
            buffer = [first_rest] if first_rest else []
        else:
            if current_role is not None:
                buffer.append(line)

    if current_role and buffer:
        messages.append((current_role, "\n".join(buffer)))

    turns = _pair_role_messages(messages)
    if turns:
        # Exports such as our Antigravity->Markdown script prefix each prompt with "(ISO time)".
        turn_times: dict[int, datetime] = {}
        stamped_turns: list[tuple[str, str]] = []
        for idx, (p, r) in enumerate(turns, start=1):
            p, at = _strip_leading_timestamp(p)
            if at is not None:
                turn_times[idx] = at
            stamped_turns.append((p, r))
        turns = stamped_turns
        turn_files = {
            idx: paths
            for idx, (p, r) in enumerate(turns, start=1)
            if (paths := extract_paths_from_text(f"{p}\n{r}"))
        }
        return ParsedConversation(
            tool_name=tool_name,
            model_name=model_name,
            turns=turns,
            turn_files=turn_files,
            turn_times=turn_times,
        )

    # Fallback: treat raw text as a single developer note/prompt
    turn_files = {1: paths} if (paths := extract_paths_from_text(stripped)) else {}
    return ParsedConversation(
        tool_name=tool_name,
        model_name=model_name,
        turns=[(stripped, "Acknowledged.")],
        turn_files=turn_files,
    )


def parse_transcript_batch(
    raw_text: str,
    *,
    tool_name: str = "AI Chat",
    model_name: str | None = None,
) -> list[ParsedConversation]:
    """
    Parse raw text containing one or multiple conversations into a list of ParsedConversation.

    Supports:
    - ChatGPT conversations.json arrays (one ParsedConversation per conversation entry)
    - JSON arrays of {tool_name, turns} objects
    - Markdown/text separated by `---` session dividers
    - Single conversation fallback via parse_transcript
    """
    stripped = raw_text.strip()
    if not stripped:
        raise ValueError("Transcript text is empty.")

    if stripped.startswith("[") or stripped.startswith("{"):
        jsonl_parsed = _try_parse_antigravity_jsonl(stripped, model_name)
        if jsonl_parsed is not None:
            return [jsonl_parsed]

        try:
            data = json.loads(stripped)
            if isinstance(data, list) and data and isinstance(data[0], dict):
                if "mapping" in data[0]:
                    results = [
                        parsed
                        for item in data
                        if (parsed := _extract_chatgpt_mapping(item)) is not None
                    ]
                    if results:
                        return results
                if "turns" in data[0]:
                    results: list[ParsedConversation] = []
                    for item in data:
                        turns = [
                            (str(t.get("prompt") or "").strip(), str(t.get("response") or "").strip())
                            for t in (item.get("turns") or [])
                            if isinstance(t, dict)
                        ]
                        turns = [(p, r) for p, r in turns if p or r]
                        if turns:
                            results.append(
                                ParsedConversation(
                                    tool_name=str(item.get("tool_name") or tool_name),
                                    model_name=item.get("model_name") or model_name,
                                    turns=turns,
                                )
                            )
                    if results:
                        return results
        except json.JSONDecodeError:
            pass

    # Markdown multi-session divider (`---` on its own line):
    # Only split into separate conversations if each section has both user and assistant messages
    # (so `---` placed between individual turns in one chat keeps it as one conversation).
    if re.search(r"(?m)^\s*---\s*$", stripped):
        sections = [s.strip() for s in re.split(r"(?m)^\s*---\s*$", stripped) if s.strip()]
        if len(sections) > 1:
            parsed_sections = [
                parse_transcript(sec, tool_name=tool_name, model_name=model_name)
                for sec in sections
            ]
            if all(any(p and r for p, r in conv.turns) for conv in parsed_sections):
                return parsed_sections

    return [parse_transcript(stripped, tool_name=tool_name, model_name=model_name)]
