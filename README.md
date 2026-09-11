# github-deploy-webhook

Deploy webhook for Victron home lab (Cerbo / Synology / Portainer / **k3s on example-worker**).
Extracted from [`inverter-monitoring/webhook`](https://github.com/victron-venus/inverter-monitoring).

## Runtime

Runs on **the same Synology**, host port **`9001`**, as a **Portainer stack**
(managed by [`deployment-infrastructure`](https://github.com/example-org/deployment-infrastructure)
`deployments/github-deploy-webhook`).

| | |
|--|--|
| Host | Synology (`192.0.2.10`) |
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

Each delivery endpoint requires its own configured credential. If `WEBHOOK_SECRET`
is absent, `/webhook` returns HTTP 503; if `GITLAB_WEBHOOK_TOKEN` is absent,
`/webhook/gitlab` returns HTTP 503. Missing or invalid delivery credentials return
HTTP 401. Authentication happens before payload parsing or deployment dispatch.
`GET /health` remains available, and either provider can be configured independently.

**Existing installations:** deliveries are no longer accepted without a configured
server credential. Set the same GitHub secret or GitLab token in the service
environment and the corresponding provider's webhook settings before the next
service restart. An unused provider can remain unconfigured; its endpoint stays
disabled. GitHub signatures must authenticate the exact delivered body.

## Handlers

| Event | Repo / project | Action |
|-------|----------------|--------|
| `workflow_run` (CI success) | `inverter-monitoring` | Sync configs + **Portainer TF** `deployments/inverter-monitoring` (push alone waits for CI unless config-only) |
| `release` | `inverter-control` | SSH Cerbo → `update.sh` |
| `push` (main) | `deployment-infrastructure` | Per-stack **`terraform apply`** for each touched `deployments/<slug>/` (git pull on `TF_DEPLOY_HOST` first) |
| `release` / `push` / tag | `inverter-dashboard` | Pin `alvit/inverter-dashboard:<tag>` in compose on `TF_DEPLOY_HOST`, then Terraform apply |
| `release` / tag | `ottplay-foss` | Pin `alvit/ottplay-foss:<semver>` (strips leading `v`) + Terraform apply (`pull_image=true`) |
| `release` / tag | `solar-forecast-langgraph` | Pin `ghcr.io/4alvit/solar-forecast-langgraph:<semver>` (strips leading `v`) + Terraform apply (`pull_image=true`; GHCR package should be public) |
| `push` / `release` / tag | `energy-data-rag-pipeline` / `energy-rag` | SSH `K3S_HOST` (default `example-worker`) → energy-rag redeploy (**never** Portainer/Synology) |
| `push` / `release` / tag | `mqtt-observability-opentelemetry` / `observability` | SSH `example-worker` → observability (prometheus/tempo/grafana) redeploy (**never** Portainer/Synology) |
| GitLab push/tag | same project names | same k3s targets via `/webhook/gitlab` |

### Portainer / Terraform redeploy

For stacks already managed under `deployment-infrastructure/deployments/<slug>`:

1. Webhook calls `redeploy_portainer_stack(slug)`.
2. Prefer **SSH** to `TF_DEPLOY_HOST` (a host with Terraform + checkout + HCP token). If unset, run Terraform **locally** inside the container / on the NAS.
3. Command: `cd $TF_DEPLOY_ROOT/deployments/<slug> && terraform init -input=false && terraform apply -input=false -auto-approve`
4. Workspaces: org `victron-venus`, name `portainer-<slug>`, **execution-mode = local** (NAS unreachable from TFC remote agents).

#### Required env (never commit / never log)

| Variable | Purpose |
|----------|---------|
| `TF_TOKEN_app_terraform_io` or `TFE_TOKEN` | HCP Terraform API token (remote state) |
| `TF_VAR_portainer_api_key` | Portainer API key |
| `TF_VAR_portainer_url` / `PORTAINER_URL` | Default LAN `http://192.0.2.10:9000` (from container use host LAN IP, not `127.0.0.1`) |
| `TF_DEPLOY_ROOT` | Checkout of `deployment-infrastructure` (default `/volume1/docker/deployment-infrastructure`) |
| `TF_DEPLOY_HOST` | Optional SSH target that runs Terraform (recommended until terraform is installed on the NAS / mounted into the image) |


### Stack secrets on Synology (webhook host)

The webhook runs on Synology; `terraform apply` is SSH’d to `TF_DEPLOY_HOST`
(Mac). HCP workspace vars are **not** injected for `execution-mode = local`.

Keep secrets **on Synology** next to the webhook (not in git):

```bash
/volume1/docker/github-deploy-webhook/tf-secrets/portainer-<slug>.env
# chmod 600, TF_VAR_* lines; mounted read-only at /tf-secrets in the container
```

The webhook loads that file and exports the vars over SSH before apply.
Example: `portainer-inverter-monitoring.env` with `TF_VAR_influx_token`, etc.

Recommended NAS layout: sync `deployment-infrastructure` to `/volume1/docker/deployment-infrastructure`, install a terraform binary on the NAS (or mount one), set `TF_DEPLOY_HOST` empty and mount root + credentials into the webhook container — **or** keep apply on the Mac via `TF_DEPLOY_HOST` with passwordless SSH from the container.

### k3s redeploy (end-to-end)

1. Push or tag on GitHub/GitLab for `energy-data-rag-pipeline` or `mqtt-observability-opentelemetry`.
2. Webhook verifies signature/token.
3. App SSHes to `K3S_HOST` (`example-worker`) and either:
   - runs `deploy/k3s/deploy.sh` if the checkout exists at `ENERGY_RAG_REMOTE_DIR` / `OBSERVABILITY_REMOTE_DIR`, or
   - `kubectl set image` / `rollout restart` via `sudo k3s kubectl`.
4. Pods roll in namespaces `energy-rag` / `observability`.

Env knobs (see `compose/.env.example`): `K3S_HOST`, `ENERGY_RAG_REMOTE_DIR`, `OBSERVABILITY_REMOTE_DIR`, `GITLAB_WEBHOOK_TOKEN`.

**Hard rule — k3s only (never Synology Portainer):** Releases, tags, and pushes for
`energy-data-rag-pipeline` / `energy-rag` and `mqtt-observability-opentelemetry` /
`observability` are routed **only** to `redeploy_k3s()` → `K3S_HOST` (example-worker). They are
**not** in `PORTAINER_STACK_TARGETS`; module load fails if those maps ever overlap,
and handlers always check `K3S_TARGETS` before Portainer so k3s wins on conflict.
After the migration, remove any leftover Synology compose/stacks for those apps —
do not re-add them as Portainer webhook targets.

**Separate stack:** Synology `inverter-monitoring` (grafana/loki/telegraf/promtail/influxdb)
stays on Synology Portainer+TF. That Grafana is not the lean observability stack on example-worker
(prometheus/tempo/grafana).

## GitLab webhook setup

1. In the GitLab project → **Settings → Webhooks**.
2. URL: `https://<your-tunnel-host>/webhook/gitlab` (same public hostname as GitHub, path `/webhook/gitlab`).
3. Secret token: value of `GITLAB_WEBHOOK_TOKEN` (sent as `X-Gitlab-Token`).
4. Trigger: **Push events** and **Tag push events** (or Releases if preferred).
5. SSL verification: enabled.
6. Ensure the Synology container has passwordless SSH to `example-worker` (same keys as for Cerbo).

## Cutover from inverter-monitoring

1. Build image on Synology from this repo
2. Copy SSH keys to `/volume1/docker/github-deploy-webhook/ssh-root`
3. Set `WEBHOOK_SECRET` and optionally `GITLAB_WEBHOOK_TOKEN` in Portainer / TF env
4. Stop legacy: `docker stop deploy-webhook`
5. `terraform apply` in `deployment-infrastructure/deployments/github-deploy-webhook`
6. Point GitHub webhooks at `/webhook`; GitLab at `/webhook/gitlab`
7. For TF redeploys: sync `deployment-infrastructure` onto the NAS (or set `TF_DEPLOY_HOST`) and inject `TF_TOKEN_app_terraform_io` + `TF_VAR_portainer_api_key`

## Redeploy this webhook image (after merge)

Typical cutover on Synology (local image `github-deploy-webhook:latest`, Portainer
stack `github-deploy-webhook`, `PullImage` false if the stack pins a local tag):

```bash
# on Synology — update the build checkout, then rebuild
cd /volume1/docker/github-deploy-webhook/build
git fetch origin && git checkout main && git pull --ff-only
/usr/local/bin/docker build -t github-deploy-webhook:latest -f app/Dockerfile app/
# then update/recreate the Portainer stack so it picks up the new local image
```

## Security

- GitHub auth = `X-Hub-Signature-256` (`WEBHOOK_SECRET`)
- GitLab auth = `X-Gitlab-Token` (`GITLAB_WEBHOOK_TOKEN`)
- Tag / stack slug names validated against a strict character set before remote shell use
- No Cloudflare Access JWT on the webhook hostname (GitHub/GitLab cannot send Access headers)
- Never print Terraform / Portainer tokens
