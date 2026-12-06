"""
integrations/ai/adapters/base.py

Shared data structures and interface for AI chat transcript adapters.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class FileEdit:
    """
    One file write/edit performed by a coding agent inside a conversation.

    Only agent transcripts that log tool calls (e.g. Antigravity JSONL) produce
    these. They are the strongest file-linking signal we have: the agent itself
    recorded which file it touched, in which turn, and at what time.

    `path` is exactly as logged by the agent (often absolute). It is matched
    against repository-relative CodeChange paths by suffix later on.
    `summary` holds the tool's own description of the edit plus the first part
    of the written code, so decisions can be scored against what was written.
    """

    turn: int
    path: str
    tool: str
    at: datetime | None = None
    summary: str = ""


@dataclass
class ParsedConversation:
    """Normalized multi-turn AI conversation ready for DevTrace ingestion."""

    tool_name: str
    model_name: str | None
    turns: list[tuple[str, str]]
    external_session_ref: str | None = None
    # Paths mentioned or edited per 1-based turn (tool edits first, then prose mentions).
    turn_files: dict[int, list[str]] = field(default_factory=dict)
    # Agent tool-call edits in transcript order (empty for chat exports without tool calls).
    file_edits: list[FileEdit] = field(default_factory=list)
    # When each 1-based turn started, if the export records timestamps.
    turn_times: dict[int, datetime] = field(default_factory=dict)


class BaseTranscriptAdapter(ABC):
    """Abstract parser converting raw exported chat logs into turns."""

    @abstractmethod
    def parse_text(self, raw_text: str) -> ParsedConversation:
        """Parse raw file text into a normalized ParsedConversation."""
