# DevTrace (`DBMS_Lab`) — Session Handover

**Written for:** The AI agent / session taking over this conversation (and teammate handoff).  
**Repo:** `/home/adithya/scratch/DBMS_Lab`  
**Branch:** `main` at `39d128c` (with uncommitted Supabase `DATABASE_URL`/SSL support + controlled MCP server `integrations/mcp/` in working tree).  
**Untracked files:** `HANDOVER.md`, `scripts/demo_experiment8.py`, plus new files listed below.

---

## 1. Project Overview & Stack

DevTrace is an engineering provenance system that tracks users, OAuth accounts, projects, memberships, AI interactions, architectural decisions, alternatives, supporting evidence, Git commits, and file-level code changes.

- **Backend:** FastAPI, Pydantic v2, SQLAlchemy 2.0 (`psycopg`), PostgreSQL 16 (local or Supabase), Alembic, `cryptography` (Fernet), `httpx`, `mcp` (`2.3.0`).
- **Database Connection (`app/core/config.py`, `app/db/session.py`):**
  - Supports `DATABASE_URL` (normalizes `postgres://`/`postgresql://` → `postgresql+psycopg://`, auto-adds `sslmode=require` for `.supabase.co`/`.supabase.com`, disables psycopg prepared statements on PgBouncer port `6543`), or falls back to local `DB_HOST`/`DB_PORT`/`DB_NAME`/`DB_USER`/`DB_PASSWORD`.
- **MCP Server (`integrations/mcp/server.py`, `integrations/mcp/tools.py`):**
  - Controlled `stdio` MCP server (`MCPServer` from `mcp.server.mcpserver`) exposing `why_does_this_exist`, `get_active_decisions`, `get_rejected_alternatives`, `check_change`, and `record_decision` (`status="proposed"` hardcoded). Enforces `ProjectMember` authorization on every call.
- **Frontend (`frontend/`):** React + Vite + `@xyflow/react`. Flow is **Login → Projects → Graph Workspace**:
  - `Login.jsx` — Vercel-style login (`Continue with GitHub` primary, `Continue with Google` secondary, muted Email/Password at bottom).
  - `Projects.jsx` — Lists user's real DevTrace projects, supports importing owned/collaborator/public GitHub repos, manual commit sync, teammate invites, and opening `ProjectWorkspace`.
  - `ProjectWorkspace.jsx` + `components/workspace/` (`WorkspaceHeader.jsx`, `ProvenanceGraph.jsx`, `ImportChatsModal.jsx`, `ProjectTimeline.jsx`, `shared.jsx`).
- **NLP Pipeline & Transcript Ingestion (`nlp/`, `integrations/ai/`, `app/services/interaction_ingestion_service.py`):**
  - `POST /interactions/ingest` and `POST /interactions/ingest-batch` parse ChatGPT/JSON/Markdown logs, extract decisions, auto-approve UI uploads (`status="active"`), and auto-link matching files as `ai_inferred`.
- **Python Environment:** `.venv/bin/python`, `.venv/bin/pytest`, `.venv/bin/uvicorn`, `.venv/bin/alembic` (default backend port `8001`).

---

## 2. Latest Changes Added (Uncommitted in Working Tree)

