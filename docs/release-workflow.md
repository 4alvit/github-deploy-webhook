# CI and release operations — 4alvit/github-deploy-webhook

The source of truth is `.release-policy.json`. `quality-gate.yml` runs the callable
validation workflows and produces the required **CI gate** status on every PR
and merge-queue commit. Missing, failed and skipped validation workflows fail
the gate. Workflow and lockfile changes are included in validation.

## Local checks

Use Python 3.11+ for the CLI and the project toolchains documented in `scripts/ci.sh`.
The scripts fail on missing dependencies and do not publish anything during checks.

```bash
python3 scripts/release.py check
python3 scripts/release.py status
```

Callable validation workflows:
- `.github/workflows/ci.yml`
- `.github/workflows/release-security.yml`

## Nightly validation and deployment

This repository uses validation-only policy: PR/merge queue checks and staggered
nightly validation. It does not publish synthetic application beta/RC releases.
Infrastructure deployments remain manual and use the checks and explicit source
approval declared by their deployment workflow. Terraform validation uses backend-disabled
copies; a green syntax/validate job is not a reviewed plan or a deployment.

## Private repository: no paid GitHub prerequisites

This policy does not require GitHub Code Security, code scanning/SARIF upload,
dependency review, paid rulesets or protected-environment reviewers. Security tools
run as ordinary processes: findings fail the job and appear in its log.

Scheduled GitHub jobs are disabled unless `NIGHTLY_CHECKS_ENABLED=true` is explicitly
set for this repository. PR and manual checks remain available within the existing
Actions allowance. Do not raise spending limits or enable paid products to activate
this migration. If runner quota is unavailable, run the local checks on an existing
machine using the toolkit's [local nightly runner](https://github.com/victron-venus/venus-os-ci-toolkit/blob/main/docs/LOCAL_NIGHTLY.md).
No local scheduler or self-hosted runner is installed automatically.

Without server-enforced branch rules, maintainers must inspect the CI gate before
merging. This is an operating policy, not a claim that GitHub prevents every admin
or branch writer from bypassing it. Deployment approval is an explicit manual
operation; a second independent reviewer is not enforced by a paid environment.

## Project limits and rollout requirements

- Infrastructure webhook has no version metadata: PR/nightly validation only until a versioned product release is declared.

Existing review/security rules remain in force. Physical hardware, real
credentials/streams and production access are not implied by unit tests or builds.

The release engine/client are vendored from `victron-venus/venus-os-ci-toolkit`.
They are excluded from consumer-specific formatting/type policy. Application
release workflows run the mandatory Release tooling contracts job; validation-only
projects receive the local client, whose contracts run in the toolkit. Update the toolkit source and rerun
`scripts/install_release.py`; `--check` detects drift.

References: [GitHub schedules](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule),
[protected environments](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments),
[artifact provenance](https://docs.github.com/en/rest/actions/artifacts).
