"""Execute the merger from the Toolkit revision the caller pins; never call GitHub's API."""

import copy
import hashlib
import json
import os
import re
import shutil
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen

TOOLKIT = "victron-venus/venus-os-ci-toolkit"
SOURCE_PATH = ".github/workflows/auto-merge.yml"
ROOT = Path(__file__).resolve().parents[2]
CALLER = ROOT / ".github/workflows/auto-merge.yml"
CALLER_USES = re.compile(
    r"^[ \t]*uses:[ \t]*"
    + re.escape(f"{TOOLKIT}/{SOURCE_PATH}")
    + r"@([0-9a-f]{40})[ \t]*(?:#.*)?$",
    re.MULTILINE,
)
LOCK = ROOT / ".github/ci-toolkit-workflows.lock.json"
CALLER_BUNDLE = re.compile(
    r"^[ \t]*uses:[ \t]*\./\.github/workflows/toolkit-auto-merge-([0-9a-f]{40})\.yml"
    r"[ \t]*(?:#.*)?$",
    re.MULTILINE,
)
PINNED_SOURCE_HASHES = {
    "08f11af7a6d14e4a98ea0a70f0ea83fca9798da9": (
        "c5cb2da0881c39ff5385bcb18b4b031949267c07410d33f18f72294e621c0046"
    ),
    "6b70855d05f0fc2d731cdc3fd4ee04c05bc4ca3b": (
        "c5cb2da0881c39ff5385bcb18b4b031949267c07410d33f18f72294e621c0046"
    ),
    "4b3bddac920c8dba040c330ac1e5488b27b26110": (
        "c5cb2da0881c39ff5385bcb18b4b031949267c07410d33f18f72294e621c0046"
    ),
    "1848c1ca0c4b2e3e02971b6cea2f77e5e82e8e17": (
        "c5cb2da0881c39ff5385bcb18b4b031949267c07410d33f18f72294e621c0046"
    ),
    "d31a7e0297069e2ea8d7f8c0ebe445ab059fd471": (
        "c5cb2da0881c39ff5385bcb18b4b031949267c07410d33f18f72294e621c0046"
    ),
    "d2117b0e108afcd9f664c9d4461bed990f2c770f": (
        "c5cb2da0881c39ff5385bcb18b4b031949267c07410d33f18f72294e621c0046"
    ),
    "20b6abe639e90b78e11b74ec0676a366b55e607f": (
        "c5cb2da0881c39ff5385bcb18b4b031949267c07410d33f18f72294e621c0046"
    ),
    "7bfbe9d92582b138fe3c7d27c2b199cb3dfc97cf": (
        "c5cb2da0881c39ff5385bcb18b4b031949267c07410d33f18f72294e621c0046"
    ),
    "909a3f8a0d3100af95171835ea9c3a45df2c4d86": (
        "d2336a2ef9eb0afba3e1f0f55ba929bc214a4f32e0e7081491a20b7e6ec96835"
    ),
    "231c9f825ac74e1969c5b651a0e6bf4cdb7fa4de": (
        "d2336a2ef9eb0afba3e1f0f55ba929bc214a4f32e0e7081491a20b7e6ec96835"
    ),
    "d6d5841373dd68d73c99c93dd5d8155fa95b2618": (
        "e88c943b9a750ac32608fb3b77d4e2b8e7cbb92a9343c956f8a1c6ce042825c0"
    ),
    "9b25982f1a5ce8f9e99efa08d28ac5f276a47036": (
        "e88c943b9a750ac32608fb3b77d4e2b8e7cbb92a9343c956f8a1c6ce042825c0"
    ),
    "e85d150a3c4fea8c1767a56246eacae02ef53baf": (
        "e88c943b9a750ac32608fb3b77d4e2b8e7cbb92a9343c956f8a1c6ce042825c0"
    ),
    "e75606cdbee96502778ad9d3fc5ab7ada82239df": (
        "53dc50326a17ec12b2033d70a8d255c2c25c92c9a39ae9f4ce00f6ad3751c933"
    ),
    "ac435cf0038e3f886abe660ec34c8d769ce0d505": (
        "53dc50326a17ec12b2033d70a8d255c2c25c92c9a39ae9f4ce00f6ad3751c933"
    ),
    "3fda993253a0beafb8310bf2dc9f7065be05e48e": (
        "f3281c3553c269489919c5965cf0481449daaf0d0fcc7df5fd6266a019f80fa1"
    ),
    "07545885900bbf964a1e059cd8e8082f395cd146": (
        "8aca72b2a5d3e1a3ccdd59a9ae804349cb53332f6b8ed67cb0128486981cdd19"
    ),
}
MARKER = "          TOOLKIT_AUTO_MERGE_SOURCE: |\n"
RUNNER = (
    "        run: |\n"
    "          python3 -I - <<'PY'\n"
    "          import os\n"
    "          exec(compile(os.environ.pop('TOOLKIT_AUTO_MERGE_SOURCE'), "
    "'<stdin>', 'exec'))\n"
    "          PY\n"
)


