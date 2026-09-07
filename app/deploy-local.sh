#!/bin/bash
#
# DEPRECATED: legacy inverter-monitoring deploy path (curl configs + docker.sock restart).
# Still used for GitHub push → inverter-monitoring until that stack is either:
#   (A) adopted into Portainer + Terraform on Synology, or
#   (B) migrated to k3s.
# New Synology Portainer stacks must use redeploy_portainer_stack() / Terraform apply.
# Do not add new callers.
#

set -e

DEPLOY_DIR="/deploy"
GITHUB_RAW="https://raw.githubusercontent.com/victron-venus/inverter-monitoring/main"

cd "$DEPLOY_DIR"

echo ">>> Downloading latest telegraf.conf..."
curl -sSL --proto '=https' --tlsv1.2 "$GITHUB_RAW/telegraf.conf" -o telegraf.conf.new
mv telegraf.conf.new telegraf.conf

echo ">>> Downloading latest promtail.yml..."
curl -sSL --proto '=https' --tlsv1.2 "$GITHUB_RAW/promtail.yml" -o promtail.yml.new
mv promtail.yml.new promtail.yml

# Grafana dashboards are bind-mounted read-only into the grafana container;
# the file provider rescans them automatically, so no restart is needed for
# new/updated dashboard JSONs - only for provisioning changes.
for f in $(curl -sSL --proto '=https' --tlsv1.2 \
    "https://api.github.com/repos/victron-venus/inverter-monitoring/contents/grafana/dashboards" \
    | grep '"name"' | cut -d'"' -f4); do
  case "$f" in
    *.json)
      echo ">>> Downloading dashboard $f..."
      curl -sSL --proto '=https' --tlsv1.2 "$GITHUB_RAW/grafana/dashboards/$f" \
          -o "grafana/dashboards/$f"
      ;;
  esac
done

echo ">>> Restarting telegraf..."
curl -s --unix-socket /var/run/docker.sock -X POST http://localhost/containers/telegraf/restart || true

echo ">>> Restarting promtail..."
curl -s --unix-socket /var/run/docker.sock -X POST http://localhost/containers/promtail/restart || true

echo ">>> Restarting grafana (picks up provisioning + datasource changes)..."
curl -s --unix-socket /var/run/docker.sock -X POST http://localhost/containers/grafana/restart || true

echo ">>> Deploy complete (legacy path)"
