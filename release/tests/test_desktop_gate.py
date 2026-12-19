"""Synthetic, entirely offline release contracts. Never use a real account in CI."""
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock
from zipfile import ZipFile

from release import desktop_gate as gate
from release.tests.clean import distribution as dist, proof, science


COMMIT = "e" * 40
NOW = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)
NONCE = "e" * 32


def dumps(value):
    return json.dumps(value).encode()


def candidate(root):
    manifest = dict(applicationCommit=COMMIT, distributionCommit=COMMIT, wheel="app.whl",
                    wheelSHA256=hashlib.sha256(b"application").hexdigest())
    for name in dist.FILES:
        if name.endswith(".exe"):
            (root/name).write_bytes(name.encode())
            continue
        with ZipFile(root/name, "w") as archive:
            archive.writestr("SCIAuto/components.json", dumps(manifest))
            archive.writestr("SCIAuto/app.whl", b"application")
            if "-offline" in name:
                archive.writestr("SCIAuto/python-3.13.17-amd64.zip", b"python")
    packages = {name: hashlib.sha256((root/name).read_bytes()).hexdigest() for name in dist.FILES}
    (root/"SHA256SUMS").write_text("".join(f"{d}  {k}\n" for k, d in packages.items()), encoding="ascii")
    return packages


