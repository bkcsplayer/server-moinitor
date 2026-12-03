<p align="center">
  <img src="docs/images/banner.png" alt="server-moinitor banner" width="100%" />
</p>

<p align="center">
  <strong>server-moinitor</strong><br/>
  <em>A private fleet cockpit for operators who live on Tailscale.</em>
</p>

<p align="center">
  <a href="#why"><img src="https://img.shields.io/badge/focus-private%20ops-0B1220?style=flat-square" alt="private ops" /></a>
  <a href="#architecture"><img src="https://img.shields.io/badge/stack-FastAPI%20%2B%20React%20%2B%20ECharts-1F6FEB?style=flat-square" alt="stack" /></a>
  <a href="#remote-actions"><img src="https://img.shields.io/badge/ops-reboot%20%2B%20update-C4473A?style=flat-square" alt="remote actions" /></a>
  <a href="#security-model"><img src="https://img.shields.io/badge/exposure-Tailscale%20only-148F5B?style=flat-square" alt="tailscale" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-5B6B85?style=flat-square" alt="license" /></a>
</p>

---

## Why

Homelabs and multi-cloud fleets outgrow a single probe UI. You need:

- one glance across **every** node
- a detail cockpit that feels like a product, not a spreadsheet
- storage that understands **NAS pools** and **Windows volumes**
- **remote reboot / system update / toolchain upgrades** without SSH hopping
- zero public surface area

