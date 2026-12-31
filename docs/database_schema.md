
# DevTrace Database Schema and Normalization

## 1. Database overview

DevTrace uses PostgreSQL to store software-development provenance. The database records users, projects, memberships, AI interactions, engineering decisions, alternatives, evidence, Git commits, and code changes.

The schema consists of eleven relations (nine core provenance relations plus two authentication/recovery relations):

1. `app_user`
2. `oauth_account`
3. `password_reset_token`
4. `project`
5. `project_member`
6. `ai_interaction`
7. `decision`
8. `alternative`
9. `evidence`
10. `git_commit`
11. `code_change`

## 2. First Normal Form (1NF)

A relation satisfies 1NF when each attribute contains an atomic value and repeating groups are not stored within a single field.

In DevTrace, alternatives are stored as separate rows in the `alternative` relation instead of being stored as comma-separated values in a decision record.

This makes individual alternatives easier to retrieve, update, and compare.

## 3. Second Normal Form (2NF)

A relation satisfies 2NF when it satisfies 1NF and every non-key attribute depends on the whole candidate key, not merely part of a composite key.

The `project_member` relation uses the composite primary key:

`(project_id, user_id)`

Attributes such as `role` and `joined_at` describe the membership of a particular user in a particular project. They depend on the combination of project and user, rather than on only one part of the key.

The remaining relations use single-column primary keys, so partial dependency on part of their primary key does not arise.

## 4. Third Normal Form (3NF)

A relation satisfies 3NF when it satisfies 2NF and non-key attributes do not depend transitively on a key through another non-key attribute.

DevTrace separates user, project, and membership information into `app_user`, `project`, and `project_member` rather than duplicating these facts across interaction and change records.

For example, programming-language information should not be redundantly stored in `code_change` when it can be derived from a file path. Similarly, user profile details should not be copied into every AI interaction.

This separation reduces insertion, update, and deletion anomalies.

## 5. Keys and integrity constraints

- Primary keys uniquely identify records.
- `project_member` uses the composite primary key `(project_id, user_id)`.
- Foreign keys enforce relationships between related records.
- Composite foreign keys enforce same-project integrity for linked records where defined by the schema.
- Check constraints restrict valid values, including decision status, provenance origin, confidence, and line counts.
- Nullable provenance links allow a code change to exist when its originating interaction, decision, or commit is unknown.
- Referential integrity rules (`ON DELETE RESTRICT`) preserve historical provenance rather than silently deleting linked records.
- `password_reset_token` stores only 64-character SHA-256 hashes (`length(token_hash) = 64`), enforces uniqueness via `uq_password_reset_token_hash`, and enforces single-use via `used_at`.

## 6. Views, stored functions, and indexes

- **Views:**
  - `active_decisions` — filters `decision` where `status = 'active'`.
  - `changes_missing_provenance` — filters `code_change` where `interaction_id IS NULL AND decision_id IS NULL` (completely unlinked changes).
- **Stored Function:**
  - `get_project_provenance_summary(p_project_id uuid)` — returns `total_changes`, `ai_exact_changes`, `ai_inferred_changes`, `human_changes`, `missing_provenance` (`interaction_id IS NULL OR decision_id IS NULL`), `completely_unlinked` (`interaction_id IS NULL AND decision_id IS NULL`), and `uncommitted_changes` (`commit_id IS NULL`).
- **Key Indexes:**
  - `idx_code_change_decision_id` on `code_change(decision_id)`
  - Partial index `idx_code_change_missing_provenance` on `code_change(project_id, changed_at DESC) WHERE interaction_id IS NULL AND decision_id IS NULL`
  - `idx_oauth_account_user_id` on `oauth_account(user_id)`
  - `idx_password_reset_token_user_id` and `idx_password_reset_token_expires_at` on `password_reset_token`
- **Current Alembic Head:** `d1e4b7a2c9f0`

## 7. Provenance principle

Missing provenance must remain explicitly unknown. The system must not invent an AI interaction, engineering decision, or rationale merely because a code change occurred near an AI interaction in time.

## 8. Maintenance note

Keep this document synchronized with `app/models/entities.py` and the applied Alembic migrations whenever the database schema changes.
