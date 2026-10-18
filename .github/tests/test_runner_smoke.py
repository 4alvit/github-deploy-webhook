"""Exercise runtime admission and failure evidence without Docker or network."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve()
ROOT = HERE.parents[2] if HERE.parent.parent.name == ".github" else HERE.parents[1]
WORKFLOW = ROOT / ".github/workflows/runner-smoke.yml"


def probe_program():
    source = WORKFLOW.read_text().split("python3 - <<'PYCODE'\n", 1)[1].split("\n          PYCODE", 1)[0]
    return "\n".join(line[10:] for line in source.splitlines())


class RuntimeSmokeTests(unittest.TestCase):
    def probe(self, profile="ci", host="x86_64", daemon=None, container=None,
              mode="self-hosted", environment="self-hosted", uid=1001,
              kernel=None, limits=True, exit_code="0", cleanup=True):
        calls = []
        config = {"NanoCpus": 250000000, "Memory": 33554432, "PidsLimit": 32,
                  "NetworkMode": "none", "ReadonlyRootfs": True,
                  "CapDrop": ["ALL"], "SecurityOpt": ["no-new-privileges"]}
        if not limits:
            config["NetworkMode"] = "bridge"

        def docker(argv, **kwargs):
            calls.append(argv)
            if argv[1] == "info":
                return json.dumps({"Architecture": daemon or host, "OSType": "linux", "ServerVersion": "test"})
            if argv[1] == "inspect":
                return exit_code if "--format" in argv else json.dumps([{"HostConfig": config}])
            if argv[1] == "start":
                return (container or host) + "\n"
            return "container-id"

        env = {"SMOKE_PROFILE": profile, "GITHUB_RUN_ID": "42", "GITHUB_RUN_ATTEMPT": "1",
               "RUNNER_MODE": mode, "RUNNER_ENVIRONMENT": environment, "RUNNER_DISPLAY_NAME": "test-runner"}
        release = kernel if kernel is not None else ("6.1-native" if profile == "arm64" else "6.1-gvisor")
        with tempfile.TemporaryDirectory() as directory:
            previous = Path.cwd()
            os.chdir(directory)
            try:
                error = None
                cleanup_failure = subprocess.CalledProcessError(1, "docker rm") if not cleanup else None
                with patch.dict(os.environ, env), patch("platform.system", return_value="Linux"), patch("platform.machine", return_value=host), patch("platform.release", return_value=release), patch("os.geteuid", return_value=uid), patch("subprocess.check_output", side_effect=docker), patch("subprocess.run", side_effect=cleanup_failure) as remove:
                    try:
                        exec(probe_program(), {})
                    except (RuntimeError, subprocess.CalledProcessError) as caught:
                        error = caught
                return json.loads(Path("runner-smoke.json").read_text()), calls, error, remove.call_count
            finally:
                os.chdir(previous)

    def test_private_ci_records_actual_isolation_and_bounded_docker(self):
        evidence, calls, error, removed = self.probe()
        self.assertIsNone(error)
        self.assertTrue(evidence["passed"])
        self.assertEqual(evidence["runner_environment"], "self-hosted")
        self.assertEqual(evidence["uid"], 1001)
        self.assertIn("-gvisor", evidence["kernel"])
        self.assertEqual(evidence["docker_container_limits"]["NetworkMode"], "none")
        self.assertEqual(removed, 1)
        self.assertIn("@sha256:", calls[1][-3])

    def test_native_arm64_records_native_docker(self):
        evidence, _, error, _ = self.probe(profile="arm64", host="aarch64", daemon="arm64")
        self.assertIsNone(error)
        self.assertTrue(evidence["passed"])
        self.assertEqual(evidence["docker_container_architecture"], "aarch64")

    def test_github_mode_accepts_hosted_nonroot_without_gvisor(self):
        evidence, _, error, _ = self.probe(mode="github", environment="github-hosted", kernel="6.1-azure")
        self.assertIsNone(error)
        self.assertTrue(evidence["passed"])

    def test_wrong_or_missing_environment_cannot_pass_from_mode_variable(self):
        for environment in ("github-hosted", ""):
            with self.subTest(environment=environment):
                evidence, calls, error, _ = self.probe(environment=environment)
                self.assertIsNotNone(error)
                self.assertFalse(evidence["passed"])
                self.assertEqual(calls, [])

    def test_github_mode_rejects_self_hosted_environment(self):
        evidence, calls, error, _ = self.probe(mode="github")
        self.assertIsNotNone(error)
        self.assertFalse(evidence["passed"])
        self.assertEqual(calls, [])

    def test_root_job_cannot_pass(self):
        evidence, calls, error, _ = self.probe(uid=0)
        self.assertIsNotNone(error)
        self.assertFalse(evidence["passed"])
        self.assertEqual(calls, [])

    def test_private_ci_requires_gvisor(self):
        evidence, calls, error, _ = self.probe(kernel="6.1-native")
        self.assertIsNotNone(error)
        self.assertFalse(evidence["passed"])
        self.assertEqual(calls, [])

    def test_private_arm64_requires_native_kernel(self):
        evidence, calls, error, _ = self.probe(profile="arm64", host="aarch64", kernel="6.1-gvisor")
        self.assertIsNotNone(error)
        self.assertFalse(evidence["passed"])
        self.assertEqual(calls, [])

    def test_wrong_host_or_daemon_architecture_is_rejected(self):
        for options in ({"profile": "arm64", "host": "x86_64"}, {"daemon": "aarch64"}):
            with self.subTest(options=options):
                evidence, _, error, _ = self.probe(**options)
                self.assertIsNotNone(error)
                self.assertFalse(evidence["passed"])

    def test_wrong_container_architecture_or_exit_is_rejected_and_cleaned(self):
        for options in ({"container": "aarch64"}, {"exit_code": "1"}):
            with self.subTest(options=options):
                evidence, _, error, removed = self.probe(**options)
                self.assertIsNotNone(error)
                self.assertFalse(evidence["passed"])
                self.assertEqual(removed, 1)

    def test_wrong_container_limits_are_rejected_and_cleaned(self):
        evidence, _, error, removed = self.probe(limits=False)
        self.assertIsNotNone(error)
        self.assertFalse(evidence["passed"])
        self.assertEqual(removed, 1)

    def test_cleanup_failure_retains_failure_artifact(self):
        evidence, _, error, removed = self.probe(cleanup=False)
        self.assertIsNotNone(error)
        self.assertFalse(evidence["passed"])
        self.assertIn("cleanup_error", evidence)
        self.assertEqual(removed, 1)

    def test_invalid_mode_is_rejected(self):
        evidence, calls, error, _ = self.probe(mode="auto")
        self.assertIsNotNone(error)
        self.assertFalse(evidence["passed"])
        self.assertEqual(calls, [])

    def test_legacy_mode_alias_requires_actual_private_runtime(self):
        evidence, _, error, _ = self.probe(mode="k3s")
        self.assertIsNone(error)
        self.assertTrue(evidence["passed"])


if __name__ == "__main__":
    unittest.main()
