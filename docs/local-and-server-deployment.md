# Aegis local and server deployment guide

## Start with one command

### Local development

Install Python 3.10+ and Node.js 24+ once, then from the repository root run:

```sh
python3 scripts/stack.py local
```

This creates `.venv` if needed, repairs missing `pip`, installs missing dependencies, creates `.env` if
absent, fills missing tokens, and starts Python, the Node gateway, and React in one terminal. Existing
credentials and source settings are preserved. It waits for each service to respond before starting
the next one, and reports failures without killing other running apps. Open **http://127.0.0.1:5173**.
**Ctrl-C stops all three services**, including child processes. Stop the older three-terminal stack
before using this launcher; it will refuse to use occupied ports.

Startup checks the authenticated health endpoint. A saved connector may take longer to restore its
history; dashboard state can temporarily report busy while that happens. The gateway and React
still start, and the UI retries automatically as restoration finishes.

Setup includes the existing `requirements.txt` packages so recent-run model chat works when a
provider key is configured, as well as the `.[agent]` dependencies for FastAPI and AG-UI.

After pulling dependency changes, reinstall explicitly:

```sh
python3 scripts/stack.py setup
python3 scripts/stack.py local
```

All local settings live in the root `.env`. Missing source configuration defaults to the Shipyard
sample. To read your logs, set `AEGIS_AGENT_SOURCES` to a JSON map of IDs to existing local file paths,
restart, and select/approve the source in the UI. Missing local storage configuration defaults to
`private/stack-data`. Optional ports are `AEGIS_AGENT_PORT=8601`, `AEGIS_GATEWAY_PORT=8200`, and
`AEGIS_FRONTEND_PORT=5173`. You do not need to activate `.venv` yourself when using the launcher.

### Server or EC2: Docker Compose

Install Docker Engine with the Compose v2 plugin and Python 3.10+ on the server once. Node and the
Python application dependencies are installed in the images. From a checkout of this repository:

```sh
python3 scripts/stack.py server
```

This prepares the root `.env`, builds the images, and starts the stack in the background using
[`compose.yaml`](../compose.yaml). Services restart automatically unless stopped. It generates a
web username/password if absent and saves them in **`private/deploy/login.txt`**, readable only by
the current account. Read that file locally to sign in; Aegis tokens remain inside the servers.

The default URL is **http://127.0.0.1:8080** on the server. From a laptop, use an SSH tunnel:

```sh
ssh -N -L 8080:127.0.0.1:8080 your-user@your-server
```

Then open **http://127.0.0.1:8080** on your laptop and use the generated login. For a public domain,
put an HTTPS reverse proxy on the host in front of `http://127.0.0.1:8080`; preserve the Host header,
disable response buffering, and allow long streaming requests. Users open your HTTPS domain.
Keep the default loopback binding for 8080; expose HTTPS through the outer proxy. DNS and HTTPS
certificates depend on your domain and must be configured separately.

The Compose request path is **browser → Nginx (React files, login and `/api`) → Node gateway → Python**.
React calls relative `/api` routes, so no frontend model key, service URL, or token is needed. Nginx
injects the operator credential after checking the web login. Python and gateway have no published
host ports. Compose sets `AEGIS_AGENT_URL=http://agent:8601` and `AEGIS_GATEWAY_HOST=0.0.0.0`
inside its private network. Do not put those container settings in your local `.env`.

| What | Where it lives |
|---|---|
| Tokens, provider keys, model routing, web login | Root `.env` on the server; never included in image builds |
| Built React assets | Nginx image, built from `frontend/` |
| Engine state, review ledger, audit, managed repository clones | Persistent Docker volume `atandra_aegis-data` |
| Your input files or read-only repositories | Host `private/docker-input/`, mounted as `/input` in Python |
| Frontend URL | `http://127.0.0.1:8080` via SSH, or your HTTPS domain via the outer proxy |

Local filesystem paths cannot be used directly inside a container. For example, put `service.log`
in `private/docker-input/` and set this in the server's root `.env`:

```dotenv
AEGIS_DOCKER_SOURCES='{"my-service":"/input/service.log"}'
AEGIS_DOCKER_REPOS='{"my-project":"/input/my-repository"}'
```

The default Docker source is the bundled Shipyard log. Configure Docker sources separately from
`AEGIS_AGENT_SOURCES` so local absolute paths are preserved. The `/input` mount is read-only:
reading/analysis works there, but applying a fix requires a writable repository (for example, a
managed Git clone in the persistent volume). Host-port discovery sees containers, not your laptop's
processes. Model provider keys remain optional for basic log processing.

From the repository root, common server commands are:

