# github-deploy-webhook

GitHub deploy webhook + Cloudflare Tunnel ingress for Victron home lab
(Cerbo / Synology / Portainer). Extracted from
[`inverter-monitoring/webhook`](https://github.com/victron-venus/inverter-monitoring).

## Why a separate repo

- One webhook endpoint was becoming the deploy brain for many projects
- Secrets (SSH to Cerbo, `docker.sock`, webhook HMAC) should not live inside
  the monitoring compose stack
- Cloudflare Tunnel / Access IaC belongs next to the service that owns the
  public hostname

## Layout

```
app/                 Flask webhook (server.py, deploy-local.sh, Dockerfile)
compose/             Standalone docker-compose for Synology
terraform/           Cloudflare DNS + optional tunnel ingress (opt-in)
```

## Current handlers (parity with inverter-monitoring)

| Event | Repo | Action |
|-------|------|--------|
| `push` (main) | `inverter-monitoring` | `deploy-local.sh` — pull telegraf/promtail/grafana, restart containers |
| `release` | `inverter-control` | SSH Cerbo → `update.sh` for release tag |
| `release` | `inverter-dashboard` | Restart dashboard container |

Next: route Synology stack updates through per-stack
`terraform-portainer-synology` applies (separate remote states).

## Security

- GitHub `X-Hub-Signature-256` HMAC (`WEBHOOK_SECRET`) is the auth gate
- Prefer **no** Cloudflare Access JWT on the webhook hostname (GitHub cannot
  send Access service-token headers). Use HMAC + CF WAF rate limits instead
- Tunnel ingress management is **off by default** (`manage_tunnel_config=false`)
  so an apply cannot wipe other hostnames on a shared tunnel

## Run on Synology

```bash
cd compose
export WEBHOOK_SECRET=...
export INVERTER_MONITORING_DIR=/volume1/docker/inverter-monitoring
docker compose up -d --build
```

Point the GitHub webhook(s) at `https://<hostname>/webhook`.

## Cloudflare Terraform

See [`terraform/`](./terraform/). Set variables locally; never commit secrets.
