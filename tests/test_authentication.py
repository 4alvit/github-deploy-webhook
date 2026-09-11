"""Webhook authentication must succeed before any deployment is dispatched."""

import hashlib
import hmac
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import server  # noqa: E402


class TestWebhookAuthentication(unittest.TestCase):
    def setUp(self):
        self.client = server.app.test_client()
        self.secret = "test-github-secret"
        self.token = "test-gitlab-token"
        for attribute, value in (
            ("WEBHOOK_SECRET", self.secret),
            ("GITLAB_WEBHOOK_TOKEN", self.token),
        ):
            patcher = mock.patch.object(server, attribute, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.handlers = {}
        for name in (
            "handle_github_push",
            "handle_github_release",
            "handle_github_workflow_run",
            "route_k3s_or_ignore",
        ):
            patcher = mock.patch.object(
                server, name, return_value=({"status": "handled"}, 200)
            )
            self.handlers[name] = patcher.start()
            self.addCleanup(patcher.stop)
        command = mock.patch.object(
            server,
            "run_command",
            side_effect=AssertionError("Real deployment attempted"),
        )
        command.start()
        self.addCleanup(command.stop)

    def assert_no_dispatch(self):
        for handler in self.handlers.values():
            handler.assert_not_called()

    def sign(self, body):
        return (
            "sha256=" + hmac.new(self.secret.encode(), body, hashlib.sha256).hexdigest()
        )

    def github(self, event="push", body=b"{}", signature=None):
        headers = {"X-GitHub-Event": event}
        if signature is not None:
            headers["X-Hub-Signature-256"] = signature
        return self.client.post(
            "/webhook", data=body, content_type="application/json", headers=headers
        )

    def gitlab(self, token=None):
        headers = {"X-Gitlab-Event": "Push Hook"}
        if token is not None:
            headers["X-Gitlab-Token"] = token
        return self.client.post(
            "/webhook/gitlab",
            json={
                "object_kind": "push",
                "ref": "refs/heads/main",
                "project": {"name": "energy-rag"},
            },
            headers=headers,
        )

    def test_missing_github_configuration_disables_only_github(self):
        with mock.patch.object(server, "WEBHOOK_SECRET", ""):
            self.assertFalse(server.verify_github_signature(b"{}", self.sign(b"{}")))
            self.assertEqual(self.github(signature=self.sign(b"{}")).status_code, 503)
            self.assert_no_dispatch()
            self.assertEqual(self.gitlab(self.token).status_code, 200)

    def test_missing_gitlab_configuration_disables_only_gitlab(self):
        with mock.patch.object(server, "GITLAB_WEBHOOK_TOKEN", ""):
            self.assertFalse(server.verify_gitlab_token(self.token))
            self.assertEqual(self.gitlab(self.token).status_code, 503)
            self.assert_no_dispatch()
            self.assertEqual(self.github(signature=self.sign(b"{}")).status_code, 200)

    def test_github_rejects_missing_malformed_and_wrong_signatures(self):
        for signature in (None, "", "sha1=" + "0" * 40, "sha256=" + "0" * 64, "\u00e9"):
            with self.subTest(signature=signature):
                self.assertEqual(self.github(signature=signature).status_code, 401)
                self.assert_no_dispatch()

    def test_github_signature_authenticates_the_exact_body(self):
        body = b'{"ref":"refs/heads/main"}'
        self.assertEqual(
            self.github(body=body + b" ", signature=self.sign(body)).status_code, 401
        )
        self.assert_no_dispatch()

    def test_each_signed_github_event_reaches_its_handler(self):
        body = b'{"repository":{"name":"energy-rag"}}'
        for event in ("push", "release", "workflow_run"):
            with self.subTest(event=event):
                response = self.github(event, body, self.sign(body))
                self.assertEqual(response.status_code, 200)
                self.handlers[f"handle_github_{event}"].assert_called_once_with(
                    json.loads(body)
                )

    def test_gitlab_rejects_missing_wrong_and_non_ascii_tokens(self):
        for token in (None, "", "wrong-token", "\u00e9"):
            with self.subTest(token=token):
                self.assertEqual(self.gitlab(token).status_code, 401)
                self.assert_no_dispatch()

    def test_valid_gitlab_token_reaches_router(self):
        self.assertEqual(self.gitlab(self.token).status_code, 200)
        self.handlers["route_k3s_or_ignore"].assert_called_once_with(
            "energy-rag", tag="latest"
        )

    def test_github_hmac_does_not_authenticate_gitlab(self):
        self.assertEqual(self.gitlab(self.sign(b"{}")).status_code, 401)
        self.assert_no_dispatch()

    def test_authentication_precedes_json_parsing(self):
        response = self.client.post(
            "/webhook", data=b"{", content_type="application/json"
        )
        self.assertEqual(response.status_code, 401)
        response = self.client.post(
            "/webhook/gitlab", data=b"{", content_type="application/json"
        )
        self.assertEqual(response.status_code, 401)
        self.assert_no_dispatch()

    def test_health_remains_available_without_credentials(self):
        with (
            mock.patch.object(server, "WEBHOOK_SECRET", ""),
            mock.patch.object(server, "GITLAB_WEBHOOK_TOKEN", ""),
        ):
            response = self.client.get("/health")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json(), {"status": "ok"})
            self.assert_no_dispatch()
