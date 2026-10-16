#!/usr/bin/env python3
"""
Deploy webhook listener (GitHub + GitLab) for Victron home lab.

Handles:
- GitHub HMAC (X-Hub-Signature-256 / WEBHOOK_SECRET)
- GitLab token (X-Gitlab-Token / GITLAB_WEBHOOK_TOKEN)
- published stable release routing only after explicit deployment opt-in
- push, tag and workflow completion deliveries never deploy

Routing invariant: energy-rag and lean observability (prometheus/tempo/grafana
on k3s) MUST never be Portainer/Synology targets. Synology inverter-monitoring
Grafana/Loki/Telegraf is a separate stack. Handlers always consult K3S_TARGETS
before PORTAINER_STACK_TARGETS so k3s wins if a mistaken Portainer mapping is
ever added; module load fails if the maps overlap.

Run with: python server.py
"""

import base64
import hashlib
import hmac
import logging
import os
import re
import shlex
import subprocess

from flask import Flask, jsonify, request

app = Flask(__name__)
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Configuration
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")
GITLAB_WEBHOOK_TOKEN = os.environ.get("GITLAB_WEBHOOK_TOKEN", "")
DEPLOY_SCRIPT = os.environ.get("DEPLOY_SCRIPT", "/app/deploy-local.sh")
# Disabled by default: registry publication and deployment are separate operator steps.
AUTO_DEPLOY_STABLE_RELEASES = (
    os.environ.get("AUTO_DEPLOY_STABLE_RELEASES", "false").lower() == "true"
)
STABLE_TAG_PATTERN = re.compile(
    r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
)

CERBO_HOST = os.environ.get("CERBO_HOST", "")
K3S_HOST = os.environ.get("K3S_HOST", "")

# Remote paths on K3S_HOST (clone or sync these on the node, or use kubectl set image).
ENERGY_RAG_REMOTE_DIR = os.environ.get("ENERGY_RAG_REMOTE_DIR", "")
OBSERVABILITY_REMOTE_DIR = os.environ.get("OBSERVABILITY_REMOTE_DIR", "")

# Terraform → Portainer redeploy (Synology stacks already in Portainer)
# Prefer SSH to TF_DEPLOY_HOST (Mac/NAS with terraform + checkout). If unset, try local.
TF_DEPLOY_HOST = os.environ.get("TF_DEPLOY_HOST", "")
TF_DEPLOY_ROOT = os.environ.get("TF_DEPLOY_ROOT", "")
PORTAINER_URL = os.environ.get("PORTAINER_URL", "")
# Per-stack Terraform secrets on the Synology webhook host (mounted into the
# container). Files: $TF_SECRETS_DIR/portainer-<slug>.env with TF_VAR_* lines.
# Loaded here and exported over SSH to TF_DEPLOY_HOST — terraform runs on the
# Mac, but secrets live next to the webhook on Synology (never in git).
TF_SECRETS_DIR = os.environ.get("TF_SECRETS_DIR", "/tf-secrets")
# TF_TOKEN_app_terraform_io / TFE_TOKEN and TF_VAR_portainer_api_key must be in
# the process env (or stack secrets file) — never log them.

TAG_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

# GitHub/GitLab repo name → Portainer stack slug (Terraform deployments/<slug>)
# Do NOT list energy-rag / observability repos here (see K3S_ONLY_REPOS).
PORTAINER_STACK_TARGETS = {
    # Repo name → deployments/<slug>. Terraform checkout handles
    # compose-only stacks (frigate, hls-proxy, …).
    "inverter-dashboard": "inverter-dashboard",
    "inverter-monitoring": "inverter-monitoring",
    "inverter-gateway": "inverter-gateway",
    "venus-alert-bridge": "venus-alert-bridge",
    "solar-forecast-langgraph": "solar-forecast",
    "ottplay-foss": "ottplay-foss",
}

# stack_slug → (image name without tag, strip leading v for registry semver tags)
# ottplay: Docker Hub alvit/ottplay-foss (CI docker-publish semver strips v; musl/Alpine)
# solar: GHCR ghcr.io/4alvit/solar-forecast-langgraph (CI docker-publish; prefer public package)
# inverter-dashboard: Docker Hub alvit/inverter-dashboard
PORTAINER_IMAGE_TARGETS = {
    "ottplay-foss": ("alvit/ottplay-foss", True),
    "solar-forecast": ("ghcr.io/4alvit/solar-forecast-langgraph", True),
    "inverter-dashboard": ("alvit/inverter-dashboard", True),
}

