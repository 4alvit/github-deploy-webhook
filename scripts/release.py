#!/usr/bin/env python3
# Vendored release toolkit; change the toolkit source, then render again.
# ruff: noqa
# mypy: ignore-errors
# pylint: skip-file
# fmt: off
"""Run checked-in local validation without requesting GitHub Actions or releases."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Modes where this checkout still runs every declared check. `local` keeps all
# CI on the workstation; `self-hosted` adds dependency validation on the private
# pool, while the validation and security entrypoints stay local. Both therefore
# execute the same `local_checks` list here.
EXECUTION_MODES = ("local", "self-hosted")


def configuration():
    """Reject incomplete local policies before executing any repository command."""
    policy = json.loads((ROOT / ".release-policy.json").read_text())
    if policy.get("mode") != "validation-only":
        raise ValueError("This client requires a validation-only policy")
    if policy.get("ci_execution") not in EXECUTION_MODES:
        raise ValueError(
            "Unsupported ci_execution: expected one of " + ", ".join(EXECUTION_MODES)
        )
    commands = policy.get("local_checks")
    if not isinstance(commands, list) or not commands:
        raise ValueError("local_checks must be a nonempty list of reviewed commands")
    for command in commands:
        if not isinstance(command, str) or not command.strip():
            raise ValueError("Each local check must be a nonempty reviewed command")
    return policy


def main():
    """Execute local checks or describe configuration; never contact GitHub."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["check", "status", "doctor"])
    args = parser.parse_args()
    try:
        policy = configuration()
        if args.command == "check":
            # These are checked-in repository programs, like scripts/ci.sh, not
            # commands assembled from CLI arguments or remote event inputs.
            for command in policy["local_checks"]:
                subprocess.run(
                    ["bash", "-e", "-o", "pipefail", "-c", command],
                    cwd=ROOT,
                    check=True,
                )
        else:
            print(
                json.dumps(
                    {
                        "repository": policy["repository"],
                        "ci_execution": policy["ci_execution"],
                        "local_checks": policy["local_checks"],
                        "note": (
                            "Configuration only. Run check to validate; "
                            "no GitHub CI gate is configured."
                        ),
                    },
                    indent=2,
                )
            )
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f"local-ci: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