**server-moinitor** is a thin, beautiful control plane that sits beside [Nezha](https://github.com/naiba/nezha): live metrics from Nezha, deep storage / services / logs / runtimes from lightweight agents you own.

<p align="center">
  <img src="docs/images/cockpit-preview.png" alt="Cockpit preview" width="92%" />
</p>

---

## What's new

| Capability | Detail |
| --- | --- |
| **Reboot** | One-click from the detail left rail — queued and executed by the node agent (~1 min). |
| **One-click system update** | Linux `apt-get upgrade` / Windows `winget upgrade --all` via whitelist. |
| **Dev environment inventory** | Auto-detects Python, Node, Docker, Go, CUDA, Git, and more — with versions. |
| **Per-runtime update** | Each toolchain row has an **Update** button. |
| **Auto discovery** | Newly installed tools appear on the next collect cycle — no dashboard redeploy. |
| **Brand + favicon** | Cockpit topbar logo and browser tab icon (`frontend/public/`). |
| **Silent Windows agent** | `wscript` hidden launcher + cached probes — no console flash every minute. |

---

## Product principles

| Principle | What it means |
| --- | --- |
| **Private by default** | Bind to your overlay network. No public marketing URL required. |
| **Dual-source truth** | Nezha for realtime CPU/mem/net; agents for pools, disks, containers, logs, runtimes. |
| **Tablet cockpit** | Detail view is framed like a large landscape tablet — readable on Windows desktops. |
| **Ops-grade icons** | SVG iconography for metrics, services, and navigation — not emoji chrome. |
| **Whitelisted actions** | Remote ops are enqueue → claim → execute. No arbitrary remote shell. |
| **Secrets stay home** | Tokens and inventory never ship in this repository. |

---

## Architecture

<p align="center">
  <img src="docs/images/architecture.png" alt="Architecture illustration" width="92%" />
</p>

```mermaid
flowchart LR
  subgraph Fleet["Your fleet"]
    A1[Linux / NAS agents]
    A2[Windows agent]
    NZ[Nezha agents]
  end

  subgraph Control["Dashboard host"]
    API[FastAPI · :5850]
    WS[Nezha WS bridge]
    DB[(SQLite history + action queue)]
    UI[React cockpit]
  end

  NZ -->|WS inventory + live metrics| WS
  WS --> API
  A1 -->|ingest + claim actions| API
  A2 -->|ingest + claim actions| API
  UI -->|enqueue reboot / update| API
  API --> DB
  API --> UI
  UI -->|Tailscale only| You[Operator browser]
```

### Data model (simple on purpose)

1. **Live layer** — Nezha v2 WebSocket → normalized server cards  
2. **Depth layer** — `/api/ingest` payloads: `pools`, `disks`, `network`, `logs`, `system`, `services`, `containers`, `runtimes`, `capabilities`, optional `gpu`  
3. **UI merge** — when pools exist, card disk % uses agent totals instead of incomplete probe disk stats  
4. **Action queue** — UI enqueues → agent claims → agent reports `done` / `failed`

---

## Capacity page

A single-node capacity view for a cloud host that runs many projects: open `#/capacity/<id>` (linked from the node card and detail view when the node reports capacity data).

It shows what the host has (CPU, memory, disk, monthly traffic vs. an optional quota), what each project uses (compose / PM2 / static / external, containers, domains with HTTP status / latency / certificate days, databases, disk), orphans (workloads and domains no project claims, nginx backups, unused databases), shared infrastructure, and a port table with listening scope and inferred public IPv4 / IPv6 reachability (`open` / `blocked` / `unknown` / `na`) read from the host firewall rules.

- **Collector**: `agent/collect-capacity.py` (+ `capacity_discovery.py`, `capacity_firewall.py`; stdlib, Python 3.8+). Root systemd one-shot `deploy/monitor-capacity.service` driven by `monitor-capacity.timer` (every minute); fast layer every run, HTTP probes every 5 min, `du` / database sizes every `MONITOR_CAPACITY_SIZES_INTERVAL`. It pushes `{"kind": "capacity", ...}` to the existing `POST /api/ingest` with the base collector's token. `--print` prints the document without pushing; `--force` runs all layers now.
- **API**: `GET /api/servers/{id}/capacity` returns the latest document plus month / day traffic totals (UTC month, accumulated server-side from interface counters), 24 h CPU / network peaks and the document age; `404` when the node has never reported capacity. `/api/servers` rows gain `has_capacity`.
- **Install** (requires the base collector's `/etc/monitor-collect/env`): copy the three `.py` files, both units, `deploy/install-capacity-collector.sh` and `deploy/capacity.env.example` into one directory and run `sudo bash install-capacity-collector.sh`. It creates `/etc/monitor-collect/capacity.env` (mode 600) from the example only if absent, dry-runs the collector under the unit's sandbox, then enables the timer.

`/etc/monitor-collect/capacity.env` (empty value = default / not configured):

| Variable | Meaning |
| --- | --- |
| `MONITOR_CAPACITY_NGINX_VHOSTS` | Comma-separated vhost globs (default `/etc/nginx/sites-enabled/*,/etc/nginx/conf.d/*.conf`) |
| `MONITOR_CAPACITY_SHARED` | Shared infrastructure container names (databases / caches used by several projects) |
| `MONITOR_CAPACITY_PG_USER` | Database user for the shared Postgres size query (default `postgres`) |
| `MONITOR_CAPACITY_QUOTA_GB` | Monthly traffic quota in decimal GB; empty = "quota not configured" |
| `MONITOR_CAPACITY_BANDWIDTH_MBPS` | Line bandwidth in Mbps |
| `MONITOR_CAPACITY_QUOTA_BASIS` | What the quota counts: `out` (outbound only, default) or `both` (inbound + outbound) |
| `MONITOR_CAPACITY_RESERVATIONS` | Port-block reservation file, lines `5820-5822 name` (default `/etc/monitor-collect/port-reservations`) |
| `MONITOR_CAPACITY_EXTRA_PROBES` | Extra hostnames to probe, shown as "extra" orphan domains |
| `MONITOR_CAPACITY_SIZES_INTERVAL` | Seconds between directory / database size scans (default `3600`) |

Local development without a real host: `python backend/dev_stack.py --serve` starts a fake Nezha + the real backend on `127.0.0.1`, seeds a `Mock-`-marked capacity document through the real ingest path, and prints the capacity page URL.

---

## Remote actions

```mermaid
sequenceDiagram
  participant Op as Operator UI
  participant API as FastAPI
  participant Q as SQLite queue
  participant Ag as Node agent

  Op->>API: POST /api/servers/{id}/actions<br/>(confirm + whitelist)
  API->>Q: status=pending
  Note over Ag: next collect (~60s)
  Ag->>API: POST /api/actions/claim
  API->>Q: status=claimed
  Ag->>Ag: execute reboot / apt / winget / runtime
  Ag->>API: POST /api/actions/{id}/result
  API->>Q: status=done|failed
```

### Allowed actions

| Action | Target | Behavior |
| --- | --- | --- |
| `reboot` | — | Schedule reboot in ~1 minute |
| `shutdown` | — | Schedule halt in ~1 minute |
| `system_update` | — | Linux apt / Windows winget |
| `runtime_update` | e.g. `python`, `node`, `docker` | Whitelisted package recipe |

### Detected runtimes (examples)

`python` · `pip` · `node` · `npm` · `pnpm` · `yarn` · `bun` · `docker` · `go` · `rust` · `java` · `php` · `ruby` · `dotnet` · `cuda` · `git` · `cmake` · `uv` · `poetry` · `gcc` · `kubectl` · …

Install something new on a node → it shows up automatically after the next agent push.

> **Safety:** confirm dialogs in UI · action whitelist on server **and** agent · Tailscale-only exposure recommended · see [SECURITY.md](SECURITY.md).

---

## Design process

We designed the cockpit the way a seed-stage product team would:

1. **Reference** — Atlas-style NAS tablets: health ring, metric rows with sparklines, storage bay lights, bottom IA tabs.  
2. **Constraint** — Windows browsers on large monitors → virtual iPad stage (centered bezel, Esc / outside click to dismiss).  
3. **Icon system** — custom SVG set for CPU / memory / network / temperature / Docker / storage / tabs.  
4. **Storage honesty** — Synology volumes via `df` + sysfs disks; Windows via `Get-Volume` + `Get-PhysicalDisk`.  
5. **Ops rail** — left column actions (Reboot / System update) + mid-column runtime list with per-tool Update.  
6. **Hardening** — UFW allowlist for Tailscale CGNAT (`100.64.0.0/10`), tokens in `0600` env files, no arbitrary shell.

```mermaid
journey
  title Operator journey
  section Overview
    Open Tailscale URL: 5: Operator
    Scan fleet cards: 5: Operator
  section Detail
    Tap a node: 5: Operator
    Inspect pools & disks: 5: Operator
    Check runtimes / queue update: 5: Operator
    Reboot if needed: 4: Operator
  section Leave
    Esc or click outside: 5: Operator
```

---

## Repository map

```text
server-moinitor/
├── backend/                 # FastAPI + Nezha bridge + SQLite + action queue
├── frontend/                # React + Vite + ECharts cockpit
├── agent/                   # Linux/NAS + macOS (read-only) + Windows collectors (+ action runners)
├── deploy/                  # systemd units + install helpers
├── docs/images/             # Banner, architecture, UI preview
└── SECURITY.md              # Network + remote-action guidance
```

---

## Quick start

### 1. Backend

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

export NEZHA_WS_URL="ws://127.0.0.1:8008/api/v1/ws/server"
export NEZHA_ORIGIN="http://127.0.0.1:8008"
export NEZHA_API_TOKEN="your-nezha-pat"
export MONITOR_INGEST_TOKEN="long-random-shared-token"
export MONITOR_STATIC_DIR="$(pwd)/../frontend/dist"

uvicorn main:app --host 0.0.0.0 --port 5850
```

Use systemd unit `deploy/monitor-dashboard.service` in production.

### 2. Frontend

```bash
cd frontend
npm install
npm run build
# dist/ is served by the FastAPI static mount
```

### 3. Collectors

Linux (systemd):

```bash
sudo MONITOR_TOKEN=... SERVER_KEY=edge-nas-01 \
  MONITOR_URL=http://YOUR_DASHBOARD_TAILSCALE_IP:5850/api/ingest \
  ./deploy/install-collector.sh
```

Synology DSM (**no systemd** — use the loop + `rc.d` variant):

```bash
sudo MONITOR_TOKEN=... SERVER_KEY=loc-x86-syno-nas \
  MONITOR_URL=http://YOUR_DASHBOARD_TAILSCALE_IP:5850/api/ingest \
  ./deploy/install-collector-synology.sh
```

Both installers verify one real push before wiring anything up. On DSM, verify
from `/api/servers/<id>` (`ingest._received_at` within ~120s) — busybox `ps`
does not reliably list background root processes there.

Windows (recommended — no console flash):

```powershell
.\deploy\install-collector-windows.ps1 `
  -MonitorUrl "http://YOUR_DASHBOARD_TAILSCALE_IP:5850/api/ingest" `
  -MonitorToken "..." `
  -ServerKey "workstation-gpu"
```

This registers a hidden scheduled task via `wscript` + `agent/run-hidden.vbs`.

macOS (user-level LaunchAgent — read-only: no sudo, never claims actions):

```bash
MONITOR_TOKEN=... SERVER_KEY=edge-mac-01 \
  MONITOR_URL=http://YOUR_DASHBOARD_TAILSCALE_IP:5850/api/ingest \
  SERVICES=com.example.agent,sh.brew.colima \
  bash deploy/install-collector-macos.sh
```

Run it as the login user. It keeps the token only in `~/monitor-collect/env` (mode 600), verifies one real push, then registers the `com.monitor-dashboard.collect` LaunchAgent (every 60 s). The collector always declares every capability `false`.

Linux/NAS and Windows agents both **push ingest** and **claim/execute** pending actions on each run. The macOS collector is push-only and never claims actions; a Linux collector without root or passwordless sudo declares every capability false, so the UI greys those buttons out.

> **Never commit** real tokens, SSH passwords, or inventory files.  
> Use `deploy/fleet-deploy.example.sh` as a template only.

### 4. Self-checks

No test framework — dependency-free checks, each guarding a branch that fails silently when it breaks:

```bash
python backend/test_overlay_storage.py              # ingest staleness branch
python backend/test_capacity.py                     # capacity validation, traffic accumulation, peaks
python backend/dev_stack.py --check                 # fake Nezha -> real backend -> capacity ingest/GET chain
python agent/test_capacity_firewall.py              # public reachability inference from iptables-save
python agent/test_capacity_discovery.py             # capacity discovery parsers + project chaining
python agent/test_collect_capacity.py               # capacity collector command whitelist + guards
node --test frontend/src/capacityModel.test.mjs     # capacity page model (traffic, quota, sorting)
node --test frontend/src/staleness.test.mjs         # the three staleness states
node --test frontend/src/deviceImage.test.mjs       # device-image selector + load-error fallback
python agent/test_collect_macos.py                  # macOS parsers + read-only guard (Python 3.9+)
python agent/test_collect_linux.py                  # capability declaration truth table
./deploy/test-collect-loop-env.sh                   # Synology loop exports env
```

---

## Security model

| Layer | Recommendation |
| --- | --- |
| Network | Allow TCP `5850` only from Tailscale (`100.64.0.0/10`) or bind to the Tailscale interface |
| Auth | Rotate `MONITOR_INGEST_TOKEN`; treat Nezha PAT as read-only inventory scope |
| Secrets | Store in `/etc/monitor-dashboard/env` with mode `0600` |
| Actions | Whitelist only; UI confirm required; audit rows in SQLite `actions` |
| Public IP | Do **not** publish `0.0.0.0/0` for this port |
| Capacity collector | Read-only by construction: one child-process entry point bound to a fixed command whitelist, validated arguments, no shell; hardened unit (`ProtectSystem=strict`, `ProtectHome=read-only`, `PrivateTmp`, `NoNewPrivileges`); never uploads env files, compose files or logs |

If you open the dashboard on your Tailscale IP and the public IP times out, you are configured correctly.

---

## Screenshots & visuals

| Asset | Purpose |
| --- | --- |
| `docs/images/banner.png` | Hero / social preview |
| `docs/images/architecture.png` | System illustration |
| `docs/images/cockpit-preview.png` | Product UI mood |

Device illustrations live under `frontend/public/devices/` (NAS, mini-PC, cloud, Pi, Windows, Jetson). Vendor product photos (AI TOP ATOM, Mac Studio) are gitignored and never committed; a fresh clone falls back to the generic mini-PC image.

---

## Roadmap

- [x] Remote reboot / shutdown  
- [x] One-click system update  
- [x] Auto-detected developer runtimes + per-tool update  
- [ ] Optional OIDC gate in front of the UI  
- [ ] Per-pool / action alerts via Telegram / webhook  
- [ ] Multi-dashboard tenants on one host  
- [ ] Official Homebrew / apt packaging for agents  

---

## Contributing

PRs that improve UX clarity, agent reliability, or security posture are welcome.  
Please scrub screenshots of hostnames, IPs, and tokens before opening an issue.

---

## License

MIT — see [LICENSE](LICENSE).

---

<p align="center">
  <sub>Built for operators who prefer a private network over a public status page.</sub>
</p>
