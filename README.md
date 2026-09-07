# github-deploy-webhook

GitHub deploy webhook for Victron home lab (Cerbo / Synology / Portainer).
Extracted from [`inverter-monitoring/webhook`](https://github.com/victron-venus/inverter-monitoring).

## Runtime

Runs on **the same Synology**, host port **`9001`**, as a **Portainer stack**
(managed by [`terraform-portainer-synology`](https://github.com/4alvit/terraform-portainer-synology)
`deployments/github-deploy-webhook`), not as an ad-hoc `docker compose` one-liner
or as a profile inside `inverter-monitoring`.

| | |
|--|--|
| Host | Synology (`192.168.167.25`) |
| Port | `9001` → container `9000` |
| Container | `deploy-webhook` |
| Image | `github-deploy-webhook:latest` (build on NAS or push to GHCR later) |
| Orchestration | Portainer + Terraform (`portainer-github-deploy-webhook` HCP workspace) |

Cloudflare Tunnel / DNS IaC lives in [`terraform/`](./terraform/) (opt-in).

## Layout

```
app/                 Flask webhook (server.py, deploy-local.sh, Dockerfile)
compose/             Compose used by Portainer (same file mirrored in TF repo)
terraform/           Cloudflare DNS + optional tunnel ingress
```

## Handlers (parity)

| Event | Repo | Action |
|-------|------|--------|
| `push` (main) | `inverter-monitoring` | `deploy-local.sh` — telegraf/promtail/grafana + container restart |
| `release` | `inverter-control` | SSH Cerbo → `update.sh` |
| `release` | `inverter-dashboard` | Restart dashboard container |

## Cutover from inverter-monitoring

1. Build image on Synology from this repo (or retag existing `inverter-monitoring-webhook`)
2. Copy SSH keys to `/volume1/docker/github-deploy-webhook/ssh-root`
3. Set `WEBHOOK_SECRET` in Portainer / TF env
4. Stop legacy: `docker stop deploy-webhook` (compose profile `webhook` in inverter-monitoring)
5. `terraform apply` in `terraform-portainer-synology/deployments/github-deploy-webhook`
6. Point GitHub webhooks at the same URL (port unchanged)

## Security

- Auth = GitHub `X-Hub-Signature-256` (`WEBHOOK_SECRET`)
- No Cloudflare Access JWT on the webhook hostname (GitHub cannot send Access headers)
- Tunnel ingress management off by default (`manage_tunnel_config=false`)