# Map GitHub/GitLab project names → k3s deploy targets on the configured host.
# energy-rag + lean observability (prometheus/tempo/grafana) deploy ONLY via
# redeploy_k3s() → K3S_HOST. Never add these repos to PORTAINER_STACK_TARGETS —
# Synology inverter-monitoring Grafana is a separate Portainer stack.
K3S_TARGETS = {
    "energy-data-rag-pipeline": "energy-rag",
    "energy-rag": "energy-rag",
    "mqtt-observability-opentelemetry": "observability",
    "observability": "observability",
}

# Explicit allowlist of repos that must never hit Synology Portainer.
K3S_ONLY_REPOS = frozenset(K3S_TARGETS.keys())

_overlap = K3S_ONLY_REPOS & frozenset(PORTAINER_STACK_TARGETS.keys())
if _overlap:
    raise RuntimeError(
        "K3S_ONLY_REPOS must not appear in PORTAINER_STACK_TARGETS: "
        + ", ".join(sorted(_overlap))
    )


def verify_github_signature(payload: bytes, signature: str) -> bool:
    """Verify GitHub webhook HMAC signature."""
    if not WEBHOOK_SECRET:
        return False

    if not re.fullmatch(r"sha256=[0-9a-f]{64}", signature):
        return False

    expected = (
        "sha256="
        + hmac.new(WEBHOOK_SECRET.encode(), payload, hashlib.sha256).hexdigest()
    )
    return hmac.compare_digest(expected, signature)


def verify_gitlab_token(token: str) -> bool:
    """Verify GitLab X-Gitlab-Token against GITLAB_WEBHOOK_TOKEN."""
    if not GITLAB_WEBHOOK_TOKEN:
        return False
    if not token:
        return False
    return hmac.compare_digest(
        token.encode("utf-8"), GITLAB_WEBHOOK_TOKEN.encode("utf-8")
    )


def run_command(cmd: list, timeout: int = 300) -> tuple:
    """Run command and return (success, output)."""
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=False
        )
        return result.returncode == 0, result.stdout + result.stderr
    except subprocess.TimeoutExpired:
        return False, "Command timed out"
    except Exception as e:  # noqa: BLE001
        logger.warning("Deploy command failed: %s", e)
        return False, str(e)


def sanitize_for_logging(value: str) -> str:
    """Sanitize user input for logging."""
    if not value:
        return "<empty>"
    if all(c.isalnum() or c in "-_" for c in value):
        return value[:50]
    return base64.b64encode(value.encode("utf-8")).decode("ascii")[:50]


def update_inverter_control(tag: str) -> tuple:
    """Update inverter-control on Cerbo via SSH."""
    if not TAG_PATTERN.fullmatch(tag):
        logger.warning("Rejected release tag with invalid format")
        return False, "Failed: invalid tag format"

    if not CERBO_HOST.strip():
        return False, "Failed: CERBO_HOST is not configured"

    version_expected = tag.removeprefix("v")
    logger.info("Updating inverter-control to %s", sanitize_for_logging(tag))

    commands = [
        (
            "set -e; "
            "DEPLOY=/data/.inverter-control-deploy; "
            'rm -rf "$DEPLOY"; mkdir -p "$DEPLOY"; '
            f"curl -fsSL 'https://codeload.github.com/victron-venus/inverter-control/tar.gz/refs/tags/{tag}' "
            '| tar -xz -C "$DEPLOY" --strip-components=1; '
            'sh "$DEPLOY/update.sh"; '
            'rm -rf "$DEPLOY"'
        ),
        f'[ "$(cat /data/inverter-control/version 2>/dev/null)" = "{version_expected}" ]',
    ]

    for cmd in commands:
        success, output = run_command(["ssh", CERBO_HOST, cmd])
        if not success:
            logger.warning("Control update failed: %s", sanitize_for_logging(output))
            return False, "Failed: see server logs"

    return True, f"Updated to {tag}"


def _tf_path_export() -> str:
    """Non-interactive SSH on macOS often lacks Homebrew in PATH."""
    return "export PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"


