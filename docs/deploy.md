# Deploy Atandra

The repository ships a Docker Compose deployment for one Linux host. It runs Nginx, the Node gateway, and the Python service. The current setup uses one Python worker and a Docker volume for SQLite state. For production readiness and future scaling, see the [architecture roadmap](architecture-overview-and-roadmap.md).

## Start the stack

1. Install Python 3.10+, Docker Engine, and the Docker Compose v2 plugin on the server. Clone the repository and run the commands from its root.
2. Run `python3 scripts/stack.py server`. The launcher prepares missing settings in `.env`, builds the images, and waits for the services to become healthy.
3. Run `docker compose ps` and open the dashboard through an SSH tunnel or your HTTPS proxy. For a fresh database, sign in with the bootstrap credentials in `private/deploy/login.txt` and change the temporary password. Existing accounts keep their current passwords when the launcher runs again.

For access from your laptop, forward the default loopback port and open **http://127.0.0.1:8080**:

```sh
ssh -N -L 8080:127.0.0.1:8080 user@server
```

For a shared HTTPS URL, keep the Compose web port bound to loopback and put a TLS reverse proxy in front of it on the same host. Forward the original hostname, set `X-Forwarded-Proto` to `https` at the TLS proxy, and disable response buffering for API streams. Allow long requests so live updates and chat can stream. The gateway and Python ports stay on the private Compose network. [Docker Compose deployment guide](https://docs.docker.com/compose/how-tos/production/)

## Configure inputs and storage

The first deploy includes the Shipyard sample. To use a server log, place it in `private/docker-input/` and set the source map in the server’s root `.env`. The Python container sees that directory as a read-only mount at `/input`.

```dotenv
ATANDRA_DOCKER_SOURCES='{"my-service":"/input/service.log"}'
```

Run the launcher again to apply configuration changes. In the dashboard, open **Sources**, choose the file, and approve the watch request. Keep `.env` private. It contains service credentials and may contain provider keys. The [environment template](../.env.example) lists supported settings.

| Location | Contents |
|---|---|
| Docker volume `atandra_aegis-data`, mounted at `/var/lib/atandra` | SQLite databases, audit files, and persistent application state |
| Server folder `private/docker-input/` | Log files and other inputs mounted into Python |
| Repository `.env` | Deployment settings and credentials |

## Operate and recover

```sh
docker compose ps
docker compose logs -f
python3 scripts/stack.py server  # Rebuild and apply code or configuration changes
docker compose down              # Stop the stack and keep the volume
```

Before updating, record the deployed revision and back up the volume and required inputs and configuration. Stop application writes before taking a file-level copy of SQLite state. Keep a protected backup off the host and rehearse restoring it on a separate host. `docker compose down --volumes` removes the data volume. [Docker volume backup and restore](https://docs.docker.com/engine/storage/volumes/#back-up-restore-or-migrate-data-volumes)

After an update, check service health, sign in, and confirm a configured source produces live dashboard data. The roadmap tracks the known blocker in signed-in chat and the remaining release checks.
