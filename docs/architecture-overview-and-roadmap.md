# Atandra architecture overview and roadmap

**Purpose:** describe what Atandra is today, the experience it should give the people who use it, what stands between the two, and how to build each missing piece.

**Status:** reviewed against the code on 28 December 2026. "Built" means it exists in this repository and has tests. Everything under "Target experience" and "Technical plan" is a proposal.

## In one minute

Atandra reads log sources, turns them into structured events, finds runs that failed or skipped a step, groups problems into incidents, and helps an operator investigate and fix them. A chat assistant works across every screen. Every change it or a person proposes waits for an administrator's approval.

The stack is React in the browser, Nginx for static files, a Node gateway for sign-in and the CopilotKit Runtime, and a single Python service that owns the analysis engine and all business rules. State lives in SQLite files on one host.

The organizing unit is now the **project**: a named group of log sources and the repositories their code lives in. The next steps are to make incidents, chat history and reports durable per project, to give sign-in sessions a shared store, and to let the engine watch more than one project at a time.

## How it works today

```mermaid
flowchart LR
    U[Browser: React app] --> WEB[Nginx]
    WEB --> GW[Node gateway: sign-in sessions, API allow-list, CopilotKit Runtime]
    GW -->|operator token + signed identity| API[Python: FastAPI and AG-UI]
    API --> OPS[Operations: approvals, projects, assignments]
    API --> ENG[Atandra engine: one active project]
    ENG --> SRC[Log files or one connector]
    ENG --> STORE[(Per-project store.db)]
    OPS --> OPSDB[(operations.db)]
    API --> ACCESS[(access.db: users, grants, teams)]
    API --> MODEL[Optional model providers]
```

- The gateway serves only the API paths it lists. With sign-in on, it holds sessions and signs the user's ID with the current time on every request. Python rejects a signature older than two minutes.
- Python checks the user's role and project access on every request. The browser hiding a button is never the only check.
- Every write goes through **prepare → review → approve → execute**. A request expires after five minutes and records who asked for it and who decided.
- The engine runs **one project at a time**. Opening a project stops the one that was open.

## What has been built

| Area | What exists | Where |
|---|---|---|
| Projects | Projects are stored records with a stable ID (also the data folder name), a display name, their sources and linked repositories. A project reads several log files together, or one connector on its own. Existing data folders were adopted under their original names on first start. | [projects.py](../atandra/projects.py), [agent_actions.py](../atandra/agent_actions.py) |
| Project actions | Create, rename, add or remove a source, link or unlink a repository, open, forget. Each one is reviewed. The chat assistant can propose them too. | `project_*` actions |
| Project UI | A project switcher in the sidebar. A Projects section on Sources showing each project's sources, repositories and, with sign-in on, the people who can access it. | [main.tsx](../frontend/src/main.tsx), [manage.tsx](../frontend/src/manage.tsx) |
| Fixes use the project's repository | Draft fix, Apply, Analyze and Build code graph use the repository linked to the open project, or the only configured repository. The review shows which one. | `project_repo()` |
| Restart | After a restart, the project that was open (all its files, or its connector) is opened again. | `resume_watching()` |
| Sign-in | Email and password, Admin and Member roles, per-project access for Members, teams. Chat works when signed in. If the gateway has sign-in on and Python has it off, Python refuses requests instead of treating everyone as an administrator. | [agui.py](../atandra/agui.py), [user_access.py](../atandra/user_access.py), [gateway/server.ts](../gateway/server.ts) |
| Member experience | Members see Monitor screens and chat. Fix controls, suppression and log injection are hidden, and the browser does not request approvals they cannot read. Python enforces the same rules. | [monitor.tsx](../frontend/src/monitor.tsx), [session.tsx](../frontend/src/session.tsx) |
| Approvals | Each request records who asked and who decided, including "assistant for <user>" when chat prepared it. An approval waits briefly for the engine lock instead of failing while the dashboard refreshes. | `prepare()`, `decide()` |
| Incident assignment | An incident can be assigned to a user or team who can access the project. The lookup covers every incident the engine holds, not only the newest 20. | [agui.py](../atandra/agui.py) |
| Tests | 703 tests pass. They include sign-in on (admin and member chat, stale identity, mismatched settings) and projects. A developer's `.env` no longer changes test results. | [tests/](../tests/) |

## Target experience

### Structure

