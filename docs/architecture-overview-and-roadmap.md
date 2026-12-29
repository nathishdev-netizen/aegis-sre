# Atandra architecture overview and roadmap

**Purpose:** explain how Atandra is built today, what a production-ready version should look like, why each technology fits, and which alternatives make sense in different situations.

**Status:** the “Today” column describes this repository. The “Recommended direction” and roadmap are proposals, not claims that those changes have already been built. Reviewed 19 December 2026.

## In one minute

Atandra reads configured log sources, turns their contents into structured events, detects unusual behavior, and presents incidents and investigation tools in a web app. The current hosted stack is React in the browser, Nginx for static files and proxying, a Node gateway for browser sessions and CopilotKit Runtime, and a Python service for Atandra analysis and APIs.

The current deployment is a **single-host, local-first system**. SQLite databases and files hold state on local disk or a persistent Docker volume. The app does not currently use PostgreSQL or a cloud database. It has one Python worker and one active project context per process. This is suitable for development and a small installation; it needs more shared state and isolation before scaling to multiple application instances or customers.

**Recommended first release.** Serve one internal organization. Keep React, Node/CopilotKit, and the Python engine. Fix signed-in chat, make project scope explicit, and give incidents durable IDs before migrating shared records to managed PostgreSQL. Keep SQLite for local use. Treat support for multiple customer organizations and availability across hosts as separate release milestones.

## Current request and data flow

```mermaid
flowchart LR
    U[Browser] --> WEB[Nginx: React app]
    WEB --> GW[Node gateway: session and CopilotKit Runtime]
    GW --> API[Python FastAPI and AG-UI]
    API --> ENG[Atandra engine]
    ENG --> SRC[Configured log files or connectors]
    ENG --> DB[(SQLite databases and state files)]
    API --> MODEL[Optional model providers]
```

The CopilotKit chat flow goes through the Node Runtime to Atandra’s Python AG-UI endpoint. The React app uses CopilotKit’s headless APIs and Atandra’s custom chat and agent behavior. Dashboard data and incident assignment also use Atandra HTTP APIs; the chat framework does not replace those APIs or the analysis engine.

## Production gaps found in the code

These findings come from static inspection. The release gates below describe the runtime checks needed to close them.