```sh
docker compose ps                 # status and health
docker compose logs -f            # service logs; Ctrl-C leaves services running
docker compose down               # stop; retain persistent state
python3 scripts/stack.py server    # rebuild/restart after code or .env changes
```

Do not use `docker compose down --volumes` unless you intend to delete stored state. Back up the
named data volume. To change only web credentials, update `AEGIS_WEB_USER` / `AEGIS_WEB_PASSWORD`
in `.env` and rerun the server command. This is the existing **single-operator** system behind a web
login; per-user workspace isolation is still required before a multi-user rollout.

The optional Vercel deployment and individual terminal commands are described below. You can use
the simpler Compose deployment now without deploying a separate frontend host.

This guide covers the three pieces used by the React dashboard:

1. **React frontend** — the browser dashboard, built from `frontend/`.
2. **CopilotKit gateway** — the Node service in `gateway/`. It receives dashboard API and chat requests, applies the operator credential, and forwards them to Python.
3. **Aegis Python service** — `aegis/agui.py` and the Aegis engine. It reads configured log sources, serves dashboard data and AG-UI agent runs, and handles reviewed operations. The Python modules under `app/` are shared engine/runtime code imported by this service; `app/` is not a fourth network service.

The existing `run.py` and HTML dashboards are a separate legacy way to run the original UI. They are not required to serve the React dashboard. Do not start the legacy app against the same source/project data directory while the new Python service is running.

## Connection map

```mermaid
flowchart LR
    U[User's browser]
    FE[React app\nVercel or static host]
    RP[HTTPS reverse proxy / authenticated API proxy\nproduction routing for /api]
    GW[Node CopilotKit gateway\ngateway/server.ts]
    PY[Python Aegis HTTP + AG-UI service\naegis/agui.py]
    APP[Shared Python modules\napp/ + aegis/ engine]
    DB[(Aegis state\nSQLite and audit files)]
    LOGS[Configured log sources / repositories]
    MODEL[Optional model provider]

    U -->|page assets| FE
    U -->|same-origin HTTPS /api/*| RP
    RP -->|authenticated requests + streaming| GW
    GW -->|REST and CopilotKit Runtime| PY
    PY --> APP
    APP --> DB
    APP -->|read configured sources| LOGS
    APP -. optional model calls .-> MODEL
```

The normal browser flow is **React → HTTPS proxy → Node gateway → Python Aegis service → shared Python engine/modules**. Python calls its own modules in-process; it does not make an extra HTTP request to `app/`. The Node gateway is a separate process, but for the current configuration it is expected to run on the same server as Python and talk to `127.0.0.1:8601`.

## Ports and URLs

| Use | Local address | Server address / exposure |
|---|---|---|
| React development server | `http://127.0.0.1:5173` | Do not expose this dev server publicly. Host the built `frontend/dist` files instead. |
| React preview server | `http://127.0.0.1:4173` | Local preview only. |
| Node gateway | `http://127.0.0.1:8200` | Private to the server/proxy. Do not open this port to the public internet. |
| Python Aegis API + AG-UI | `http://127.0.0.1:8601` | Private to the gateway. Do not open this port to the public internet. |
| Public dashboard | — | For example `https://aegis.example.com/`; browser API calls use `https://aegis.example.com/api/...`. |