def _terraform_pull_cmd() -> str:
    """Update TF_DEPLOY_ROOT to origin/main so apply sees the triggering commit."""
    root = TF_DEPLOY_ROOT.rstrip("/")
    return (
        "set -euo pipefail; "
        f"{_tf_path_export()}; "
        f"cd {shlex.quote(root)} && "
        "git fetch origin main && "
        "git checkout -B main origin/main"
    )


def _terraform_apply_cmd(stack_slug: str) -> str:
    """Shell snippet: init+apply one stack under TF_DEPLOY_ROOT/deployments/<slug>.

    Secrets are loaded on the Synology webhook (see load_stack_tf_vars) and
    exported over SSH — not sourced from the Mac home directory.
    """
    root = TF_DEPLOY_ROOT.rstrip("/")
    return (
        "set -euo pipefail; "
        f"{_tf_path_export()}; "
        f"cd {shlex.quote(root)}/deployments/{stack_slug} && "
        "terraform init -input=false && "
        "terraform apply -input=false -auto-approve"
    )


def load_stack_tf_vars(stack_slug: str) -> dict:
    """Read TF_VAR_* from Synology-mounted secrets file for a stack slug."""
    if not SLUG_PATTERN.fullmatch(stack_slug):
        return {}
    path = os.path.join(TF_SECRETS_DIR, f"portainer-{stack_slug}.env")
    if not os.path.isfile(path):
        return {}
    out = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                if not key.startswith("TF_VAR_"):
                    continue
                if not re.fullmatch(r"TF_VAR_[A-Za-z_][A-Za-z0-9_]*", key):
                    continue
                val = val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                    val = val[1:-1]
                out[key] = val
    except OSError as exc:
        logger.warning(
            "Failed reading stack secrets file: %s", sanitize_for_logging(str(exc))
        )
        return {}
    return out


def slugs_from_github_push(payload: dict) -> list:
    """Unique deployments/<slug> touched in a push (skips _orphans)."""
    found = []
    seen = set()
    path_re = re.compile(r"(?:^|/)deployments/([a-z0-9][a-z0-9_-]{0,63})/")
    for commit in payload.get("commits") or []:
        for key in ("added", "modified", "removed"):
            for path in commit.get(key) or []:
                match = path_re.search(path)
                if not match:
                    continue
                slug = match.group(1)
                if slug == "_orphans" or not SLUG_PATTERN.fullmatch(slug):
                    continue
                if slug not in seen:
                    seen.add(slug)
                    found.append(slug)
    return found


def redeploy_portainer_stack(stack_slug: str, extra_env=None) -> tuple:
    """Redeploy a Portainer-managed stack via Terraform apply (local exec + HCP state).

    Prefer SSH to TF_DEPLOY_HOST when set; otherwise run terraform locally
    (e.g. when the webhook image mounts the checkout + terraform binary).
    """
    if not SLUG_PATTERN.fullmatch(stack_slug):
        logger.warning("Rejected stack_slug with invalid format")
        return False, "Failed: invalid stack slug"
    if not TF_DEPLOY_ROOT.strip().rstrip("/"):
        return False, "Failed: TF_DEPLOY_ROOT is not configured"

    env_exports = []
    if PORTAINER_URL:
        env_exports.append(f"export TF_VAR_portainer_url={shlex.quote(PORTAINER_URL)}")
    # Pass through tokens already in this process env without logging values.
    for key in (
        "TF_TOKEN_app_terraform_io",
        "TFE_TOKEN",
        "TF_VAR_portainer_api_key",
        "PORTAINER_API_KEY",
    ):
        val = os.environ.get(key)
        if val:
            if key == "PORTAINER_API_KEY" and not os.environ.get(
                "TF_VAR_portainer_api_key"
            ):
                env_exports.append(
                    f"export TF_VAR_portainer_api_key={shlex.quote(val)}"
                )
            elif key != "PORTAINER_API_KEY":
                env_exports.append(f"export {key}={shlex.quote(val)}")
    # Stack secrets from Synology ($TF_SECRETS_DIR/portainer-<slug>.env)
    for key, val in load_stack_tf_vars(stack_slug).items():
        env_exports.append(f"export {key}={shlex.quote(val)}")

    if extra_env:
        for k, v in extra_env.items():
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
                return False, "Failed: invalid env name"
            env_exports.append(f"export {k}={shlex.quote(str(v))}")

    # Pull checkout first so apply matches the triggering commit, then apply.
    pull_remote = "; ".join(env_exports + [_terraform_pull_cmd()])
    apply_remote = "; ".join(env_exports + [_terraform_apply_cmd(stack_slug)])
    logger.info(
        "Portainer TF redeploy slug=%s host=%s root=%s",
        sanitize_for_logging(stack_slug),
        sanitize_for_logging(TF_DEPLOY_HOST or "local"),
        sanitize_for_logging(TF_DEPLOY_ROOT),
    )

    def _run_remote(remote: str):
        if TF_DEPLOY_HOST:
            return run_command(["ssh", TF_DEPLOY_HOST, remote], timeout=600)
        return run_command(["bash", "-lc", remote], timeout=600)

    success, output = _run_remote(pull_remote)
    if not success:
        logger.warning("TF git pull failed: %s", sanitize_for_logging(output))
        return False, "Failed: git pull on TF host (see server logs)"

    success, output = _run_remote(apply_remote)

    if not success:
        logger.warning("TF redeploy failed: %s", sanitize_for_logging(output))
        return False, "Failed: see server logs"
    return True, f"Terraform applied stack {stack_slug}"


