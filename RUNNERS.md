# Runner selection

This private repository supports an explicit choice between GitHub-hosted minutes and one-job ARC runners in k3s. There is no billing inference or automatic retry on another backend. The operator sets the repository Actions variable `CI_RUNNER_MODE` to `self-hosted` for the current rollout, or `github` to use hosted minutes. `k3s` is a compatibility alias for `self-hosted`; an unset value keeps the GitHub-hosted default.

## Switch in either direction

```sh
gh variable set CI_RUNNER_MODE --repo 4alvit/github-deploy-webhook --body github
# Restore the pre-provisioned private ARC pools:
gh variable set CI_RUNNER_MODE --repo 4alvit/github-deploy-webhook --body self-hosted
gh workflow run runner-smoke.yml --repo 4alvit/github-deploy-webhook --ref main
```

Set `CI_RUNNER_LABELS` to the JSON array containing the exact scale-set name provisioned for this repository (for example `["<repository-ci-scale-set>"]`). Where used, `CI_RUNNER_AUTOMATION_LABELS` and `CI_RUNNER_RELEASE_LABELS` name separate metadata and release pools. Keep these values when switching to `github`, so switching back needs only one variable change. Missing self-hosted labels fail scheduling rather than silently spending hosted minutes. Configure the matching scale sets before selecting self-hosted.

Changing mode affects newly evaluated jobs; jobs already queued or running keep their assigned route. Let running jobs finish. If a queued run is obsolete, inspect its source and purpose before cancelling it. Verify the new route with **Runner smoke** on the current default branch after its pool is ready; do not rerun a deployment or release just to test routing. The manual **Runner smoke** workflow never checks out repository code or uses deployment secrets. It uploads a small artifact with run ID, attempt, mode, OS and architecture. Verify the artifact and the controller's return to zero worker pods separately.

## Lifecycle and isolation

```mermaid
sequenceDiagram
  participant G as GitHub job queue
  participant A as ARC controller and listener
  participant P as One-job runner pod
  G->>A: Job requests this repository scale set
  A->>P: Create JIT runner, minRunners 0
  P->>G: Register and run one job
  P->>G: Upload logs and artifacts, finish post steps
  A->>P: Deregister and delete after completion
```

A pod runs one job, not the entire workflow. Transfer data between jobs using artifacts, never a shared runner workspace. The controller and listener remain available while worker pods scale to zero. Job timeouts and controller reconciliation own cleanup; the workflow must not kill its worker before artifact and post steps finish. A node crash can lose files not yet uploaded.

Public repositories continue to use GitHub-hosted runners. Fork pull requests do not route to private infrastructure. Never give code-executing CI workers a Kubernetes service-account token, host Docker socket, production credentials or metadata-bot credentials.

## Legacy runner retirement

Static runner Deployments are retired. Do not restore their registration PVCs, bootstrap scripts, replicas or system services. The central k3s self-healing desired state and namespace admission controls must keep legacy runners disabled; the ARC pools live in separate namespaces. Historical manifests retained in this repository are recovery evidence, not the active runner installation path.

## Scope

This repository previously had no Actions workflows. The manual smoke verifies runner routing and artifact delivery only; it does not claim to test or deploy the application.

Shared reusable workflows used by private jobs are materialized locally from their pinned toolkit source with a provenance lock. This keeps execution under the caller owner and avoids cross-organization self-hosted restrictions. Update generated files through the shared generator, retaining the source SHA and hash lock.

### Verify the actual runtime

The manual `Runner smoke` workflow checks the allocated `RUNNER_ENVIRONMENT`
against `CI_RUNNER_MODE`, records the runner name, effective UID, kernel and
native Docker architecture, and rejects root job execution. Self-hosted x64
jobs must report the gVisor kernel; a native ARM64 profile, where available,
must use its native kernel. GitHub-hosted mode is checked independently and
does not require gVisor.

The probe runs a digest-pinned, network-disabled BusyBox container with CPU,
memory and process limits, a read-only root filesystem, dropped capabilities
and no new privileges. It verifies the applied limits and native execution,
then removes the container. The `runner-smoke-<run-id>-<attempt>` artifact is
uploaded even when a check fails and records `passed: false` with the failure.
A successful artifact is runtime evidence, not a substitute for application CI.

Run the local probe regression tests without Docker or network access:

```sh
python3 -m unittest discover -s .github/tests -p test_runner_smoke.py
```

## Current route

`CI_RUNNER_LABELS` is `["self-hosted","jit-ci-github-deploy-webhook"]`, the jit runner broker's CI pool in
`4alvit/k3s-self-healing` (`deployments/16-jit-runner-broker`).
`CI_RUNNER_AUTOMATION_LABELS` is `["self-hosted","jit-automation-github-deploy-webhook"]`, the broker's
`automation-github-deploy-webhook` pool. The bot jobs keep a label set of their own: a write-scoped
`pull_request_target` job must not queue behind a CI suite whose deadline is
1800-2400 seconds, on the same label set that untrusted pull-request code lands on.
The `private-015b933e02c1-ci` and `private-015b933e02c1-automation` scale sets were deleted with the
`arc-private-ci` namespace on 2026-12-14; `private-9f95fd05bbfc-arm64`
(`arc-private-arm64`) and `private-562022016361-lan` (`arc-private-lan`) are the
only surviving private scale sets. A label that names no runner does not fail a job,
it queues it, so this record and the repository variables must move together.
