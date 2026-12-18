# User sign-in and project access

This document describes the user, project access, and incident assignment flow currently implemented in Aegis. Automated team notifications and handoff workflows, invitations, and Microsoft sign-in are not implemented yet.

## Why this model

The first version keeps access understandable for a small staff group: an administrator creates accounts directly, and each account is either an **Admin** or a **Member**. Existing project identifiers are the access boundary. This avoids introducing a separate workspace or team hierarchy before the product needs one, while leaving room to add one later.

Authentication data lives in a separate shared SQLite database. Existing project analysis data and operations storage continue to use their existing databases. This keeps sign-in changes from restructuring the incident and project data already collected by Aegis.

## User flow

1. **First start:** when authentication is enabled and no Admin exists, Aegis creates the initial Admin from `AEGIS_INITIAL_ADMIN_EMAIL` and `AEGIS_INITIAL_ADMIN_PASSWORD`. The account is marked to require a password change. The local launcher saves generated initial credentials in `.env`; the server launcher writes them to `private/deploy/login.txt`. These settings bootstrap only the first Admin. Editing them later does not change an account already stored in the database.
2. **Admin adds staff:** an Admin opens Users and enters a name, email, temporary password, role, and (for Members) project access. There is no invite email or self-registration; the Admin gives the temporary password to the user. The new account must change that password at first sign-in.
3. **User signs in:** the React app checks whether authentication is enabled and whether the browser has a valid session. The user enters email and password. On success, the gateway sets a session cookie. If the account requires a password change, the app shows that step before opening the dashboard.
4. **Admin maintains access:** an Admin can change a user's role, project grants, active status, or temporary password. A password reset requires the user to choose a new password. Deactivated users are rejected on subsequent backend identity checks. An Admin account cannot be deactivated or demoted if it is the last active Admin.
5. **User signs out:** the browser posts to logout; the gateway removes the session and expires its cookie.

## Roles and access

| Role | Current access |
| --- | --- |
| Admin | All projects, user administration, and the existing administrative actions, approvals, audit, and configuration endpoints. |
| Member | Read access to explicitly assigned projects. Write/action endpoints and administrative data such as audit and ports are restricted. The UI also hides administrative source, repository, and provider details. |

Project assignments are grants to existing project IDs, not team membership. Admins can create teams from active users in the Users screen. Teams are assignment groups, not permission roles: a team does not grant project access to its members. An Admin can assign an incident to an active user with access to that project or to a team with at least one active member who has project access. Assignment is currently managed by Admins from the incident detail page.

Assignments are stored in `operations.db` and keyed by project, incident ID, and observed timestamp. The timestamp prevents an incident ID reused by a later run from inheriting an older assignment. Clearing the selection removes the assignment. This is assignment tracking only; it does not send alerts or transfer an on-call process.

## How a request reaches the backend

```mermaid
sequenceDiagram
    participant Browser
    participant React as React app
    participant Gateway as Node gateway
    participant API as Python FastAPI
    participant DB as access.db / Aegis data
    Browser->>React: Open app; check sign-in status
    React->>Gateway: /api/auth/status, /api/auth/me
    Browser->>Gateway: Email + password at /api/auth/login
    Gateway->>API: /internal/auth/login (service credential)
    API->>DB: Verify password hash and active account
    Gateway-->>Browser: HttpOnly session cookie
    Browser->>Gateway: App request with session cookie
    Gateway->>API: Operator credential + signed user identity
    API->>DB: Reload account; check role and project grant
    API->>DB: Read existing project/incident data
    API-->>Browser: Authorized response through gateway
```

The browser receives a session cookie, not the Python operator credential or gateway service credential. The gateway keeps sessions in memory for up to 12 hours, uses `HttpOnly` and `SameSite=Strict` cookie attributes, and sets `Secure` for HTTPS requests. Sessions are lost when the gateway restarts. Login failures are rate-limited per address and email.

For application requests, the gateway verifies the browser session and signs the user ID with HMAC-SHA256 before forwarding it to Python. Python validates the signature, reloads the active account from the access database, and checks access in backend dependencies. The browser UI helps present the right screens, but backend checks enforce permissions. Project checks apply to API reads and live event streams; records outside a Member's grants are returned as not found.

The Python service currently has one active project per process. A Member's grant controls whether they may access that active project; it does not give each user an independent project selection. Audit and approval data use existing shared storage, so those endpoints remain Admin-only.

## Storage and password handling

- `UserAccess` creates `access.db` under `AEGIS_DATA_DIR` by default; `AEGIS_ACCESS_DB` can override its path.
- The `users` table stores account ID, unique case-insensitive email, display name, password hash, role, active flag, first-login password-change flag, and creation time.
- `user_projects` maps user IDs to project IDs. Project analysis databases and existing operations/approval records are not moved into this database.
- Passwords are not encrypted for later decryption. Aegis stores PBKDF2-HMAC-SHA256 hashes with a random salt and 310,000 iterations, and compares hashes during login. Passwords must be at least 8 characters.

## Code paths

- `frontend/src/auth.tsx` implements the sign-in boundary, forced password-change screen, and Admin Users page. `frontend/src/main.tsx` places the app behind that boundary and controls Admin navigation.
- `gateway/server.ts` implements browser-facing auth routes, session cookies, login throttling, and signed identity forwarding.
- `aegis/agui.py` provides internal auth routes and checks identity, role, and project access on Python API and AG-UI requests.
- `aegis/user_access.py` owns the SQLite account store, password hashing, initial Admin bootstrap, and project grants.
- `aegis/user_access.py` also stores team names and memberships. `aegis/agent_actions.py` stores incident assignments in the existing operations database.
- `scripts/stack.py` provisions initial local/server credentials when needed.

## Current scope and next extension

Accounts are added directly by an Admin. The current UI can add users, change roles, grant projects, deactivate/reactivate users, set temporary passwords, and manage teams. It does not provide email editing, invitations, self-service password recovery, or Microsoft/OIDC login.

Assignment to a person or team is available on incident detail pages for Admins. Automated notifications, acknowledgement, escalation, and status transitions are still future work. A separate workspace layer can be considered later if projects need a parent grouping; it is not required for the current sign-in, project-grant, and assignment flow.
