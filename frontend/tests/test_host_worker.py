from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from local_backend import Library
import local_host_worker


class HostOpenTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(root, [])
        self.project = self.lib.create("星图")
        self.key = self.project["id"]

    def test_opens_project_with_verified_reader_and_reports_return_value(self):
        reader = Mock(return_value="SCIAuto P2.1")
        self.lib.host_reader = reader
        result = self.lib.open_host_project(self.key)
        self.assertEqual({"project":self.key,"worker":{"state":"verified","version":"SCIAuto P2.1"}},result)
        project,lease = reader.call_args.args
        self.assertEqual((self.key,project.owner),(lease.project,lease.sid))

    def test_offline_open_preserves_project_but_reports_unavailable_worker(self):
        self.lib.host_reader = Mock(side_effect=local_host_worker.MediumOffline())
        result = self.lib.open_host_project(self.key)
        self.assertEqual({"project":self.key,"worker":{"state":"offline"}},result)

    def test_denial_and_source_failure_do_not_open_the_project(self):
        for error in (PermissionError(),local_host_worker.WorkerFailure()):
            self.lib.host_reader = Mock(side_effect=error)
            with self.assertRaises(type(error)):self.lib.open_host_project(self.key)
        self.lib.host_reader = Mock()
        with self.assertRaises(KeyError):self.lib.open_host_project("unregistered")
        self.lib.host_reader.assert_not_called()

    def test_host_file_reads_the_selected_project_member(self):
        (Path(self.project["workdir"])/"观测.txt").write_text("星图",encoding="utf8")
        item, = self.lib.members(self.key,"")["items"]
        self.assertEqual(self.lib.host_file(self.key,item),{"text":"星图"})
        with self.assertRaises(PermissionError):
            self.lib.host_file(self.key,{**item,"ticket":"0"*64})

    def test_version_is_withheld_when_lease_ends_during_read(self):
        def read(project,lease):
            project.leave(lease)
            return "SCIAuto P2.1"
        self.lib.host_reader=read
        with self.assertRaises(PermissionError):
            self.lib.open_host_project(self.key)


class SourceTests(TestCase):
    def setUp(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        self.source=local_host_worker.Source.at(root)
        self.assertEqual(self.source.medium,root/"sciauto.iso")
        self.assertEqual(self.source.capsule,root/"capsule.json")
        self.assertEqual(self.source.worker_install,root/"install.json")
        self.status=self.enterContext(patch.object(local_host_worker,"storage"))
        self.read=self.enterContext(patch.object(local_host_worker,"frozen_version"))

    def test_absent_or_unmounted_medium_does_not_spawn(self):
        with self.assertRaises(local_host_worker.MediumOffline):self.source("project","lease")
        self.status.assert_not_called()
        self.source.medium.touch()
        self.status.return_value={"Attached":False}
        with self.assertRaises(local_host_worker.MediumOffline):self.source("project","lease")
        self.status.assert_called_once_with("status",self.source.medium)
        self.read.assert_not_called()

    def test_attached_source_is_read_under_the_supplied_lease(self):
        self.source.medium.touch()
        self.status.return_value={"Attached":True}
        self.assertIs(self.source("project","lease"),self.read.return_value)
        self.read.assert_called_once_with(self.source,"project","lease")

    def test_corrupt_source_fails_closed_and_project_denial_is_preserved(self):
        self.source.medium.touch()
        self.status.return_value={"Attached":True}
        for cause in (ValueError(),OSError(),KeyError(),RuntimeError(),local_host_worker.subprocess.SubprocessError()):
            self.read.side_effect=cause
            with self.assertRaises(local_host_worker.WorkerFailure) as caught:self.source("project","lease")
            self.assertIs(caught.exception.__cause__,cause)
        self.read.side_effect=PermissionError("拒绝")
        with self.assertRaises(PermissionError):self.source("project","lease")