def lock_revision(caller, lock=None, root=None):
    """Return the revision the generated lock records for this caller's call."""
    base = Path(root or ROOT).resolve()
    relative = Path(caller).resolve().relative_to(base).as_posix()
    path = Path(lock) if lock else base / ".github/ci-toolkit-workflows.lock.json"
    try:
        recorded = json.loads(path.read_text())["calls"][relative]["auto-merge"]
    except FileNotFoundError:
        raise ValueError("Caller must pin exactly one Toolkit auto-merge workflow: no lock")
    except (KeyError, ValueError):
        raise ValueError("Caller must pin exactly one Toolkit auto-merge workflow: no call")
    match = re.fullmatch(re.escape(f"{TOOLKIT}/{SOURCE_PATH}") + r"@([0-9a-f]{40})", recorded)
    if match is None:
        raise ValueError("Caller must pin exactly one Toolkit auto-merge workflow: other source")
    return match.group(1)


def caller_pin(path=None, lock=None, root=None):
    """Derive the tested revision from the tree that actually runs it."""
    caller = Path(path or CALLER)
    text = caller.read_text()
    pins = CALLER_USES.findall(text)
    bundles = CALLER_BUNDLE.findall(text)
    if len(pins) + len(bundles) != 1:
        raise ValueError("Caller must pin exactly one Toolkit auto-merge workflow")
    if pins:
        return pins[0]
    recorded = lock_revision(caller, lock=lock, root=root)
    if recorded != bundles[0]:
        raise ValueError("Caller and lock name different Toolkit auto-merge revisions")
    expected_digest(recorded)
    return recorded


def expected_digest(pin):
    """Return the reviewed hash for the pinned revision and refuse unrecorded ones."""
    try:
        return PINNED_SOURCE_HASHES[pin]
    except KeyError:
        raise ValueError(f"No recorded Toolkit workflow hash for revision {pin}") from None


PIN = caller_pin()
URL = f"https://raw.githubusercontent.com/{TOOLKIT}/{PIN}/{SOURCE_PATH}"
SOURCE_SHA256 = expected_digest(PIN)


def read_workflow():
    """Read the pinned workflow: local override for offline runs, HTTPS otherwise."""
    local = os.environ.get("TOOLKIT_AUTO_MERGE_WORKFLOW")
    if local:
        return Path(local).read_bytes()
    request = Request(URL, headers={"User-Agent": "auto-merge-regression-test"})
    with urlopen(request, timeout=30) as response:  # noqa: S310 - fixed HTTPS URL
        return response.read()


def validate_workflow(text):
    """Accept only the canonical env-source launcher shape around the merger."""
    if text.count(MARKER) != 1 or not text.endswith(RUNNER):
        raise ValueError("Missing canonical env-source merger transport")
    body = text.split(MARKER, 1)[1][: -len(RUNNER)]
    if not body or any(
        line.strip() and not line.startswith(" " * 12) for line in body.splitlines()
    ):
        raise ValueError("Malformed merger source literal")
    return textwrap.dedent(body).rstrip("\n") + "\n"


def load_source(raw=None):
    """Fail closed unless the pinned source is unchanged and structurally valid."""
    if raw is None:
        raw = read_workflow()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != SOURCE_SHA256:
        raise ValueError(f"Pinned Toolkit workflow hash differs: {digest}")
    return validate_workflow(raw.decode("utf-8"))


WORKFLOW = Path(f"toolkit-auto-merge-{PIN}.yml")
RAW = read_workflow()
text = RAW.decode("utf-8")
SOURCE = load_source(RAW)