def _normalize_image_tag(tag: str, strip_v: bool) -> str:
    """Map a git release tag to a container image tag."""
    if strip_v and len(tag) > 1 and tag.startswith("v") and tag[1].isdigit():
        return tag[1:]
    return tag


def pin_compose_image_on_tf_host(stack_slug: str, image_name: str, tag: str) -> tuple:
    """Materialize compose.yml from redacted and pin image:name:tag on TF host.

    compose.yml is gitignored (may hold secrets on some stacks); redacted is
    committed. Release deploys copy redacted → compose then rewrite the image line
    so Portainer gets a concrete tag (not only an env hint).
    """
    if not SLUG_PATTERN.fullmatch(stack_slug):
        return False, "Failed: invalid stack slug"
    if not TAG_PATTERN.fullmatch(tag):
        return False, "Failed: invalid tag format"
    if not re.fullmatch(r"[A-Za-z0-9_./-]+", image_name):
        return False, "Failed: invalid image name"
    if not TF_DEPLOY_ROOT.strip().rstrip("/"):
        return False, "Failed: TF_DEPLOY_ROOT is not configured"

    root = TF_DEPLOY_ROOT.rstrip("/")
    # Python pin on the remote host — avoid sed quoting pitfalls.
    py = (
        "import re, pathlib, sys\n"
        f"tag = {tag!r}\n"
        f"image = {image_name!r}\n"
        "p = pathlib.Path('compose.yml')\n"
        "text = p.read_text()\n"
        "pat = re.compile(r'(^\\s*image:\\s*)' + re.escape(image) + r'(?::\\S+|@\\S+)?\\s*$', re.M)\n"
        "new, n = pat.subn(r'\\g<1>' + image + ':' + tag, text)\n"
        "if n != 1:\n"
        "    sys.stderr.write(f'pin failed: expected 1 image line for {image}, got {n}\\n')\n"
        "    sys.exit(1)\n"
        "p.write_text(new)\n"
        "print(f'pinned {image}:{tag}')\n"
    )
    remote = (
        "set -euo pipefail; "
        f"{_tf_path_export()}; "
        f"cd {shlex.quote(root)}/deployments/{stack_slug} && "
        "if [ ! -f compose.redacted.yml ]; then "
        "  echo 'missing compose.redacted.yml' >&2; exit 1; "
        "fi; "
        "cp -f compose.redacted.yml compose.yml; "
        f"python3 -c {shlex.quote(py)}"
    )
    logger.info(
        "Pinning compose image slug=%s image=%s tag=%s",
        sanitize_for_logging(stack_slug),
        sanitize_for_logging(image_name),
        sanitize_for_logging(tag),
    )
    if TF_DEPLOY_HOST:
        return run_command(["ssh", TF_DEPLOY_HOST, remote], timeout=120)
    return run_command(["bash", "-lc", remote], timeout=120)