```mermaid
flowchart TB
    ORG[Organization - later, only for more than one company] --> P1[Project: Checkout]
    ORG --> P2[Project: Payments]
    P1 --> S1[Sources: log files, or one connector]
    P1 --> R1[Repositories: one used for fixes]
    P1 --> PE1[People and teams]
    P1 --> I1[Incidents, runs, expected flow]
    P1 --> C1[Chat history and handoff report]
```

Everything a person sees and does belongs to one project. Users and teams are set up once and given access to projects.

### Roles

| Role | Can do |
|---|---|
| Administrator | Everything: projects, sources, repositories, people, approvals, fixes, audit |
| Member | Read the projects they were given: overview, incidents, runs, logs, chat. Add to the handoff report. Be assigned incidents. |
| Organization admin (later) | Administrator rights limited to one organization's projects and people |

### The day-to-day flow

1. **Sign in** and land on the project you used last, on the Ask page.
2. **Switch projects** from the sidebar. Each project shows whether it needs attention (open incidents, failed runs), including projects that aren't open, once several projects can be watched at once.
3. **Ask.** The Ask page lists what Atandra noticed and answers questions with findings, the runs behind them and what to do next. The conversation is kept with the project, so you can come back to it after a restart or from another browser.
4. **Monitor.** Overview, Incidents, Runs and Logs. An incident keeps the same ID and link for its whole life, and its history stays after it resolves.
5. **Own the incident.** Each project has a responsible team. New incidents go to that team, and the person or team assigned is notified. Reassignments are recorded.
6. **Fix.** The Fix tab is a guided sequence: draft → review the patch → apply → verify against live errors → record whether it worked. Each step shows where you are and what comes next.
7. **Hand off.** Anyone with access adds findings, runs and incidents to the project's handoff report. The report is stored with the project and shared by everyone on it.
8. **Set up** (administrators). One project settings view: sources, repositories (and which source comes from which repository), people and teams, expected flow, retention.
9. **Across projects** (later). A workspace view ranks the projects that need attention, and the assistant can answer "which project should I look at first?"

### Principles that stay

- Atandra asks before it starts reading a source or changes anything.
- The server enforces every permission. Hiding a control is a courtesy, not a check.
- Members never see server file paths, credentials or other projects' data.

## Gap between today and the target

| # | Pending | Why it matters | Size | Depends on |
|---|---|---|---|---|
| 1 | Fix tab as a guided sequence | Today the six buttons have no order. | S | — |
| 2 | Hide server paths from Members | Chat answers show paths such as `/srv/…/app.log`. | S | — |
| 3 | Continuous integration | No pipeline runs the tests on every change. | S | — |
| 4 | Project carried on every request | Requests are checked against whichever project is open, so a switch in one tab can affect another. | S | — |
| 5 | One application database with versioned migrations | Users and projects are in different files, and each module creates its own tables. | M | — |
| 6 | Shared, revocable sign-in sessions | A gateway restart signs everyone out. Deactivating a user does not end open sessions. | M | 5 |
| 7 | Durable incidents | IDs restart at `INC-1` each run, links break, only retained incidents can be opened. | M | 5 helps |
| 8 | Shared handoff report per project | The report lives in one browser's storage. | S–M | 5 |
| 9 | Chat history per project | Conversations are held in the gateway's memory. | M | 5 |
| 10 | Team routing and notifications | Nobody is told when an incident opens or is assigned to them. | M | 5, 7 |
| 11 | Repository per source | A project with several codebases cannot pick the right one for a fix. | S | 7 |
| 12 | A file and a connector in one project | The engine replaces its pipeline when it reads a connector. | M–L | — |
| 13 | Several projects watched at once, workspace view | Only the open project is watched. | L | 4, 5, 12 |
| 14 | Organizations | Needed only when one install serves more than one company. | M | 5, 6 |
| 15 | PostgreSQL and more than one server | Needed for hosting with failover or scale. | L | 5, 6, 13 |
| 16 | Platform safeguards | Secrets in `.env`, code actions with push rights, model data policy, Atandra's own telemetry. | M | — |

## Technical plan

Each item lists the approach, the changes to data and APIs, what the screens need, and the check that says it's done.

### 1. Fix tab as a guided sequence

- **Approach:** frontend only. Work out the current step from data the incident already has: approvals for `draft_fix`, `apply_fix` and `record_outcome` on this incident, the proposal from the `proposal` query, and the recorded outcome.
- **UI:** a five-step rail (Draft, Review patch, Apply, Verify, Record outcome). Only the next step's button is primary. Later steps are disabled with a reason ("Draft a fix first"). "Reset attempt limit" moves to a menu.
- **Done when:** an incident with no draft shows only "Draft fix" as available, and each completed approval moves the rail forward without a reload.