class PinnedSourceTests(unittest.TestCase):
    """Refuse a stale, unrecorded or restructured Toolkit workflow before executing it."""

    def caller(self, *lines):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "auto-merge.yml"
        path.write_text("jobs:\n  auto-merge:\n" + "".join(lines))
        return path

    def test_caller_pin_matches_the_recorded_source(self):
        self.assertEqual(hashlib.sha256(read_workflow()).hexdigest(), SOURCE_SHA256)

    def generated(self, lines, recorded=None):
        """Write a caller, and the lock that either records it or does not."""
        root = Path(tempfile.TemporaryDirectory().name)
        self.addCleanup(shutil.rmtree, root, True)
        caller = root / ".github/workflows/auto-merge.yml"
        caller.parent.mkdir(parents=True)
        caller.write_text("jobs:\n  auto-merge:\n" + "".join(lines))
        if recorded is not None:
            (root / ".github/ci-toolkit-workflows.lock.json").write_text(json.dumps(
                {"calls": {".github/workflows/auto-merge.yml": {"auto-merge": recorded}}}))
        return caller, root

    def test_mutable_missing_or_ambiguous_caller_reference_is_refused(self):
        good = f"    uses: {TOOLKIT}/{SOURCE_PATH}@{PIN}\n"
        for lines in (
            ("    uses: " + f"{TOOLKIT}/{SOURCE_PATH}@main\n",),
            (),
            (good, good),
        ):
            with self.subTest(lines=lines):
                with self.assertRaisesRegex(ValueError, "exactly one"):
                    caller_pin(self.caller(*lines))

    def test_a_vendored_caller_is_resolved_through_the_lock(self):
        caller, root = self.generated(
            ("    uses: ./" + f".github/workflows/toolkit-auto-merge-{PIN}.yml\n",),
            recorded=f"{TOOLKIT}/{SOURCE_PATH}@{PIN}")
        self.assertEqual(caller_pin(caller, root=root), PIN)

    def test_a_bundle_without_a_lock_is_refused(self):
        caller, root = self.generated(
            ("    uses: ./" + f".github/workflows/toolkit-auto-merge-{PIN}.yml\n",))
        with self.assertRaisesRegex(ValueError, "exactly one"):
            caller_pin(caller, root=root)

    def test_a_lock_that_disagrees_with_the_caller_is_refused(self):
        caller, root = self.generated(
            ("    uses: ./" + f".github/workflows/toolkit-auto-merge-{PIN}.yml\n",),
            recorded=f"{TOOLKIT}/{SOURCE_PATH}@" + "b" * 40)
        with self.assertRaisesRegex(ValueError, "different Toolkit auto-merge revisions"):
            caller_pin(caller, root=root)

    def test_a_lock_that_names_an_unreviewed_revision_is_refused(self):
        caller, root = self.generated(
            ("    uses: ./" + ".github/workflows/toolkit-auto-merge-" + "b" * 40 + ".yml\n",),
            recorded=f"{TOOLKIT}/{SOURCE_PATH}@" + "b" * 40)
        with self.assertRaisesRegex(ValueError, "No recorded Toolkit workflow hash"):
            caller_pin(caller, root=root)

    def test_unrecorded_revision_is_refused(self):
        with self.assertRaisesRegex(ValueError, "No recorded Toolkit workflow hash"):
            expected_digest("0" * 40)

    def test_changed_source_is_refused(self):
        with self.assertRaisesRegex(ValueError, "hash differs"):
            load_source(b"# changed\n")

    def test_transport_drift_is_refused(self):
        for changed in (
            text.replace(MARKER, "          OTHER_SOURCE: |\n"),
            text.replace("python3 -I - <<'PY'", "python3 - <<'PY'"),
        ):
            with self.subTest(changed=changed[-120:]):
                with self.assertRaisesRegex(ValueError, "transport"):
                    validate_workflow(changed)


def own_check():
    """Represent the currently registered merger waiting on other checks."""
    return {
        "name": "Auto Merge",
        "workflowName": "Auto Merge PRs",
        "status": "IN_PROGRESS",
        "startedAt": "2026-09-12T01:23:55Z",
        "detailsUrl": "https://github.com/example/repo/actions/runs/123/job/4",
    }