def deploy_portainer_image_release(stack_slug: str, tag: str) -> tuple:
    """Pull TF checkout, pin image tag in compose, then terraform apply.

    Order matters: pin after git pull so origin/main compose.redacted is the base.
    """
    if not SLUG_PATTERN.fullmatch(stack_slug):
        return False, "Failed: invalid stack slug"
    if not TAG_PATTERN.fullmatch(tag):
        logger.warning("Rejected release tag with invalid format")
        return False, "Failed: invalid tag format"
    if not TF_DEPLOY_ROOT.strip().rstrip("/"):
        return False, "Failed: TF_DEPLOY_ROOT is not configured"

    image_info = PORTAINER_IMAGE_TARGETS.get(stack_slug)
    image_tag = tag
    if image_info:
        image_name, strip_v = image_info
        image_tag = _normalize_image_tag(tag, strip_v)

    extra = {"TF_VAR_image_tag": image_tag}
    if stack_slug == "inverter-dashboard":
        extra["INVERTER_DASHBOARD_TAG"] = image_tag

    env_exports = []
    if PORTAINER_URL:
        env_exports.append(f"export TF_VAR_portainer_url={shlex.quote(PORTAINER_URL)}")
    for key in (
        "TF_TOKEN_app_terraform_io",
        "TFE_TOKEN",
        "TF_VAR_portainer_api_key",
        "PORTAINER_API_KEY",
    ):
        val = os.environ.get(key)
        if val:
            if key == "PORTAINER_API_KEY" and not os.environ.get(
                "TF_VAR_portainer_api_key"
            ):
                env_exports.append(
                    f"export TF_VAR_portainer_api_key={shlex.quote(val)}"
                )
            elif key != "PORTAINER_API_KEY":
                env_exports.append(f"export {key}={shlex.quote(val)}")
    for key, val in load_stack_tf_vars(stack_slug).items():
        env_exports.append(f"export {key}={shlex.quote(val)}")
    for k, v in extra.items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
            return False, "Failed: invalid env name"
        env_exports.append(f"export {k}={shlex.quote(str(v))}")

    def _run_remote(remote: str):
        if TF_DEPLOY_HOST:
            return run_command(["ssh", TF_DEPLOY_HOST, remote], timeout=600)
        return run_command(["bash", "-lc", remote], timeout=600)

    logger.info(
        "Updating Portainer stack via Terraform (slug=%s tag=%s)",
        sanitize_for_logging(stack_slug),
        sanitize_for_logging(image_tag),
    )

    pull_remote = "; ".join(env_exports + [_terraform_pull_cmd()])
    success, output = _run_remote(pull_remote)
    if not success:
        logger.warning("TF git pull failed: %s", sanitize_for_logging(output))
        return False, "Failed: git pull on TF host (see server logs)"

    if image_info:
        image_name, _strip = image_info
        ok, msg = pin_compose_image_on_tf_host(stack_slug, image_name, image_tag)
        if not ok:
            logger.warning("Compose image pin failed: %s", sanitize_for_logging(msg))
            return False, "Failed: compose image pin (see server logs)"

    apply_remote = "; ".join(env_exports + [_terraform_apply_cmd(stack_slug)])
    success, output = _run_remote(apply_remote)
    if not success:
        logger.warning("TF redeploy failed: %s", sanitize_for_logging(output))
        return False, "Failed: see server logs"
    return True, f"Terraform applied stack {stack_slug} image_tag={image_tag}"


def update_inverter_dashboard(tag: str) -> tuple:
    """Update inverter-dashboard Portainer stack via pin + Terraform apply."""
    return deploy_portainer_image_release("inverter-dashboard", tag)


