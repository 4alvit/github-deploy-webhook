"""The image and source checks must exercise the same runtime dependencies."""

import importlib.metadata
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def validate_contract(dockerfile, requirements, lock):
    versions = {}
    for line in requirements.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+!-]+)", line)
        if match is None:
            raise ValueError("Runtime requirements must be exact package pins")
        name, version = match.groups()
        name = re.sub(r"[-_.]+", "-", name.lower())
        if name in versions:
            raise ValueError("Duplicate runtime package")
        versions[name] = version
    if not versions:
        raise ValueError("Empty runtime requirements")
    locked = {}
    for match in re.finditer(r"(?m)^([A-Za-z0-9_.-]+)==([^\s\\;]+)(?:\s|$)", lock):
        name, version = match.groups()
        name = re.sub(r"[-_.]+", "-", name.lower())
        if name in locked:
            raise ValueError("Duplicate locked package")
        locked[name] = version
    if any(locked.get(name) != version for name, version in versions.items()):
        raise ValueError("CI and runtime package versions differ")

    folded = dockerfile.replace("\\\n", " ")
    if len(re.findall(r"(?mi)^\s*FROM(?:\s|$)", folded)) != 1:
        raise ValueError("The reviewed runtime recipe must have exactly one stage")
    copies = list(re.finditer(
        r"(?m)^COPY requirements\.txt /app/requirements\.txt\s*$", folded))
    installs = list(re.finditer(r"\bpip\s+install\s+([^\n]+)", folded))
    if len(copies) != 1 or len(installs) != 1 or copies[0].start() > installs[0].start():
        raise ValueError("Copy the app-context requirements before the single install")
    tokens = shlex.split(installs[0].group(1))
    options = {}
    while tokens:
        token = tokens.pop(0)
        if token == "--no-cache-dir" and token not in options:
            options[token] = True
        elif token in ("--only-binary", "-r") and token not in options and tokens:
            options[token] = tokens.pop(0)
        else:
            raise ValueError("Unexpected or duplicate Docker install argument")
    if options != {"--no-cache-dir": True, "--only-binary": ":all:",
                   "-r": "/app/requirements.txt"}:
        raise ValueError("Runtime install must consume only the app requirements")


class RuntimeDependencyContract(unittest.TestCase):
    def setUp(self):
        self.dockerfile = (ROOT / "app/Dockerfile").read_text()
        self.requirements = (ROOT / "app/requirements.txt").read_text()
        self.lock = (ROOT / "requirements-ci.lock").read_text()

    def test_image_and_ci_consume_matching_runtime_versions(self):
        validate_contract(self.dockerfile, self.requirements, self.lock)

    def test_rejects_old_or_missing_ci_package(self):
        for lock in (self.lock.replace("gunicorn==", "unrelated-package=="),
                     re.sub(r"(?m)^gunicorn==[^\s\\;]+", "gunicorn==0.0.0", self.lock)):
            with self.subTest(lock=lock[:40]), self.assertRaises(ValueError):
                validate_contract(self.dockerfile, self.requirements, lock)

    def test_rejects_hardcoded_or_overriding_image_packages(self):
        for replacement in ("flask==3.1.3 gunicorn==26.0.0",
                            "-r /app/requirements.txt gunicorn==26.0.0"):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                validate_contract(self.dockerfile.replace(
                    "-r /app/requirements.txt", replacement), self.requirements, self.lock)

    def test_rejects_wrong_context_copy_or_later_second_install(self):
        for dockerfile in (self.dockerfile.replace("COPY requirements.txt", "COPY ../requirements.txt"),
                           self.dockerfile + "\nRUN pip install gunicorn==26.0.0\n"):
            with self.subTest(dockerfile=dockerfile[-50:]), self.assertRaises(ValueError):
                validate_contract(dockerfile, self.requirements, self.lock)

    def test_rejects_a_hidden_final_stage_without_the_checked_dependencies(self):
        with self.assertRaises(ValueError):
            validate_contract(self.dockerfile + "\nFROM python:3.15-slim AS actual-runtime\n",
                              self.requirements, self.lock)

    def test_rejects_ambiguous_or_unpinned_runtime_manifest(self):
        for requirements in ("", "gunicorn>=27.0.1\n",
                             self.requirements + self.requirements.splitlines()[0] + "\n"):
            with self.subTest(requirements=requirements), self.assertRaises(ValueError):
                validate_contract(self.dockerfile, requirements, self.lock)

    def test_real_gunicorn_accepts_the_actual_app_without_starting_a_server(self):
        for line in self.requirements.splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                name, version = line.strip().split("==", 1)
                self.assertEqual(importlib.metadata.version(name), version)
        with tempfile.TemporaryDirectory() as home:
            result = subprocess.run(
                [sys.executable, "-m", "gunicorn", "--check-config",
                 "--bind", "127.0.0.1:0", "server:app"],
                cwd=ROOT / "app",
                env={"HOME": home, "PATH": os.environ.get("PATH", ""),
                     "PYTHONDONTWRITEBYTECODE": "1"},
                text=True, capture_output=True, timeout=15, check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