Native local processes bind to loopback by default. For separate hosts/containers, the gateway now accepts `AEGIS_AGENT_URL` (Python's private HTTP origin) and `AEGIS_GATEWAY_HOST` (its listening address). Compose configures both automatically. Keep the Python service private and preserve service-token authentication when changing this topology.

## Local setup

### Requirements

- Python 3.10 or newer
- Node.js 24 or newer (the frontend and gateway packages declare this requirement)
- npm

Run commands from the repository root unless stated otherwise.

### 1. Configure the local environment

Create the root `.env` file. It is gitignored; never commit real tokens or provider keys.

```sh
cp .env.example .env
```

Generate two **different** secrets of at least 32 characters:

```sh
python3 -c 'import secrets; print(secrets.token_urlsafe(32))'
python3 -c 'import secrets; print(secrets.token_urlsafe(32))'
```

Put one value in `AEGIS_OPERATOR_TOKEN` and the other in `AEGIS_GATEWAY_TOKEN` in `.env`. Do not put either value in React source or a `VITE_*` variable. The operator token authorizes dashboard access at the gateway and Python API. The gateway token authenticates only the Node gateway to Python.

For a sample data source, add:

```dotenv
AEGIS_AGENT_SOURCES='{"shipyard":"examples/shipyard.log"}'
```

The ID `shipyard` is the source ID used by the dashboard. Add only files/repositories that the Python process is meant to access. Optional settings include `AEGIS_AGENT_REPOS`, `AEGIS_DATA_DIR`, `AEGIS_AGENT_STATE_DIR`, model provider keys, `AEGIS_PROFILE`, and per-task model routing; see [`.env.example`](../.env.example). Keep persistent state on a disk-backed directory, not an ephemeral deployment filesystem.

### 2. Install and start Python Aegis

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[agent]'
python -m uvicorn aegis.agui:create_app --factory --host 127.0.0.1 --port 8601
```

This process runs the Aegis engine, API, and AG-UI endpoint. Leave it running. For a different local port, set `AEGIS_AGENT_PORT` in `.env` and use the same port in the Uvicorn command. The gateway reads `AEGIS_AGENT_PORT`; the Python command-line port does not automatically change itself from that variable.

### 3. Install and start the Node gateway

Open another terminal in the repository root:

```sh
npm ci --prefix gateway
node --env-file=.env gateway/server.ts
```

The gateway listens on `127.0.0.1:8200` by default. To use another gateway port, set `AEGIS_GATEWAY_PORT` in `.env`; the local Vite proxy reads that setting. If you changed the Python port, set `AEGIS_AGENT_PORT` to the port used in the Uvicorn command.

### 4. Install and start React

In another terminal:

```sh
npm ci --prefix frontend
npm run dev --prefix frontend
```

Open <http://127.0.0.1:5173>. Vite proxies `/api/*` to the gateway and adds the operator token on the server side. The browser does not need a model key or Aegis token. Verify the services locally:

- Gateway liveness: <http://127.0.0.1:8200/healthz>
- Python service health: use the authenticated gateway endpoint `/api/v1/health` through React, or inspect the dashboard connection state.
- React production build: `npm run build --prefix frontend` (output is `frontend/dist`).

On first open, no source is attached yet. Ask Aegis to `watch shipyard`, then approve the review in the dialog or under **Reviews**. Answers about the runs appear after the source is attached. Every review needs a decision in the dashboard. The chat can prepare a review but cannot approve it.

Stop each process with Ctrl-C. The local three-terminal setup is intended for development, not a public deployment.

### Run the tests

The backend tests use pytest, which the `agent` extra does not install:

```sh
python -m pip install pytest
python -m pytest tests
```

`npm run build --prefix frontend` type-checks the React code before it builds.

## Server deployment: one EC2 host for the backend

The simplest arrangement for the current code is to deploy the gateway and Python service as two managed processes on the **same EC2 instance**. The gateway talks to Python over loopback. React can be served from Vercel/CDN or from the same host. Public users reach HTTPS only; gateway and Python ports remain closed in the EC2 security group.

### Server environment

Create a private environment file on the EC2 instance, for example `/etc/aegis/aegis.env`, readable only by the service account. It contains backend configuration, not frontend build-time secrets:

```dotenv
AEGIS_OPERATOR_TOKEN=<long-random-operator-token>
AEGIS_GATEWAY_TOKEN=<different-long-random-gateway-token>
AEGIS_GATEWAY_PORT=8200
AEGIS_AGENT_PORT=8601
AEGIS_DATA_DIR=/var/lib/aegis/data
AEGIS_AGENT_STATE_DIR=/var/lib/aegis/integration
AEGIS_AGENT_SOURCES={"shipyard":"/srv/aegis-input/shipyard.log"}
AEGIS_PROFILE=prod
OPENAI_API_KEY=<provider-key-if-needed>
```

The JSON values must be valid JSON strings for the environment-file parser. Ensure the service account can read configured log files and repository directories, and can write only to the Aegis state directories. Keep provider keys and tokens out of Git, Vercel browser variables, deployment logs, and React bundles. If model-backed features are not needed, omit model keys; core log processing still runs.

The Python service loads `.env` from the repository root during startup. For systemd, either place the file at the repo root with strict permissions or pass it through systemd's `EnvironmentFile=`. The Node command supports `--env-file=/etc/aegis/aegis.env`. Systemd environment files have their own escaping rules; quote JSON values appropriately and validate service startup logs.

### Build the React files

On a build machine or CI:

```sh
npm ci --prefix frontend
npm run build --prefix frontend
```

Publish `frontend/dist` to Vercel or another static host. Each client's name, colours and logo come from `brand.json` at the site root, copied from `frontend/public/brand.json`. Edit it in the published files to rebrand a deployment without rebuilding. See [White-label branding](../frontend/README.md#white-label-branding). The React code calls relative `/api/...` routes, so its public URL must route those requests to an authenticated server-side proxy. A static Vercel deployment by itself does **not** add the private `AEGIS_OPERATOR_TOKEN` header. Do not set the token as `VITE_AEGIS_OPERATOR_TOKEN` or any other client-visible variable.

You must provide one of these production routing patterns:

1. **Recommended initial option: serve the React build and API under one HTTPS origin.** Nginx serves `frontend/dist` and forwards `/api/` to the local Node gateway. Protect the origin with an authentication layer before it forwards requests, and have the trusted proxy add the operator credential server-side.
2. **React on Vercel, backend on EC2:** use an authenticated server-side proxy/function under the same frontend origin (or a dedicated backend domain plus a deliberate browser auth/CORS design). That proxy must securely attach the operator credential when it sends `/api/*` requests to EC2. A plain Vercel rewrite to the gateway is not enough with the current gateway auth. Never expose the operator token to browser JavaScript.

For either pattern, preserve streaming for `/api/v1/events` and CopilotKit requests. Disable response buffering for those routes and allow sufficiently long read timeouts. The React frontend expects `/api` to be same-origin; a production proxy should retain that route shape. If you instead expose a separate API origin, the frontend needs a configurable API base URL and the backend needs an explicit CORS and browser authentication policy before deployment.

### Start services reliably

Run Python and Node under a process manager such as systemd, with restart-on-failure, separate logs, and the private environment file. The existing [`deploy/aegis.service`](../deploy/aegis.service) is for the legacy `run.py` server on port 3000; it does **not** start `aegis/agui.py` or the Node gateway and should not be copied unchanged for this deployment.

For a production service, create two service definitions with:

- Python working directory set to the deployed repository; command `.../.venv/bin/python -m uvicorn aegis.agui:create_app --factory --host 127.0.0.1 --port 8601`.
- Node working directory set to the deployed repository; command `node --env-file=/etc/aegis/aegis.env gateway/server.ts`.
- The same private environment values available to both processes; Python needs the gateway and operator tokens, while Node needs the tokens and its ports.
- Persistent writable directories for `AEGIS_DATA_DIR` and `AEGIS_AGENT_STATE_DIR`.
- Read access to only the configured log and repository paths.
- Restart policies and startup ordering so Python is available before the gateway.

Put Nginx or the chosen HTTPS proxy in front of the React static files and gateway. Configure TLS, real authentication, authorization, and request limits before permitting users to connect. Keep EC2 inbound rules for ports 8200 and 8601 closed to the internet; expose only HTTPS (normally 443). The proxy must send `/api/*` to `http://127.0.0.1:8200`, add `Authorization: Bearer <operator token>` from a server-side secret, and serve React's `index.html` for frontend routes. Do not reuse the legacy Nginx example as-is; it proxies the old port-3000 dashboard and does not add the gateway authentication required by this React app.

### URLs after deployment

Example when Vercel serves the React files and an authenticated proxy is configured:

| Setting / destination | Example |
|---|---|
| User opens | `https://aegis.example.com/` |
| React API base | same origin, `/api` |
| Proxy upstream | `http://127.0.0.1:8200` on EC2 |
| Gateway's Python upstream | `http://127.0.0.1:8601` on EC2 |
| Python AG-UI route | internal `/internal/ag-ui/aegis` |
| CopilotKit Runtime route used by React | public same-origin `/api/copilotkit` |

The browser should never be configured with the internal Python URL, the gateway token, the operator token, or model-provider keys. Only the public HTTPS site is user-facing; the remaining URLs are server-to-server.

## Important multi-user limitation

This repository's current gateway uses a single configured `AEGIS_OPERATOR_TOKEN` and identifies requests as a local operator. It is suitable for local use and a restricted single-operator deployment behind a trusted access layer. It is **not yet a production-ready multi-user security model**. Before opening it to multiple users, implement verified per-user identity, workspace/project isolation, per-user action permissions and approval attribution, and test that one user's data and operations cannot cross into another user's workspace. A shared token behind a login page alone does not provide that isolation.

## Quick operations checklist

- [ ] Configure unique operator and gateway tokens on the server.
- [ ] Configure source/repository IDs and persistent state paths.
- [ ] Start Python on private loopback port 8601.
- [ ] Start Node gateway on private loopback port 8200.
- [ ] Publish the React build and route same-origin `/api/*` through an authenticated server-side proxy.
- [ ] Enable HTTPS and real access control; do not expose backend ports.
- [ ] Confirm gateway `/healthz`, React loading, live events, CopilotKit chat, and an approval/rejection flow.
- [ ] Confirm state survives a service restart and backup the Aegis data directory.
- [ ] Do not enable multi-user access until tenant isolation and per-user authorization are implemented.