def redeploy_k3s(target: str, tag: str = "latest") -> tuple:
    """SSH to K3S_HOST and redeploy energy-rag or observability.

    Prefers remote deploy.sh when the checkout exists; falls back to
    kubectl set image / rollout restart.
    """
    if not TAG_PATTERN.fullmatch(tag):
        return False, "Failed: invalid tag format"
    if not K3S_HOST.strip():
        return False, "Failed: K3S_HOST is not configured"

    logger.info(
        "k3s redeploy target=%s tag=%s host=%s",
        sanitize_for_logging(target),
        sanitize_for_logging(tag),
        sanitize_for_logging(K3S_HOST),
    )

    if target == "energy-rag":
        remote = (
            "set -e; "
            f"TAG={shlex.quote(tag)}; "
            f"DIR={shlex.quote(ENERGY_RAG_REMOTE_DIR)}; "
            'if [ -n "$DIR" ] && [ -x "$DIR/deploy/k3s/deploy.sh" ]; then '
            '  export TAG KUBECTL="sudo k3s kubectl"; '
            '  "$DIR/deploy/k3s/deploy.sh"; '
            "else "
            "  sudo k3s kubectl -n energy-rag set image deployment/api "
            f"api=ghcr.io/4alvit/energy-data-rag-pipeline:{tag}; "
            "  sudo k3s kubectl -n energy-rag set image deployment/mcp "
            f"mcp=ghcr.io/4alvit/energy-data-rag-pipeline:{tag}; "
            "  sudo k3s kubectl -n energy-rag set image deployment/fcc "
            f"fcc=ghcr.io/4alvit/free-claude-code:{tag}; "
            "  sudo k3s kubectl -n energy-rag rollout restart "
            "deployment/api deployment/mcp deployment/fcc; "
            "fi"
        )
    elif target == "observability":
        remote = (
            "set -e; "
            f"DIR={shlex.quote(OBSERVABILITY_REMOTE_DIR)}; "
            'if [ -n "$DIR" ] && [ -x "$DIR/deploy/k3s/deploy.sh" ]; then '
            '  export KUBECTL="sudo k3s kubectl"; '
            '  "$DIR/deploy/k3s/deploy.sh"; '
            "else "
            "  sudo k3s kubectl -n observability rollout restart "
            "deployment/prometheus deployment/tempo deployment/grafana; "
            "fi"
        )
    else:
        return False, f"Unknown k3s target: {target}"

    success, output = run_command(["ssh", K3S_HOST, remote], timeout=600)
    if not success:
        logger.warning("k3s redeploy failed: %s", sanitize_for_logging(output))
        return False, "Failed: see server logs"
    return True, f"Redeployed {target} (tag={tag})"


def sync_inverter_monitoring_configs() -> tuple:
    """Pull telegraf/promtail/grafana dashboards into /deploy (NAS bind mount).

    Configs are bind-mounted from the configured host directory; Terraform
    only refreshes the Portainer stack definition. Sync files first, then
    redeploy_portainer_stack("inverter-monitoring").
    """
    deploy_dir = os.environ.get("INVERTER_MONITORING_DEPLOY_DIR", "/deploy")
    github_raw = os.environ.get(
        "INVERTER_MONITORING_GITHUB_RAW",
        "https://raw.githubusercontent.com/victron-venus/inverter-monitoring/main",
    )
    api_dashboards = (
        "https://api.github.com/repos/victron-venus/inverter-monitoring/"
        "contents/grafana/dashboards"
    )

    try:
        os.makedirs(deploy_dir, exist_ok=True)
        for name in ("telegraf.conf", "promtail.yml"):
            dest = os.path.join(deploy_dir, name)
            tmp = dest + ".new"
            success, output = run_command(
                [
                    "curl",
                    "-sSL",
                    "--proto",
                    "=https",
                    "--tlsv1.2",
                    f"{github_raw}/{name}",
                    "-o",
                    tmp,
                ],
                timeout=120,
            )
            if not success:
                logger.warning(
                    "Config download failed for %s: %s",
                    name,
                    sanitize_for_logging(output),
                )
                return False, f"Failed downloading {name}"
            os.replace(tmp, dest)

        dash_dir = os.path.join(deploy_dir, "grafana", "dashboards")
        os.makedirs(dash_dir, exist_ok=True)
        success, listing = run_command(
            ["curl", "-sSL", "--proto", "=https", "--tlsv1.2", api_dashboards],
            timeout=120,
        )
        if not success:
            logger.warning(
                "Dashboard listing failed: %s", sanitize_for_logging(listing)
            )
            return False, "Failed listing dashboards"

        import json as _json

        try:
            entries = _json.loads(listing)
        except Exception:  # noqa: BLE001
            return False, "Failed parsing dashboard listing"

        for entry in entries if isinstance(entries, list) else []:
            name = entry.get("name") or ""
            if not name.endswith(".json"):
                continue
            if not re.fullmatch(r"[A-Za-z0-9._-]{1,200}", name):
                continue
            dest = os.path.join(dash_dir, name)
            success, output = run_command(
                [
                    "curl",
                    "-sSL",
                    "--proto",
                    "=https",
                    "--tlsv1.2",
                    f"{github_raw}/grafana/dashboards/{name}",
                    "-o",
                    dest,
                ],
                timeout=120,
            )
            if not success:
                logger.warning(
                    "Dashboard download failed for %s", sanitize_for_logging(name)
                )
                return False, f"Failed downloading dashboard {name}"

        logger.info(
            "Synced inverter-monitoring configs into %s",
            sanitize_for_logging(deploy_dir),
        )
        return True, "configs synced"
    except Exception as e:  # noqa: BLE001
        logger.warning("Config sync failed: %s", e)
        return False, "Failed: config sync error"


