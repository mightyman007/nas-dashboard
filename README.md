# NAS Dashboard

A local homelab container monitor and updater:

- **NAS agent** (`agent/`): standalone FastAPI container on the NAS (port `8787` on the tailnet IP),
  authenticated with a bearer token. Talks to the Docker socket, discovers compose stacks, checks
  registries/GitHub for updates, runs serialized update jobs, streams logs, and provides container
  exec terminals.
- **PC UI server** (`server/`): FastAPI app on `127.0.0.1:8788` that serves the built React SPA and
  proxies `/api` + `/ws` to the NAS agent, injecting the bearer token. The browser never sees the token.
- **Frontend** (`frontend/`): React + TypeScript + Vite UI (TanStack Query for server state, xterm.js
  for terminals) with Overview, Stack, Container detail (logs, diagnostics, terminal, inspect),
  Updates & Jobs, and Policies & Settings pages.

## Repository layout

```
agent/          NAS agent FastAPI service + Dockerfile + tests
server/         PC localhost proxy/static server + tests
frontend/       React/TypeScript/Vite UI + tests
deploy/         NAS compose file, systemd unit template
```

## Local development

```bash
python3 -m venv .venv
.venv/bin/pip install -r agent/requirements.txt -r server/requirements.txt pytest
cd frontend && npm install && npm run build && npm test
cd ..
PYTHONPATH=agent .venv/bin/python -m pytest agent/tests
.venv/bin/python -m pytest server/tests
# PC UI server
.venv/bin/uvicorn server.app.main:create_app --factory --host 127.0.0.1 --port 8788
```

PC config lives at `~/.config/nas-dashboard/config.toml` (mode 0600):

```toml
agent_url = "http://100.75.25.33:8787"
token = "<DASHBOARD_TOKEN from /volume1/appdata/nas-dashboard/agent.env>"
host = "127.0.0.1"
port = 8788
```

The PC UI is installed as a systemd user service (`~/.config/systemd/user/nas-dashboard-ui.service`):

```bash
systemctl --user status nas-dashboard-ui
systemctl --user restart nas-dashboard-ui
```

## NAS agent deployment

Compose project lives on the NAS at `/volume1/appdata/nas-dashboard/`:

- `docker-compose.yml` (from `deploy/agent-compose.yml`)
- `agent/` (copied from this repo)
- `agent.env` (chmod 600) with `DASHBOARD_TOKEN=...` and `TZ=America/Los_Angeles`
- `data/` for `dashboard.db`

```bash
cd /volume1/appdata/nas-dashboard
docker compose up -d --build
```

The agent binds only `100.75.25.33:8787:8787` (tailnet IP). It mounts the Docker socket, compose
directories, and `/pipeline` read-only for the Plex token and ntfy URL.

## Update behavior

- **Detection**: OCI registry v2 digest comparison for floating tags, managed Immich GitHub release
  check with major soak rules (follow-up patch or `major_soak_days`, default 7), pinned/ignored
  classification for exact tags, digest pins, local builds, Nextcloud AIO children, helper containers.
- **Policies**: per-stack and per-container overrides (`auto`, `notify`, `pinned`, `ignored`).
- **Global settings**: auto-updates enabled/disabled, nightly maintenance window (`03:00`–`06:00`
  local default), major soak days.
- **Workflows**:
  - generic compose update: `docker compose pull <service>` + `up -d --no-deps <service>`, health
    wait, image rollback on failure;
  - Plex: defers while active playback sessions exist, then generic update;
  - Immich: pre-update DB dump (`backup-db.sh`), exact pin rewrite, pull/recreate, health + API
    version verification, rollback attempt.
- **Jobs**: serialized worker, live output in the UI, persisted history in SQLite, ntfy notifications.

## API (agent)

All `/api/*` and `/ws/*` routes require `Authorization: Bearer <token>`.

- `GET /api/overview`, `POST /api/refresh`
- `GET /api/containers/{ref}` (`/logs`, `/diagnostics`)
- `POST /api/containers/{ref}/action` (`start|stop|restart`)
- `POST /api/containers/{ref}/update`
- `POST /api/stacks/{project}/update`, `POST /api/updates/apply-all`
- `GET/POST /api/policies`, `GET/PUT /api/settings`
- `GET /api/jobs`, `GET /api/jobs/{id}`, `GET /api/audit`
- `WS /ws/logs/{ref}`, `WS /ws/terminal/{ref}`

## Security notes

- The agent has Docker socket access (root-equivalent on the NAS) and a web terminal; it is bound
  only to the tailnet IP and requires the bearer token.
- The PC server binds `127.0.0.1` only, validates Host/Origin, injects the token on the server side,
  and never exposes it to the browser.
- Secrets in container env/diagnostics are redacted.

## Limitations / next steps

- Managed auto-major Immich upgrades still need the approved upstream-compose refresh +
  Postgres `-upgrade` migration phase; the generic managed workflow (backup, pin, pull,
  health/API verify, rollback attempt) is wired and runs from the agent.
- Terminal resize forwarding is best-effort; basic interactive shell works.
