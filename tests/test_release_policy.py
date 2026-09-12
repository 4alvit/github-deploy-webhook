"""Signed webhook deliveries must never bypass release promotion or deployment opt-in."""

import hashlib
import hmac
import importlib.util
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import server


class TestReleaseDeploymentPolicy(unittest.TestCase):
    def setUp(self):
        server.app.config["TESTING"] = True
        self.client = server.app.test_client()
        self.secret = "policy-test-secret"
        for name, value in [
            ("WEBHOOK_SECRET", self.secret),
            ("GITLAB_WEBHOOK_TOKEN", "test-token"),
            ("AUTO_DEPLOY_STABLE_RELEASES", False),
        ]:
            patcher = mock.patch.object(server, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for target in ["run_command", "subprocess.run"]:
            patcher = mock.patch(
                "server." + target,
                side_effect=AssertionError(
                    "A deployment command must never run during tests"
                ),
            )
            patcher.start()
            self.addCleanup(patcher.stop)

    def github(self, event, payload):
        body = json.dumps(payload).encode()
        signature = (
            "sha256=" + hmac.new(self.secret.encode(), body, hashlib.sha256).hexdigest()
        )
        return self.client.post(
            "/webhook",
            data=body,
            content_type="application/json",
            headers={"X-GitHub-Event": event, "X-Hub-Signature-256": signature},
        )

    @staticmethod
    def release(**changes):
        release = {"tag_name": "v1.2.3", "draft": False, "prerelease": False}
        release.update(changes)
        return {
            "action": "published",
            "release": release,
            "repository": {"name": "inverter-control"},
        }

    def test_process_defaults_to_manual_deployment(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            spec = importlib.util.spec_from_file_location(
                "isolated_release_policy", server.__file__
            )
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            self.assertFalse(module.AUTO_DEPLOY_STABLE_RELEASES)

    def test_stable_release_does_not_deploy_without_opt_in(self):
        result = self.github("release", self.release())
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["reason"], "automatic stable deployment disabled")

    def test_only_opted_in_published_stable_release_reaches_deployer(self):
        with (
            mock.patch.object(server, "AUTO_DEPLOY_STABLE_RELEASES", True),
            mock.patch.object(
                server, "update_inverter_control", return_value=(True, "ok")
            ) as deploy,
        ):
            result = self.github("release", self.release())
        self.assertEqual(result.json["status"], "deployed")
        deploy.assert_called_once_with("v1.2.3")

    def test_unverified_release_metadata_never_deploys_even_with_opt_in(self):
        cases = [
            {"tag_name": tag}
            for tag in [
                "nightly",
                "v1.2.3-beta.1",
                "v1.2.3-rc.1",
                "v1.2.3+build",
                "v01.2.3",
                "v1.2.3\n",
                "latest",
            ]
        ]
        cases += [
            {"draft": True},
            {"prerelease": True},
            {"draft": None},
            {"prerelease": "false"},
            {"draft": 0},
        ]
        with mock.patch.object(server, "AUTO_DEPLOY_STABLE_RELEASES", True):
            for changes in cases:
                with self.subTest(changes=changes):
                    result = self.github("release", self.release(**changes))
                    self.assertEqual(result.json["status"], "ignored")
            payload = self.release()
            del payload["release"]["prerelease"]
            self.assertEqual(self.github("release", payload).json["status"], "ignored")
            payload = self.release()
            payload["action"] = "created"
            self.assertEqual(self.github("release", payload).json["status"], "ignored")

    def test_push_tags_config_changes_and_ci_success_never_deploy(self):
        with mock.patch.object(server, "AUTO_DEPLOY_STABLE_RELEASES", True):
            for repo in [
                "inverter-monitoring",
                "ottplay-foss",
                "energy-rag",
                "terraform-portainer-synology",
            ]:
                for ref in [
                    "refs/heads/main",
                    "refs/tags/v1.2.3",
                    "refs/tags/v1.2.3-rc.1",
                ]:
                    payload = {
                        "repository": {"name": repo},
                        "ref": ref,
                        "commits": [
                            {"modified": ["deployments/ottplay-foss/compose.yml"]}
                        ],
                    }
                    with self.subTest(repo=repo, ref=ref):
                        self.assertEqual(
                            self.github("push", payload).json["status"], "ignored"
                        )
                payload = {
                    "action": "completed",
                    "repository": {"name": repo},
                    "workflow_run": {
                        "name": "CI",
                        "head_branch": "main",
                        "conclusion": "success",
                    },
                }
                self.assertEqual(
                    self.github("workflow_run", payload).json["status"], "ignored"
                )

    def test_authenticated_gitlab_push_and_tag_never_deploy(self):
        with mock.patch.object(server, "AUTO_DEPLOY_STABLE_RELEASES", True):
            for kind, ref in [
                ("push", "refs/heads/main"),
                ("tag_push", "refs/tags/v1.2.3"),
            ]:
                payload = {
                    "object_kind": kind,
                    "ref": ref,
                    "project": {"name": "energy-rag"},
                }
                result = self.client.post(
                    "/webhook/gitlab",
                    json=payload,
                    headers={"X-Gitlab-Token": "test-token"},
                )
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json["status"], "ignored")
