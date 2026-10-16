"""Missing installation settings must never select a deployment target."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import server


class TestDeploymentConfiguration(unittest.TestCase):
    def test_clean_environment_has_no_installation_defaults(self):
        settings = (
            "CERBO_HOST",
            "K3S_HOST",
            "ENERGY_RAG_REMOTE_DIR",
            "OBSERVABILITY_REMOTE_DIR",
            "TF_DEPLOY_HOST",
            "TF_DEPLOY_ROOT",
            "PORTAINER_URL",
        )
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import json,server; print(json.dumps(["
                + ",".join("server." + name for name in settings)
                + "]))",
            ],
            cwd=Path(server.__file__).parent,
            env={
                key: value for key, value in os.environ.items() if key not in settings
            },
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(json.loads(result.stdout), [""] * len(settings))

    def test_missing_ssh_host_never_executes(self):
        for setting, operation in (
            ("CERBO_HOST", lambda: server.update_inverter_control("v1.2.3")),
            ("K3S_HOST", lambda: server.redeploy_k3s("energy-rag", "v1.2.3")),
            ("K3S_HOST", lambda: server.redeploy_k3s("observability", "v1.2.3")),
        ):
            for value in ("", " \t"):
                with (
                    self.subTest(setting=setting, value=value),
                    mock.patch.object(server, setting, value),
                    mock.patch.object(server, "run_command") as command,
                ):
                    success, message = operation()
                    self.assertFalse(success)
                    self.assertIn(setting, message)
                    command.assert_not_called()

    def test_missing_terraform_root_never_reads_secrets_or_executes(self):
        operations = (
            lambda: server.redeploy_portainer_stack("fixture"),
            lambda: server.deploy_portainer_image_release("fixture", "v1.2.3"),
            lambda: server.pin_compose_image_on_tf_host(
                "fixture", "example/app", "v1.2.3"
            ),
        )
        for operation in operations:
            for value in ("", " \t", "/", "///"):
                with (
                    self.subTest(operation=operation, value=value),
                    mock.patch.object(server, "TF_DEPLOY_ROOT", value),
                    mock.patch.object(server, "run_command") as command,
                    mock.patch.object(server, "load_stack_tf_vars") as secrets,
                ):
                    success, message = operation()
                    self.assertFalse(success)
                    self.assertIn("TF_DEPLOY_ROOT", message)
                    command.assert_not_called()
                    secrets.assert_not_called()

    def test_configured_cerbo_uses_only_explicit_host(self):
        with (
            mock.patch.object(server, "CERBO_HOST", "fixture-device"),
            mock.patch.object(
                server, "run_command", return_value=(True, "ok")
            ) as command,
        ):
            self.assertTrue(server.update_inverter_control("v1.2.3")[0])
            self.assertEqual(command.call_count, 2)
            for call in command.call_args_list:
                self.assertEqual(call.args[0][:2], ["ssh", "fixture-device"])

    def test_empty_checkout_uses_kubectl_on_explicit_host(self):
        for target, setting in (
            ("energy-rag", "ENERGY_RAG_REMOTE_DIR"),
            ("observability", "OBSERVABILITY_REMOTE_DIR"),
        ):
            with (
                self.subTest(target=target),
                mock.patch.object(server, "K3S_HOST", "fixture-cluster"),
                mock.patch.object(server, setting, ""),
                mock.patch.object(
                    server, "run_command", return_value=(True, "ok")
                ) as command,
            ):
                self.assertTrue(server.redeploy_k3s(target, "v1.2.3")[0])
                args = command.call_args.args[0]
                self.assertEqual(args[:2], ["ssh", "fixture-cluster"])
                self.assertIn(
                    'if [ -n "$DIR" ] && [ -x "$DIR/deploy/k3s/deploy.sh" ]', args[2]
                )
                self.assertIn("sudo k3s kubectl", args[2])
