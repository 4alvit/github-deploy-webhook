#!/usr/bin/env python3
"""Fail-closed release publication and promotion; GitHub I/O uses the gh CLI.

Run candidate/promote inside the generated release-pipeline.yml. Local entry
points should dispatch that workflow, so the same checks and approvals apply.
Only the Python standard library and authenticated gh/git executables are used.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from urllib.parse import quote
import zipfile


WORKFLOW = ".github/workflows/release-pipeline.yml"
MANIFEST = "release-manifest.json"
EVIDENCE = Path(".release-evidence") / MANIFEST
VERSION_RE = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z")
SHA_RE = re.compile(r"[0-9a-f]{40}\Z")
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,199}\Z")
REPO_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*\Z")


class ReleaseError(RuntimeError):
    """A release precondition failed. No retry should overwrite existing data."""


class GitHubError(ReleaseError):
    def __init__(self, message: str, not_found: bool = False):
        super().__init__(message)
        self.not_found = not_found


def require(condition: object, message: str) -> None:
    if not condition:
        raise ReleaseError(message)


def version(value: str) -> str:
    require(bool(VERSION_RE.fullmatch(value)), "Version must be strict X.Y.Z without leading zeros")
    return value


def positive(value: object, name: str) -> int:
    require(isinstance(value, (str, int)) and not isinstance(value, bool), f"Invalid {name}")
    require(bool(re.fullmatch(r"[1-9][0-9]*", str(value))), f"Invalid {name}")
    return int(value)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()


def parse_json(data: bytes, label: str) -> object:
    def no_duplicates(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, f"Duplicate JSON field in {label}: {key}")
            result[key] = value
        return result

    try:
        return json.loads(data, object_pairs_hook=no_duplicates)
    except (ValueError, UnicodeError) as exc:
        raise ReleaseError(f"Invalid JSON in {label}") from exc


class GitHub:
    def __init__(self, repository: str):
        require(bool(REPO_RE.fullmatch(repository)), "Repository must be OWNER/REPO")
        self.repo = repository
        self.base = f"repos/{repository}"

    def command(self, args: list[str], data: bytes | None = None) -> bytes:
        result = subprocess.run(["gh", *args], input=data, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, check=False)
        if result.returncode:
            message = result.stderr.decode(errors="replace").strip()
            raise GitHubError(message, "HTTP 404" in message)
        return result.stdout

    def api(self, path: str, method: str = "GET", body: dict | None = None):
        args = ["api", "--method", method, f"{self.base}/{path}".rstrip("/")]
        data = None
        if body is not None:
            args += ["--input", "-"]
            data = json_bytes(body)
        raw = self.command(args, data)
        return parse_json(raw, path) if raw.strip() else None

    def optional(self, path: str):
        try:
            return self.api(path)
        except GitHubError as exc:
            if exc.not_found:
                return None
            raise

    def pages(self, path: str, field: str | None = None) -> list:
        separator = "&" if "?" in path else "?"
        raw = self.command(["api", "--paginate", "--slurp", f"{self.base}/{path}{separator}per_page=100"])
        pages = parse_json(raw, path)
        require(isinstance(pages, list), f"Invalid pagination response: {path}")
        records = []
        for page in pages:
            values = page.get(field) if field and isinstance(page, dict) else page
            require(isinstance(values, list), f"Invalid paginated records: {path}")
            records.extend(values)
        return records

    def binary(self, path: str) -> bytes:
        return self.command(["api", "-H", "Accept: application/octet-stream", f"{self.base}/{path}"])

    def upload(self, tag: str, path: Path) -> None:
        self.command(["release", "upload", tag, str(path), "--repo", self.repo])


def repository_info(gh: GitHub) -> dict:
    info = gh.api("")
    require(isinstance(info, dict), "Invalid repository response")
    require(info.get("full_name", "").lower() == gh.repo.lower(), "Repository identity mismatch")
    require(bool(info.get("default_branch")), "Repository has no default branch")
    return info


def check_ancestry(gh: GitHub, sha: str, default_branch: str) -> None:
    comparison = gh.api(f"compare/{sha}...{quote(default_branch, safe='')}")
    require(comparison.get("status") in ("ahead", "identical"),
            "Source commit is not an ancestor of the current default branch")
    require(comparison.get("merge_base_commit", {}).get("sha") == sha,
            "Source/default branch ancestry could not be verified")


def checked_out_sha() -> str:
    result = subprocess.run(["git", "rev-parse", "HEAD"], text=True, capture_output=True, check=False)
    require(result.returncode == 0, "Must run from the checked-out release repository")
    return result.stdout.strip()


def check_execution(gh: GitHub, run_id: int, channel: str, info: dict, run: dict) -> None:
    require(os.environ.get("GITHUB_ACTIONS") == "true", "Publication must run inside GitHub Actions; dispatch the release workflow locally")
    require(os.environ.get("GITHUB_REPOSITORY", "").lower() == gh.repo.lower(), "Execution repository mismatch")
    require(os.environ.get("GITHUB_RUN_ID") == str(run_id), "Execution run ID mismatch")
    require(os.environ.get("GITHUB_RUN_ATTEMPT") == str(run.get("run_attempt")), "Execution run attempt mismatch")
    require(os.environ.get("GITHUB_REF") == f"refs/heads/{info['default_branch']}", "Dispatch must target the default branch")
    require(os.environ.get("GITHUB_WORKFLOW_REF") == f"{info['full_name']}/{WORKFLOW}@refs/heads/{info['default_branch']}", "Execution workflow mismatch")
    require(checked_out_sha() == run.get("head_sha"), "Checkout does not match the source run SHA")
    event = os.environ.get("GITHUB_EVENT_NAME")
    require(event == run.get("event"), "Execution event mismatch")
    allowed = {"nightly": {"schedule", "workflow_dispatch"}, "beta": {"push", "workflow_dispatch"},
               "rc": {"workflow_dispatch"}, "stable": {"workflow_dispatch"}}
    require(event in allowed[channel], f"Event cannot publish channel {channel}")
    if event == "workflow_dispatch":
        event_file = os.environ.get("GITHUB_EVENT_PATH")
        require(bool(event_file), "Missing workflow dispatch event")
        payload = parse_json(Path(event_file).read_bytes(), "workflow dispatch event")
        require(isinstance(payload, dict) and payload.get("inputs", {}).get("channel") == channel,
                f"Workflow dispatch input channel must be {channel}")


def validate_run(gh: GitHub, run: dict, info: dict, sha: str, attempt: int,
                 completed: bool, gate: bool = True) -> None:
    require(run.get("repository", {}).get("full_name", "").lower() == gh.repo.lower(), "Source run belongs to another repository")
    require(run.get("head_repository", {}).get("full_name", "").lower() == gh.repo.lower(), "Source run comes from another repository")
    require(run.get("head_sha") == sha and SHA_RE.fullmatch(sha), "Source run SHA mismatch")
    require(run.get("path") == WORKFLOW, "Source run uses an unexpected workflow path")
    require(run.get("head_branch") == info["default_branch"], "Source run does not target the default branch")
    require(run.get("event") in ("push", "schedule", "workflow_dispatch"), "Untrusted source run event")
    require(run.get("run_attempt") == attempt, "Source run was rerun; evidence is not from its latest attempt")
    if completed:
        require(run.get("status") == "completed" and run.get("conclusion") == "success", "Source run has not completed successfully")
    else:
        require(run.get("status") == "in_progress", "Publication run is not in progress")
    if gate:
        jobs = gh.pages(f"actions/runs/{positive(run.get('id'), 'run ID')}/attempts/{attempt}/jobs", "jobs")
        gates = [job for job in jobs if job.get("name") == "Release gate"]
        require(len(gates) == 1 and gates[0].get("status") == "completed" and gates[0].get("conclusion") == "success",
                "Exactly one successful, completed Release gate is required; skipped is not a pass")
        require(gates[0].get("head_sha") == sha, "Release gate SHA mismatch")


def ensure_absent(gh: GitHub, tag: str) -> None:
    require(gh.optional(f"git/ref/tags/{quote(tag, safe='')}") is None, f"Tag already exists: {tag}")
    require(gh.optional(f"releases/tags/{quote(tag, safe='')}") is None, f"Release already exists: {tag}")
    # GitHub's releases-by-tag endpoint can hide drafts. Explicitly check them.
    require(not any(release.get("tag_name") == tag for release in gh.pages("releases")), f"Draft release already exists: {tag}")


def next_sequence(gh: GitHub, base_version: str, channel: str) -> int:
    require(channel in ("beta", "rc"), "Sequence only applies to beta and rc")
    prefix = f"v{version(base_version)}-{channel}."
    numbers = []
    tags = [item.get("name", "") for item in gh.pages("tags")]
    tags += [item.get("tag_name", "") for item in gh.pages("releases")]
    for tag in tags:
        if tag.startswith(prefix) and re.fullmatch(r"[1-9][0-9]*", tag[len(prefix):]):
            numbers.append(int(tag[len(prefix):]))
    return max(numbers, default=0) + 1


def candidate_tag(gh: GitHub, channel: str, base_version: str, run_id: int, attempt: int,
                  sequence: int | None, now: datetime) -> str:
    prefix = f"v{version(base_version)}-{channel}."
    if channel == "nightly":
        require(sequence is None, "Nightly tags do not accept a sequence")
        return prefix + now.strftime("%Y%m%d%H%M%S") + f".{run_id}.{attempt}"
    require(channel in ("beta", "rc"), "Invalid candidate channel")
    return prefix + str(positive(sequence, "sequence") if sequence is not None else next_sequence(gh, base_version, channel))


def stage_assets(source: Path, destination: Path) -> list[dict]:
    require(source.is_dir() and not source.is_symlink(), "Assets must be a regular directory")
    assets = []
    folded_names = set()
    for entry in sorted(source.iterdir()):
        require(not entry.is_symlink() and entry.is_file(), f"Assets must be flat regular files: {entry.name}")
        require(NAME_RE.fullmatch(entry.name) and entry.name.casefold() != MANIFEST.casefold(), f"Unsafe or reserved asset name: {entry.name}")
        require(entry.name.casefold() not in folded_names, f"Asset name collision: {entry.name}")
        folded_names.add(entry.name.casefold())
        # Hash and upload the same private snapshot, never a mutable build path.
        descriptor = os.open(entry, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "rb") as stream:
            require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), f"Asset is not a regular file: {entry.name}")
            data = stream.read()
        (destination / entry.name).write_bytes(data)
        assets.append({"name": entry.name, "size": len(data), "sha256": digest(data)})
    require(assets, "Cannot publish an empty assets directory")
    return assets


def publish(gh: GitHub, tag: str, sha: str, directory: Path, prerelease: bool, body: str) -> dict:
    ensure_absent(gh, tag)
    gh.api("git/refs", "POST", {"ref": f"refs/tags/{tag}", "sha": sha})
    release = gh.api("releases", "POST", {"tag_name": tag, "target_commitish": sha, "name": tag,
                     "body": body, "draft": True, "prerelease": prerelease, "make_latest": "false"})
    require(release.get("draft") is True and release.get("tag_name") == tag, "Unexpected draft release response")
    release_id = positive(release.get("id"), "release ID")
    for path in sorted(directory.iterdir()):
        gh.upload(tag, path)
    uploaded = gh.pages(f"releases/{release_id}/assets")
    expected = {path.name: path for path in directory.iterdir()}
    require(len(uploaded) == len(expected) and {item.get("name") for item in uploaded} == set(expected), "Uploaded asset inventory mismatch; draft left unpublished")
    for item in uploaded:
        local = expected[item["name"]].read_bytes()
        require(item.get("state") == "uploaded" and item.get("size") == len(local), "Incomplete asset upload; draft left unpublished")
        remote = gh.binary(f"releases/assets/{positive(item.get('id'), 'asset ID')}")
        require(digest(remote) == digest(local), "Uploaded bytes differ; draft left unpublished")
    result = gh.api(f"releases/{release_id}", "PATCH", {"draft": False, "prerelease": prerelease, "make_latest": "false" if prerelease else "true"})
    require(result.get("draft") is False and result.get("tag_name") == tag and result.get("prerelease") is prerelease,
            "Publication response did not confirm the requested state")
    return result


def emit_result(result: dict) -> None:
    print(json.dumps(result, sort_keys=True))
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as handle:
            for key, value in result.items():
                require("\n" not in str(value) and "\r" not in str(value), "Unsafe workflow output")
                handle.write(f"{key}={value}\n")


def candidate(args) -> dict:
    gh = GitHub(args.repo)
    base_version = version(args.version)
    require(SHA_RE.fullmatch(args.sha), "Source SHA must be a full lowercase 40-character commit SHA")
    run_id, attempt = positive(args.run_id, "run ID"), positive(args.run_attempt, "run attempt")
    info = repository_info(gh)
    run = gh.api(f"actions/runs/{run_id}")
    require(run.get("id") == run_id, "Run identity mismatch")
    check_execution(gh, run_id, args.channel, info, run)
    validate_run(gh, run, info, args.sha, attempt, completed=False)
    check_ancestry(gh, args.sha, info["default_branch"])
    now = datetime.now(timezone.utc)
    tag = candidate_tag(gh, args.channel, base_version, run_id, attempt, args.sequence, now)
    with tempfile.TemporaryDirectory(prefix="release-candidate-") as temp:
        stage = Path(temp)
        assets = stage_assets(Path(args.assets), stage)
        manifest = {"schema": 1, "repository": info["full_name"], "version": base_version, "channel": args.channel,
                    "tag": tag, "source_sha": args.sha, "workflow_path": WORKFLOW, "run_id": run_id,
                    "run_attempt": attempt, "created_at": now.isoformat(), "assets": assets}
        content = json_bytes(manifest)
        (stage / MANIFEST).write_bytes(content)
        EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
        EVIDENCE.write_bytes(content)
        release = publish(gh, tag, args.sha, stage, True,
                          f"{args.channel} candidate from `{args.sha}`.\n\nValidation: https://github.com/{gh.repo}/actions/runs/{run_id}\n\nSee `{MANIFEST}` for checksums and immutable Actions evidence provenance.")
    return {"tag": tag, "release_url": release["html_url"], "manifest_path": str(EVIDENCE)}


def validate_manifest(raw: bytes, repo: str, rc_tag: str) -> dict:
    require(len(raw) <= 2_000_000, "Manifest is unreasonably large")
    manifest = parse_json(raw, MANIFEST)
    require(isinstance(manifest, dict) and type(manifest.get("schema")) is int and manifest["schema"] == 1, "Unsupported manifest schema")
    require(isinstance(manifest.get("repository"), str) and manifest["repository"].lower() == repo.lower(), "Manifest repository mismatch")
    base_version = manifest.get("version")
    require(isinstance(base_version, str), "Missing manifest version")
    version(base_version)
    require(manifest.get("channel") == "rc", "Only release candidates can be promoted")
    require(manifest.get("tag") == rc_tag and re.fullmatch(rf"v{re.escape(base_version)}-rc\.[1-9][0-9]*", rc_tag), "Manifest RC tag/version mismatch")
    require(isinstance(manifest.get("source_sha"), str) and SHA_RE.fullmatch(manifest["source_sha"]), "Invalid manifest source SHA")
    require(manifest.get("workflow_path") == WORKFLOW, "Manifest workflow path mismatch")
    positive(manifest.get("run_id"), "manifest run ID")
    positive(manifest.get("run_attempt"), "manifest run attempt")
    assets = manifest.get("assets")
    require(isinstance(assets, list) and assets, "Manifest contains no assets")
    names = set()
    for item in assets:
        require(isinstance(item, dict), "Invalid manifest asset")
        name = item.get("name")
        require(isinstance(name, str) and NAME_RE.fullmatch(name) and name.casefold() != MANIFEST.casefold(), "Unsafe manifest asset name")
        require(name.casefold() not in names, "Duplicate manifest asset name")
        names.add(name.casefold())
        require(type(item.get("size")) is int and item["size"] >= 0, "Invalid manifest asset size")
        require(isinstance(item.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", item["sha256"]), "Invalid asset checksum")
    return manifest


def release_snapshot(gh: GitHub, tag: str) -> tuple[dict, dict, list[dict]]:
    ref = gh.api(f"git/ref/tags/{quote(tag, safe='')}")
    require(ref.get("ref") == f"refs/tags/{tag}" and ref.get("object", {}).get("type") == "commit", "Candidate must have a lightweight commit tag")
    release = gh.api(f"releases/tags/{quote(tag, safe='')}")
    require(release.get("tag_name") == tag and release.get("draft") is False and release.get("prerelease") is True, "Candidate is not a published prerelease")
    assets = gh.pages(f"releases/{positive(release.get('id'), 'release ID')}/assets")
    require(all(asset.get("state") == "uploaded" for asset in assets), "Candidate has incomplete uploads")
    names = [asset.get("name") for asset in assets]
    require(all(isinstance(name, str) and NAME_RE.fullmatch(name) for name in names), "Unsafe release asset name")
    require(len(names) == len(set(name.casefold() for name in names)), "Duplicate release assets")
    return ref, release, assets


def snapshot_identity(snapshot: tuple) -> bytes:
    ref, release, assets = snapshot
    return json_bytes({"ref": ref, "release": {key: release.get(key) for key in ("id", "tag_name", "target_commitish", "draft", "prerelease", "updated_at")},
                       "assets": sorted(assets, key=lambda asset: asset["id"])})


def verify_evidence(gh: GitHub, manifest: dict, raw: bytes) -> None:
    artifacts = gh.pages(f"actions/runs/{manifest['run_id']}/artifacts", "artifacts")
    matching = [item for item in artifacts if item.get("name") == "release-evidence" and not item.get("expired")]
    require(len(matching) == 1, "Exactly one unexpired immutable release-evidence artifact is required")
    artifact = matching[0]
    require(artifact.get("workflow_run", {}).get("id") == manifest["run_id"] and
            artifact.get("workflow_run", {}).get("head_sha") == manifest["source_sha"], "Evidence artifact provenance mismatch")
    archive = gh.binary(f"actions/artifacts/{positive(artifact.get('id'), 'artifact ID')}/zip")
    require(artifact.get("digest") == f"sha256:{digest(archive)}", "Evidence must have a matching immutable v4 artifact digest")
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
            entries = [entry for entry in zipped.infolist() if not entry.is_dir()]
            require(len(entries) == 1 and entries[0].filename in (MANIFEST, str(EVIDENCE)), "Evidence artifact has unexpected contents")
            require(entries[0].file_size <= 2_000_000, "Evidence artifact manifest is too large")
            require(zipped.read(entries[0]) == raw, "Release manifest differs from immutable Actions evidence")
    except zipfile.BadZipFile as exc:
        raise ReleaseError("Cannot read release evidence archive") from exc


def require_reviewers(gh: GitHub) -> None:
    environment = gh.api("environments/release")
    require(environment.get("name") == "release", "Protected release environment is missing")
    rules = environment.get("protection_rules", [])
    require(any(rule.get("type") == "required_reviewers" and rule.get("reviewers") for rule in rules),
            "The release environment must have required reviewers configured")


def promote(args) -> dict:
    gh = GitHub(args.repo)
    require(re.fullmatch(r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)-rc\.[1-9][0-9]*", args.rc), "Promotion requires a strict vX.Y.Z-rc.N tag")
    current_id = positive(args.run_id, "run ID")
    info = repository_info(gh)
    current = gh.api(f"actions/runs/{current_id}")
    require(current.get("id") == current_id, "Current run identity mismatch")
    check_execution(gh, current_id, "stable", info, current)
    validate_run(gh, current, info, current.get("head_sha", ""), positive(current.get("run_attempt"), "current run attempt"), completed=False, gate=False)
    require_reviewers(gh)
    initial = release_snapshot(gh, args.rc)
    ref, candidate_release, release_assets = initial
    manifest_assets = [asset for asset in release_assets if asset.get("name") == MANIFEST]
    require(len(manifest_assets) == 1, "Candidate manifest is missing")
    raw = gh.binary(f"releases/assets/{positive(manifest_assets[0].get('id'), 'manifest asset ID')}")
    manifest = validate_manifest(raw, gh.repo, args.rc)
    require(ref["object"].get("sha") == manifest["source_sha"], "Candidate tag SHA differs from manifest")
    require(manifest["run_id"] != current_id, "Candidate and promotion must use separate runs")
    source_run = gh.api(f"actions/runs/{manifest['run_id']}")
    require(source_run.get("id") == manifest["run_id"], "Source run identity mismatch")
    validate_run(gh, source_run, info, manifest["source_sha"], manifest["run_attempt"], completed=True)
    require(source_run.get("event") == "workflow_dispatch", "RC must originate from a manual workflow dispatch")
    check_ancestry(gh, manifest["source_sha"], info["default_branch"])
    verify_evidence(gh, manifest, raw)
    tag = f"v{manifest['version']}"
    ensure_absent(gh, tag)
    expected = {item["name"]: item for item in manifest["assets"]}
    require({item["name"] for item in release_assets} == set(expected) | {MANIFEST}, "Candidate assets differ from manifest inventory")
    with tempfile.TemporaryDirectory(prefix="release-promote-") as temp:
        stage = Path(temp)
        for asset in release_assets:
            name = asset["name"]
            data = raw if name == MANIFEST else gh.binary(f"releases/assets/{positive(asset.get('id'), 'asset ID')}")
            require(asset.get("size") == len(data), f"Release asset size mismatch: {name}")
            if name != MANIFEST:
                require(len(data) == expected[name]["size"] and digest(data) == expected[name]["sha256"], f"Candidate checksum mismatch: {name}")
            (stage / name).write_bytes(data)
        require(snapshot_identity(release_snapshot(gh, args.rc)) == snapshot_identity(initial), "Candidate changed during verification")
        # Recheck mutable authorization/provenance just before the first write.
        latest_run = gh.api(f"actions/runs/{manifest['run_id']}")
        validate_run(gh, latest_run, info, manifest["source_sha"], manifest["run_attempt"], completed=True)
        require_reviewers(gh)
        release = publish(gh, tag, manifest["source_sha"], stage, False,
                          f"Promoted unchanged from [{args.rc}]({candidate_release['html_url']}).\n\nSource: `{manifest['source_sha']}`\n\nValidation: https://github.com/{gh.repo}/actions/runs/{manifest['run_id']}\n\nPromotion: https://github.com/{gh.repo}/actions/runs/{current_id}\n\nAssets and `{MANIFEST}` are byte-for-byte copies of the verified release candidate.")
    return {"tag": tag, "release_url": release["html_url"]}


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    commands = result.add_subparsers(dest="command", required=True)
    new = commands.add_parser("candidate", help="Publish a checked prerelease from the current Actions run")
    new.add_argument("--repo", required=True)
    new.add_argument("--channel", choices=("nightly", "beta", "rc"), required=True)
    new.add_argument("--version", required=True)
    new.add_argument("--sha", required=True)
    new.add_argument("--run-id", required=True)
    new.add_argument("--run-attempt", required=True)
    new.add_argument("--assets", required=True)
    new.add_argument("--sequence", type=int)
    stable = commands.add_parser("promote", help="Promote an existing verified RC without rebuilding")
    stable.add_argument("--repo", required=True)
    stable.add_argument("--rc", required=True)
    stable.add_argument("--run-id", required=True)
    sequence = commands.add_parser("next", help="Read-only next beta/RC sequence; publication still detects races")
    sequence.add_argument("--repo", required=True)
    sequence.add_argument("--channel", choices=("beta", "rc"), required=True)
    sequence.add_argument("--version", required=True)
    verify = commands.add_parser("verify-manifest", help="Validate a local RC manifest's structure")
    verify.add_argument("--repo", required=True)
    verify.add_argument("--rc", required=True)
    verify.add_argument("--manifest", type=Path, required=True)
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "candidate":
            result = candidate(args)
        elif args.command == "promote":
            result = promote(args)
        elif args.command == "next":
            result = {"sequence": next_sequence(GitHub(args.repo), args.version, args.channel)}
        else:
            result = validate_manifest(args.manifest.read_bytes(), args.repo, args.rc)
        emit_result(result)
        return 0
    except (ReleaseError, OSError, KeyError, TypeError) as exc:
        print(f"release-control: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