def pr(author="californiantiramisu", head="abc", state="SUCCESS"):
    """Create a PR response containing a genuine independent check."""
    return {
        "state": "OPEN",
        "isDraft": False,
        "mergeStateStatus": "CLEAN",
        "author": {"login": author},
        "baseRefName": "main",
        "baseRefOid": "base",
        "isCrossRepository": False,
        "labels": [{"name": "automerge"}],
        "headRefOid": head,
        "statusCheckRollup": [
            {"name": "CI", "status": "COMPLETED", "conclusion": state},
            own_check(),
        ],
    }

class AutoMergeTests(unittest.TestCase):
    def setUp(self):
        """Load trusted workflow definitions; API transport is mocked before main runs."""
        self.code = {"__name__": "workflow_under_test"}
        # Load repository-owned definitions; main runs only after API mocks are installed.
        # pylint: disable-next=exec-used
        exec(compile(SOURCE, str(WORKFLOW), "exec"), self.code)  # noqa: S102
        self.environment = {
            "GH_TOKEN": "test-token",
            "GITHUB_REPOSITORY": "example/repo",
            "PR_NUMBER": "7",
            "PR_AUTHORS": "4alvit,californiantiramisu",
            "MERGE_METHOD": "squash",
            "REQUIRED_CHECKS": "",
            "GITHUB_RUN_ID": "123",
            "GITHUB_ACTOR": "unrelated-event-actor",
        }

class ReviewedMergeTests(unittest.TestCase):
    def setUp(self):
        """Load the same workflow while declaring the dynamically populated namespace."""
        self.code = {}
        AutoMergeTests.setUp(self)

    @staticmethod
    def reviewed(head="abc", state="SUCCESS"):
        """Include the paginated REST review metadata used by the strict mode."""
        return pr(author="4alvit", head=head, state=state) | {
            "isCrossRepository": False,
            "reviewHistory": [
                {
                    "id": 1,
                    "user": {"login": "californiantiramisu"},
                    "state": "APPROVED",
                    "commit_id": head,
                }
            ],
        }

