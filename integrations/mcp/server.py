"""
integrations/mcp/server.py

DevTrace MCP Server exposing controlled provenance retrieval and candidate
decision staging tools over stdio for Cursor, Claude Code, and Antigravity.

Usage:
    DEVTRACE_USER_ID=<uuid> DEVTRACE_PROJECT_ID=<uuid> \
        .venv/bin/python -m integrations.mcp.server
"""

from typing import Any

from mcp.server.mcpserver import MCPServer

from app.db.session import SessionLocal
from integrations.mcp import tools as mcp_tools


mcp = MCPServer(
    name="devtrace",
    instructions=(
        "DevTrace engineering provenance server. Query why files exist, active "
        "architectural decisions, and rejected alternatives before editing code. "
        "Use record_decision to stage proposed decisions (never auto-approved)."
    ),
)


@mcp.tool(description="Trace why a file or line range exists (commits, decisions, rationale, and AI chats).")
def why_does_this_exist(
    file_path: str,
    line: int | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    with SessionLocal() as db:
        return mcp_tools.why_does_this_exist(
            db,
            file_path=file_path,
            line=line,
            project_id=project_id,
        )


@mcp.tool(description="List all active engineering decisions, alternatives, and evidence for a project.")
def get_active_decisions(project_id: str | None = None) -> dict[str, Any]:
    with SessionLocal() as db:
        return mcp_tools.get_active_decisions(db, project_id=project_id)


@mcp.tool(description="Find previously rejected alternatives matching a topic so they are not re-suggested.")
def get_rejected_alternatives(
    topic: str,
    project_id: str | None = None,
) -> dict[str, Any]:
    with SessionLocal() as db:
        return mcp_tools.get_rejected_alternatives(
            db,
            topic=topic,
            project_id=project_id,
        )


@mcp.tool(description="Check a planned code change against active decisions, rejected alternatives, and file history.")
def check_change(
    description: str,
    file_paths: list[str] | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    with SessionLocal() as db:
        return mcp_tools.check_change(
            db,
            description=description,
            file_paths=file_paths,
            project_id=project_id,
        )


@mcp.tool(description="Stage a candidate engineering decision (always status='proposed') for human review.")
def record_decision(
    title: str,
    description: str,
    decision_type: str = "architecture",
    reason_text: str | None = None,
    reason_source_type: str = "INFERRED",
    alternatives: list[dict[str, str]] | None = None,
    prompt: str | None = None,
    response: str | None = None,
    tool_name: str = "MCP Assistant",
    model_name: str = "mcp-agent",
    project_id: str | None = None,
) -> dict[str, Any]:
    with SessionLocal() as db:
        return mcp_tools.record_decision(
            db,
            title=title,
            description=description,
            decision_type=decision_type,
            reason_text=reason_text,
            reason_source_type=reason_source_type,
            alternatives=alternatives,
            prompt=prompt,
            response=response,
            tool_name=tool_name,
            model_name=model_name,
            project_id=project_id,
        )


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
