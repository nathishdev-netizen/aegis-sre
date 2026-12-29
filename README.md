# Atandra

Atandra reads application logs and shows what happened in a request or job, which steps failed or were skipped, and what evidence led to an incident. Use the dashboard to inspect runs, investigate incidents, and assign an owner.

- [Deploy Atandra on a server](docs/deploy.md)
- [How Atandra works](docs/how-it-works.md)
- [Architecture and production roadmap](docs/architecture-overview-and-roadmap.md)

## Set up and run locally

Install Python 3.10 or newer and Node.js 24 or newer with npm. From the repository root, run:

```sh
python3 scripts/stack.py local
```

The launcher installs missing dependencies, creates `.env` if needed, and starts the frontend, gateway, and Python service. Open **http://127.0.0.1:5173**. The first run provides an initial Admin account. Find the temporary credentials in `.env` and change the password when prompted. Once the Admin exists, changing the initial credentials in `.env` does not reset it.

Open **Sources**, choose **Watch file** for `shipyard`, and approve the request. Open **Runs**, **Incidents**, or **Logs** to explore the bundled sample. Log processing works without a model key. See [the environment template](.env.example) to configure a provider for model-backed investigation.

## Use your own logs

Set `ATANDRA_AGENT_SOURCES` in the root `.env`, restart Atandra, and select the source in **Sources**.

```dotenv
ATANDRA_AGENT_SOURCES='{"my-service":"/absolute/path/to/service.log"}'
```

Local state defaults to `private/stack-data/`. Press **Ctrl+C** to stop all three services. If startup reports an occupied port, stop the old instance or set a free port using `ATANDRA_FRONTEND_PORT`, `ATANDRA_GATEWAY_PORT`, or `ATANDRA_AGENT_PORT`. After dependency changes, run `python3 scripts/stack.py setup` before starting again.

## Upgrading from Aegis

Atandra was previously called Aegis. Existing installs keep working without changes:

- `AEGIS_*` settings in `.env` are still read. When both names are set, the `ATANDRA_*` one wins. Rename them when convenient.
- When only `~/.aegis` exists, `~/.atandra` is created as a link to it. No data is moved.
- Docker keeps using the existing `atandra_aegis-data` volume, and paths under `/opt/aegis` and `/var/lib/aegis` still resolve.
- The `aegis` and `aegis-mcp` commands still work alongside `atandra` and `atandra-mcp`.
- Saved browser settings (theme, branding, report pins) carry over.
- New fix branches are pushed as `atandra-changes` instead of `aegis-atandra-changes`. Set `ATANDRA_FIX_BRANCH=aegis-atandra-changes` to keep the old branch.