class SinglePassReviewedTests(unittest.TestCase):
    setUp = ReviewedMergeTests.setUp

    HEAD = "a" * 40

    BASE = "b" * 40

    @classmethod
    def ready(cls):
        """A same-repository, current-base branch with a current-head approval."""
        value = ReviewedMergeTests.reviewed(head=cls.HEAD)
        value["baseRefOid"] = cls.BASE
        value["statusCheckRollup"][1]["__typename"] = "CheckRun"
        return value

    @staticmethod
    def candidate(number=7):
        """REST candidate discovery is separate from authoritative snapshots."""
        return {
            "number": number,
            "draft": False,
            "base": {"ref": "main"},
            "head": {"repo": {"full_name": "example/repo"}},
            "user": {"login": "4alvit"},
            "labels": [{"name": "automerge"}],
        }

    def run_once(
        self,
        snapshots,
        *,
        pages=None,
        event=None,
        environment=None,
        runs=None,
        jobs=None,
        check_runs=None,
        compare=None,
        base_refs=None,
        failure=None,
        rejected_merges=(),
        budget=None,
    ):
        """Mock only metadata transport; execute the actual main and merge decision."""
        import json  # pylint: disable=import-outside-toplevel

        current = {}
        values = (
            {number: iter(items) for number, items in snapshots.items()}
            if isinstance(snapshots, dict)
            else iter(snapshots)
        )
        branch_refs = iter(base_refs) if base_refs is not None else None

        def read_snapshot(*_args, **_kwargs):
            current.clear()
            sequence = values[int(_args[1])] if isinstance(values, dict) else values
            current.update(copy.deepcopy(next(sequence)))
            return copy.deepcopy(current)

        def transport(*args):
            if args == ("api", "user", "--jq", "{id,login,type}"):
                return json.dumps({"id": 123456, "login": "merge-account", "type": "User"})
            if args == ("api", "repos/example/repo", "--jq", ".default_branch"):
                return "main"
            # Reading the budget is free and the reviewed merger makes it its first
            # question, so the fake has to answer it before any observation.
            if args[:2] == ("api", "rate_limit"):
                return json.dumps(
                    budget
                    if budget is not None
                    else {"limit": 5000, "remaining": 5000, "reset": 1893456000}
                )
            if args[:2] == ("pr", "merge"):
                if int(args[2]) in rejected_merges:
                    raise self.code["subprocess"].CalledProcessError(1, args)
                return ""
            endpoint = next(item for item in args if item.startswith("repos/"))
            if failure and failure in endpoint:
                raise RuntimeError("API/authentication failed")
            if endpoint == "repos/example/repo/git/ref/heads/main":
                return next(branch_refs) if branch_refs is not None else self.BASE
            if "/actions/runs/" in endpoint:
                number = int(endpoint.rsplit("/", 1)[1])
                return json.dumps(
                    (runs or {}).get(
                        number,
                        {
                            "id": number,
                            "workflow_id": 10,
                            "repository": {"full_name": "example/repo"},
                        },
                    )
                )
            if "/actions/jobs/" in endpoint:
                number = int(endpoint.rsplit("/", 1)[1])
                return json.dumps(
                    (jobs or {}).get(
                        number,
                        {
                            "id": number,
                            "run_id": 123,
                            "name": "Auto Merge",
                            "check_run_url": "https://api.github.com/repos/example/repo/check-runs/42",
                        },
                    )
                )
            if "/check-runs?" in endpoint:
                checks = (
                    check_runs
                    if check_runs is not None
                    else [
                        {
                            "name": "Auto Merge",
                            "app": {"slug": "github-actions"},
                            "details_url": own_check()["detailsUrl"],
                            "head_sha": current["headRefOid"],
                            "url": "https://api.github.com/repos/example/repo/check-runs/42",
                        }
                    ]
                )
                return json.dumps([{"check_runs": checks}])
            if "/compare/" in endpoint:
                return compare if compare is not None else current["baseRefOid"]
            if endpoint.endswith("/pulls?state=open&per_page=100"):
                return json.dumps(pages if pages is not None else [[self.candidate()]])
            raise AssertionError(f"Unexpected API call: {args}")

        env = (
            self.environment
            | {
                "PR_NUMBER": "",
                "REVIEWED_MERGE": "true",
                "REVIEWED_SINGLE_PASS": "true",
                "REQUIRED_CHECKS": "CI",
                "GITHUB_EVENT_NAME": "workflow_run",
                "GITHUB_EVENT_PATH": "/test/event.json",
                "GITHUB_SERVER_URL": "https://github.com",
            }
            | (environment or {})
        )
        payload = (
            event
            if event is not None
            else {"repository": {"full_name": "example/repo"}}
        )
        mocked = unittest.mock.Mock(side_effect=transport)
        with (
            patch.dict(os.environ, env, clear=True),
            patch.dict(self.code, {"snapshot": read_snapshot, "gh": mocked}),
            patch(
                "builtins.open", unittest.mock.mock_open(read_data=json.dumps(payload))
            ),
            patch("time.sleep") as sleep,
        ):
            try:
                self.code["main"]()
            finally:
                self.last_calls = mocked.call_args_list
                sleep.assert_not_called()
        return mocked.call_args_list

    @staticmethod
    def merges(calls):
        """Select only actual merge mutations from read-only API calls."""
        return [call.args for call in calls if call.args[:2] == ("pr", "merge")]

    def test_default_branch_wakeups_need_no_own_check_or_pr_number(self):
        """Completion/cron events evaluate current state even for an old event head."""
        ready = self.ready()
        ready["statusCheckRollup"] = ready["statusCheckRollup"][:1]
        for event_name in ("workflow_run", "schedule", "status", "pull_request_review"):
            with self.subTest(event=event_name):
                calls = self.run_once(
                    [ready] * 3,
                    environment={"GITHUB_EVENT_NAME": event_name},
                    event={
                        "repository": {"full_name": "example/repo"},
                        "workflow_run": {"head_sha": "old", "pull_requests": []},
                    },
                )
                self.assertEqual(len(self.merges(calls)), 1)
                self.assertEqual(
                    self.merges(calls)[0][-2:], ("--match-head-commit", self.HEAD)
                )
                self.assertNotIn("--admin", self.merges(calls)[0])
                self.assertNotIn("--auto", self.merges(calls)[0])

    def test_historical_pr_base_does_not_hide_a_behind_candidate(self):
        """A green reviewed PR must include actual main, not only its old PR base."""
        behind = self.ready() | {"mergeStateStatus": "BEHIND"}
        calls = self.run_once(
            [behind] * 3,
            base_refs=["c" * 40],
            compare=self.BASE,
        )
        self.assertFalse(self.merges(calls))
        comparison = next(call for call in calls if "/compare/" in " ".join(call.args))
        self.assertIn(f"/compare/{'c' * 40}...{self.HEAD}", comparison.args[1])

    def test_behind_candidate_does_not_fail_or_starve_the_ready_candidate(self):
        """Expected outdated ancestry is skipped while a later page still merges."""
        behind = self.ready() | {"mergeStateStatus": "BEHIND"}
        ready = self.ready() | {"baseRefOid": "c" * 40}
        calls = self.run_once(
            {7: [behind] * 3, 8: [ready] * 3},
            pages=[[self.candidate()], [self.candidate(8)]],
            base_refs=["c" * 40] * 4,
            rejected_merges=(7,),
        )
        self.assertEqual([call[2] for call in self.merges(calls)], ["8"])

    def test_actual_base_advances_before_final_read_without_changing_pr_base(self):
        """Three stable PR-base values cannot mask a new default branch commit."""
        calls = self.run_once(
            [self.ready()] * 3,
            base_refs=[self.BASE, self.BASE, "c" * 40],
        )
        self.assertFalse(self.merges(calls))

    def test_unstable_own_failed_orchestration_check_does_not_block_ready_source(self):
        """Provider UNSTABLE is not a substitute for verified product-check state."""
        ready = self.ready() | {"mergeStateStatus": "UNSTABLE"}
        ready["statusCheckRollup"][1].update(status="COMPLETED", conclusion="FAILURE")
        self.assertEqual(len(self.merges(self.run_once([ready] * 3))), 1)

    def test_missing_or_malformed_actual_branch_identity_fails_closed(self):
        """A denied or incomplete branch-ref response cannot authorize a merge."""
        for value in ("", "null", "main", "c" * 39):
            with self.subTest(value=value):
                with self.assertRaisesRegex(RuntimeError, "default branch identity"):
                    self.run_once([self.ready()] * 3, base_refs=[value])
                self.assertFalse(self.merges(self.last_calls))

    def test_read_failure_aborts_before_attempting_any_candidate_merge(self):
        """Continuing after write rejection never hides a read or authentication error."""
        snapshots = [self.ready()] * 6
        pages = [[self.candidate(), self.candidate(8)]]
        with self.assertRaisesRegex(RuntimeError, "API/authentication"):
            self.run_once(snapshots, pages=pages, failure="/compare/")
        self.assertFalse(self.merges(self.last_calls))
        self.assertEqual(
            sum("/compare/" in " ".join(call.args) for call in self.last_calls), 1
        )

    def test_current_base_is_required_before_first_observation_and_merge(self):
        """A stable but outdated branch must be updated and revalidated first."""
        self.assertFalse(self.merges(self.run_once([self.ready()], compare="c" * 40)))
        calls = self.run_once([self.ready()] * 3)
        self.assertEqual(sum("/compare/" in " ".join(call.args) for call in calls), 3)

    def test_final_state_changes_never_merge(self):
        """Current base, head, decisions and eligibility are checked at the last read."""
        ready = self.ready()
        for change in (
            {"baseRefOid": "c" * 40},
            {"headRefOid": "d" * 40},
            {"reviewHistory": []},
            {"reviewHistory": [ready["reviewHistory"][0] | {"id": 2}]},
            {
                "headRefOid": "d" * 40,
                "reviewHistory": [ready["reviewHistory"][0] | {"commit_id": "d" * 40}],
            },
            {"isCrossRepository": True},
            {"state": "CLOSED"},
            {"isDraft": True},
            {"author": {"login": "stranger"}},
            {"labels": []},
            {"baseRefName": "other"},
            {"statusCheckRollup": [{"name": "CI", "status": "IN_PROGRESS"}]},
        ):
            with self.subTest(change=change):
                self.assertFalse(
                    self.merges(self.run_once([ready, ready, ready | change]))
                )

    def test_exhausted_budget_names_the_reset_before_reading_anything(self):
        """A pass that cannot cover its reads stops and says when GitHub restores them."""
        with self.assertRaisesRegex(RuntimeError, "GitHub restores its budget at"):
            self.run_once(
                [self.ready()] * 3,
                budget={"limit": 5000, "remaining": 4, "reset": 1893456000},
            )

if __name__ == "__main__":
    unittest.main()
