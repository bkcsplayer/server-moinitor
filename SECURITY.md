# Security notes

- Do not publish this dashboard on `0.0.0.0/0`.
- Prefer Tailscale (or another private overlay) and firewall allowlists.
- Never commit `/etc/monitor-dashboard/env`, SSH passwords, or fleet inventories.
- Rotate `MONITOR_INGEST_TOKEN` if a node is compromised.
- Nezha PAT should be least-privilege (inventory / read only).

## Remote actions

- UI can enqueue **whitelisted** actions only: `reboot`, `shutdown`, `system_update`, `runtime_update`.
- Agents claim jobs with the same Bearer ingest token — there is **no** arbitrary remote shell.
- Always require a confirm dialog in the UI; agents execute on the next collect cycle (~1 min).
- Treat action capability as privileged: anyone on your Tailnet who can open the UI can queue reboots.
- Consider putting the dashboard behind additional auth (SSO / Tailscale ACLs) before sharing the Tailnet widely.
