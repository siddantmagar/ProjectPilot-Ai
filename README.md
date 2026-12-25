# ProjectPilot AI

A multi-agent AI assistant that turns a plain-English project goal into a reviewed plan, real Jira issues, assignments, a live monitoring dashboard, a scored risk register, a project health status, and exportable status reports. It runs on a local LLM (Ollama) and uses Jira Cloud as the system of record.

> **Status:** final-year B.E. project, working prototype for a single user running locally. *Currently Implemented* and *Planned Features* are kept strictly separate, and the *Known Limitations* section lists what does not work or works only partly. Nothing in the planned section is claimed to exist.

---

## Contents

1. [Overview](#1-overview)
2. [Technology stack](#2-technology-stack)
3. [Currently implemented features](#3-currently-implemented-features)
4. [Using the application](#4-using-the-application)
5. [System workflow](#5-system-workflow)
6. [Setup and execution](#6-setup-and-execution)
7. [Project structure](#7-project-structure)
8. [Testing](#8-testing)
9. [Known limitations](#9-known-limitations)
10. [Planned features](#10-planned-features-future-scope)
11. [Security and deployment notes](#11-security-and-deployment-notes)

---

## 1. Overview

Project managers spend a lot of time on repetitive work: breaking goals into tasks, assigning people, checking Jira for status, spotting risks, and writing reports. ProjectPilot AI automates that loop with specialised agents orchestrated by LangGraph, and keeps a human in control of the one action that writes plans into Jira.

Design principles used throughout the code:

- **Agents decide, deterministic code acts.** The LLM never calls Jira directly. Every Jira write happens in plain Python after validation.
- **The LLM does not own facts.** Counts, risk selection, risk scores and health status are computed in code. The LLM only writes explanations.
- **Validate every LLM output.** Responses are schema-constrained, checked against real input (task titles, team names), and retried up to a fixed limit before failing loudly.
- **Human approval before side effects.** The generated plan is shown for approval, editing or rejection before any Jira issue is created.
- **Jira stays the source of truth** for status and assignee. The local database is a cache, an audit trail and a history store.

| Component | Role | LLM involved? |
|---|---|---|
| Planner agent | Goal to epics and tasks (priority, estimate) | Yes |
| Assignment agent | Matches tasks to team members by skill, or leaves them unassigned | Yes, constrained to the real roster |
| Progress agent | Counts and completion percentage | No |
| Risk agent | Code selects at-risk tasks and scores them; the LLM writes reason and recommendation | Hybrid |
| Health classifier | Green / Yellow / Red from scores and counts | No |
| Reporting agent | Narrative summary and recommendations; numbers are copied from code | Narrative only |

---

## 2. Technology stack

Versions are those installed in the development environment.

| Area | Technology |
|---|---|
| Language | Python 3.13 (developed on 3.13.7) |
| Orchestration | LangGraph 1.2.11 (state graph, `interrupt()`, in-memory checkpointer) |
| LLM framework | LangChain 1.4.0; the `ollama` client 0.6.2 is used directly for structured output |
| Local LLM | Ollama running `qwen3:4b` (reasoning mode disabled with `think=False`) |
| Validation | Pydantic 2.13 |
| UI | Streamlit 1.63 (multi-page; uses pandas for tables) |
| Database | SQLite through SQLAlchemy 2.0 ORM |
| Migrations | Alembic 1.19 |
| Jira | Jira Cloud REST API v3 over `httpx` |
| Reports | `python-docx` (DOCX) and `reportlab` (PDF) |
| Config | `python-dotenv` |
| Testing | pytest 9 |

`requirements.txt` also lists `fastapi`, `uvicorn` and `chromadb`. **They are not used by the current implementation**; they are reserved for planned work.

---

## 3. Currently implemented features

### Planning and approval

| Feature | What it does |
|---|---|
| AI task planning | The Planner agent turns a goal and deadline into epics and tasks with priority and estimated days. Output is schema-constrained and retried up to 3 times. |
| Project member selection | On the main page you choose which team members take part in a run. Team size is derived from the selection, and only the selected members are considered for assignment. |
| Human approval gate | The run pauses after planning. You can **Approve**, **Reject**, or **Modify** (edit title, description, priority and estimate in a table, then approve the edited plan). |
| Audit log | Every decision (approved, modified, rejected) is stored with the proposed and final plan. |
| Approvals page | Lists all recorded decisions and shows the proposed plan and, for edits, the final plan. |

### Jira execution

| Feature | What it does |
|---|---|
| Issue creation | Creates one Jira `Task` per planned task. Duplicate protection: a title already linked in the same Jira project is reused instead of recreated. |
| Assignment | The Assignment agent picks an assignee from the real roster by skill, or returns "unassigned" with a reason. The assignee is written to Jira using the member's account ID. |
| Assignment recovery | If assignment fails or leaves issues unassigned, `scripts/recover_assignments.py` assigns the already-created issues from the stored approved plan. It never creates issues and never overwrites an existing assignee. Dry run by default. |

### Monitoring

| Feature | What it does |
|---|---|
| Refresh from Jira | Re-reads live status and assignee for a project's tasks, recomputes progress, risks, the register and health, and saves a snapshot. It does not re-plan. |
| Projects dashboard | Project list with latest health and completion, metric cards, a completion trend chart over snapshots, a task table (Jira status, assignee, priority, estimate, link to Jira), and the risk register. |
| Status sync | Reads issue status by key from Jira and maps it to an internal status. Handles Jira's delayed search index with the reconcile parameter and a per-issue fallback. |
| Progress tracking | Totals, completed, in progress, to do, and completion percentage, computed deterministically. |
| Risk identification | Rule-based selection: overdue (Jira flag), blocked, or high priority still to do. The LLM adds reason and recommendation only. A healthy project returns no risks without any LLM call. |
| Risk register | Each flagged task gets probability, impact and score (probability 1 to 3 x impact 1 to 3). The register is stored per project and replaced on each refresh. Severity bands: score 9 or more is high, 5 to 8 medium, below 5 low. |
| Project health | Red if any risk scores 9 or more, or more than 20% of tasks are overdue. Yellow if any risk exists or any task is blocked. Green otherwise. The explanation is built in code, so identical data always gives the same status. |

### Reporting

| Feature | What it does |
|---|---|
| Report generation | The Projects page has **Generate report**: it runs a refresh, then one Reporting agent call for the narrative and recommendations. Tables and numbers come from stored data, not from the LLM. |
| PDF and DOCX export | Download buttons produce a report with health, progress, task table, risk register, summary and recommendations. Unassigned tasks are shown as "Unassigned". |

### Team management

| Feature | What it does |
|---|---|
| Team page | The full roster. Add a person by Jira email, import people who are assignable in the configured Jira project, and edit skills and weekly capacity. Skill levels are limited to low, medium and high through a dropdown. |

---

## 4. Using the application

1. **Team** page: add yourself and your teammates, then set skills and weekly capacity. The main page will not run with an empty roster.
2. **App** (main) page: choose project members, enter a goal and deadline, and press **Run Project Pilot AI**. The Planner takes roughly 10 to 25 seconds.
3. Review the proposed plan and **Approve**, **Reject**, or edit it under **Modify plan** and press **Approve edited plan**. Approving creates real Jira issues, assigns them, and shows tasks, assignments, progress, health, risks and the report. Use **Open in Projects** to continue there.
4. **Projects** page: select a project and press **Refresh from Jira** to update status, assignees, risks, health and the trend chart. Use **Generate report** to create a PDF or DOCX.
5. **Approvals** page: review the history of plan decisions.

Streamlit caches the compiled graph. **Restart `streamlit run` after changing code or switching branches**; a browser reload is not enough.

---

## 5. System workflow

```mermaid
flowchart TD
    A[Goal, deadline, selected members] --> B[Create project record]
    B --> C[Planner agent]
    C --> D{Human approval}
    D -->|Reject| X[Logged, run ends, no Jira writes]
    D -->|Approve or Modify| E[Audit log]
    E --> F[Jira issue creation]
    F --> G[Jira status sync]
    G --> H[Assignment agent and Jira assignment]
    H --> I[Progress]
    I --> J[Risk agent]
    J --> K[Risk register]
    K --> L[Project health]
    L --> M[Reporting agent]
```

- The audit log node runs for every decision, including rejections, then a conditional edge either ends the run or continues.
- **Refresh** is a separate plain function (`app/graph/refresh.py`), not a second graph. It reuses the same nodes for status sync, progress, risk, register and health, writes no Jira data, and then stores a snapshot.
- Status sync runs before assignment in the graph. Newly created issues all start in the same status, so this order does not change results.
- The graph uses an in-memory checkpointer, so a paused approval lives only as long as the Streamlit process.

---

## 6. Setup and execution

### Prerequisites

- Windows with PowerShell, Python 3.13, Git
- [Ollama](https://ollama.com) installed and running
- A Jira Cloud site with a project that has a **Task** issue type and the workflow statuses **Idea, To Do, In Progress, Testing, Done** (the status mapping is written for this workflow)

### Install

```powershell
git clone https://github.com/siddantmagar/ProjectPilot-Ai.git
cd ProjectPilot-Ai\ai-project-manager

python -m venv venv
.\venv\Scripts\Activate.ps1
# If activation is blocked: Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

python -m pip install --upgrade pip
pip install -r requirements.txt
```

### Model

```powershell
ollama pull qwen3:4b
```

The model name is currently fixed in the agent code. `LLM_PROVIDER` and `LLM_MODEL` in `.env.example` are not read yet.

### Configuration

```powershell
Copy-Item .env.example .env
```

| Variable | Meaning |
|---|---|
| `JIRA_BASE_URL` | `https://<your-site>.atlassian.net` |
| `JIRA_EMAIL` | The Atlassian account email that owns the token |
| `JIRA_API_TOKEN` | Token from https://id.atlassian.com/manage-profile/security/api-tokens |
| `JIRA_PROJECT_KEY` | Key of the Jira project to use |
| `DATABASE_URL` | Optional; defaults to `sqlite:///./project_pilot.db` |

`.env` is git-ignored. Never commit it or share the token. A variable already set in your PowerShell session overrides `.env`, so remove stale ones with `Remove-Item Env:NAME`.

### Database

The application does not create tables itself:

```powershell
alembic upgrade head
```

### Run

```powershell
streamlit run frontend/app.py
```

Open the URL Streamlit prints (default `http://localhost:8501`), go to **Team**, add members, then use the main page. **Each approved run creates real issues in your Jira project.**

### Command-line tools

```powershell
python -m scripts.refresh_project --project-id 25
python -m scripts.recover_assignments --project-id 25            # dry run
python -m scripts.recover_assignments --project-id 25 --apply    # writes assignments to Jira
```

`scripts/verify_*.py` are manual verification harnesses. Those that touch Jira (create, assign, status sync, interrupt, project wiring) also create real issues.

---

## 7. Project structure

```
ai-project-manager/
├── app/
│   ├── agents/          planner, assignment, progress, risk, risk_score, health, reporting
│   ├── graph/           state.py, nodes.py, workflow.py, refresh.py, recovery.py
│   ├── models/          Pydantic models (tasks, assignment, progress, risk, report, health, team)
│   ├── database/        connection.py, models.py (SQLAlchemy ORM), repositories.py
│   ├── integrations/
│   │   └── jira/        client.py (REST calls), schemas.py, status_map.py
│   ├── reports/         export.py (PDF and DOCX), service.py (assembles report data)
│   └── api/, tools/, llm/   scaffold folders, not used by the current implementation
├── alembic/             database migrations
├── alembic.ini
├── frontend/
│   ├── app.py           main page: planning, approval, results
│   └── pages/           Projects, Team, Approvals
├── scripts/             refresh_project.py, recover_assignments.py, verify_*.py
├── tests/               agents/  database/  graph/  integrations/  reports/
├── pyproject.toml       pytest configuration (registers the `integration` marker)
├── requirements.txt
└── .env.example
```

Database tables: `projects` (with the selected member IDs), `team_members`, `project_tasks` (saved plan plus last known Jira status and assignee), `project_snapshots` (progress and health over time), `risk_register`, `task_jira_links` (duplicate-protection ledger), `audit_log`.

---

## 8. Testing

Framework: **pytest**. The `integration` marker flags tests that call the real local LLM or create real Jira issues.

```powershell
pytest tests/ -q -m "not integration"   # fast; no LLM, no Jira writes
pytest tests/ -v                         # everything, including real model calls
```

**Last recorded run of the fast suite: 132 passed, 14 deselected.** Tests cover the agents (including failure paths such as corrupted names, fabricated risks and invalid output), the graph nodes (approval gate, audit log, Jira creation and idempotency, status sync, assignment, recovery, refresh, project wiring), the repositories, the Jira client (error handling per HTTP status, ADF descriptions, user lookup, search, assign), the status mapping, and the report exports.

Notes:

- The end-to-end workflow test uses real agents and **creates real Jira issues**.
- LLM-backed tests can occasionally fail from model variance.
- Tests that use SQLite build temporary databases from the models, so they do not catch a missing migration. After adding a table or column, verify migrations on a fresh database:

```powershell
$env:DATABASE_URL="sqlite:///./fresh_check.db"; alembic upgrade head; Remove-Item Env:DATABASE_URL; Remove-Item fresh_check.db
```

---

## 9. Known limitations

**Access and scope**
- **No login.** The app is for one user running it locally. The Jira token in `.env` acts for everyone who can open the page, so do not expose it publicly.
- One Jira site and one project, taken from `.env`. The explicit status mapping covers project key `AIPM`; other projects fall back to Jira's status categories, which can misclassify custom workflows.

**Assignment**
- Assignment uses skills only. `weekly_capacity_hours` is stored and shown but **not used** in decisions, so one person can receive every task.
- The model matches skill wording rather than meaning, so quality varies by goal. Goals whose tasks clearly match listed skills split well. A task nobody fits is left unassigned with a reason.
- The free-text reason can occasionally contain a name fragment from the model.

**Model behaviour**
- `qwen3:4b` is a small model. Outputs are validated and retried (up to 5 attempts for assignment), and invalid output fails loudly instead of reaching Jira. Wording of reasons and summaries varies between runs and can occasionally contradict the data in the surrounding tables.
- Planner priority and epics are internal. Priority is not synchronised with Jira's priority field, and epics are labels only (no Jira epics are created).

**Jira data**
- **"Overdue" is Jira's flagged field.** Due dates are not set on created issues, so nothing becomes overdue by date.
- **"Blocked" is never produced from Jira.** The internal status exists, but the status mapping never sets it.
- Duplicate protection matches on Jira project key and task title. A generic title that exists from an earlier run attaches the new run to the old issue, which may already be Done.
- Jira search is not paginated beyond 50-key batches per request, and status relies on the reconcile parameter because new issues are not instantly searchable.
- Some Jira users hide their email, so imported team members can show no email. Their account ID is what the system uses.

**Monitoring and reports**
- Refresh works only for projects that have saved tasks (runs made after the task table was introduced). Older runs appear without a snapshot or are hidden from the project list.
- The risk register keeps only the current state. History exists for progress and health (snapshots), not per-risk.
- In a fresh project every flagged task is a high-priority task not yet started, so scores are all 6. Scores differentiate as tasks become overdue or blocked in Jira.
- Generating a report triggers a refresh and one model call, so it takes a while.
- Decisions logged before projects were persisted have no project ID and do not appear on the Approvals page.

**Platform**
- Pending approvals live in memory and are lost if Streamlit restarts.
- SQLite and a local Ollama model: no multi-user concurrency, and a full run takes on the order of a minute or two on CPU-only hardware (observed during development, not a benchmark).
- The Team page has no remove button, and member names and emails cannot be edited.

---

## 10. Planned features (future scope)

None of the following is implemented. These are directions under consideration.

| Area | Idea |
|---|---|
| Capacity-aware assignment | Count each person's open estimated hours against weekly capacity and leave overflow tasks unassigned; later, rank by skill fit and available capacity in code, with the LLM only explaining the choice. A pure capacity function was started but is not wired in. |
| Realistic overdue and blocked | Set due dates on created issues, and read blocked state from a Jira flag, label or status |
| Login and workspaces | Sign-in, separate workspaces per manager, per-workspace data isolation, a Jira connection and onboarding flow (connect Jira, choose a project, confirm the status mapping, import users) |
| Better Jira auth | Atlassian OAuth in place of a pasted API token |
| Dependencies and critical path | Task dependencies emitted by the Planner, impact analysis, critical-path calculation |
| Timeline views | Gantt chart and milestones |
| Proactive alerts | Scheduled refresh with notifications and reminders for delays and blockers |
| Project memory | Reuse past projects and answer questions about project documents (ChromaDB is already listed as a dependency) |
| Natural-language queries | Ask questions about project status in plain English |
| Reporting | Scheduled weekly reports |
| Infrastructure | FastAPI backend, PostgreSQL, durable approval checkpoints, hosted model inference |

---

## 11. Security and deployment notes

- Credentials live only in `.env`, which is git-ignored. The application authenticates to Jira with a single API token and never asks team members for their own passwords or tokens.
- A public deployment would need login first. Today anyone who can open the page can create and assign issues in the configured Jira project through the server's token.
- Multi-tenant use needs workspace-scoped data access and per-workspace encrypted Jira credentials. The Jira client currently reads credentials from the environment, so it would have to accept them per call.
