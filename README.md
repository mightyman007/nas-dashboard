# NAS Dashboard

A local homelab container monitor and updater:

- **NAS agent** (`agent/`): standalone FastAPI container on the NAS (port `8787` on the tailnet IP),
  authenticated with a bearer token. Talks to the Docker socket, discovers compose stacks, checks
  registries/GitHub for updates, runs serialized update jobs, streams logs, and provides container
  exec terminals.
- **PC UI server** (`server/`): FastAPI app on `127.0.0.1:8788` that serves the built React SPA and
  proxies `/api` + `/ws` to the NAS agent, injecting the bearer token. The browser never sees the token.
  The same server also runs as an always-on **NAS UI container** (`nas-dashboard-ui`), published
  tailnet-only via Tailscale Serve at `https://ugreen-nas-dns.tailfa3155.ts.net:8444/`; that instance
  sets `enable_osu = false` so the PC-local osu! Backups page is hidden there.
- **Frontend** (`frontend/`): React + TypeScript + Vite UI (TanStack Query for server state, xterm.js
  for terminals) with Overview, Stack, Container detail (logs, diagnostics, terminal, inspect),
  Updates & Jobs, **osu! Backups** (PC-local instance only), and Policies & Settings pages.

## Repository layout

```
agent/          NAS agent FastAPI service + Dockerfile + tests
server/         PC localhost proxy/static server + tests
frontend/       React/TypeScript/Vite UI + tests
deploy/         NAS compose file, systemd unit template
```

**Guides**

- [Shoko Unrecognized Files — Picture Guide](docs/index.html) (open in a browser: diagrams + annotated screenshots)
- [Shoko Unrecognized Files — Markdown Tutorial](docs/media-unrecognized-tutorial.md)

## NAS-hosted UI (always-on)

The always-on UI runs as the `ui` service in the NAS compose project
(`/volume1/appdata/nas-dashboard/docker-compose.yml`, source `deploy/agent-compose.yml`):

- Build context: `./ui-src` (server code + built `frontend/dist` + `server/Dockerfile`).
- Config: `./ui-config/config.toml` (chmod 600, mounted read-only at `/config/config.toml`):
  ```toml
  agent_url = "http://agent:8787"
  token = "<DASHBOARD_TOKEN from /volume1/appdata/nas-dashboard/agent.env>"
  host = "0.0.0.0"
  port = 8788
  enable_osu = false
  allowed_hosts = [
    "ugreen-nas-dns.tailfa3155.ts.net",
    "ugreen-nas-dns.tailfa3155.ts.net:8444",
    "100.75.25.33:8788",
  ]
  ```
- Container port is published only on NAS loopback (`127.0.0.1:8788:8788`), never LAN/public.
- Tailscale Serve (inside the host-networked `tailscale` container) publishes it tailnet-only:
  ```bash
  docker exec tailscale tailscale serve --bg --https=8444 http://127.0.0.1:8788
  ```
  Remote URL: `https://ugreen-nas-dns.tailfa3155.ts.net:8444/`
- `enable_osu = false` disables the PC-local osu! Backups routes and hides that nav item; the
  local PC UI service remains for osu! backups.


## Multi-host (NAS + PC) — added 2026-12-25

The UI server can proxy to multiple dashboard agents. Configure them in the
TOML config used by the UI (`~/.config/nas-dashboard/config.toml` on the PC
and `/volume1/appdata/nas-dashboard/ui-config/config.toml` in the NAS UI
container):

```toml
default_agent = "nas"

[agents.nas]
label = "NAS"
url = "http://agent:8787"        # or http://100.75.25.33:8787 on the PC UI
token = "<NAS DASHBOARD_TOKEN>"

[agents.pc]
label = "PC"
url = "http://192.168.0.49:8787"
token = "<PC DASHBOARD_TOKEN>"
```

Legacy single-agent configs (`agent_url` + `token`) still work and are treated
as the default agent. The frontend shows a Host selector in the top bar; the
selected host is sent via `X-Dashboard-Host` for HTTP and `?host=pc` on
WebSockets, and the server injects that agent's token. Logs, exec terminal,
container actions, policies, update checks and compose updates all work per
selected host.

### PC agent deployment

Runtime files live in the repo root and are gitignored (`pc-agent.env`,
`pc-data/`):

```bash
cp deploy/pc-agent.env.example pc-agent.env   # set DASHBOARD_TOKEN
cd ~/Projects/nas-dashboard
docker compose -f deploy/pc-agent-compose.yml up -d --build
```

The PC agent mounts the PC Docker socket, `/home/jpeezy/homelab-media` at the
same path (so compose update workflows can read `docker-compose.pc.yml` and
`.env`), `/mnt/nas/.pipeline` read-only (Plex token), and binds
`192.168.0.49:8787`. Its compose/update workflows use the project labels
(`homelab-media-pc`) from the running PC containers automatically.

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

## osu! Backups (PC-local)

The **osu! Backups** page (`/osu`) snapshots `~/.local/share/osu` to
`/mnt/nas/hd backup/osu-backups/` via `~/homelab-scripts/osu-backup.sh`.
These routes are handled locally by the PC UI server (registered before the NAS-agent proxy):

- `GET /api/osu/status` — osu! data size, NAS availability, osu! running state, snapshot list,
  current/last job
- `POST /api/osu/backup` — start a snapshot job (409 if osu! is running or a job is active)
- `POST /api/osu/restore` `{ "snapshot": "osu-YYYYMMDD-HHMMSS.tar.gz" }` — start a restore job
  (current data is moved to a `.restore-bak-<ts>` folder first)

The same script runs on a daily `osu-backup.timer` (07:05, keep last 7 snapshots).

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
