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

Always pass repo_path = the absolute path of the workspace you are editing. If the first DevTrace call errors with "No DevTrace project", this repo is not tracked: stop using DevTrace for it.

The whole workflow is at most two calls per non-trivial change, and zero for trivial ones (typos, formatting, renames, small fixes):
  1. Before: check_change(description, file_paths). It also imports new local commits, so you never need sync_commits in normal use. If verdict is "conflict_risk", do not re-propose the rejected alternative without telling the user.
  2. After: record_decision ONCE per decision you implemented (a choice of library/approach/architecture/data model/behaviour/UX rule the user asked for or accepted):
     - title: <= 8 words, what was decided;
     - description: one sentence of context;
     - reason_text: the user's or your stated reason (omit if none was given; never invent one);
     - alternatives: options considered, with selection_status selected/rejected/considered;
     - file_paths: every file you created or edited for this decision;
     - prompt: the user's request that led to it.
     If a decision with nearly the same title exists, record_decision adds your files to it instead of creating a duplicate.

Housekeeping (only when the user asks, or a result is clearly wrong): search_decisions to find decisions, update_decision to fix one, delete_decision to remove junk or merge duplicates (merge_into keeps their files), link_files / unlink_file to fix file links."""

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


@mcp.tool(
    description=(
        "List ALL decisions (id, title, source, alternatives, files). Large output: "
        "prefer search_decisions unless you need the full list, e.g. to find duplicates."
    )
)
def list_decisions(
    include_evidence: bool = False,
    repo_path: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    with SessionLocal() as db:
        return mcp_tools.list_decisions(
            db, include_evidence=include_evidence, repo_path=repo_path, project_id=project_id
        )


@mcp.tool(
    description=(
        "Ranked search over decisions by topic (titles, reasons, alternatives, linked file names) "
        "and/or file paths. Returns the few best matches with their ids."
    )
)
def search_decisions(
    query: str,
    file_paths: list[str] | None = None,
    limit: int = 5,
    repo_path: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    with SessionLocal() as db:
        return mcp_tools.search_decisions(
            db, query=query, file_paths=file_paths, limit=limit, repo_path=repo_path, project_id=project_id
        )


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
        "rejected alternatives and the decisions behind the files you will touch. "
        "Also imports new local commits (replaces sync_commits)."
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
        '{"description": "JWT", "selection_status": "rejected"}. Call once per decision. '
        "If a decision with nearly the same title exists, the files are added to it instead "
        "(status merged_into_existing); pass allow_duplicate=true only if it is really different."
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
    allow_duplicate: bool = False,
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
            allow_duplicate=allow_duplicate,
            project_id=project_id,
            repo_path=repo_path,
        )


@mcp.tool(description="Correct an existing decision's title, description, type or reason. Get decision_id from search_decisions.")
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


@mcp.tool(
    description=(
        "Delete one or more decisions (any source), e.g. junk or duplicates. With merge_into=<decision_id>, "
        "their file links, alternatives and evidence move to that decision first. Committed code "
        "history is kept. Only delete when the user asked or the decision is clearly a duplicate or not a decision."
    )
)
def delete_decision(
    decision_ids: list[str],
    merge_into: str | None = None,
    repo_path: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    with SessionLocal() as db:
        return mcp_tools.delete_decision(
            db, decision_ids=decision_ids, merge_into=merge_into, repo_path=repo_path, project_id=project_id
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
        "Import the workspace's recent local commits into DevTrace so pending files attach to their commit. "
        "Rarely needed: check_change and record_decision already do this, and the optional git post-commit "
        "hook (scripts/install_devtrace_hook.sh) does it on every commit. Safe to call repeatedly."
    )
)
def sync_commits(repo_path: str, limit: int = 30, project_id: str | None = None) -> dict[str, Any]:
    with SessionLocal() as db:
        return mcp_tools.sync_commits(db, repo_path=repo_path, limit=limit, project_id=project_id)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