class ReleaseTests(TestCase):
    def setUp(self):
        # Hosted Windows TEMP may contain a short name (e.g. RUNNER~1).
        # Production ROOT is canonical before verify_sources checks descendants.
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve(strict=True)
        self.packages = candidate(self.root)
        self.live = dict(schemaVersion=1, sourceCommit=COMMIT, packages=self.packages,
                         testedAt="2026-12-19T12:00:00Z", challenge=NONCE, provider="codex-official",
                         checks={name: True for name in ("officialLogin", "modelReply", "webSearch",
                                  "publicSource", "skillLoaded", "mcpCalled", "multipleSources")})

    def validate(self, raw):
        return gate.verify_model(raw, COMMIT, self.packages, NONCE, NOW, NOW)

    def test_live_probe_accepts_only_bound_fresh_redacted_results(self):
        self.validate(dumps(self.live))
        for changes in ({"challenge": "0"*32}, {"sourceCommit": "a"*40}, {"packages": {}},
                        {"provider": "synthetic"}, {"testedAt": "2026-12-19T11:59:59Z"},
                        {"testedAt": "2026-12-19T12:00:01Z"}, {"testedAt": "not a date"},
                        {"schemaVersion": True}, {"raw": "private"}, {"checks": {}}):
            with self.subTest(keys=changes.keys()), self.assertRaises(ValueError):
                self.validate(dumps(self.live | changes))
        for flag in self.live["checks"]:
            for value in (False, 1, "true"):
                with self.subTest(flag=flag), self.assertRaises(ValueError):
                    self.validate(dumps(self.live | {"checks": self.live["checks"] | {flag: value}}))

    def test_extra_stdout_duplicate_fields_and_timeouts_are_not_accepted(self):
        receipt = dumps(self.live)
        for raw in (b"", b"debug\n"+receipt, receipt+b"\n\n", b'{"schemaVersion":1,'+receipt[1:]):
            with self.assertRaises(ValueError):
                self.validate(raw)
        with self.assertRaises(ValueError):
            gate.verify_model(receipt, COMMIT, self.packages, NONCE, NOW, NOW+timedelta(minutes=11))

    def test_stage_receipt_needs_all_actual_markers(self):
        for stage, checks in proof.STAGES.items():
            markers = self.root / (stage+".events")
            markers.write_text("\n".join(checks), "ascii")
            proof.check_events(stage, markers)
            for missing in checks:
                markers.write_text("\n".join(c for c in checks if c != missing), "ascii")
                with self.assertRaises(ValueError):
                    proof.check_events(stage, markers)
            markers.write_text("\n".join(checks) + "\n" + checks[0], "ascii")
            with self.assertRaises(ValueError):
                proof.check_events(stage, markers)

    def test_credentialed_test_is_local_and_cannot_forward_github_credentials(self):
        def invoke(command, **options):
            self.assertEqual(command[4], gate.ROOT/gate.PROBE)
            self.assertEqual(command[-1], "--run-live")
            self.assertIn(NONCE, command)
            self.assertEqual(options["timeout"], 600)
            self.assertNotIn("GH_TOKEN", options["env"])
            self.assertNotIn("GITHUB_TOKEN", options["env"])
            self.assertEqual(options["env"]["CODEX_HOME"], "local")
            return subprocess.CompletedProcess(command, 0, dumps(self.live))
        with mock.patch.dict(os.environ, GH_TOKEN="synthetic", GITHUB_TOKEN="synthetic", CODEX_HOME="local"), \
             mock.patch.object(gate.secrets, "token_hex", return_value=NONCE), \
             mock.patch.object(gate, "utc", return_value=NOW), \
             mock.patch.object(gate.subprocess, "run", side_effect=invoke):
            self.assertEqual(gate.live(self.root, COMMIT, self.packages), NOW+gate.LIVE_WINDOW)
        with mock.patch.dict(os.environ, GITHUB_ACTIONS="true"), self.assertRaises(ValueError):
            gate.checkout(COMMIT)

    def test_nonzero_probe_even_with_success_json_is_a_failure(self):
        result = subprocess.CompletedProcess([], 1, dumps(self.live), b"private")
        with mock.patch.object(gate.subprocess, "run", return_value=result), \
             mock.patch.object(gate, "utc", return_value=NOW), \
             mock.patch.object(gate.secrets, "token_hex", return_value=NONCE), \
             self.assertRaisesRegex(gate.Blocked, "Official model test failed"):
            gate.live(self.root, COMMIT, self.packages)

    def test_missing_untracked_changed_or_uncommitted_helper_is_blocked(self):
        paths = {"release/desktop_gate.py", "release/candidate.py", "release/promotion.py",
                 "release/tests/live_official.py", "release/tests/live_turn.py",
                 "release/tests/clean/distribution.py", "release/tests/clean/proof.py"}
        self.assertEqual(paths, set(gate.SOURCES))
        tracked = set(paths)
        frozen = io.BytesIO()
        with ZipFile(frozen, "w") as archive:
            for name in paths:
                (self.root/name).parent.mkdir(exist_ok=True, parents=True)
                (self.root/name).write_bytes(b"original\r\n")
                archive.writestr(name, b"original\n")
        def git(cmd, **options):
            self.assertEqual(options["cwd"], self.root)
            if cmd[1] == "ls-files":
                return b"".join(name.encode()+b"\0" for name in tracked)
            self.assertIn(COMMIT, cmd)
            return frozen.getvalue()
        with mock.patch.object(gate, "ROOT", self.root), mock.patch.object(gate.subprocess, "check_output", git):
            gate.verify_sources(COMMIT)
            for name in paths:
                tracked.remove(name)
                with self.subTest(untracked=name), self.assertRaises(gate.Blocked):
                    gate.verify_sources(COMMIT)
                tracked.add(name)
                (self.root/name).unlink()
                with self.subTest(missing=name), self.assertRaises(gate.Blocked):
                    gate.verify_sources(COMMIT)
                (self.root/name).write_bytes(b"modified\n")
                with self.subTest(modified=name), self.assertRaises(gate.Blocked):
                    gate.verify_sources(COMMIT)
                (self.root/name).write_bytes(b"original\n")


