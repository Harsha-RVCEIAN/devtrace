"""
content.py

Purpose:
    Single source of truth for the DevTrace DBMS lab report body (chapters 1-7, references, appendix).
    Both build_latex.py and build_docx.py render these blocks, so the LaTeX/PDF
    report and the Word report always contain identical text, tables and figures.

Inline markup understood by both renderers:
    **bold**   *italic*   `code`

Block types:
    ("chapter", title)                 new page + centred 16pt bold heading;
                                       "Chapter N – Title" or an unnumbered title
    ("intro", text)                    opening paragraph of a chapter
    ("section", title, pagebreak?)     14pt bold heading
    ("module", title)                  12pt bold sub-heading
    ("para", text)                     justified body paragraph
    ("bullets", [text, ...])           bulleted list
    ("figure", file, caption, width)   width = fraction of text width
    ("table", widths, header, rows, caption)
                                       widths = relative column widths; the caption
                                       ("Table 2.1: ...") is printed above the table
    ("ref", number, text)              IEEE reference entry
"""

PROJECT_TITLE = "Intelligent Software Development Provenance System"

BLOCKS = [
    # ------------------------------------------------------------------ 1
    ("chapter", "Chapter 1 – Introduction"),
    ("intro",
     "A large part of software today is written with help from AI coding assistants such as ChatGPT, "
     "Claude and Antigravity. The reasoning behind that code, however, ends up spread across chat "
     "histories, commit messages and the memory of the people who wrote it. Git tells us what changed and "
     "who committed it, but it does not tell us why a design was chosen, what other options were "
     "considered, or whether a change was written by a developer or suggested by an AI tool. Our project, "
     "DevTrace (Intelligent Software Development Provenance System), addresses this problem. It is a "
     "database application built with PostgreSQL, FastAPI and React that stores AI conversations, design "
     "decisions, alternatives, evidence, Git commits and file changes, and links them together so that "
     "the history of any file can be traced."),
    ("section", "1.1 Objective"),
    ("para", "The main objectives of the project are:"),
    ("bullets", [
        "To design a normalized relational database that stores users, projects, project members, AI "
        "interactions, decisions, alternatives, evidence, commits and code changes, and that does not allow "
        "records of one project to refer to records of another project.",
        "To import AI chat logs (ChatGPT exports, Antigravity transcripts and Markdown files) and extract "
        "possible decisions, reasons and alternatives from them using a rule-based NLP module, with an "
        "optional LLM-based mode.",
        "To import GitHub repositories and store their commits and changed files automatically.",
        "To link code changes to decisions only when there is supporting evidence, and to mark each change "
        "as AI exact, AI inferred or human. When no reason is known, it is stored as UNKNOWN instead of "
        "being guessed.",
        "To show the stored data as an interactive graph and to provide a SQL view and a stored function "
        "for reports.",
    ]),
    ("section", "1.2 Scope"),
    ("para",
     "The project covers database design, schema migrations, a REST API, a web interface, processing of "
     "AI chat transcripts and testing. The database is PostgreSQL, run locally during development and on "
     "a hosted Supabase instance for the demonstration. Integrity rules are written into the schema using "
     "primary keys, composite foreign keys, CHECK constraints and ON DELETE RESTRICT, and the schema is "
     "managed with eight Alembic migrations. The backend is written in Python using FastAPI and "
     "SQLAlchemy, and provides 45 API endpoints. Users can sign in with an email and password or with "
     "their GitHub account. The frontend is a React application with a projects page and a "
     "graph view of each project. The system was tested with 94 automated tests and with real data from our "
     "own repositories: 5 projects, 53 commits and 241 code changes."),

    # ------------------------------------------------------------------ 2
    ("chapter", "Chapter 2 – Software Requirement Specification"),
    ("intro",
     "This chapter lists the software and hardware needed to develop and run DevTrace, followed by the "
     "functional requirements of each module."),
    ("section", "2.1 Software Requirements"),
    ("para",
     "All the tools used are open source and work on Linux, Windows and macOS. Table 2.1 lists the main "
     "software components."),
    ("table", [1.5, 2.0, 1.8, 3.2],
     ["Component Category", "Software / Library", "Version / Specification", "Role in the System"],
     [
         ["Operating System", "Linux, Windows 10/11 or macOS", "64-bit OS",
          "Runs Python, Node.js and PostgreSQL"],
         ["Database", "PostgreSQL (local) or Supabase (hosted)", "PostgreSQL 16 or later",
          "Stores all data; tables, constraints, views and function"],
         ["Backend", "Python, FastAPI, Uvicorn", "Python 3.12", "REST API on port 8001"],
         ["ORM and Migrations", "SQLAlchemy, psycopg, Alembic", "SQLAlchemy 2.x, psycopg 3",
          "Database access and schema versions"],
         ["Validation and Security", "Pydantic, cryptography", "Pydantic 2.x",
          "Input validation and encryption of login tokens"],
         ["Integrations", "GitHub API, Groq, MCP", "MCP 2.x",
          "Login, repository import, LLM extraction, coding-agent tools"],
         ["Frontend", "React, Vite, React Flow", "React 18", "Web interface and graph view"],
         ["Testing", "pytest", "pytest 9.x", "Unit and integration tests"],
     ],
     "Table 2.1: Software components used to build and run DevTrace"),
    ("section", "2.2 Hardware Requirements"),
    ("para", "The application is light and runs on an ordinary laptop. Table 2.2 gives the requirements."),
    ("table", [1.5, 1.9, 2.1, 3.0],
     ["Hardware Resource", "Minimum Requirement", "Recommended Specification", "Reason"],
     [
         ["Processor", "Dual-core, 2.0 GHz", "Quad-core, 2.5 GHz or above",
          "Runs the API server, frontend server and database"],
         ["Memory (RAM)", "4 GB", "8 GB", "Database, Node.js tools and browser"],
         ["Storage", "2 GB free", "5 GB free (SSD)", "Python and Node packages, database files"],
         ["Network", "Localhost", "Internet connection", "GitHub login and sync, Supabase, Groq"],
     ],
     "Table 2.2: Minimum and recommended hardware for running DevTrace"),
    ("section", "2.3 Functional Requirements"),
    ("para", "The system is divided into five modules, which match the processes in the Level 1 DFD."),
    ("module", "Module 1: Login and Project Management"),
    ("bullets", [
        "Users can register and sign in with an email and password, or through GitHub. "
        "Passwords are stored as salted hashes and the session is kept in a signed cookie.",
        "Users can create a project or import one from GitHub, and invite teammates. A user can only see "
        "the projects they are a member of.",
    ]),
    ("module", "Module 2: AI Interaction Import"),
    ("bullets", [
        "Chat logs can be uploaded one at a time or in a batch. Each conversation is stored as an AI "
        "interaction belonging to a project member.",
        "Decisions, reasons and alternatives are extracted from the conversation. Files that the AI agent "
        "edited while carrying out a decision are linked to it through the commit that contains the edit.",
        "A coding agent (Antigravity) can record decisions itself while it works, through an MCP server "
        "with a fixed set of tools. These decisions are tagged as coming from the agent.",
    ]),
    ("module", "Module 3: Decisions, Alternatives and Evidence"),
    ("bullets", [
        "A decision has a title, description, type, source (rules, ai or agent) and a "
        "reason. A newer decision can replace an older one.",
        "Each alternative and each piece of evidence for a decision is stored as a separate record.",
    ]),
    ("module", "Module 4: Commits and Code Changes"),
    ("bullets", [
        "Commits and the files changed in them are pulled from GitHub. Commits that are already stored "
        "are skipped.",
        "For any changed file, the system stores the commit, AI conversation and decisions behind it. One "
        "file change can implement several decisions.",
    ]),
    ("module", "Module 5: Graph View and Reports"),
    ("bullets", [
        "Each project has two read-only views: a board with one card per decision listing its files, and "
        "a map that connects folders to decisions with one bundled line per folder.",
        "A SQL view and a stored function give summaries such as changes with no known source and "
        "counts of changes by origin.",
    ]),

    # ------------------------------------------------------------------ 3
    ("chapter", "Chapter 3 – ER Diagram"),
    ("intro",
     "The ER diagram shows the entities in the system, their attributes and keys, and how they are "
     "related to each other. Figure 3.1 shows the ER diagram of DevTrace."),
    ("figure", "er_diagram.png",
     "Figure 3.1: ER Diagram of the Intelligent Software Development Provenance System", 1.0),
    ("section", "3.1 Description of Entities and Core Attributes"),
    ("para", "Every entity uses a UUID as its primary key. The entities are:"),
    ("bullets", [
        "**User:** user_id, name, email (unique), role and created_at. A separate OAuth account table "
        "stores the GitHub account linked to a user.",
        "**Project:** project_id, project_name, description, repository_url and created_at.",
        "**Project Member:** connects users and projects. Its key is (project_id, user_id), and it stores "
        "the member's role and joining date.",
        "**AI Interaction:** interaction_id, tool name, model name, prompt, response and created_at.",
        "**Decision:** decision_id, title, description, type, source, reason, reason source, confidence "
        "and decided_at. It also has replaced_by_decision_id, which points to the decision that replaced "
        "it.",
        "**Alternative and Evidence:** the options considered for a decision, and the sources that "
        "support it.",
        "**Commit and Code Change:** commit hash, message and time; and for each changed file, the path, "
        "type of change, origin, confidence and number of lines added and deleted.",
    ]),
    ("section", "3.2 Relationships and Cardinality Constraints"),
    ("bullets", [
        "User and Project have a many-to-many relationship, which is stored through Project Member.",
        "A project member can have many AI interactions and many commits. Only members of a project can "
        "add these.",
        "One AI interaction can lead to many decisions. A decision can also be added by hand, so this link "
        "is optional.",
        "A decision can be replaced by another decision (a recursive relationship).",
        "A decision can have many alternatives and many pieces of evidence.",
        "A code change can be linked to one commit and one AI interaction. Both links are optional, so a "
        "change with an unknown source can still be stored.",
        "Code Change and Decision have a many-to-many relationship, stored through Code Change Decision: one "
        "file change can implement several decisions, and one decision is usually spread over many files.",
    ]),

    # ------------------------------------------------------------------ 4
    ("chapter", "Chapter 4 – Detailed Design"),
    ("intro",
     "This chapter shows the data flow diagrams of the system at three levels: the context diagram "
     "(Level 0), the main processes (Level 1) and the breakdown of each process (Level 2). The data stores "
     "D1 to D9 correspond to the database tables."),
    ("section", "4.1 DFD Level 0 (Context Diagram)"),
    ("figure", "dfd_level0.png", "Figure 4.1: Context Level Data Flow Diagram (DFD Level 0)", 1.0),
    ("para",
     "Figure 4.1 shows the whole system as a single process connected to one external entity, the "
     "developer. The developer sends registration details, project details, AI interactions, decisions, "
     "alternatives, evidence, commits and code changes. The system sends back confirmations, stored "
     "records, provenance information and error messages."),
    ("section", "4.2 DFD Level 1 (System Overview)"),
    ("figure", "dfd_level1.png", "Figure 4.2: Level 1 Data Flow Diagram", 1.0),
    ("para",
     "Figure 4.2 breaks the system into six processes: user and project management (1.0), AI interaction "
     "management (2.0), decision management (3.0), alternative and evidence management (4.0), Git commit "
     "management (5.0) and code change management (6.0). They use nine data stores, from D1 (User) to D9 "
     "(Code Change). Processes 5.0 and 6.0 are drawn with dashed lines because they were planned at the "
     "design stage. They have since been implemented through GitHub sync."),
    ("section", "4.3 DFD Level 2 (Decomposition of Processes 1.0 - 6.0)", True),
    ("figure", "dfd_2.jpeg", "Figure 4.3: Level 2 DFDs for Processes 1.0, 2.0 and 3.0", 1.0),
    ("figure", "dfd_3.jpeg", "Figure 4.4: Level 2 DFDs for Processes 4.0, 5.0 and 6.0", 1.0),
    ("para",
     "Figures 4.3 and 4.4 show the sub-processes of each process. Most of them follow the same steps: "
     "the input is validated, the user's membership in the project is checked, any linked record is "
     "checked to belong to the same project, and the record is then stored. Each process also has a "
     "sub-process to retrieve the stored records."),

    # ------------------------------------------------------------------ 5
    ("chapter", "Chapter 5 – Relational Schema and Normalization"),
    ("intro",
     "This chapter gives the relational schema of the database, the details of each table and the steps "
     "followed to normalize it."),
    ("section", "5.1 Relational Schema Diagram"),
    ("figure", "db_schema.jpeg", "Figure 5.1: Relational Schema Diagram", 1.0),
    ("para",
     "Figure 5.1 shows the nine main tables with their primary keys and foreign keys. Three tables were "
     "added later: oauth_account for GitHub login, password_reset_token for resetting a "
     "forgotten password, and code_change_decision, which lets one file change be linked to many "
     "decisions. code_change.decision_id is kept as the main link, and code_change_decision holds every "
     "link with its origin and confidence. Instead of enum types, columns such as source and origin are "
     "stored as text and restricted using CHECK constraints."),
    ("section", "5.2 Normalized Table Specifications"),
    ("table", [2.0, 1.6, 2.3, 3.0],
     ["Table Name", "Primary Key", "Foreign Keys", "Key Constraints"],
     [
         ["app_user", "user_id", "None", "email is unique"],
         ["oauth_account", "oauth_account_id", "user_id", "provider is github"],
         ["project", "project_id", "None", "project_name not null"],
         ["project_member", "(project_id, user_id)", "project_id, user_id", "composite primary key"],
         ["ai_interaction", "interaction_id", "(project_id, user_id)", "prompt and response not null"],
         ["decision", "decision_id", "project_id, (project_id, interaction_id), replaced_by_decision_id",
          "checks on source, reason source and confidence"],
         ["alternative", "alternative_id", "decision_id", "check on selection status"],
         ["evidence", "evidence_id", "decision_id", "source reference not null"],
         ["git_commit", "commit_id", "(project_id, user_id)", "commit hash unique within a project"],
         ["code_change", "change_id", "(project_id, commit_id), (project_id, interaction_id), "
                                      "(project_id, decision_id)",
          "checks on origin, confidence and line counts; (project_id, change_id) unique"],
         ["code_change_decision", "(change_id, decision_id)", "(project_id, change_id), (project_id, decision_id)",
          "checks on origin and confidence"],
         ["password_reset_token", "token_id", "user_id", "token_hash unique; check on expiry"],
     ],
     "Table 5.1: Primary keys, foreign keys and key constraints of each table"),
    ("section", "5.3 Normalization"),
    ("para",
     "**First Normal Form:** If all the information about a piece of work were kept in one record, it "
     "would contain lists of alternatives, evidence and changed files. These repeating groups were moved "
     "into separate tables (alternative, evidence and code_change), so every column now holds a single "
     "value."),
    ("para",
     "**Second Normal Form:** In a table with the key (project_id, user_id), the project name and "
     "repository URL depend only on project_id, and the user name and email depend only on user_id. These "
     "are partial dependencies. The table was split into project_member, project and app_user, as shown "
     "in Figure 5.2."),
    ("figure", "figure_1_2nf_normalization.png", "Figure 5.2: Conversion to Second Normal Form", 0.85),
    ("para",
     "**Third Normal Form:** In a table with the key decision_id, the tool name, prompt and response depend "
     "on interaction_id, which in turn depends on decision_id. This is a transitive dependency. The table "
     "was split into decision and ai_interaction, as shown in Figure 5.3. In the final schema, every "
     "determinant is a candidate key, so the tables are also in BCNF."),
    ("figure", "figure_2_3nf_normalization.png", "Figure 5.3: Conversion to Third Normal Form", 0.85),
    ("section", "5.4 Constraints, Views, Function and Indexes"),
    ("table", [1.7, 3.3, 3.6],
     ["Mechanism", "Objects", "Purpose"],
     [
         ["Composite foreign keys (8)", "(project_id, ...) in ai_interaction, git_commit, decision, "
                                        "code_change and code_change_decision",
          "Only members can add data, and links cannot point to another project"],
         ["CHECK constraints (14)", "source, origin, provider, confidence, line counts, token expiry",
          "Invalid values are rejected by the database"],
         ["ON DELETE RESTRICT", "All foreign keys", "Records that have history cannot be deleted"],
         ["View (1)", "changes_missing_provenance",
          "List changes with no known source"],
         ["Function (1)", "get_project_provenance_summary", "Counts of changes by origin for a project"],
         ["Indexes", "Indexes on decision_id, partial index on changes with no source",
          "Faster lookups and reports"],
     ],
     "Table 5.2: Database mechanisms that enforce the rules of the system"),

    # ------------------------------------------------------------------ 6
    ("chapter", "Chapter 6 – Results and Discussion"),
    ("intro",
     "This chapter presents the results of testing DevTrace and of running it on one of our own "
     "repositories, typing.code, and discusses what worked well and what did not."),
    ("section", "6.1 Testing"),
    ("para",
     "The backend has an automated test suite written with pytest. Unit tests check the transcript "
     "parser, decision extraction, file linking and the MCP tools. Integration tests run against a "
     "separate PostgreSQL database and check that the constraints reject invalid data. Table 6.1 "
     "summarises the results."),
    ("table", [2.4, 1.2, 1.2, 1.2, 3.0],
     ["Test Group", "Passed", "Failed", "Skipped", "What is Checked"],
     [
         ["Unit tests", "58", "0", "1", "Parsing, extraction, file linking, MCP tools"],
         ["Integration tests", "36", "0", "0",
          "Composite foreign keys, CHECK constraints, ON DELETE RESTRICT, API routes"],
         ["Total", "94", "0", "1", "The skipped test needs a local Ollama server"],
     ],
     "Table 6.1: Results of the automated test suite"),
    ("section", "6.2 Decision Extraction and File Linking"),
    ("para",
     "The typing.code repository has 5 commits that change 35 files (48 file changes in total). It was "
     "built with the Antigravity coding agent in a single 14-turn conversation. Table 6.2 compares the "
     "first version of the import with the rule-based engine and the LLM engine of the final version."),
    ("table", [2.6, 1.6, 1.6, 1.6],
     ["Measure", "First version", "Rules engine", "LLM engine (Groq)"],
     [
         ["Decisions extracted", "15", "7", "21"],
         ["Decisions linked to at least one file", "-", "1", "18"],
         ["File changes linked (out of 48)", "12", "1", "19"],
         ["Decisions with a reason quoted from the chat", "-", "0", "16"],
         ["Time to import", "-", "1.8 s", "67 s (3 LLM requests)"],
     ],
     "Table 6.2: Extraction results on the typing.code conversation"),
    ("para",
     "The first version linked files to a decision only when the file name appeared in the same part of "
     "the chat, so most files stayed unlinked and some were linked to the wrong decision. The final "
     "version uses the file edits that Antigravity records in its log: each edit is linked to the "
     "decision it carried out and then to the first commit of that file after the edit. For example, "
     "api/progress.js was linked to the decision to sync progress through Vercel KV, and the six problem "
     "files were linked to the decision on C++ formatting. Of the 29 links, 23 come directly from an "
     "edit the agent made (ai_exact) and 6 were inferred from commits made during the conversation "
     "(ai_inferred)."),
    ("para",
     "The rule-based engine is faster and needs no network, but it only recognises fixed sentence "
     "patterns. It found 7 decisions, could link only one of them to a file, and found no reasons, so all "
     "7 reasons were stored as UNKNOWN. The LLM engine found 21 decisions with clearer titles. Every "
     "reason it gives must be quoted from the conversation; for 5 of its decisions no reason was found, "
     "and these were also stored as UNKNOWN instead of being made up. It also recorded 27 alternatives "
     "and 81 pieces of evidence."),
    ("section", "6.3 Coding Agent Integration"),
    ("para",
     "The MCP server gives the coding agent ten tools, such as checking past decisions before a change "
     "and recording a new decision after it. It can also correct a decision that is already stored, "
     "including one imported from a chat, and add or remove its file links. When the agent recorded a decision, it appeared in the web "
     "interface within about 8 seconds without reloading the page. Files that were not yet committed "
     "were stored as pending code changes and were attached to the commit once it was synced."),
    ("section", "6.4 Graph View"),
    ("para",
     "In the first version, every file was connected to every decision it implemented. With dozens of "
     "files, the lines crossed each other and the graph was hard to read. The decision board (Figure A3) "
     "removes the lines altogether: each decision is a card with its files inside, and hovering a file "
     "highlights every decision that uses it (Figure A4). The map (Figure A5) draws one line per folder "
     "instead of one per file and places each folder next to its decisions, so few lines cross. Decisions are tagged with where they came from (rule-based import, LLM "
     "import or coding agent), and the toolbar can hide the rule-based or the LLM-imported ones. "
     "There is no approval step: every stored decision is shown, and the website only reads data."),
    ("section", "6.5 Limitations"),
    ("bullets", [
        "18 of the 35 files are not linked to any decision. Most of them are configuration files or were "
        "written before the conversation was recorded, so there is no evidence to link them.",
        "Accurate file links need the coding agent's own log of edits. For chats copied from ChatGPT "
        "without such a log, the system falls back to matching file names in the text.",
        "The LLM engine depends on an external service with daily limits; the rules engine is used when "
        "it is unavailable.",
    ]),

    # ------------------------------------------------------------------ 7
    ("chapter", "Chapter 7 – Conclusion"),
    ("para",
     "In this project we designed and built DevTrace, a system that records why code was written by "
     "storing AI conversations, decisions, alternatives, evidence, commits and file changes in a "
     "PostgreSQL database. The database is in BCNF, and the main rules are enforced by the database "
     "itself through composite foreign keys, CHECK constraints and ON DELETE RESTRICT. Only project "
     "members can add data, links cannot cross between projects, history cannot be deleted, and a missing "
     "reason is stored as UNKNOWN. The system passes its 94 automated tests and was tested on our own "
     "repositories. For typing.code, the imported AI conversation produced 21 decisions, and 19 of its 48 "
     "file changes were linked to them automatically."),
    ("para",
     "In the future, the system can be extended with line-level tracking of AI-written code, row-level "
     "security in PostgreSQL, support for more coding agents through the MCP server, and cloud "
     "deployment."),

    # ------------------------------------------------------------------ references
    ("chapter", "References"),
    ("ref", 1, "R. Elmasri and S. B. Navathe, *Fundamentals of Database Systems*, 7th ed. Hoboken, NJ, USA: "
               "Pearson, 2016."),
    ("ref", 2, "A. Silberschatz, H. F. Korth, and S. Sudarshan, *Database System Concepts*, 7th ed. New York, "
               "NY, USA: McGraw-Hill Education, 2020."),
    ("ref", 3, "The PostgreSQL Global Development Group, \"PostgreSQL 16 Documentation,\" 2024. [Online]. "
               "Available: https://www.postgresql.org/docs/16/"),
    ("ref", 4, "L. Moreau and P. Missier, Eds., \"PROV-DM: The PROV Data Model,\" W3C Recommendation, Apr. "
               "2013. [Online]. Available: https://www.w3.org/TR/prov-dm/"),
    ("ref", 5, "S. Ramírez, \"FastAPI Documentation,\" 2025. [Online]. Available: https://fastapi.tiangolo.com/"),
    ("ref", 6, "M. Bayer, \"SQLAlchemy 2.0 Documentation,\" 2025. [Online]. Available: "
               "https://docs.sqlalchemy.org/"),
    ("ref", 7, "Meta Open Source, \"React Documentation,\" 2025. [Online]. Available: https://react.dev/"),
    ("ref", 8, "Supabase Inc., \"Supabase Database Documentation,\" 2025. [Online]. Available: "
               "https://supabase.com/docs/guides/database"),
    ("ref", 9, "GitHub Inc., \"GitHub REST API Documentation,\" 2025. [Online]. Available: "
               "https://docs.github.com/en/rest"),
    ("ref", 10, "S. Robertson and H. Zaragoza, \"The Probabilistic Relevance Framework: BM25 and Beyond,\" "
                "*Foundations and Trends in Information Retrieval*, vol. 3, no. 4, pp. 333-389, 2009."),
    ("ref", 11, "Anthropic, \"Model Context Protocol Specification,\" 2025. [Online]. Available: "
                "https://modelcontextprotocol.io/"),

    # ------------------------------------------------------------------ appendix
    ("chapter", "Appendix: Snapshots"),
    ("intro", "This appendix contains screenshots of the application running with our project data."),
    ("section", "Sign-In Page"),
    ("para", "Figure A1 shows the sign-in page. Users can sign in with GitHub or an email and password."),
    ("figure", "01_login.png", "Figure A1: Sign-In Page", 0.9),
    ("section", "Projects and GitHub Import"),
    ("para",
     "Figure A2 shows the projects page. The user's GitHub repositories are listed and can be imported "
     "with the Import button. A public repository can also be imported by pasting its URL."),
    ("figure", "02_projects.png", "Figure A2: Projects Page with GitHub Import", 0.9),
    ("section", "Decision Board", True),
    ("para",
     "Figure A3 shows the decision board of the typing.code project, which has 5 commits, 35 files and "
     "21 decisions. Each card shows a decision, its type, its reason and the files that implement it, "
     "grouped by folder. The number next to a file (for example ×5) is how many decisions that file "
     "implements."),
    ("figure", "03_decision_board.png", "Figure A3: Decision Board", 0.9),
    ("para",
     "In Figure A4, the pointer is over useTyping.js. The five decisions that this file implements are "
     "highlighted and the other cards are faded."),
    ("figure", "04_board_hover.png", "Figure A4: Decisions Sharing a File", 0.9),
    ("section", "Folder–Decision Map", True),
    ("para",
     "Figure A5 shows the map view. Folders are on the left and decisions on the right, with one line "
     "per folder and decision; the number on a line is the number of files in that folder. A folder can "
     "be clicked to show its individual files."),
    ("figure", "05_map.png", "Figure A5: Folder–Decision Map", 0.9),
    ("para",
     "Clicking a decision keeps it in focus, as in Figure A6: only the folders linked to it stay "
     "highlighted."),
    ("figure", "06_map_focus.png", "Figure A6: Map with One Decision in Focus", 0.9),
    ("section", "Importing AI Chats", True),
    ("para",
     "Figure A7 shows the dialog used to upload AI chat files. After upload, the chats are stored, "
     "decisions are extracted and the files edited for them are linked."),
    ("figure", "07_import.png", "Figure A7: Import AI Chats Dialog", 0.9),
]
