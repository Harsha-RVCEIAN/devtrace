"""
integrations/mcp/server.py

DevTrace MCP server (stdio) for coding agents such as Antigravity, Claude Code
and Cursor. It lets the agent read the project's decision history before
changing code, and record the decisions it makes with
the files it changed, so the provenance graph updates by itself.

The project is found from the agent's workspace: pass repo_path (absolute path
of the workspace) and the server matches the checkout's GitHub origin remote
against the user's DevTrace projects.

Usage (one config entry works for every workspace):
    DEVTRACE_USER_EMAIL=<you@example.com> PYTHONPATH=<repo> \
        <repo>/.venv/bin/python -m integrations.mcp.server
"""

from typing import Any

from mcp.server.mcpserver import MCPServer

from app.db.session import SessionLocal
from integrations.mcp import tools as mcp_tools


INSTRUCTIONS = """DevTrace records WHY code exists: engineering decisions, rejected alternatives and the files that implement them.

Always pass repo_path = the absolute path of the workspace you are editing.

Before a non-trivial change:
  - call check_change with a one-line description and the files you plan to touch, and respect existing decisions and previously rejected alternatives it reports;
  - use why_does_this_exist when you need the history of a file.

After you implement a decision (a choice of library/approach/architecture/data model/behaviour/UX rule that the user asked for or accepted), call record_decision ONCE per decision with:
  - title: <= 8 words, what was decided;
  - description: one sentence of context;
  - reason_text: the user's or your stated reason (omit if none was given; never invent one);
  - alternatives: options considered, with selection_status selected/rejected/considered;
  - file_paths: every file you created or edited for this decision;
  - prompt: the user's request that led to it.
Skip trivial edits (typos, formatting, renames).

Decisions already in DevTrace (imported from chats or recorded earlier) can be corrected: call list_decisions to find the decision_id, then update_decision to fix its title/description/reason, link_files to attach files it also covers, or unlink_file to remove a wrong file link.

After you run `git commit`, call sync_commits so the files are attached to the commit."""

mcp = MCPServer(name="devtrace", instructions=INSTRUCTIONS)


@mcp.tool(
    description=(
        "Show which DevTrace project and user this workspace maps to, with decision counts. "
        "Use it to verify the DevTrace connection."
    )
)
def project_status(repo_path: str | None = None, project_id: str | None = None) -> dict[str, Any]:
    with SessionLocal() as db:
        return mcp_tools.project_status(db, repo_path=repo_path, project_id=project_id)


@mcp.tool(description="Trace why a file (or line) exists: commits, linked decisions, rationale and the AI chat behind it.")
def why_does_this_exist(
    file_path: str,
    line: int | None = None,
    repo_path: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    with SessionLocal() as db:
        return mcp_tools.why_does_this_exist(
            db, file_path=file_path, line=line, repo_path=repo_path, project_id=project_id
        )


@mcp.tool(description="List the project's engineering decisions (id, source, alternatives, evidence).")
def list_decisions(repo_path: str | None = None, project_id: str | None = None) -> dict[str, Any]:
    with SessionLocal() as db:
        return mcp_tools.list_decisions(db, repo_path=repo_path, project_id=project_id)


@mcp.tool(description="Find previously rejected alternatives about a topic so they are not suggested again.")
def get_rejected_alternatives(
    topic: str,
    repo_path: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    with SessionLocal() as db:
        return mcp_tools.get_rejected_alternatives(
            db, topic=topic, repo_path=repo_path, project_id=project_id
        )


@mcp.tool(
    description=(
        "Before a non-trivial change: check a planned change against existing decisions, "
        "rejected alternatives and the decisions behind the files you will touch."
    )
)
def check_change(
    description: str,
    file_paths: list[str] | None = None,
    repo_path: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    with SessionLocal() as db:
        return mcp_tools.check_change(
            db,
            description=description,
            file_paths=file_paths,
            repo_path=repo_path,
            project_id=project_id,
        )


@mcp.tool(
    description=(
        "After implementing a decision: record it and link the files you created/edited for it. alternatives items look like "
        '{"description": "JWT", "selection_status": "rejected"}. Call once per decision.'
    )
)
def record_decision(
    title: str,
    description: str,
    file_paths: list[str] | None = None,
    reason_text: str | None = None,
    alternatives: list[dict[str, str]] | None = None,
    decision_type: str = "implementation",
    prompt: str | None = None,
    repo_path: str | None = None,
    tool_name: str = "Antigravity",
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
            reason_source_type="EXPLICIT" if reason_text else "UNKNOWN",
            alternatives=alternatives,
            file_paths=file_paths,
            prompt=prompt,
            response=description if prompt else None,
            tool_name=tool_name,
            model_name=model_name,
            project_id=project_id,
            repo_path=repo_path,
        )


@mcp.tool(description="Correct an existing decision's title, description, type or reason. Get decision_id from list_decisions.")
def update_decision(
    decision_id: str,
    title: str | None = None,
    description: str | None = None,
    decision_type: str | None = None,
    reason_text: str | None = None,
    repo_path: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    with SessionLocal() as db:
        return mcp_tools.update_decision(
            db,
            decision_id=decision_id,
            title=title,
            description=description,
            decision_type=decision_type,
            reason_text=reason_text,
            repo_path=repo_path,
            project_id=project_id,
        )


@mcp.tool(description="Attach more files to an existing decision (committed files link to their commit, others stay pending).")
def link_files(
    decision_id: str,
    file_paths: list[str],
    repo_path: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    with SessionLocal() as db:
        return mcp_tools.link_files(
            db, decision_id=decision_id, file_paths=file_paths, repo_path=repo_path, project_id=project_id
        )


@mcp.tool(description="Remove a wrongly linked file from a decision. The file's commit history is kept.")
def unlink_file(
    decision_id: str,
    file_path: str,
    repo_path: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    with SessionLocal() as db:
        return mcp_tools.unlink_file(
            db, decision_id=decision_id, file_path=file_path, repo_path=repo_path, project_id=project_id
        )


@mcp.tool(
    description=(
        "After `git commit`: import the workspace's recent local commits into DevTrace so files "
        "recorded with record_decision attach to their commit. Safe to call repeatedly."
    )
)
def sync_commits(repo_path: str, limit: int = 30, project_id: str | None = None) -> dict[str, Any]:
    with SessionLocal() as db:
        return mcp_tools.sync_commits(db, repo_path=repo_path, limit=limit, project_id=project_id)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
