# How Atandra works

Atandra helps an engineer move from a log line to the run it belongs to, the incident it may explain, and the person responsible for following up. A run is one request or job. An incident groups related signals so the team can investigate them together.

## What people do

1. **Start watching a source.** An Admin selects a configured log file or connector and approves the request. Atandra starts reading from that source.
2. **Follow a run or incident.** The dashboard shows recent events, runs, and incidents. Open one to see evidence, timing, and which steps ran or were skipped.
3. **Assign an owner.** An Admin can assign or reassign an incident to an active user or team, or clear the assignment. A team needs at least one active member with project access. Joining a team leaves a user’s project permissions unchanged.
4. **Investigate and review.** The chat interface is designed to explain evidence and request actions. Sensitive actions such as applying a fix go through a server-side approval. The [roadmap](architecture-overview-and-roadmap.md#production-gaps-found-in-the-code) tracks the current signed-in chat bug.

Admins add accounts directly with a temporary password and choose which projects a Member can read. New users change their password on first sign-in. The current deployment has one active project per Python process.

## How the pieces connect

```mermaid
flowchart LR
    Browser[React dashboard] --> Gateway[Node gateway]
    Gateway --> API[Python API and AG-UI]
    Source[Log file or connector] --> Engine[Atandra pipeline]
    API --> Engine
    API --> State[(SQLite and local files)]
    Engine --> State
```

| Part | What it owns |
|---|---|
| [React dashboard](../frontend/src) | Screens for runs, logs, incidents, users, and reviews. It uses HTTP for data and actions, plus server-sent events for live dashboard updates. |
| [Node gateway](../gateway/server.ts) | Browser sessions and requests to Python. It runs CopilotKit and forwards chat to the Python AG-UI endpoint, which streams messages and tool events back to the custom chat UI. |
| [Python API](../atandra/agui.py) | Sign-in checks, project permissions, dashboard queries, and actions. Python enforces access even when a browser control is hidden. |
| [Atandra pipeline](../atandra/pipeline.py) | Reads and normalizes logs, redacts sensitive fields, links events into runs, and detects signals that may form incidents. Core analysis works without a model provider. |

## Where the data lives

| Store | Contents |
|---|---|
| `access.db` | Users, password hashes, project grants, and teams |
| Per-project `store.db` | Derived data such as log templates, counts, duration samples, and incident history |
| `operations.db` | Approval records and current incident assignments |
| Memory | Recent events, live engine state, and gateway login sessions |

Original log files stay at their configured source. Current assignments appear on incident details. Assignment history, notifications, and escalation are future work. See [deployment](deploy.md) for the disk locations and the [architecture roadmap](architecture-overview-and-roadmap.md) for the production design.