### 2. Hide server paths from Members

- **Approach:** where the assistant and the overview describe the watched source, use the configured source ID and project name instead of the file path. Keep the path in administrator-only views (Sources, Audit).
- **Done when:** a test signed in as a Member asks "What is being watched?" and the answer contains the project and source names but no `/`-rooted path.

### 3. Continuous integration

- **Approach:** a GitHub Actions workflow on pull requests: install Python dependencies, run `pytest`, run `tsc --noEmit` and `npm run build` for the frontend, and type-check the gateway.
- **Done when:** a pull request shows the three checks, and a failing test blocks merging.

### 4. Project carried on every request

- **Approach:** the browser sends the project it is showing as an `X-Atandra-Project` header on API calls, and as context on chat runs. Python compares it with the open project and returns `409 Project changed` when they differ. The browser then refreshes to the open project instead of showing another project's data. This is the first half of project isolation; the second half is item 13.
- **Changes:** the gateway passes the header through; `check_scope` in [agent_actions.py](../atandra/agent_actions.py) already compares projects for chat and can be reused.
- **Done when:** with two tabs on different projects, a request from the older tab is refused and that tab updates.

### 5. One application database with versioned migrations

- **Approach:** a single `app.db` for shared records: users, project access, teams, projects, project sources and repositories, approvals, incident assignments, and later sessions, reports and chat threads. Per-project `store.db` files stay as they are, because they hold high-volume derived data for one project.
- **Migrations:** a `schema_migrations` table and numbered SQL files in `atandra/migrations/`, applied in order at startup inside a transaction. A plain runner is enough for SQLite. Alembic becomes the natural choice if SQLAlchemy is adopted with PostgreSQL (item 15).
- **Moving existing installs:** on first start with the new version, back up `access.db` and `operations.db`, copy their rows into `app.db`, record the import, and keep the old files read-only for one release. Add a foreign key from project access to projects, so access can only be granted to real projects.
- **Done when:** a fresh install and an upgraded install produce the same schema, a restore from backup works on a clean host, and a downgrade path (restore the backup) is documented.

### 6. Shared, revocable sign-in sessions

- **Approach:** store sessions in `app.db`: a hash of the session token, user ID, created, expires, last seen, revoked at. The gateway checks a session through a Python endpoint and caches the answer for up to 30 seconds. Login throttling can stay in gateway memory on a single host.
- **Revocation:** deactivating a user, changing their role or removing their access revokes their sessions. Open live-update streams are re-checked every minute and closed when the session is no longer valid.
- **More than one gateway:** the same table works with PostgreSQL. A cache such as Redis is only needed if the lookups become a measured bottleneck.
- **Done when:** sessions survive a gateway restart; a deactivated user's open dashboard stops receiving data within a minute.

### 7. Durable incidents

- **Constraint:** the archive deliberately keys incidents on `INC-n@opened_at`, so replaying the same log updates the same rows instead of duplicating them. A counter that continues across runs would break that: a replay would create new IDs for the same incidents.
- **Approach:** derive the ID from what the incident is: a short hash of the project, the time the incident opened (taken from the log, so it is the same on replay) and its ranked cause. Display it as `INC-7K2Q` instead of `INC-3`.
- **Storage:** write live incidents to an `incidents` table in the project's `store.db` whenever they change, not only when they resolve. The incident list and incident pages read from it, with paging, so links work after a restart and for any age. Assignments and approvals refer to the stable ID.
- **Moving existing records:** map assignments and archived incidents from `(INC-n, opened_at)` to the new ID with one lookup. Report any that cannot be matched.
- **Done when:** replaying a log gives the same IDs; an incident and its assignee survive a restart; an old incident's link still opens.

### 8. Shared handoff report per project

- **Approach:** a `report_items` table in `app.db`: ID, project, the item (the same block the page shows today), who added it, when. Endpoints to list, add and remove items for one project, added to the gateway allow-list. Members may add items to projects they can access.
- **Moving existing reports:** on first load, the browser offers to upload what is in its local storage, then clears it.
- **Done when:** two people on the same project see the same report, and it survives clearing the browser.

### 9. Chat history per project