def run_deploy_script():
    """DEPRECATED fallback: docker.sock restarts for inverter-monitoring.

    Primary path is sync_inverter_monitoring_configs() + redeploy_portainer_stack().
    Kept only as emergency fallback if Portainer/TF is unavailable.
    """
    try:
        result = subprocess.run(
            [DEPLOY_SCRIPT], capture_output=True, text=True, timeout=300, check=False
        )
        if result.returncode == 0:
            logger.info("Deploy successful")
            return jsonify({"status": "deployed"})
        logger.error("Deploy failed: %s", sanitize_for_logging(result.stderr))
        return jsonify({"status": "failed", "error": "deploy failed"}), 500
    except subprocess.TimeoutExpired:
        logger.exception("Deploy timed out")
        return jsonify({"status": "timeout"}), 500


@app.route("/health", methods=["GET"])
def health():
    """Health check endpoint."""
    return jsonify({"status": "ok"})


@app.route("/webhook", methods=["POST"])
def webhook():
    """GitHub webhook endpoint (HMAC)."""
    if not WEBHOOK_SECRET:
        logger.error("GitHub webhook disabled: WEBHOOK_SECRET is not configured")
        return jsonify({"error": "GitHub webhook secret is not configured"}), 503

    signature = request.headers.get("X-Hub-Signature-256", "")
    if not verify_github_signature(request.data, signature):
        logger.warning("Invalid GitHub webhook signature")
        return jsonify({"error": "Invalid signature"}), 401

    raw_event = request.headers.get("X-GitHub-Event", "")
    event = sanitize_for_logging(raw_event)
    logger.info("Received GitHub %s event", event)

    if event == "release":
        return handle_github_release(request.json or {})
    if event == "push":
        return handle_github_push(request.json or {})
    if event == "workflow_run":
        return handle_github_workflow_run(request.json or {})

    logger.info("Ignoring GitHub event: %s", event)
    return jsonify({"status": "ignored", "event": event})


@app.route("/webhook/gitlab", methods=["POST"])
def webhook_gitlab():
    """GitLab webhook endpoint (X-Gitlab-Token)."""
    if not GITLAB_WEBHOOK_TOKEN:
        logger.error("GitLab webhook disabled: GITLAB_WEBHOOK_TOKEN is not configured")
        return jsonify({"error": "GitLab webhook token is not configured"}), 503

    token = request.headers.get("X-Gitlab-Token", "")
    if not verify_gitlab_token(token):
        logger.warning("Invalid GitLab webhook token")
        return jsonify({"error": "Invalid token"}), 401

    payload = request.json or {}
    event = sanitize_for_logging(
        request.headers.get("X-Gitlab-Event", payload.get("object_kind", ""))
    )
    logger.info("Received GitLab %s event", event)

    # Authentication is still mandatory even though GitLab push/tag delivery
    # cannot authorize a release or deployment in the promoted-artifact workflow.
    return jsonify(
        {"status": "ignored", "reason": "GitLab automatic deployment disabled"}
    )