class HostedCandidate(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.packages = candidate(self.root)
        self.stage = self.root/"stage"
        self.stage.mkdir()
        self.args = SimpleNamespace(commit=COMMIT, artifact_id=22, packages=self.root,
                                    create_draft=None, publish_draft=None)
        self.run = dict(id=12, run_attempt=2, head_sha=COMMIT, status="completed", conclusion="success",
                        path=".github/workflows/fresh-desktop.yml", head_branch="main", event="push",
                        repository={"full_name": gate.REPO}, head_repository={"full_name": gate.REPO},
                        run_started_at="2026-12-19T10:00:00Z")
        self.jobs = [dict(name=name, head_sha=COMMIT, run_attempt=2, status="completed",
                          conclusion="success", steps=[dict(name=s, conclusion="success") for s in steps])
                     for name, steps in gate.STEPS.items()]
        self.items = {name: (self.root/name).read_bytes() for name in gate.FILES}
        with mock.patch.dict(os.environ, GITHUB_SHA=COMMIT, GITHUB_RUN_ID="12", GITHUB_RUN_ATTEMPT="2"):
            for stage, checks in proof.STAGES.items():
                events = self.root/(stage+".events")
                events.write_text("\n".join(checks), "ascii")
                proof.save(stage, self.root, events)
                self.items[stage+".json"] = (self.root/(stage+".json")).read_bytes()
        self.art = dict(id=22, name="desktop-accepted-2", workflow_run={"id":12, "head_sha": COMMIT},
                        expired=False, created_at="2026-12-19T11:00:00Z", expires_at="2026-12-22T11:00:00Z")
        self.repack()
        self.enterContext(mock.patch.object(gate, "api", side_effect=self.api))
        self.enterContext(mock.patch.object(gate, "utc", return_value=NOW))
        self.enterContext(mock.patch.object(gate, "checkout"))
        self.live = self.enterContext(mock.patch.object(gate, "live", return_value=NOW+timedelta(minutes=5)))
        self.remote = self.enterContext(mock.patch.object(gate, "GitHubRegistry")).return_value
        self.assets = {**self.packages, "SHA256SUMS": gate.digest(self.items["SHA256SUMS"])}

    def repack(self):
        data = io.BytesIO()
        with ZipFile(data, "w") as archive:
            for name, value in self.items.items():
                archive.writestr(name, value)
        self.raw = data.getvalue()
        self.art.update(digest="sha256:"+gate.digest(self.raw), size_in_bytes=len(self.raw))

    def api(self, path):
        return {"artifacts/22": dumps(self.art), "runs/12": dumps(self.run),
                "runs/12/attempts/2/jobs": dumps(dict(total_count=len(self.jobs), jobs=self.jobs)),
                "artifacts/22/zip": self.raw}[path]

    def accept(self):
        return gate.accept(self.args, self.stage)

    def test_default_rechecks_exact_assets_without_remote_writes(self):
        self.assertEqual(self.accept(), "verified")
        self.assertEqual(sorted(p.name for p in self.stage.iterdir()), sorted(gate.FILES))
        self.live.assert_called_once_with(self.stage, COMMIT, self.packages)
        self.assertFalse(self.remote.mock_calls)

    def test_draft_and_publication_require_separate_rechecks(self):
        self.args.create_draft = "v1.0.0-r15"
        self.remote.inspect_release.side_effect = [(None, {}), (None, {}), ("draft", self.assets)]
        self.assertEqual(self.accept(), "draft")
        self.remote.create.assert_called_once()
        self.remote.publish.assert_not_called()
        self.assertEqual([c.args[0].name for c in self.remote.upload.call_args_list], list(gate.FILES))
        self.args.publish_draft, self.args.create_draft = self.args.create_draft, None
        self.remote.inspect_release.side_effect = [("draft", self.assets), ("draft", self.assets),
                                                  ("published", self.assets)]
        self.assertEqual(self.accept(), "published")
        self.assertEqual(self.live.call_count, 2)
        self.remote.publish.assert_called_once()

    def test_failed_live_probe_does_not_create_draft(self):
        self.args.create_draft = "v1.0.0-r15"
        self.remote.inspect_release.return_value = (None, {})
        self.live.side_effect = ValueError("offline")
        with self.assertRaises(ValueError):
            self.accept()
        self.remote.create.assert_not_called()
        self.remote.upload.assert_not_called()

    def test_wrong_origin_stale_missing_failed_or_skipped_ci_blocks_before_probe(self):
        for item, patch in ((self.run, {"event":"release"}), (self.run, {"head_sha":"b"*40}),
                            (self.run, {"head_branch":"other"}), (self.run, {"path":"other"}),
                            (self.run, {"head_repository":{"full_name":"another/repo"}}),
                            (self.run, {"conclusion":"failure"}), (self.run, {"run_attempt":3}),
                            (self.art, {"expired":True}), (self.art, {"digest":"sha256:"+"a"*64}),
                            (self.art, {"expires_at":"2026-12-19T11:12:01Z"}),
                            (self.art, {"created_at":"2026-12-19T13:12:01Z"}),
                            (self.art, {"name":"clean-input-2"}), (self.art, {"id":21}),
                            (self.jobs[0], {"steps":[]}), (self.jobs[1], {"conclusion":"cancelled"}),
                            (self.jobs[1], {"run_attempt":1}), (self.jobs[1]["steps"][0], {"conclusion":"skipped"})):
            with self.subTest(patch=patch), mock.patch.dict(item, patch), self.assertRaises(ValueError):
                self.accept()
        self.jobs.pop()
        with self.assertRaises(ValueError):
            self.accept()
        self.live.assert_not_called()

    def test_repacked_changed_candidate_wrong_receipt_or_missing_file_blocks(self):
        good = json.loads(self.items["windows.json"])
        for replacement in ({"runAttempt":1}, {"sourceCommit":"a"*40}, {"packages":{}},
                            {"schemaVersion":True}, {"checks":[]}, {"unknown":"private"}):
            self.items["windows.json"] = dumps(good | replacement)
            self.repack()
            with self.assertRaises(ValueError):
                self.accept()
        self.items["windows.json"] = dumps(good)
        self.items[dist.FILES[0]] = b"tampered"
        self.repack()
        with self.assertRaises(ValueError):
            self.accept()
        self.items.pop("linux.json")
        self.repack()
        with self.assertRaises(ValueError):
            self.accept()
        self.live.assert_not_called()

    def test_artifact_cannot_be_replaced_by_same_commit_local_build(self):
        name = dist.FILES[0]
        (self.root/name).write_bytes(b"other")
        sums = self.root/"SHA256SUMS"
        sums.write_text(sums.read_text().replace(self.packages[name], gate.digest(b"other")))
        with self.assertRaisesRegex(ValueError, "Local packages"):
            self.accept()
        self.live.assert_not_called()

    def test_draft_is_read_back_after_live_test(self):
        self.args.publish_draft = "v1.0.0-r15"
        self.remote.inspect_release.side_effect = [("draft", self.assets), ("draft", self.packages)]
        with self.assertRaises(ValueError):
            self.accept()
        self.remote.publish.assert_not_called()

    def test_changed_ci_after_probe_cannot_publish(self):
        self.args.publish_draft = "v1.0.0-r15"
        self.remote.inspect_release.return_value = ("draft", self.assets)
        for item, changes in ((self.run, dict(status="queued")), (self.run, dict(run_attempt=3)),
                              (self.run, dict(id=21)), (self.art, dict(id=30)),
                              (self.art, dict(digest="sha256:"+"f"*64)), (self.art, dict(expired=True))):
            def change(*unused):
                item.update(changes)
                return NOW+timedelta(minutes=5)
            self.live.side_effect = change
            with mock.patch.dict(item, {}), self.assertRaises(ValueError):
                self.accept()
        self.assertEqual(self.live.call_count, 6)
        self.remote.publish.assert_not_called()

    def test_mutation_or_expiration_during_model_test_blocks_draft(self):
        self.args.create_draft = "v1.0.0-r15"
        self.remote.inspect_release.return_value = (None, {})
        self.live.return_value = NOW
        with self.assertRaisesRegex(ValueError, "expired"):
            self.accept()
        def change(stage, *unused):
            (stage/dist.FILES[0]).write_bytes(b"other")
            return NOW+timedelta(minutes=5)
        self.live.side_effect = change
        with self.assertRaisesRegex(ValueError, "Changed"):
            self.accept()
        self.remote.create.assert_not_called()

    def test_workflow_has_no_live_secrets_and_keeps_prepublication_steps(self):
        text = (gate.ROOT/".github/workflows/fresh-desktop.yml").read_text("utf8")
        for names in gate.STEPS.values():
            for name in names:
                self.assertIn("- name: "+name, text)
        self.assertIn("desktop-accepted-", text)
        for private in ("--run-live", "live_official", "secrets.", "contents: write"):
            self.assertNotIn(private, text)

    def test_science_result_requires_actual_environment_and_each_check(self):
        record = {"checks": dict(linearSolve=True, png=True, notebookRoundTrip=True)}
        with self.assertRaises(ValueError):
            science.verify_result(record, self.root)
        (self.root/"Scripts").mkdir()
        (self.root/"Scripts/python.exe").write_bytes(b"fixture")
        science.verify_result(record, self.root)
        for field in record["checks"]:
            with mock.patch.dict(record["checks"], {field:1}), self.assertRaises(ValueError):
                science.verify_result(record, self.root)
