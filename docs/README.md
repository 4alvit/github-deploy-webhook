# Documentation

A private webhook deployment repository that validates locally rather than on
GitHub-hosted runners. Its only tracked document is the generated policy record.

- [Local validation and deployment](release-workflow.md) — the local validation flow, why hosted runners are unavailable and what a release means here.

## Shared auto-merge workflow pin

`.github/workflows/auto-merge.yml` calls
`victron-venus/venus-os-ci-toolkit/.github/workflows/auto-merge.yml` at an
immutable commit. `.github/scripts/test_renovate_merge_base.py` reads that
revision from the caller's `uses:` line and refuses to run unless the commit has
a recorded SHA-256 in its `PINNED_SOURCE_HASHES` map, so the regression test can
never exercise a revision this repository does not run.

When bumping the pin, change the `uses:` line and, in the same commit, add the
new commit and the SHA-256 of the upstream workflow file at that commit to
`PINNED_SOURCE_HASHES`:

```sh
git -C "$TOOLKIT" show "$COMMIT:.github/workflows/auto-merge.yml" | shasum -a 256
```
