"""
integrations/ai/adapters/transcript_parser.py

Parses uploaded or pasted AI chat exports (JSON arrays, ChatGPT conversations.json,
Markdown/plain-text User:/Assistant: logs) into (prompt, response) turns.
"""

import json
import re
from typing import Any

from integrations.ai.adapters.base import ParsedConversation


_ROLE_LINE_RE = re.compile(
    r"^\s*(?:(?:#{1,4}\s+)(?:\*\*)?(user|developer|human|prompt|you|assistant|ai|chatgpt|claude|gemini|model|response)(?:\*\*)?(?:\s*:)?\s*(.*)|(?:\*\*)?(user|developer|human|prompt|you|assistant|ai|chatgpt|claude|gemini|model|response)(?:\*\*)?\s*:\s*(.*))$",
    re.IGNORECASE,
)

_USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
_FILE_PATH_RE = re.compile(r"/?(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,8}")
_EDIT_TOOL_NAMES = {
    "write_file",
    "edit_file",
    "replace_file_content",
    "multi_replace_file_content",
}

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


def _try_parse_antigravity_jsonl(raw_text: str, model_name: str | None) -> ParsedConversation | None:
    """Parse Antigravity transcript.jsonl / transcript_full.jsonl logs directly."""
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    if not lines or not lines[0].startswith("{"):
        return None

    messages: list[tuple[str, str]] = []
    # Track exact files edited by write_file/edit_file tool calls keyed by current user turn (1-based)
    tool_files_by_turn: dict[int, list[str]] = {}
    current_turn_idx = 0
    detected_model = model_name
    saw_antigravity_row = False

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
        content = str(row.get("content") or "")

        if row_type == "USER_INPUT":
            m = _USER_REQ_RE.search(content)
            user_text = m.group(1).strip() if m else content.strip()
            if user_text:
                current_turn_idx += 1
                messages.append(("user", user_text))
        elif row_type == "PLANNER_RESPONSE":
            if not detected_model and row.get("model"):
                detected_model = str(row["model"])
            # Extract file paths touched via tool_calls in this turn
            for tc in row.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                if tc.get("name") in _EDIT_TOOL_NAMES:
                    args = tc.get("args") or {}
                    raw_path = str(args.get("Path") or args.get("TargetFile") or "").strip().strip('"')
                    if raw_path and current_turn_idx > 0:
                        raw_path = raw_path.lstrip("./")
                        bucket = tool_files_by_turn.setdefault(current_turn_idx, [])
                        if raw_path not in bucket:
                            bucket.append(raw_path)
            if content.strip():
                messages.append(("assistant", content.strip()))

    if not saw_antigravity_row:
        return None
    turns = _pair_role_messages(messages)
    if not turns:
        return None
    for idx, (p, r) in enumerate(turns, start=1):
        prose_paths = extract_paths_from_text(f"{p}\n{r}")
        if prose_paths:
            bucket = tool_files_by_turn.setdefault(idx, [])
            for path in prose_paths:
                if path not in bucket:
                    bucket.append(path)
    return ParsedConversation(
        tool_name="Antigravity",
        model_name=detected_model,
        turns=turns,
        turn_files=tool_files_by_turn,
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
