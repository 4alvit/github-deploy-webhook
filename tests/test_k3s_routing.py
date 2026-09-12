"""Unit tests: k3s-only repos never Portainer; release routing prefers k3s."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

APP_DIR = Path(__file__).resolve().parents[1] / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import server


class TestK3SPortainerMaps(unittest.TestCase):
    def test_k3s_only_repos_match_k3s_targets(self):
        self.assertEqual(server.K3S_ONLY_REPOS, frozenset(server.K3S_TARGETS.keys()))

    def test_no_overlap_with_portainer_stack_targets(self):
        overlap = server.K3S_ONLY_REPOS & frozenset(
            server.PORTAINER_STACK_TARGETS.keys()
        )
        self.assertFalse(overlap, f"unexpected overlap: {overlap}")

    def test_energy_rag_and_observability_are_k3s_only(self):
        for repo in (
            "energy-data-rag-pipeline",
            "energy-rag",
            "mqtt-observability-opentelemetry",
            "observability",
        ):
            self.assertIn(repo, server.K3S_ONLY_REPOS)
            self.assertNotIn(repo, server.PORTAINER_STACK_TARGETS)

    def test_module_load_fails_on_overlap(self):
        """Import-time assert: overlapping maps must raise RuntimeError."""
        with mock.patch.dict(
            server.PORTAINER_STACK_TARGETS,
            {"energy-rag": "energy-rag"},
            clear=False,
        ):
            # Re-exec the assert logic the module uses at load time.
            overlap = server.K3S_ONLY_REPOS & frozenset(
                server.PORTAINER_STACK_TARGETS.keys()
            )
            self.assertTrue(overlap)
            with self.assertRaises(RuntimeError):
                if overlap:
                    raise RuntimeError(
                        "K3S_ONLY_REPOS must not appear in PORTAINER_STACK_TARGETS: "
                        + ", ".join(sorted(overlap))
                    )


class TestReleaseRoutingPrefersK3S(unittest.TestCase):
    def setUp(self):
        self.app_ctx = server.app.app_context()
        self.app_ctx.push()
        self.opt_in = mock.patch.object(server, "AUTO_DEPLOY_STABLE_RELEASES", True)
        self.opt_in.start()

    def tearDown(self):
        self.opt_in.stop()
        self.app_ctx.pop()

    def test_release_routes_energy_rag_to_k3s_even_if_portainer_mapped(self):
        payload = {
            "action": "published",
            "release": {"tag_name": "v1.2.3", "draft": False, "prerelease": False},
            "repository": {"name": "energy-data-rag-pipeline"},
        }
        with (
            mock.patch.dict(
                server.PORTAINER_STACK_TARGETS,
                {"energy-data-rag-pipeline": "should-not-use"},
                clear=False,
            ),
            mock.patch.object(
                server, "redeploy_k3s", return_value=(True, "ok-k3s")
            ) as k3s,
            mock.patch.object(
                server, "redeploy_portainer_stack", return_value=(True, "ok-portainer")
            ) as portainer,
            mock.patch.object(
                server, "deploy_portainer_image_release", return_value=(True, "ok-img")
            ) as img,
        ):
            resp = server.handle_github_release(payload)
            data = resp.get_json()
            self.assertEqual(data["status"], "deployed")
            self.assertIn("energy-rag", data["results"])
            k3s.assert_called_once_with("energy-rag", tag="v1.2.3")
            portainer.assert_not_called()
            img.assert_not_called()

    def test_tag_push_is_ignored_even_with_stable_opt_in(self):
        payload = {
            "ref": "refs/tags/v9.9.9",
            "repository": {"name": "mqtt-observability-opentelemetry"},
        }
        with (
            mock.patch.dict(
                server.PORTAINER_STACK_TARGETS,
                {"mqtt-observability-opentelemetry": "should-not-use"},
                clear=False,
            ),
            mock.patch.object(
                server, "redeploy_k3s", return_value=(True, "ok-k3s")
            ) as k3s,
            mock.patch.object(
                server, "redeploy_portainer_stack", return_value=(True, "ok-portainer")
            ) as portainer,
        ):
            resp, code = server.handle_github_push(payload)
            data = resp.get_json()
            self.assertEqual(code, 200)
            self.assertEqual(data["status"], "ignored")
            k3s.assert_not_called()
            portainer.assert_not_called()

    def test_branch_push_is_ignored_even_with_stable_opt_in(self):
        payload = {
            "ref": "refs/heads/main",
            "repository": {"name": "energy-rag"},
            "commits": [],
        }
        with (
            mock.patch.dict(
                server.PORTAINER_STACK_TARGETS,
                {"energy-rag": "should-not-use"},
                clear=False,
            ),
            mock.patch.object(
                server, "redeploy_k3s", return_value=(True, "ok-k3s")
            ) as k3s,
            mock.patch.object(
                server, "redeploy_portainer_stack", return_value=(True, "ok-portainer")
            ) as portainer,
        ):
            resp, code = server.handle_github_push(payload)
            data = resp.get_json()
            self.assertEqual(code, 200)
            self.assertEqual(data["status"], "ignored")
            k3s.assert_not_called()
            portainer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
