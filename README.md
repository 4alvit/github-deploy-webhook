# github-deploy-webhook

Deploy webhook for Victron devices, Portainer stacks and k3s workloads.
Extracted from [`inverter-monitoring/webhook`](https://github.com/victron-venus/inverter-monitoring).

<!-- ci-release-process:start -->
## CI and deployment

See [local validation and deployment](docs/release-workflow.md) for commands and review requirements. Unavailable GitHub-hosted workflows have been removed. This repository does not publish application releases.
<!-- ci-release-process:end -->

## Runtime

The example runs on a Docker host, host port **`9001`**, as a **Portainer stack**
managed from an operator-selected Terraform checkout under
`deployments/github-deploy-webhook`.

| | |
|--|--|
| Host | Operator-configured Docker host |
| Port | `9001` → container `9000` |
| Container | `deploy-webhook` |
| Image | `github-deploy-webhook:latest` |
| Orchestration | Portainer + Terraform |
| Container user | `webhook`, UID/GID `10001:10001`, home `/home/webhook` |

## Explicit installation configuration

Copy `compose/.env.example` to an untracked environment file and configure the
reviewed SSH aliases, Portainer endpoint, Terraform checkout and Docker bind-mount
paths for your installation. The examples contain no deployment host defaults.
Missing `CERBO_HOST` or `K3S_HOST` disables only its SSH route; missing
`TF_DEPLOY_ROOT` disables Terraform routes before any command or secret read.
Optional empty k3s checkout paths select the existing kubectl fallback on the
explicitly configured host. Provider authentication remains independently required.

Before upgrading an existing installation, record its current effective values
in that private environment file, including values previously supplied by defaults.
Set all three host bind-mount variables to the existing directories; do not move
credentials or data as part of this configuration change. Render and review Compose
with `docker compose --env-file /private/path/webhook.env -f compose/docker-compose.yml config`
locally (its output may contain secrets). This source change does not deploy or
alter a running container, and automatic stable deployment remains off by default.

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

## Release and deployment policy

Deployment is manual by default. Keep `AUTO_DEPLOY_STABLE_RELEASES=false` in
Compose/Portainer, including when upgrading an existing installation. GitHub
branch pushes, tag pushes and successful `workflow_run` deliveries are
acknowledged as `ignored`. GitLab push/tag deliveries are also authenticated and
ignored. They never run Terraform, SSH, config synchronization or container
restarts.

A GitHub release can reach the existing deployment routes only when all of these
conditions hold:

- The action is `published`, with explicit `draft: false` and `prerelease: false`.
- The tag is exactly `vX.Y.Z`; nightly, beta, RC and build-metadata tags are rejected.
- The service has explicitly been started with `AUTO_DEPLOY_STABLE_RELEASES=true`.

Normal operation keeps that last switch off. In the application's repository,
validate and build a candidate using `python3 scripts/release.py check` and
`python3 scripts/release.py package`, then request an RC and promote its existing
artifacts with `python3 scripts/release.py stable --rc vX.Y.Z-rc.N`. Complete the
separate registry-promotion step, verify its published image digest, review the
infrastructure change, and run the existing operator deployment script or an
approved Terraform plan. Deployment helpers in `app/server.py` remain available
for explicit operator tools; receiving a webhook is not authorization to invoke
them.

For a controlled compatibility cutover, the switch may be enabled only after the
selected stable release's images have reached the registry. Redeliver that
published release from GitHub, verify the rollout, then restore the switch to
`false`. Do not leave the switch enabled for normal release publication: the
listener does not verify registry readiness and the release event can arrive
before registry promotion. GitLab and push/CI deployment stay disabled even
while the stable-release switch is enabled.

Opted-in stable releases keep the existing routing: inverter-control uses Cerbo;
energy-rag and lean observability use the configured k3s host; mapped Synology stacks use
Portainer/Terraform. k3s targets always take precedence over a conflicting
Portainer entry.

### Portainer / Terraform redeploy

For stacks already managed under `$TF_DEPLOY_ROOT/deployments/<slug>`:

1. An explicit operator action (or an opted-in stable release) calls `redeploy_portainer_stack(slug)`.
2. Prefer **SSH** to `TF_DEPLOY_HOST` (a host with Terraform + checkout + HCP token). If unset, run Terraform **locally** inside the container / on the NAS.
3. Command: `cd $TF_DEPLOY_ROOT/deployments/<slug> && terraform init -input=false && terraform apply -input=false -auto-approve`
4. Workspaces: org `victron-venus`, name `portainer-<slug>`, **execution-mode = local** (NAS unreachable from TFC remote agents).

#### Required env (never commit / never log)

| Variable | Purpose |
|----------|---------|
| `TF_TOKEN_app_terraform_io` or `TFE_TOKEN` | HCP Terraform API token (remote state) |
| `TF_VAR_portainer_api_key` | Portainer API key |
| `TF_VAR_portainer_url` / `PORTAINER_URL` | Explicit Portainer endpoint reachable from the Terraform execution host; no default |
| `TF_DEPLOY_ROOT` | Required Terraform checkout on the Terraform execution host; no default |
| `TF_DEPLOY_HOST` | Optional SSH target that runs Terraform (recommended until terraform is installed on the NAS / mounted into the image) |


### Stack secrets on Synology (webhook host)

When `TF_DEPLOY_HOST` is configured, Terraform runs over SSH on that host.
HCP workspace vars are **not** injected for `execution-mode = local`.

Keep secrets in the operator-configured `WEBHOOK_TF_SECRETS_DIR` on the Docker host (not in git):

```bash
$WEBHOOK_TF_SECRETS_DIR/portainer-<slug>.env
# chmod 600, TF_VAR_* lines; mounted read-only at /tf-secrets in the container
```

The webhook loads that file and exports the vars over SSH before apply.
Example: `portainer-inverter-monitoring.env` with `TF_VAR_influx_token`, etc.

Choose an explicit `TF_DEPLOY_ROOT` checkout. For local execution, install Terraform and mount the checkout and credentials into the container; leave `TF_DEPLOY_HOST` empty. For remote execution, configure `TF_DEPLOY_HOST` and its dedicated SSH credentials. Keep environment files and host paths outside Git.

### k3s redeploy (end-to-end)

1. Promote and publish the approved stable image, then authorize its deployment explicitly.
2. For an opted-in GitHub stable release, the webhook verifies its signature and stable metadata.
3. App SSHes to `K3S_HOST` and either:
   - runs `deploy/k3s/deploy.sh` if the checkout exists at `ENERGY_RAG_REMOTE_DIR` / `OBSERVABILITY_REMOTE_DIR`, or
   - `kubectl set image` / `rollout restart` via `sudo k3s kubectl`.
4. Pods roll in namespaces `energy-rag` / `observability`.

Env knobs (see `compose/.env.example`): `K3S_HOST`, `ENERGY_RAG_REMOTE_DIR`, `OBSERVABILITY_REMOTE_DIR`, `GITLAB_WEBHOOK_TOKEN`.

**Hard rule — k3s only (never Synology Portainer):** Explicit deployments and opted-in stable releases for
`energy-data-rag-pipeline` / `energy-rag` and `mqtt-observability-opentelemetry` /
`observability` are routed **only** to `redeploy_k3s()` → `K3S_HOST`. They are
**not** in `PORTAINER_STACK_TARGETS`; module load fails if those maps ever overlap,
and handlers always check `K3S_TARGETS` before Portainer so k3s wins on conflict.
After the migration, remove any leftover Synology compose/stacks for those apps —
do not re-add them as Portainer webhook targets.

**Separate stack:** Synology `inverter-monitoring` (grafana/loki/telegraf/promtail/influxdb)
stays on Synology Portainer+TF. That Grafana is not the lean observability stack on k3s
(prometheus/tempo/grafana).

## GitLab webhook setup

1. In the GitLab project → **Settings → Webhooks**.
2. URL: `https://<your-tunnel-host>/webhook/gitlab` (same public hostname as GitHub, path `/webhook/gitlab`).
3. Secret token: value of `GITLAB_WEBHOOK_TOKEN` (sent as `X-Gitlab-Token`).
4. Push and tag deliveries can be used to verify authentication only; they return `ignored` and do not deploy.
5. SSL verification: enabled.
6. Run deployment through reviewed operator scripts after stable registry promotion.

## Cutover from inverter-monitoring

1. Build image on Synology from this repo
2. Prepare the existing SSH/secrets directories and monitoring config write access for UID/GID `10001:10001`, following the non-root cutover below
3. Set `WEBHOOK_SECRET` and optionally `GITLAB_WEBHOOK_TOKEN` in Portainer / TF env
4. Stop legacy: `docker stop deploy-webhook`
5. `terraform apply` in `$TF_DEPLOY_ROOT/deployments/github-deploy-webhook`
6. Point GitHub webhooks at `/webhook`; GitLab at `/webhook/gitlab`
7. For TF redeploys: sync the Terraform checkout onto the NAS (or set `TF_DEPLOY_HOST`) and inject `TF_TOKEN_app_terraform_io` + `TF_VAR_portainer_api_key`

## Redeploy this webhook image (after merge)

Prepare the host permissions and both Compose definitions described below before
this coordinated image/stack cutover. Typical cutover on Synology uses local image
`github-deploy-webhook:latest`, Portainer stack `github-deploy-webhook`, and
`PullImage` false if the stack pins a local tag:

```bash
# on Synology — update the build checkout, then rebuild
cd "${WEBHOOK_BUILD_DIR:?Set the reviewed build checkout}"
git fetch origin && git checkout main && git pull --ff-only
/usr/local/bin/docker build -t github-deploy-webhook:latest -f app/Dockerfile app/
# then update/recreate the Portainer stack so it picks up the new local image
```

The `app/` build context includes `requirements.txt`, the single source of the
image's Flask and Gunicorn versions. CI installs the matching versions from
`requirements-ci.lock`, checks the real Gunicorn application configuration, and
builds the same Dockerfile. Update both dependency files together; the Dockerfile
must not carry a separate package pin. A source merge does not rebuild or deploy
the installed service.

## Non-root container cutover

The image and standalone Compose definition use UID/GID `10001:10001`. Application
code remains root-owned inside the image; Gunicorn runs as `webhook`. Set `WEBHOOK_SSH_DIR` to the existing credentials directory to avoid moving
credentials; it mounts read-only at `/home/webhook/.ssh`. `/tf-secrets` remains
read-only.

Before recreating the stack, review the dedicated directories and prepare their
ownership on the Synology host. These are operator commands, not startup actions;
no host permission changes are performed by the image or workflow. Back up the
current SSH configuration and record existing permissions first. Verify UID/GID
10001 is reserved for this service on this host.

```bash
# On Synology, after reviewing these exact paths.
webhook_ssh="${WEBHOOK_SSH_DIR:?Set the reviewed SSH directory}"
webhook_secrets="${WEBHOOK_TF_SECRETS_DIR:?Set the reviewed secrets directory}"
webhook_configs="${INVERTER_MONITORING_CONFIG_DIR:?Set the reviewed config directory}"

sudo mkdir -p "$webhook_ssh" "$webhook_secrets" "$webhook_configs/grafana/dashboards"
sudo chown -R 10001:10001 "$webhook_ssh" "$webhook_secrets"
sudo find "$webhook_ssh" "$webhook_secrets" -type d -exec chmod 700 {} +
sudo find "$webhook_ssh" "$webhook_secrets" -type f -exec chmod 600 {} +

# The primary monitoring sync creates/replaces two configs and dashboard JSON.
# Change only those writable paths; preserve the other services' data ownership.
sudo chown 10001:10001 "$webhook_configs" "$webhook_configs/grafana/dashboards"
sudo chmod u+rwx "$webhook_configs" "$webhook_configs/grafana/dashboards"
sudo find "$webhook_configs/grafana/dashboards" -maxdepth 1 -type f -name '*.json' -exec chown 10001:10001 {} +
sudo find "$webhook_configs/grafana/dashboards" -maxdepth 1 -type f -name '*.json' -exec chmod u+rw {} +
```

Preserve existing read/traverse access for Grafana, Telegraf and Promtail. In
particular, the parent `grafana` directory must remain traversable by UID 10001.
Check Synology ACLs as well as Unix modes: an ACL denial can still prevent access.
Do not recursively chown the monitoring directory, database volumes or other
service data. The existing `telegraf.conf` and `promtail.yml` files are replaced
through their writable parent directory, so their previous owner does not need
to change.

Update the mounted SSH `config` before cutover:

- Set an explicit existing remote `User` for each configured deployment SSH alias. The local account is now `webhook`, so an omitted `User`
  would select a different remote login.
- Change any `/root/.ssh/...` `IdentityFile`, `Include` or `UserKnownHostsFile`
  paths to `/home/webhook/.ssh/...` or home-relative paths. Use `IdentitiesOnly yes`
  and `BatchMode yes` for the dedicated deployment keys.
- Populate `known_hosts` from independently verified host keys before mounting it.
  Keep `StrictHostKeyChecking yes`; the read-only directory cannot save new keys
  or update known-host entries.

Both stack definitions must change together: `compose/docker-compose.yml` in this
repository and the configured Terraform checkout's `deployments/github-deploy-webhook/`
`compose.redacted.yml`. Materialize the latter into the ignored `compose.yml` used
by `main.tf`, preserving deployment-specific settings. Both require user
`10001:10001`, SSH mounted at `/home/webhook/.ssh:ro`, and no Docker socket mount.
Keep `AUTO_DEPLOY_STABLE_RELEASES=false` throughout the migration. Review the
Terraform plan before applying the updated stack.

After an operator starts the new container, verify its UID and `/health`, then
check that SSH configuration resolves the intended user/key and that the mounted
keys, known-host entries and required `/tf-secrets/portainer-<slug>.env` are
readable by UID 10001. Check write access to `/deploy` and
`/deploy/grafana/dashboards` without changing production files. These permissions
are required for the existing monitoring-config sync. SSH continues to execute
Terraform on `TF_DEPLOY_HOST`; `TF_DEPLOY_ROOT` remains a path on that remote host.
An explicitly configured local-Terraform setup must separately grant UID 10001
access to its mounted checkout and credentials.

The Docker-socket restart fallback is retired from the supported container
configuration. `run_deploy_script()` and `app/deploy-local.sh` remain legacy source
with no route callers; the image has no Docker socket access and Compose no
longer advertises `DEPLOY_SCRIPT`. Do not invoke that helper in the new container.
The primary paths remain SSH to Cerbo/k3s and monitoring-config synchronization
followed by Portainer/Terraform deployment.

## Security

- GitHub auth = `X-Hub-Signature-256` (`WEBHOOK_SECRET`)
- GitLab auth = `X-Gitlab-Token` (`GITLAB_WEBHOOK_TOKEN`)
- Tag / stack slug names validated against a strict character set before remote shell use
- No Cloudflare Access JWT on the webhook hostname (GitHub/GitLab cannot send Access headers)
- Never print Terraform / Portainer tokens

## CI runner selection

See [RUNNERS.md](RUNNERS.md) for GitHub-hosted / ephemeral self-hosted switching, smoke verification and legacy runner retirement.
