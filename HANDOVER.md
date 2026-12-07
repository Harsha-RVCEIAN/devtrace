# DevTrace (`DBMS_Lab`) — Session Handover

**Written for:** The AI agent / session taking over this conversation (and teammate handoff).
**Repo:** `/home/adithya/scratch/DBMS_Lab`
**Branch:** `main`. The 2026-12-06 work is committed locally (`58dda29` app, then the report commit); not pushed. `chat.md` (raw chat export) is intentionally untracked.
**Live DB (Supabase):** migrated to `c3f1d2e4a5b6` (head) on 2026-12-06.

---

## 1. Project Overview & Stack

DevTrace is an engineering provenance system: users, OAuth accounts, projects, memberships, AI interactions, decisions, alternatives, evidence, Git commits, file-level code changes, and the many-to-many links between changes and decisions.

- **Backend:** FastAPI, Pydantic v2, SQLAlchemy 2.0 (`psycopg`), PostgreSQL 16 (Supabase or local), Alembic, `httpx`, `mcp` 2.3.0. Python env: `.venv/bin/{python,pytest,uvicorn,alembic}`; backend port `8001`.
- **Frontend (`frontend/`):** React + Vite + `@xyflow/react`. Login → Projects → Workspace.
- **NLP (`nlp/`):** `rules` (deterministic), `llm` (Groq via `LLM_API_KEY`, or Ollama), `auto` (LLM, falls back to rules). The import modal and API now default to `auto`.
- **MCP (`integrations/mcp/`):** stdio server, registered in Antigravity (see §4).

---

## 2. What changed on 2026-12-06

### Linking files to decisions (the main fix)
- **Parser** (`integrations/ai/adapters/transcript_parser.py`, `base.py`): Antigravity JSONL now yields `file_edits` (`FileEdit(turn, path, tool, at, summary)`) from `write_file`/`write_to_file`/`edit_file`/`replace_file_content`/`multi_replace_file_content`, plus `turn_times`. Turns are built directly, so consecutive user messages no longer shift turn numbers. Markdown exports with `(ISO time)` prefixes get `turn_times`.
- **LLM engine** (`nlp/llm_engine.py`): real extraction prompt; the LLM writes a short specific `title` + `summary`; edits appear inline as `[F#] edited <path>` lines and the LLM cites `file_ids` per decision (`CandidateDecision.file_edit_ids`). Every citation is validated; rationale is still quoted from the transcript only.
- **Linking service** (`app/services/file_linking_service.py`, new): an agent edit goes to the decision the LLM cited (or, deterministically, the unambiguous decision of that turn), then to the **first commit of that file at/after the edit time**. Commits made *during* a turn (agent ran `git commit` after shell edits) link to that turn's decision when the message matches, skipping files already explained by earlier agent edits. Chats without tool calls fall back to the old text matcher, restricted to commits made during/after the chat.
- **Many-to-many links:** new table `code_change_decision` (migration `c3f1d2e4a5b6`, composite FKs, `ON DELETE RESTRICT`, backfilled). `code_change.decision_id` stays as the *primary* link. All link writes go through `app/services/decision_link_service.py`. API: `POST /changes/{id}/decisions`, `DELETE /changes/{id}/decisions/{decision_id}`; provenance responses include `linked_decisions`.
- **Rules engine:** new `nlp/directive_extractor.py` catches developer directives ("keep it to lenient", "i dont want X") in turns where option-based rules found nothing. Precision over recall; Groq/`auto` is the recommended engine.
- Decisions' `decided_at` now comes from the chat timestamp when available.

### MCP for coding agents
- Project resolved from `repo_path` (git `origin` remote → `Project.repository_url`), then env vars, then cwd.
- `record_decision(..., file_paths, repo_path)`: syncs local commits first; links committed files directly; uncommitted files become **pending** `code_change` rows (`commit_id` NULL). `commit_service.ingest_commit_with_changes` attaches pending rows to the commit (no duplicates). Status always `proposed`.
- New tools `sync_commits(repo_path)` (`app/services/local_git_sync_service.py`) and `project_status(repo_path)`.
- Fixed `integrations/git/collector.py`: root commits were imported with zero files (`diff-tree` needs `--root`).

### Frontend graph
- `ProvenanceGraph.jsx` is now a container with two views and a shared toolbar (search, All/Active/Proposed, unlinked/rejected toggles):
  - **Decisions board** (`DecisionBoard.jsx`): one card per decision with its files inside (grouped by folder, `×N` = file implements N decisions, hover highlights all cards sharing the file). No edges.
  - **Map** (`ProvenanceMap.jsx`): folders → decisions with edges bundled per folder (count label), click to expand a folder, barycenter ordering + barycentric placement, hover/selection focus.