| Priority | What exists today | Required change |
|---|---|---|
| Blocker · Signed-in chat | The AG-UI handler calls `access(request)` without retaining the returned user. When authentication is enabled, a nonempty chat run reads the undefined `user` variable and reaches the generic run error. [AG-UI handler](../atandra/agui.py#L380) | Retain the authenticated actor and use it for role checks. Verify Admin and Member behavior through the actual CopilotKit gateway. |
| Blocker · Project isolation | Access checks use the engine’s shared active project. Assignment handlers read it separately from authorization. The engine has one active pipeline, and the operations worker locks its state directory. [Project access](../atandra/agui.py#L151), [assignment handlers](../atandra/agui.py#L302), [engine state](../atandra/server.py#L194), [worker lock](../atandra/agent_actions.py#L103) | Resolve and authorize an explicit project ID for each request, stream, agent run, and job. Carry that context through execution and storage. Verify isolation before running additional replicas. |
| High · Incident ownership | Assignment rows persist, but the API only resolves incidents from the latest 20 live rows. The assignment key combines project, short incident ID, and observed timestamp. [Assignment storage](../atandra/agent_actions.py#L491), [live incident lookup](../atandra/agent_actions.py#L913) | Persist incidents with stable IDs. Record assignment, reassignment, and clearing as history. During migration, reconcile legacy records and report assignments that cannot be matched unambiguously. |
| High · Sessions and approvals | Gateway sessions, login throttling, and the CopilotKit runner are in memory. Approval records are tied to a worker boot, and startup marks pending and executing approvals as stale or interrupted. [Gateway state](../gateway/server.ts#L36), [approval startup handling](../atandra/agent_actions.py#L109) | Give hosted sessions a shared, revocable store. Define how open streams respond to revocation. Record requester and reviewer identities and reconcile interrupted actions before allowing retries. |
| High · Ingestion recovery | The file collector tracks its offset and inode in memory. Detection also uses in-process pipeline state. [File collector](../atandra/l1_ingestion/file_collector.py#L55), [project pipeline](../atandra/pipeline.py#L32) | Persist source checkpoints and define how detector state is rebuilt. Prove that restart and replay preserve progress and avoid duplicate incident effects before distributing ingestion. |

## Technology choices

| Layer | What it does | In the repository today | Recommended direction | Why this choice | Alternatives and when they fit |
|---|---|---|---|---|---|
| Web UI | Shows incidents, evidence, project views, admin screens, and chat | React 19, TypeScript, Vite; static assets served by Nginx | Keep React and TypeScript; serve static assets behind the production HTTPS proxy/CDN | The UI is already established and does not need a rewrite to become production-capable | Next.js or another full-stack framework only if server-rendering, SEO, or a unified web deployment becomes a concrete need |
| Web edge | Serves the UI and forwards same-origin API and streaming requests | Nginx in the Compose stack | Keep Nginx for a single host; use a managed HTTPS load balancer and CDN when hosted on AWS | The current same-origin setup simplifies cookies and keeps internal services private | Cloudflare, an AWS load balancer, or another reverse proxy can fill this role; preserve streaming and session cookies |
| Browser gateway | Handles browser sessions, API proxying, and CopilotKit Runtime | Node.js 24; `gateway/server.ts`; session and login-throttle state are in memory | Keep it initially. Before multiple replicas, move session/revocation state to a shared service or use a deliberate stateless session design | CopilotKit Runtime is already integrated here, and this keeps browser credentials out of Python and the browser bundle | Move gateway responsibilities into Python only if the operational cost of a second runtime outweighs the CopilotKit integration benefit |
| Agent protocol | Streams user/agent messages, tool activity, and state | CopilotKit Runtime in Node connects to Python through AG-UI | Keep AG-UI as the boundary between the chat UI/runtime and Atandra’s Python agent | It allows the UI and agent implementation to evolve separately while keeping Atandra domain logic in Python | Direct browser-to-agent connections can be useful in development; avoid exposing service credentials or filesystem access to the browser |
| API and domain logic | Enforces access and runs Atandra analysis and operations | Python 3.12 image, FastAPI/Uvicorn, Atandra modules | Keep Python as the owner of analysis, incident, and operational rules. Define stable, versioned API contracts | Atandra’s engine and ingestion logic are already Python; a rewrite would add risk without fixing the main scale limits | A single-language backend is possible later, but would require reimplementing or wrapping the Python engine |
| Ingestion | Reads log sources and turns them into events | Direct file/provider connectors and in-process polling; source paths are configured for each deployment | Keep local file ingestion for local mode. For hosted ingestion, introduce explicit source adapters and separate workers; add OTLP/Collector support where customers use OpenTelemetry | Separating source reading from web requests lets ingestion retry and scale without tying up the dashboard | Fluent Bit, Vector, or OpenTelemetry Collector may fit particular source ecosystems; each still needs a supported Atandra adapter and data contract |
| Analysis engine | Normalizes/redacts events, links runs, detects signals, and forms incidents | Atandra L1–L8 Python pipeline with in-memory working state and a project-bound pipeline | Preserve the pipeline/domain modules; move long-lived checkpoints and multi-project coordination out of process before running multiple workers | This keeps the product’s existing analysis behavior while making runtime state replaceable | Replacing the engine with a commercial observability backend would change the product rather than merely modernize its hosting |
| Transactional database | Stores users, projects, grants, assignments, approvals, configuration, and audit | Separate SQLite files: `access.db`, per-project `store.db`, `operations.db`; some state is JSON or in memory | Use managed PostgreSQL as the production system of record for shared users, organizations/projects, grants, incident workflow, assignments, approvals, and audit. Keep SQLite for local/offline mode where useful | These records relate to each other and need consistent concurrent updates. PostgreSQL provides multi-session transaction and concurrency controls | MySQL is a reasonable relational alternative. SQLite remains excellent for device-local/single-process workloads, but has one writer at a time per database file. See [SQLite guidance](https://www.sqlite.org/whentouse.html) and [PostgreSQL concurrency control](https://www.postgresql.org/docs/current/mvcc.html) |
| High-volume analytics | Searches large volumes of time-indexed event data | Project SQLite stores derived templates, counts, durations, suppressions, and incident history; raw input generally stays at the source | Start with PostgreSQL for product metadata and moderate derived data. Benchmark real workload before selecting a separate analytical database | Avoid running multiple databases before query volume proves a need | ClickHouse or a cloud data warehouse can be added for high-volume analytical scans; they should not own transactional user and assignment records |
| Raw/archive storage | Retains original files or evidence when required | Sources remain external; Docker inputs are mounted read-only; not all raw logs are copied into Atandra | Retain only what product and customer policies require. If Atandra must retain raw archives, use encrypted object storage with tenant separation and lifecycle deletion | Raw logs can contain personal or secret data and grow much faster than structured incident records | S3 is a natural fit on AWS; Azure Blob or another object store is equivalent. Do not treat object storage as a relational database |
| Background work | Retries and buffers ingestion and notifications | No durable shared queue in the hosted path; work is primarily handled in the Python process | Add a durable queue when ingestion or notifications need independent retries and scaling. On AWS, begin with SQS | Queues decouple producers and consumers and absorb bursts. AWS recommends SQS for components with different availability needs; see [SQS guidance](https://docs.aws.amazon.com/prescriptive-guidance/latest/modernization-integrating-microservices/sqs.html) | Kafka/MSK is appropriate when replayable high-throughput streams, ordering, or many independent consumers justify its operations. Do not introduce it just for fashion |
| Authentication | Proves who signed in and maps them to Atandra permissions | Email/password bootstrap, Admin/Member roles, project grants, gateway cookie, signed user identity to Python | For hosted staff use, integrate an OIDC identity provider such as Microsoft Entra ID; keep Atandra roles and project grants in its own database. Use shared/revocable sessions before horizontal scaling | The identity provider owns sign-in and MFA; Atandra owns application-specific access | Other OIDC providers work. Self-managed passwords remain suitable for local/offline installations |
| Authorization | Controls which actions and project data are available | Python checks identity, role, and project grants; assignment teams are separate from project grants | Put `organization_id` and `project_id` on all tenant-owned records and enforce authorization in every backend path. Consider PostgreSQL row-level security as defense in depth | It makes the customer/project boundary explicit in code and data | Separate database per customer gives stronger isolation but adds cost and migrations. PostgreSQL RLS can help, but is not a replacement for application checks; see [PostgreSQL row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html) |
| Cache/session store | Shares short-lived state between app instances | Gateway sessions and login attempt counters are in process memory | Add Redis only when multiple instances require shared session, cache, or publish/subscribe state | A dedicated cache is useful for ephemeral shared data, not the authoritative user or incident database | PostgreSQL can hold sessions at small scale; signed cookies can avoid a session lookup but need a revocation strategy |
| Deployment | Builds and runs the web, gateway, and Python services | Docker Compose on one host; named volume stores Atandra data | Keep Compose for local and small single-host setups. If production needs host failover or independent scaling, use ECS/Fargate or another managed container platform | The current Compose setup is simple and can run production on one server; high availability requires more than a Compose file | Kubernetes/EKS only when team skills and orchestration needs justify its additional operational burden. Docker documents Compose for single-server production use [here](https://docs.docker.com/compose/how-tos/production/) |
| Observability | Shows whether Atandra itself is healthy and where requests fail | Health endpoints, service logs, application-level Atandra metrics; no complete distributed tracing pipeline is evident in the stack config | Add structured service logs, metrics, traces, dashboards, alerting, and tested SLOs. OpenTelemetry Collector can receive, process, and export Atandra service telemetry | Operators need visibility into the Atandra platform separately from the customer logs Atandra analyzes | A hosted observability platform or self-managed Prometheus/Grafana stack can receive OTel data; the [Collector](https://opentelemetry.io/docs/collector/architecture/) supports configurable pipelines |
| Schema evolution | Changes database structure safely between versions | SQLite tables are created/upgraded in application code across modules; no shared production migration system is present | Introduce versioned migrations before PostgreSQL rollout, plus a repeatable SQLite-to-PostgreSQL import and rollback plan | Schema changes need to be auditable, deployable, and recoverable across environments | Alembic is a natural Python option if SQLAlchemy is adopted; SQL migrations can also be managed directly with another migration tool |

## Recommended hosted architecture

The diagram shows the later hosted topology. The first internal release can run on one host. Add the queue, separate workers, and a dedicated cache when load or availability requirements justify them.

```mermaid
flowchart TB
    U[User browser] --> EDGE[HTTPS edge / CDN]
    EDGE --> WEB[React app]
    WEB --> GW[Node gateway: sessions, API proxy, CopilotKit Runtime]
    GW --> API[Python API: identity context and domain rules]
    API --> PG[(Managed PostgreSQL)]
    API --> AGENT[Atandra analysis and incident services]
    AGENT --> PG
    SRC[Files, connectors, OTLP] --> ADAPTER[Source adapters / optional OTel Collector]
    ADAPTER --> Q[Durable queue when needed]
    Q --> WORKER[Python ingestion workers]
    WORKER --> PG
    WORKER -. optional raw archive .-> OBJ[(Encrypted object storage)]
    API --> LLM[Approved model providers]
    GW --> CACHE[(Shared sessions/cache only if needed)]
    API --> OBS[OpenTelemetry / logs / metrics / traces]
    GW --> OBS
    WORKER --> OBS
```

The API remains the policy enforcement point: the browser can hide controls, but every data read and write is authorized on the server. The gateway forwards verified identity; Python checks the account, role, and project access. The database stores the durable application records. The queue is for asynchronous work, not a replacement for the database. Object storage is only for explicitly retained files or archives.

## Data model to design before migration

This is a domain outline, not a final SQL schema. The IDs and relationships should be settled before moving data.

| Entity | Important fields/relationships | Purpose |
|---|---|---|
| Organization | `id`, `name`, `created_at` | Customer or company boundary if Atandra will serve multiple organizations |
| Project | `id`, `organization_id`, `name`, `created_at` | Boundary for sources, incidents, grants, and project settings |
| User | `id`, identity-provider issuer and subject, email, display name, active status | Atandra user linked to a stable OIDC identity, with email used as profile data |
| Role / project grant | `user_id`, `project_id`, role, granted by, timestamps | Authorization within a project; avoid treating a team label as a permission |
| Team / membership | `team_id`, `organization_id`, name; membership links to users | Routing and incident assignment group |
| Source | `id`, `project_id`, source type, external reference, status, retention settings | Configured log/telemetry input without putting provider secrets in ordinary rows |
| Incident | `id`, `project_id`, source/run identity, severity, status, opened/resolved times, evidence reference | Durable incident record independent of one process’s memory |
| Assignment event | `incident_id`, target user or team, actor, timestamp, previous target, reason | Preserves reassignment history and supports notification/escalation later |
| Approval | `id`, `project_id`, operation, requester, reviewer, decision, expiry, result reference | Reviewed actions and their outcomes |
| Audit event | `id`, organization/project, actor, action, target, timestamp, safe metadata | Security and operational accountability; append-only behavior is preferred |
| Ingestion checkpoint | `source_id`, cursor/offset, worker lease, updated time | Lets a worker resume without reprocessing or losing data |

Raw log payloads should not be added to these tables by default. Keep a retention policy, encryption, redaction rules, and deletion behavior explicit for every data type.

## How to build it in stages

| Stage | Build | Release gate |
|---|---|---|
| 1. Verify the existing app | Fix signed-in chat. Exercise roles through the browser and gateway. Inventory SQLite files, JSON state, and external data sources. Establish acceptable recovery time and data loss for the internal release. | Admin and Member chat complete through CopilotKit. A Member can read an authorized project and is denied administrative actions. A backup restores on a clean host within the agreed recovery targets. |
| 2. Establish project scope | Assign stable project and source IDs. Bind HTTP requests, SSE streams, chat runs, and jobs to a server-authorized project context. Scope stored records and approvals to that same context. | Two users can use different projects concurrently. Cross-project reads and writes are denied, and switching projects in one browser leaves the other user’s work intact. |
| 3. Persist incidents and ownership | Give each incident a durable ID. Store current ownership and assignment history with the actor and timestamp. Validate eligible assignees against project access and mark assignments that need reassignment when their target becomes ineligible. | An incident and its assignee can be read after a restart and after leaving the latest incident view. Assignment, reassignment, and clearing each leave a history entry. |
| 4. Rehearse and cut over PostgreSQL | Introduce versioned migrations and import shared users, grants, teams, incidents, assignments, approvals, audit records, and configuration. Reconcile legacy project and incident references. Rehearse both restore and cutover rollback, including how writes after cutover will be handled. | Compare source and destination counts and verify relationships and representative records. Report unmatched legacy assignments and resolve or explicitly accept them before cutover. Restore the migrated database and verify that users can see their projects and incidents. |
| 5. Cut over hosted identity and sessions | Connect the chosen OIDC provider, bind accounts to stable provider identities, and keep project grants in Atandra. Store hosted sessions centrally and define revocation for active streams. Audit permission changes and approval decisions. | Sign-in, logout, deactivation, and grant changes work through the hosted gateway. A revoked account loses access on new requests and existing streams within the agreed time. |
| 6. Add handoff delivery and scale ingestion | Add acknowledgement and notifications on top of assignment history. Measure ingestion lag and dashboard stream load. Add durable checkpoints and introduce a queue and separate workers when the measurements justify them. Monitor retries, backlog, and delivery failures. | Replaying a batch after a crash preserves source progress and produces no duplicate incident effects. Verify file rotation, duplicate or out-of-order deliveries, and notification retries. [AWS SQS standard queue behavior](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/standard-queues.html) |

Before accepting multiple customer organizations, verify tenant isolation across APIs, streams, jobs, and stored records. Before promising availability across hosts, exercise failover and rollback against the agreed recovery targets.

## Key recommendations and non-goals

- **Choose PostgreSQL for shared production transactions.** Keep SQLite as a useful local/offline option; don’t force one database to serve every deployment mode before the migration path is designed.
- **Do not adopt NoSQL as the general application database.** User/project/team/incident relationships and transactional workflow fit relational storage. Add a specialized store only for a demonstrated need such as high-volume analytical scans, full-text search, or cache/session throughput.
- **Do not start with Kafka or Kubernetes by default.** A managed queue and managed container service are simpler starting points if hosted scale requires them. Add heavier infrastructure only against measured requirements.
- **Do not store all raw logs indefinitely.** Decide which evidence must be retained, where it lives, how it is encrypted and redacted, and when it is deleted.
- **Do not treat assignment teams as access groups.** Membership can route work; project grants determine who may read the project.
- **Do not call the current Compose stack highly available.** It is a valid single-host deployment with persistent local state. Host failure, restore time, and redundancy need separate provisions.

## Decisions needed before implementation

1. The roadmap assumes one internal organization for the first release. Confirm customer isolation requirements before committing to a shared hosted deployment.
2. Is AWS the intended long-term hosting provider? Repository deployment docs currently describe EC2/Compose, but this document does not assume that is a final cloud decision.
3. Must Atandra retain raw logs, or should it retain only derived events, evidence, and incident summaries?
4. Is Microsoft Entra ID the required login provider, or should any OIDC-compatible provider be supported?
5. What are the expected source count, event rate, retention period, and recovery targets? These determine whether PostgreSQL is sufficient for analytics and when queues or a columnar store are justified.

## Primary references

- [SQLite: Appropriate Uses For SQLite](https://www.sqlite.org/whentouse.html)
- [PostgreSQL: Concurrency Control](https://www.postgresql.org/docs/current/mvcc.html)
- [PostgreSQL: Row Security Policies](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)
- [Docker: Use Compose in production](https://docs.docker.com/compose/how-tos/production/)
- [AWS Prescriptive Guidance: Amazon SQS](https://docs.aws.amazon.com/prescriptive-guidance/latest/modernization-integrating-microservices/sqs.html)
- [Amazon RDS: Multi-AZ DB instances](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Concepts.MultiAZSingleStandby.html)
- [OpenTelemetry Collector architecture](https://opentelemetry.io/docs/collector/architecture/)
