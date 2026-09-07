# github-deploy-webhook

Deploy webhook for Victron home lab (Cerbo / Synology / Portainer / **k3s on h7**).
Extracted from [`inverter-monitoring/webhook`](https://github.com/victron-venus/inverter-monitoring).

## Runtime

Runs on **the same Synology**, host port **`9001`**, as a **Portainer stack**
(managed by [`terraform-portainer-synology`](https://github.com/4alvit/terraform-portainer-synology)
`deployments/github-deploy-webhook`).

| | |
|--|--|
| Host | Synology (`192.168.167.25`) |
| Port | `9001` → container `9000` |
| Container | `deploy-webhook` |
| Image | `github-deploy-webhook:latest` |
| Orchestration | Portainer + Terraform |

## Endpoints

| Path | Auth | Source |
|------|------|--------|
| `POST /webhook` | GitHub `X-Hub-Signature-256` (`WEBHOOK_SECRET`) | GitHub |
| `POST /webhook/gitlab` | GitLab `X-Gitlab-Token` (`GITLAB_WEBHOOK_TOKEN`) | GitLab |
| `GET /health` | none | probes |

## Handlers

| Event | Repo / project | Action |
|-------|----------------|--------|
| `push` (main) | `inverter-monitoring` | `deploy-local.sh` — telegraf/promtail/grafana |
| `release` | `inverter-control` | SSH Cerbo → `update.sh` |
| `release` | `inverter-dashboard` | Restart dashboard container |
| `push` / `release` / tag | `energy-data-rag-pipeline` | SSH `K3S_HOST` (default `h7`) → energy-rag redeploy |
| `push` / tag | `mqtt-observability-opentelemetry` | SSH `h7` → observability redeploy |
| GitLab push/tag | same project names | same k3s targets via `/webhook/gitlab` |

### k3s redeploy (end-to-end)

1. Push or tag on GitHub/GitLab for `energy-data-rag-pipeline` or `mqtt-observability-opentelemetry`.
2. Webhook verifies signature/token.
3. App SSHes to `K3S_HOST` (`h7`) and either:
   - runs `deploy/k3s/deploy.sh` if the checkout exists at `ENERGY_RAG_REMOTE_DIR` / `OBSERVABILITY_REMOTE_DIR`, or
   - `kubectl set image` / `rollout restart` via `sudo k3s kubectl`.
4. Pods roll in namespaces `energy-rag` / `observability`.

Env knobs (see `compose/.env.example`): `K3S_HOST`, `ENERGY_RAG_REMOTE_DIR`, `OBSERVABILITY_REMOTE_DIR`, `GITLAB_WEBHOOK_TOKEN`.

## GitLab webhook setup

1. In the GitLab project → **Settings → Webhooks**.
2. URL: `https://<your-tunnel-host>/webhook/gitlab` (same public hostname as GitHub, path `/webhook/gitlab`).
3. Secret token: value of `GITLAB_WEBHOOK_TOKEN` (sent as `X-Gitlab-Token`).
4. Trigger: **Push events** and **Tag push events** (or Releases if preferred).
5. SSL verification: enabled.
6. Ensure the Synology container has passwordless SSH to `h7` (same keys as for Cerbo).

## Cutover from inverter-monitoring

1. Build image on Synology from this repo
2. Copy SSH keys to `/volume1/docker/github-deploy-webhook/ssh-root`
3. Set `WEBHOOK_SECRET` and optionally `GITLAB_WEBHOOK_TOKEN` in Portainer / TF env
4. Stop legacy: `docker stop deploy-webhook`
5. `terraform apply` in `terraform-portainer-synology/deployments/github-deploy-webhook`
6. Point GitHub webhooks at `/webhook`; GitLab at `/webhook/gitlab`

## Security

- GitHub auth = `X-Hub-Signature-256` (`WEBHOOK_SECRET`)
- GitLab auth = `X-Gitlab-Token` (`GITLAB_WEBHOOK_TOKEN`)
- Tag names validated against a strict character set before remote shell use
- No Cloudflare Access JWT on the webhook hostname (GitHub/GitLab cannot send Access headers)