def route_k3s_or_ignore(repo: str, tag: str = "latest"):
    """Route by project name: K3S_TARGETS first, then PORTAINER_STACK_TARGETS.

    energy-rag / observability must never fall through to Portainer; k3s wins
    if both maps ever listed the same repo (module load also asserts no overlap).
    """
    target = K3S_TARGETS.get(repo)
    if target:
        success, msg = redeploy_k3s(target, tag=tag or "latest")
        status = "deployed" if success else "failed"
        code = 200 if success else 500
        return jsonify(
            {
                "status": status,
                "target": target,
                "tag": tag,
                "message": msg,
                "via": "k3s",
            }
        ), code

    if repo in PORTAINER_STACK_TARGETS:
        slug = PORTAINER_STACK_TARGETS[repo]
        if slug in PORTAINER_IMAGE_TARGETS and tag and tag != "latest":
            success, msg = deploy_portainer_image_release(slug, tag)
        else:
            success, msg = redeploy_portainer_stack(slug)
        status = "deployed" if success else "failed"
        code = 200 if success else 500
        return jsonify(
            {
                "status": status,
                "stack": slug,
                "tag": tag,
                "message": msg,
                "via": "portainer",
            }
        ), code

    logger.info("No deploy target for repo=%s", sanitize_for_logging(repo))
    return jsonify({"status": "ignored", "repo": sanitize_for_logging(repo)})


def deploy_inverter_monitoring_portainer() -> tuple:
    """Sync bind-mounted configs then terraform apply Portainer stack."""
    ok, msg = sync_inverter_monitoring_configs()
    if not ok:
        return False, f"sync failed: {msg}"
    success, tf_msg = redeploy_portainer_stack("inverter-monitoring")
    if not success:
        return False, tf_msg
    return True, f"{msg}; {tf_msg}"


def handle_github_workflow_run(payload: dict):
    """A successful CI run is validation evidence, not a deployment request."""
    return jsonify({"status": "ignored", "reason": "workflow deployment disabled"})


def handle_github_release(payload: dict):
    """Handle GitHub release event."""
    action = payload.get("action", "")
    if action != "published":
        logger.info("Ignoring release action: %s", sanitize_for_logging(action))
        return jsonify({"status": "ignored", "action": action})

    release = payload.get("release")
    if not isinstance(release, dict):
        return jsonify({"status": "ignored", "reason": "release metadata required"})
    tag = release.get("tag_name", "")
    if not tag:
        return jsonify({"status": "ignored", "reason": "no tag"})
    # Missing flags are not proof of a stable release; accept explicit JSON false only.
    if (
        not isinstance(tag, str)
        or not STABLE_TAG_PATTERN.fullmatch(tag)
        or release.get("prerelease") is not False
        or release.get("draft") is not False
    ):
        return jsonify(
            {"status": "ignored", "reason": "published stable release required"}
        )
    if not AUTO_DEPLOY_STABLE_RELEASES:
        return jsonify(
            {"status": "ignored", "reason": "automatic stable deployment disabled"}
        )

    repo = payload.get("repository", {}).get("name", "")
    logger.info(
        "Processing release %s for %s",
        sanitize_for_logging(tag),
        sanitize_for_logging(repo),
    )

    results = {}

    if repo == "inverter-control":
        success, msg = update_inverter_control(tag)
        results["inverter-control"] = {"success": success, "message": msg}
    elif repo in K3S_TARGETS:
        # Prefer k3s before Portainer (energy-rag / observability must stay on k3s).
        success, msg = redeploy_k3s(K3S_TARGETS[repo], tag=tag)
        results[K3S_TARGETS[repo]] = {"success": success, "message": msg}
    elif repo in PORTAINER_STACK_TARGETS:
        slug = PORTAINER_STACK_TARGETS[repo]
        if slug in PORTAINER_IMAGE_TARGETS:
            success, msg = deploy_portainer_image_release(slug, tag)
        else:
            success, msg = redeploy_portainer_stack(slug)
        results[slug] = {"success": success, "message": msg}
    else:
        return jsonify({"status": "ignored", "repo": sanitize_for_logging(repo)})

    status = "deployed" if all(r["success"] for r in results.values()) else "partial"
    return jsonify({"status": status, "tag": tag, "results": results})


def handle_github_push(payload: dict):
    """A branch or tag push never authorizes deployment."""
    ref = payload.get("ref", "")
    branch = ref.removeprefix("refs/heads/") if isinstance(ref, str) else ""
    return jsonify(
        {"status": "ignored", "reason": "push deployment disabled", "branch": branch}
    ), 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "9000"))
    host = os.environ.get("HOST", "127.0.0.1")
    logger.info("Starting webhook server on %s:%s", host, port)
    app.run(host=host, port=port)
