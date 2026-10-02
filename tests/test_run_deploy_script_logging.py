"""Exercise deployment failure logging with no Flask or real subprocess."""
import ast
import io
import logging
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


class RunDeployScriptLoggingTests(unittest.TestCase):
    def setUp(self):
        source = Path(__file__).resolve().parents[1] / "app" / "server.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        function = next(node for node in tree.body
                        if isinstance(node, ast.FunctionDef)
                        and node.name == "run_deploy_script")
        self.stream = io.StringIO()
        logger = logging.Logger("deployment-regression")
        logger.addHandler(logging.StreamHandler(self.stream))
        self.run = Mock()
        namespace = {
            "subprocess": SimpleNamespace(run=self.run, TimeoutExpired=subprocess.TimeoutExpired),
            "DEPLOY_SCRIPT": "/not-executed/deploy.sh",
            "logger": logger,
            "jsonify": lambda value: value,
            "sanitize_for_logging": lambda value: value,
        }
        exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), "exec"), namespace)
        self.deploy = namespace["run_deploy_script"]

    def test_nonzero_exit_does_not_log_a_phantom_exception(self):
        self.run.return_value = SimpleNamespace(returncode=1, stderr="expected failure")
        self.assertEqual(self.deploy(), ({"status": "failed", "error": "deploy failed"}, 500))
        self.assertIn("Deploy failed: expected failure", self.stream.getvalue())
        self.assertNotIn("NoneType: None", self.stream.getvalue())

    def test_timeout_keeps_the_real_exception_diagnostic(self):
        self.run.side_effect = subprocess.TimeoutExpired("/not-executed/deploy.sh", 300)
        self.assertEqual(self.deploy(), ({"status": "timeout"}, 500))
        self.assertIn("Deploy timed out", self.stream.getvalue())
        self.assertIn("TimeoutExpired", self.stream.getvalue())

    def test_success_does_not_log_a_failure(self):
        self.run.return_value = SimpleNamespace(returncode=0, stderr="")
        self.assertEqual(self.deploy(), {"status": "deployed"})
        self.assertNotIn("failed", self.stream.getvalue())


if __name__ == "__main__":
    unittest.main()