- **Approach:** Atandra records the conversation itself, because Python already receives every chat run with its messages and knows the user and project. Store threads (ID, project, user, title, updated) and their messages in `app.db`. Add endpoints to list a project's threads and open one, and wire them to the History and New chat buttons the chat panel already has. The CopilotKit runner can stay in memory, since it only needs to hold the running conversation.
- **Alternative:** CopilotKit's runtime exposes an `AgentRunner` base class, so a custom runner could persist threads in the gateway. Keeping it in Python keeps project access checks in one place.
- **Done when:** a conversation can be reopened after a restart; Members only see their own threads in projects they can access.

### 10. Team routing and notifications

- **Approach:** a `project_teams` table (project, team, role). A new incident is assigned to the project's responsible team automatically. Assignment changes are stored as history rows (who, from, to, when, reason) instead of replacing one row.
- **Delivery:** an outbox table written in the same transaction as the assignment, and a worker that sends to the chosen channel (email, Slack or Teams) with retries and a record of failures.
- **Done when:** opening an incident notifies the project's team once; a failed delivery is retried and visible to administrators.

### 11. Repository per source

- **Approach:** add an optional repository to each project source. Every raw record already carries its `source_id` and `service` ([events.py](../atandra/contracts/events.py)), so an incident can name the source its cause came from, and Draft fix can pick that source's repository before falling back to the project's.
- **Done when:** in a project with two sources linked to two repositories, a fix for each source's incident is drafted in the right repository.

### 12. A file and a connector in one project

- **Approach:** today a project reads files through collectors, but a connector replaces the whole pipeline. Give connectors the same shape as file collectors: something the pipeline polls for new records. Then the pipeline reads any mix of sources, and connector polling stops being a separate path in the engine.
- **Watch for:** connector polling costs money and quota, so polling intervals and limits stay per connector. The project registry's "one connector on its own" rule is removed only when this lands.
- **Done when:** one project reads a log file and a connector service, and a run that spans both is joined.

### 13. Several projects watched at once, workspace view

- **Approach:** the engine holds one pipeline per open project instead of one in total, with a lock per project instead of the single global lock. The project from item 4 selects which pipeline a request uses. Live updates are sent per project.
- **Limits:** a cap on watched projects and on memory per project, with the least recently used project paused first.
- **Workspace view:** a summary endpoint (open incidents, failed and skipped-step runs, last event time per project) feeds the switcher's attention markers and a workspace page. The assistant gets a read-only tool over the same summary.
- **Done when:** two projects ingest at the same time, two people on different projects see only their own data, and pausing one does not affect the other.

### 14. Organizations

- **Approach:** an `organizations` table and organization membership with an organization-admin role. Projects already carry `organization_id = "default"`, so no data moves. Every query for shared records filters by organization as well as project.
- **Done when:** an organization admin can manage only their organization's projects and people, and tests check isolation across APIs, live updates, chat and stored records.

### 15. PostgreSQL and more than one server

- **Approach:** after item 5, run the same migrations against managed PostgreSQL for `app.db`'s contents. Per-project `store.db` stays with the worker that owns the project, through a lease, until high-volume storage is measured.
- **Running several servers:** needs shared sessions (item 6), per-project pipelines with leases (item 13), and live updates that reach the right server. Docker Compose remains the single-host option. For several servers, use a managed container platform such as ECS on AWS.
- **Done when:** a rehearsed migration from SQLite passes count and relationship checks, and a restore and rollback have been run.

### 16. Platform safeguards

- **Secrets:** move tokens, model provider keys and repository credentials out of `.env` into a secrets manager (AWS Secrets Manager or SSM on AWS) when hosting.
- **Code actions:** applying a fix runs project tests and can push with the operator's GitHub account. Run tests in a separate container with no network by default, limit push rights to fix branches, and record every push in the audit log.
- **Model data:** document what log content goes to model providers. Make sure redaction runs before every model call and that the budget is shared when there are several workers.
- **Atandra's own telemetry:** structured logs, metrics and traces through OpenTelemetry, with alerts on ingestion lag, approval failures and gateway errors.

## Delivery stages

| Stage | Work | Release check |
|---|---|---|
| 1. Quick wins | Items 1, 2, 3, 4 | CI is green; a Member sees no server paths; two tabs on different projects cannot mix data. |
| 2. Foundation | Items 5, 6 | An upgraded install keeps every user, project and approval; sessions survive a gateway restart; revoking a user ends their access within a minute. |
| 3. Durable work | Items 7, 8, 9 | Incident links, handoff reports and conversations survive restarts and are shared within a project. |
| 4. Ownership | Items 10, 11 | New incidents reach the responsible team; fixes use the right repository per source. |
| 5. Scale the engine | Items 12, 13 | Several projects and mixed sources run together without affecting each other. |
| 6. Hosting | Items 14, 15, 16 | Organization isolation is tested; failover and restore are rehearsed. |

