"""Exercise generated shell commands against local, inert deployment fixtures."""

import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import server


class TestShellCommands(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.log = self.root / "commands.jsonl"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        (self.bin / "python3").symlink_to(sys.executable)
        self.recorder = (
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "with open(os.environ['FIXTURE_LOG'], 'a') as out:\n"
            "    out.write(json.dumps({'command': Path(sys.argv[0]).name, "
            "'args': sys.argv[1:], 'cwd': os.getcwd(), 'env': dict(os.environ)}) + '\\n')\n"
        )
        for name in ("git", "terraform"):
            executable = self.bin / name
            executable.write_text(self.recorder)
            executable.chmod(0o755)
        # A bad checkout path must never reach a real cluster fallback, even in
        # the negative control against the old implementation.
        sudo = self.bin / "sudo"
        sudo.write_text(self.recorder + "raise SystemExit(99)\n")
        sudo.chmod(0o755)
        # Every value is synthetic. No real credentials or host configuration enter bash.
        environment = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.root),
            "FIXTURE_LOG": str(self.log),
        }
        patcher = mock.patch.dict(os.environ, environment, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(
            server,
            "_tf_path_export",
            return_value=f"export PATH={shlex.quote(str(self.bin))}:/usr/bin:/bin",
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.checkout = self.root / "checkout"
        (self.checkout / "deployments" / "fixture").mkdir(parents=True)
        for name, value in (
            ("TF_DEPLOY_ROOT", str(self.checkout)),
            ("TF_DEPLOY_HOST", ""),
            ("PORTAINER_URL", ""),
            ("K3S_HOST", "fixture-host"),
            ("TF_SECRETS_DIR", str(self.root / "no-secrets")),
        ):
            patcher = mock.patch.object(server, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def local_shell(self, command, timeout=300):
        if command[0] == "ssh":
            self.assertIn(command[1], ("fixture-host", server.K3S_HOST))
        else:
            self.assertEqual(command[:2], ["bash", "-lc"])
        # Intercept the transport: only the shell text runs, with inert git/terraform.
        result = subprocess.run(
            ["/bin/bash", "-c", command[-1]],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return result.returncode == 0, result.stdout + result.stderr

    def records(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_compose_pin_executes_python_and_changes_only_target_image(self):
        directory = self.checkout / "deployments" / "fixture"
        for host in ("", "fixture-host"):
            for suffix in ("", ":old", "@sha256:" + "a" * 64):
                (directory / "compose.redacted.yml").write_text(
                    "services:\n  neighbor:\n    image: example/application:keep\n"
                    f"  app:\n    image: example/app{suffix}\n"
                    "  other:\n    image: example/other:keep\n"
                )
                with (
                    self.subTest(host=host, suffix=suffix),
                    mock.patch.object(server, "TF_DEPLOY_HOST", host),
                    mock.patch.object(
                        server, "run_command", side_effect=self.local_shell
                    ),
                ):
                    success, message = server.pin_compose_image_on_tf_host(
                        "fixture", "example/app", "v1.2.3"
                    )
                    self.assertTrue(success, message)
                    result = (directory / "compose.yml").read_text()
                    self.assertIn("image: example/app:v1.2.3\n", result)
                    self.assertIn("image: example/application:keep\n", result)
                    self.assertIn("image: example/other:keep\n", result)

    def test_compose_pin_rejects_missing_or_ambiguous_target_without_rewriting(self):
        directory = self.checkout / "deployments" / "fixture"
        for count in (0, 2):
            content = "services:\n  neighbor:\n    image: example/application:keep\n"
            content += "".join(
                f"  app{index}:\n    image: example/app:old\n" for index in range(count)
            )
            (directory / "compose.redacted.yml").write_text(content)
            with (
                self.subTest(count=count),
                mock.patch.object(server, "run_command", side_effect=self.local_shell),
            ):
                success, message = server.pin_compose_image_on_tf_host(
                    "fixture", "example/app", "v1.2.3"
                )
                self.assertFalse(success)
                self.assertIn(
                    f"expected 1 image line for example/app, got {count}", message
                )
                self.assertEqual((directory / "compose.yml").read_text(), content)

    def test_terraform_checkout_path_is_literal_shell_data(self):
        directory = self.root / "operator's $HOME $(touch injected)"
        (directory / "deployments" / "fixture").mkdir(parents=True)
        with mock.patch.object(server, "TF_DEPLOY_ROOT", str(directory)):
            for script in (
                server._terraform_pull_cmd(),
                server._terraform_apply_cmd("fixture"),
            ):
                success, message = self.local_shell(["bash", "-lc", script])
                self.assertTrue(success, message)
        self.assertFalse((self.root / "injected").exists())
        records = self.records()
        self.assertEqual(
            [r["command"] for r in records], ["git", "git", "terraform", "terraform"]
        )
        self.assertEqual(
            [r["cwd"] for r in records],
            [str(directory)] * 2 + [str(directory / "deployments" / "fixture")] * 2,
        )

    def test_environment_exports_preserve_values_without_evaluating_them(self):
        values = (
            "operator's $(touch injected)",
            "line one\nline two\\literal",
            "both'quotes\" and `touch injected` and $HOME",
        )
        for value in values:
            for host in ("", "fixture-host"):
                for release in (False, True):
                    with self.subTest(value=value, host=host, release=release):
                        self.log.unlink(missing_ok=True)
                        (self.root / "injected").unlink(missing_ok=True)
                        with (
                            mock.patch.dict(os.environ, {"PORTAINER_API_KEY": value}),
                            mock.patch.object(server, "PORTAINER_URL", value),
                            mock.patch.object(server, "TF_DEPLOY_HOST", host),
                            mock.patch.object(
                                server,
                                "load_stack_tf_vars",
                                return_value={"TF_VAR_stack": value},
                            ),
                            mock.patch.object(
                                server, "run_command", side_effect=self.local_shell
                            ),
                        ):
                            if release:
                                success, message = (
                                    server.deploy_portainer_image_release(
                                        "fixture", "v1.2.3"
                                    )
                                )
                            else:
                                success, message = server.redeploy_portainer_stack(
                                    "fixture", {"TF_VAR_extra": value}
                                )
                        self.assertTrue(success, message)
                        self.assertFalse((self.root / "injected").exists())
                        records = self.records()
                        self.assertEqual(len(records), 4)
                        for record in records:
                            for key in (
                                "TF_VAR_portainer_url",
                                "TF_VAR_portainer_api_key",
                                "TF_VAR_stack",
                            ):
                                self.assertEqual(record["env"][key], value)
                            if release:
                                self.assertEqual(
                                    record["env"]["TF_VAR_image_tag"], "v1.2.3"
                                )
                            else:
                                self.assertEqual(record["env"]["TF_VAR_extra"], value)

    def test_k3s_checkout_paths_are_literal_shell_data(self):
        directory = self.root / "operator's $(touch injected)"
        script = directory / "deploy" / "k3s" / "deploy.sh"
        script.parent.mkdir(parents=True)
        script.write_text(self.recorder)
        script.chmod(0o755)
        for target, setting in (
            ("energy-rag", "ENERGY_RAG_REMOTE_DIR"),
            ("observability", "OBSERVABILITY_REMOTE_DIR"),
        ):
            with (
                self.subTest(target=target),
                mock.patch.object(server, setting, str(directory)),
                mock.patch.object(server, "run_command", side_effect=self.local_shell),
            ):
                success, message = server.redeploy_k3s(target, "v1.2.3")
                self.assertTrue(success, message)
                self.assertFalse((self.root / "injected").exists())
        records = self.records()
        self.assertEqual(len(records), 2)
        self.assertEqual([r["command"] for r in records], ["deploy.sh", "deploy.sh"])
        self.assertEqual(records[0]["env"]["TAG"], "v1.2.3")
        self.assertTrue(all(r["env"]["KUBECTL"] == "sudo k3s kubectl" for r in records))