- **Supabase Cloud DB Support (`app/core/config.py`, `app/db/session.py`, `.env.example`):** Added `DATABASE_URL` + `DB_SSLMODE` settings and `build_database_url()` with automatic `sslmode=require` for Supabase and `prepare_threshold=None` for port `6543`.
- **Controlled MCP Server (`integrations/mcp/__init__.py`, `integrations/mcp/tools.py`, `integrations/mcp/server.py`, `pyproject.toml`, `uv.lock`):** Installed `mcp==2.3.0` and implemented all 5 project-scoped MCP tools + unit tests (`tests/unit/test_mcp_tools.py`).
- **Native Antigravity `.jsonl` & Heading Markdown Parsing (`integrations/ai/adapters/transcript_parser.py`, `ImportChatsModal.jsx`):** Added direct parsing of Antigravity `transcript.jsonl`/`transcript_full.jsonl` (`USER_INPUT`/`PLANNER_RESPONSE`) and colon-less `## User`/`## Assistant` Markdown (keeping `---` between turns as one conversation).
- **Bulk Provenance Loading (`app/services/provenance_service.py`, `app/api/routes/code_changes.py`, `app/services/interaction_ingestion_service.py`, `ProjectWorkspace.jsx`):** Replaced N+1 per-change queries in `GET /projects/{id}/code-changes` and ingestion auto-linking with `get_code_changes_provenance_bulk()` (at most 5 `IN (...)` queries) and skipped redundant workspace refreshes when GitHub sync finds 0 new commits.
- **Deterministic NLP + Turn-Scoped File Linking + Groq/LLM Chunking (`nlp/`, `integrations/ai/adapters/transcript_parser.py`, `app/services/interaction_ingestion_service.py`, `app/core/config.py`):**
  - **Deterministic NLP (`rules` engine):** Added Issue-Position-Argument (IPA) discourse gating (`rule_engine.py`), stripped markdown tables/git commit echo lines/arrow progress lines/quoted illustrative examples (`transcript.py`), upgraded `clean_option_phrase` with verb/pronoun/determiner/contraction/number/UI-word rejection (`text_utils.py`), guarded `INLINE_CAUSAL` colon/dash matches (`rationale_extractor.py`), guarded checklist headers from turning into false `OptionSet`s (`alternative_extractor.py`), added contrastive (`instead_of_choice`, `x_instead_of_y`, `starting_with_or_prefer`, `use_with_explicit_rationale`) patterns (`decision_extractor.py`), and preserved more-specific option names across merges.
  - **Turn-Scoped File Linking:** Extracted Antigravity `tool_calls` (`write_file`/`edit_file`/`replace_file_content`/`multi_replace_file_content`) and per-turn relative/file paths into `ParsedConversation.turn_files`, then matched unlinked `CodeChange`s per decision by exact evidence turns → `±1` neighbor turns (demoting `.md`/`.txt` docs vs code files) → BM25/IDF `file_path + commit.message` similarity (`shared >= 2`, `score >= 0.35`).
  - **Chunked Cloud/Local LLM (`llm` engine):** Added sliding-window sentence chunking (`chunk_sentences=80`, `chunk_overlap=15`) with cross-chunk deduplication and OpenAI-compatible client (`LLM_API_URL`, default `https://api.groq.com/openai/v1`, `LLM_API_KEY`).

---

## 3. Current Verification State

- **Unit tests:** `.venv/bin/pytest -v tests/unit` → `50 passed, 1 skipped` (`test_live_ollama_extraction` skipped).
- **Live Supabase Check:** `alembic current` → `b8e2f1a9c3d4 (head)`, `check_database_connection()` → `True`. Project `c19ffc82-5f72-46e3-ac09-07aa087b411f` cleaned (`0` junk decisions, `182` human code changes).

---

## 4. Next Milestones

1. **Test Re-Upload on Supabase (`rules` vs `groq`):** Re-upload exported `.jsonl` / `.md` chats using updated `rules` or Groq (`LLM_API_KEY`), and run `scripts/campuscart_demo_chat.md` against the auto-seeded `CampusCart (Test)` project.
2. **Windows Teammate Onboarding:** Share `.env` securely out-of-band; teammate runs Windows setup in `README.md` (`pip install -e ".[dev]"`, `alembic upgrade head`, `uvicorn`, `frontend` Vite dev server), signs in with GitHub (which auto-seeds `CampusCart (Test)`), and tests with their own Groq key.
3. **Test MCP Server live in IDE & Cloud Deployment:** Add `.mcp.json` / MCP client entry pointing to `.venv/bin/python -m integrations.mcp.server` (`.\.venv\Scripts\python.exe` on Windows), configure `GOOGLE_CLIENT_ID`/`SECRET`, and deploy Frontend + Backend.

---

## 5. Constraints & User Preferences

- Explain design choices and how files work underneath before/when creating them; ask for input on non-trivial decisions first.
- Keep code logical, readable, and free of "vibe-coded" clever tricks.
- Maintain DBMS invariants: automated/MCP extractions stay `status="proposed"`, composite FKs enforce project isolation, `ON DELETE RESTRICT` protects audit history, missing rationale stays `UNKNOWN`.
- Do not mention AI co-authors in git commit messages.
- Do not auto-push to remote unless asked.
- Keep `HANDOVER.md` updated at the end of every session / major milestone so any new chat always has accurate, current context.