## Technology choices

| Layer | Today | Direction | Alternatives |
|---|---|---|---|
| Web UI | React 19, TypeScript, Vite, served by Nginx | Keep. | A full-stack framework only if server rendering becomes a real need. |
| Web edge | Nginx in Compose | Keep for one host; a managed HTTPS load balancer when hosted. | Any reverse proxy that keeps streaming and cookies working. |
| Gateway | Node 24, CopilotKit Runtime 1.91, sessions in memory | Keep. Move sessions to the database (item 6). | Folding the gateway into Python only if running two runtimes costs more than CopilotKit saves. |
| Agent protocol | AG-UI between the runtime and Python | Keep as the boundary. | Direct browser-to-agent only in development. |
| API and domain | Python 3.12, FastAPI, Uvicorn, one worker | Keep Python as the owner of analysis and rules. | Rewriting the engine adds risk without fixing the scale limits. |
| Shared records | SQLite: `access.db`, `operations.db` | One `app.db` with migrations (item 5), then PostgreSQL when hosting (item 15). | MySQL is a reasonable relational alternative. A document database does not fit the relationships between users, projects, teams and incidents. |
| Per-project data | SQLite `store.db` per project | Keep until volume is measured. | ClickHouse or a warehouse for large analytical scans; never for users or assignments. |
| Background work | In-process | An outbox and worker for notifications (item 10); a queue such as SQS when ingestion is split out. | Kafka only when replayable high-volume streams justify running it. |
| Sign-in | Email and password, roles, project access, teams | Keep for local installs; add an OIDC provider (for example Microsoft Entra ID) for hosted staff use. Atandra keeps roles and project access. | Any OIDC provider. |
| Deployment | Docker Compose on one host | Keep for one host; a managed container platform for failover. | Kubernetes only when the team and the workload need it. |

## Data model

Built today (SQLite):

| Table | Holds |
|---|---|
| `projects` | ID (stable, also the data folder name), name, `organization_id` (always `default` for now), created time |
| `project_sources` | project, kind (`file` or `connector`), source reference, connector services, order |
| `project_repos` | project, repository, whether it is used for fixes |
| `approvals` | operation, parameters, preview, project, status, expiry, decision, `requested_by`, `decided_by`, result |
| `incident_assignments` | project, incident ID, opened time, assignee (user or team), who changed it, when |
| `users`, `user_projects`, `teams`, `team_members` | accounts, roles, project access, teams (in `access.db`) |
| `incident_archive` (per project) | incidents keyed `INC-n@opened_at`, cause, outcome, fix snapshot |

Planned: `schema_migrations`, `sessions`, `incidents` (per project, durable IDs), `assignment_events`, `project_teams`, `report_items`, `chat_threads`, `chat_messages`, `notification_outbox`, `organizations`, `organization_members`.

Raw log lines are not copied into these tables. Retention, encryption and deletion should be decided per data type before hosting.

## Decisions needed

1. **Hosting:** will Atandra stay on one server, or be hosted with failover? This decides when items 6 and 15 are needed and whether AWS is the target.
2. **Companies:** will one install serve more than one company? If not, item 14 waits.
3. **Incident IDs:** is a short hash such as `INC-7K2Q` acceptable in place of `INC-3`? Item 7 depends on it.
4. **Opening a project:** keep the approval step for every switch, or let administrators switch without review once a project's sources were approved?
5. **Notifications:** email, Slack or Teams first?
6. **Raw logs:** must Atandra keep raw logs, or only derived events, evidence and incident summaries?
7. **Model providers:** which providers may receive log content, and is redaction before every call required?

## References

- [SQLite: Appropriate Uses For SQLite](https://www.sqlite.org/whentouse.html)
- [PostgreSQL: Concurrency Control](https://www.postgresql.org/docs/current/mvcc.html)
- [PostgreSQL: Row Security Policies](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)
- [Docker: Use Compose in production](https://docs.docker.com/compose/how-tos/production/)
- [AWS Prescriptive Guidance: Amazon SQS](https://docs.aws.amazon.com/prescriptive-guidance/latest/modernization-integrating-microservices/sqs.html)
- [OpenTelemetry Collector architecture](https://opentelemetry.io/docs/collector/architecture/)
