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
  <a href="#security-model"><img src="https://img.shields.io/badge/exposure-Tailscale%20only-148F5B?style=flat-square" alt="tailscale" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-5B6B85?style=flat-square" alt="license" /></a>
</p>

---

## Why

Homelabs and multi-cloud fleets outgrow a single probe UI. You need:

- one glance across **every** node
- a detail cockpit that feels like a product, not a spreadsheet
- storage that understands **NAS pools** and **Windows volumes**
- zero public surface area

**server-moinitor** is a thin, beautiful control plane that sits beside [Nezha](https://github.com/naiba/nezha): live metrics from Nezha, deep storage / services / logs from lightweight agents you own.

<p align="center">
  <img src="docs/images/cockpit-preview.png" alt="Cockpit preview" width="92%" />
</p>

---

## Product principles

| Principle | What it means |
| --- | --- |
| **Private by default** | Bind to your overlay network. No public marketing URL required. |
| **Dual-source truth** | Nezha for realtime CPU/mem/net; agents for pools, disks, containers, logs. |
| **Tablet cockpit** | Detail view is framed like a large landscape tablet — readable on Windows desktops. |
| **Ops-grade icons** | SVG iconography for metrics, services, and navigation — not emoji chrome. |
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
    DB[(SQLite history)]
    UI[React cockpit]
  end

  NZ -->|WS inventory + live metrics| WS
  WS --> API
  A1 -->|HTTPS ingest + Bearer| API
  A2 -->|HTTPS ingest + Bearer| API
  API --> DB
  API --> UI
  UI -->|Tailscale only| You[Operator browser]
```

### Data model (simple on purpose)

1. **Live layer** — Nezha v2 WebSocket → normalized server cards  
2. **Depth layer** — `/api/ingest` payloads: `pools`, `disks`, `network`, `logs`, `system`, `services`, `containers`, optional `gpu`  
3. **UI merge** — when pools exist, card disk % uses agent totals instead of incomplete probe disk stats  

---

## Design process

We designed the cockpit the way a seed-stage product team would:

1. **Reference** — Atlas-style NAS tablets: health ring, metric rows with sparklines, storage bay lights, bottom IA tabs.  
2. **Constraint** — Windows browsers on large monitors → virtual iPad stage (centered bezel, Esc / outside click to dismiss).  
3. **Icon system** — custom SVG set for CPU / memory / network / temperature / Docker / storage / tabs.  
4. **Storage honesty** — Synology volumes via `df` + sysfs disks; Windows via `Get-Volume` + `Get-PhysicalDisk`.  
5. **Hardening** — UFW / firewall allowlist for Tailscale CGNAT (`100.64.0.0/10`), tokens in `0600` env files.

```mermaid
journey
  title Operator journey
  section Overview
    Open Tailscale URL: 5: Operator
    Scan 15 cards: 5: Operator
  section Detail
    Tap a node: 5: Operator
    Inspect pools & disks: 5: Operator
    Check network / logs: 4: Operator
  section Leave
    Esc or click outside: 5: Operator
```

---

## Repository map

```text
server-moinitor/
├── backend/                 # FastAPI + Nezha bridge + SQLite
├── frontend/                # React + Vite + ECharts cockpit
├── agent/                   # Linux/NAS + Windows collectors
├── deploy/                  # systemd units + install helpers
└── docs/images/             # Banner, architecture, UI preview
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

Linux / Synology:

```bash
sudo MONITOR_TOKEN=... SERVER_KEY=edge-nas-01 \
  MONITOR_URL=http://YOUR_DASHBOARD_TAILSCALE_IP:5850/api/ingest \
  ./deploy/install-collector.sh
```

Windows: schedule `agent/collect-windows.ps1` every minute with the same three env vars.

> **Never commit** real tokens, SSH passwords, or inventory files.  
> Use `deploy/fleet-deploy.example.sh` as a template only.

---

## Security model

| Layer | Recommendation |
| --- | --- |
| Network | Allow TCP `5850` only from Tailscale (`100.64.0.0/10`) or bind to the Tailscale interface |
| Auth | Rotate `MONITOR_INGEST_TOKEN`; treat Nezha PAT as read-only inventory scope |
| Secrets | Store in `/etc/monitor-dashboard/env` with mode `0600` |
| Public IP | Do **not** publish `0.0.0.0/0` for this port |

If you open the dashboard on your Tailscale IP and the public IP times out, you are configured correctly.

---

## Screenshots & visuals

| Asset | Purpose |
| --- | --- |
| `docs/images/banner.png` | Hero / social preview |
| `docs/images/architecture.png` | System illustration |
| `docs/images/cockpit-preview.png` | Product UI mood |

Device illustrations live under `frontend/public/devices/` (NAS, mini-PC, cloud, Pi, Windows, Jetson).

---

## Roadmap

- [ ] Optional OIDC gate in front of the UI  
- [ ] Per-pool health alerts via Telegram / webhook  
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
