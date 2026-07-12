# Security notes

- Do not publish this dashboard on `0.0.0.0/0`.
- Prefer Tailscale (or another private overlay) and firewall allowlists.
- Never commit `/etc/monitor-dashboard/env`, SSH passwords, or fleet inventories.
- Rotate `MONITOR_INGEST_TOKEN` if a node is compromised.
- Nezha PAT should be least-privilege (inventory / read only).