- No inspector / approve-reject UI (removed on user request: the website is a read-only view of provenance, not a review tool). Clicking a Map node pins focus; the board is hover-only.
- `graphModel.js`: pure model + ordering helpers.
- Workspace polls `GET /projects/{id}/activity-stamp` every 8 s and reloads on change (MCP updates appear without refresh).

### Migrations brought in from the teammate branch
- Supabase was stamped `d1e4b7a2c9f0` (from `origin/harsha`). `c4f8a2d9e1b6` (password_reset_token) and `d1e4b7a2c9f0` (completely_unlinked) were copied verbatim from `origin/harsha` so the chain matches the live DB; the new migration follows them.

---

### 2b. Status removed, source added (2026-12-06, later; uncommitted)
- `decision.status` (proposed/active/replaced/rejected) and the `active_decisions` view are gone (migration `e5a7c1b3d9f2`, **applied to the local test DB only, NOT to Supabase yet**). New `decision.source` = `rules` | `ai` | `agent` (import engine that actually ran; MCP = `agent`). Existing rows default to `ai`.
- Graph toolbar: "Rules import" and "AI import (Groq/auto)" checkboxes replace the status filter and Rejected toggle; agent decisions are always shown. `auto_approve` removed from the ingest API.
- MCP: `get_active_decisions` -> `list_decisions`; new `update_decision`, `link_files`, `unlink_file` (can edit any decision, whatever its source).
- Google OAuth removed (routes, config, login button, env). The `oauth_account.provider` check still allows 'google' (harmless).
- Tests: 94 passed, 1 skipped. Deployment skipped: the demo runs on localhost against Supabase (backend `uvicorn app.main:app --port 8001`, frontend `npm run dev`). Supabase IS migrated to `e5a7c1b3d9f2`.
- Report text updated to match (source, counts, no Google); rebuilt PDF/DOCX. Screenshots 01 and 03-06 and the ER/schema images still show the old UI/status (user: not worth retaking).
- typing.code on Supabase has 43 decisions: 15 stale from the 29 Nov import (all `ai`, previously hidden as rejected), 21 Groq (`ai`), 7 rules (`rules`). The stale 15 were not deleted.

### 2c. MCP: delete, ranked search, dedupe, less overhead (2026-12-06, latest; uncommitted)
Prompted by Antigravity's review (noisy duplicate decisions, keyword false positives like "key sounds" → "passwords or keys", no delete, 3-4 extra calls per change).
- **Search** (`app/services/decision_search_service.py`, new): field-weighted BM25 (title 3, file names 2, alternatives 1.5, description/reason 1), light stemming, camelCase splitting, number words → digits, relative-score cutoff + top-k. Loads decisions, alternatives and file links in 3 queries (old code did N+1). Used by `check_change`, `get_rejected_alternatives`, new `search_decisions` tool. Rejected alternatives match only if most of their words are in the query. `check_change` returns `verdict` (`conflict_risk` / `related_decisions` / `no_prior_decisions`). Live typing.code: ~180 ms/call (Supabase round trips).
- **Delete**: `decision_service.delete_decision(decision, merge_into=None)` + MCP `delete_decision(decision_ids, merge_into)`. All FKs are RESTRICT, so it moves (merge) or removes links/alternatives/evidence explicitly, deletes now-orphaned *pending* code_change rows, keeps committed history, repoints `replaced_by_decision_id`. No REST/UI delete (UI is read-only by request).
- **Dedupe at source**: `record_decision` merges into an existing decision whose title is ≥0.6 Jaccard similar (status `merged_into_existing`); `allow_duplicate=true` forces a new one. Live typing.code has 6 such duplicate pairs (compact CP syntax, auto-closing brackets, wipe personal info, tab=4 spaces, auto-indent, lenient default) — NOT cleaned up yet; ask the user first.
- **Overhead**: `check_change` auto-syncs local commits, so the agent flow is `check_change` → `record_decision` (2 calls, 0 for trivial edits); `project_status`/`sync_commits` are optional. `scripts/install_devtrace_hook.sh <repo> <email>` installs a post-commit hook (`integrations/mcp/sync_hook.py`) that syncs in the background. Server INSTRUCTIONS rewritten accordingly. `~/.gemini/GEMINI.md` still describes the old 4-call flow (edit was blocked by permissions; user to update).
- Tests: 96 passed, 1 skipped (new: ranking/noise, file-match ranking, conflict verdict, dedupe merge, delete with merge and plain delete).

## 3. Verification state

- `pytest tests` with `DEVTRACE_TEST_DATABASE_URL` pointing at local `devtrace_test_db` (migrated to head this session): **79 passed, 1 skipped** (live Ollama). New tests: `tests/unit/test_file_linking.py`, MCP end-to-end test in `tests/unit/test_mcp_tools.py`, directive test in `tests/unit/test_transcript_nlp.py`.
- Real-data dry run (rolled back) on the typing.code Antigravity chat (`~/.gemini/antigravity/brain/fab92040-…/transcript_full.jsonl`): Groq → ~20 decisions with specific titles; files resolve to the right commits (e.g. turn-8 dashboard edits → `98ecf35`, Vercel KV → `api/progress.js@4fd848a`, formatting pass → problem files in `9b78a05`).
- UI verified with Playwright against a seeded copy in `devtrace_test_db` (since cleared): board, hover highlight, map, MCP decision appearing live (~8 s).
- MCP stdio handshake verified against live Supabase: 7 tools, `project_status` resolves `~/scratch/typing.code`.

---

## 4. MCP in Antigravity (done on this machine)

- `~/.gemini/config/mcp_config.json` has a `devtrace` stdio server (`.venv/bin/python -m integrations.mcp.server`, env `DEVTRACE_USER_EMAIL`, `PYTHONPATH`). Check with `agy mcp list`.
- `~/.gemini/GEMINI.md` has a short rule: call `project_status`, `check_change` before changes, `record_decision` after, `sync_commits` after commits.
- Restart the Antigravity agent in Zed to pick these up.

---

## 5. Next milestones

1. Done 2026-12-06: the 15 old typing.code decisions were set to `rejected` and the chat was re-imported with Groq (21 decisions, 19/48 changes linked, 17/35 files). Imports from the UI use `auto_approve=true`, so imported decisions are `active`; MCP ones stay `proposed`.
2. User to test MCP in Zed (new Antigravity thread → `project_status` → record a decision → commit → `sync_commits`).
3. GitHub OAuth token is expired → GitHub sync fails until the user signs in with GitHub again. MCP `sync_commits` works without it.
4. Done: `origin/harsha` merged locally (not pushed). Kept: password reset (backend, ForgotPassword/ResetPassword pages, email service), reports/timeline changes, their integration tests (backend suite now 94 passed, 1 skipped) and `frontend/tests/password_recovery.test.mjs`. Dropped: their `DecisionGraphView.jsx` / `ProvenanceInspector.jsx` rewrites, their old-workspace hardening in `ProjectWorkspace.jsx`, the offline NLP Studio entry on Login, and the 4 frontend tests for those components (main had already replaced that UI; user wants no inspector).
5. Google OAuth, then deployment.
- Groq: one key is enough (typing.code import = 3 requests, ~10–12K tokens; limits 8K TPM / 200K TPD / 1K RPD per org). Rotation not implemented.

---

## 6. Constraints & User Preferences

- Explain design choices and how files work underneath before/when creating them; ask for input on non-trivial decisions first.
- Keep code logical, readable, and free of "vibe-coded" clever tricks.
- Maintain DBMS invariants: composite FKs enforce project isolation, `ON DELETE RESTRICT` protects audit history, missing rationale stays `UNKNOWN`.
- Do not mention AI co-authors in git commit messages.
- Do not auto-push to remote unless asked.
- Keep `HANDOVER.md` updated at the end of every session / major milestone.

---

## 7. Lab Report (added 2026-12-03)

- `report/content.py` is the single source of the report body (chapters 1–8). `report/build_latex.py` → `report/latex/report.tex` + `report/DevTrace_Report.pdf`; `report/build_docx.py` → `report/DevTrace_Report.docx`, which keeps the cover/certificate/TOC from `Report format.docx` and auto-fills the TOC page numbers.
- Screenshots in `report/figures/` were captured from the running app against live Supabase (project `AdithyaP-72/typing.code`). `02_projects.png` is the user's own screenshot (taken before the GitHub token expired) — do not overwrite it. Updated 2026-12-06: every table has a numbered caption above it (`("table", widths, header, rows, caption)`); new **Chapter 6 – Results and Discussion** (tests, extraction comparison on typing.code, MCP, graph, limitations); Conclusion is Chapter 7; **References** and **Appendix: Snapshots** are unnumbered (headings without `" – "`), appendix figures are numbered A1–A7 (tables there would be A1, A2…). `build_docx.py` rewrites the template's TOC rows (`update_toc_rows`). Schema chapter covers `code_change_decision` and `password_reset_token`. New screenshots 03–07 show the decision board, hover, map, map focus and import dialog (captured with a minted session cookie via Playwright in `/tmp/pwtool`). Old 03_graph_files/04b/05_decision_detail PNGs are unused and untracked.
- DB drift: the `password_reset_token` table and the `completely_unlinked` column now have their migrations in this repo (copied from `origin/harsha`).

**Page layout (updated 2026-12-04):** the page border appears only on the front matter (cover, certificate and TOC). It is 1.5 pt, inset 24 pt from the page edge: `set_page_borders()` in `build_docx.py`, `\ifpageborder` in `build_latex.py`. From Chapter 1 onward, pages have the header and footer with their rules and no border.
