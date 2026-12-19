"""Two isolated accounts exchange only explicitly released data, never control state."""
from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from unittest import TestCase
from unittest.mock import patch

from frontend import local_navigation
from workbench import project_transfer as transfer
from workbench.identity import current_sid, file_owner
from workbench.jobs import Jobs
from workbench.project import Project


class ProjectTransfer(TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ,SCIAUTO_BLIND_VAULT_DIR=str(base/"vault")))
        self.source, self.package = base/"合成 源工程", base/"离线交接"
        self.target, self.receipt = base/"新用户 还原", base/"独立"/"回执.json"
        self.receipt.parent.mkdir()
        with Project.create(self.source) as project:
            self.pid, self.db = project.id, project.db
            jobs, lease = Jobs(project,None), project.enter()
            self.chat = jobs.new_chat(lease)
            other = jobs.new_chat(lease)
            with project.transaction(write=True) as db:
                project.authorize(db,lease,"write")
                for job, chat in (("source_job_1",self.chat),("source_job_2",other)):
                    db.execute("""INSERT INTO jobs(id,chat,actor,generation,model,label,status)
                                  VALUES(?,?,?,?,'source-model','source-label','done')""",
                               (job,chat,lease.sid,lease.generation))
                    db.executemany("INSERT INTO messages(job,role,text) VALUES(?,?,?)",
                                   [(job,"user","问题"),(job,"assistant","回复\n测试")])
            local_navigation.edit(project,lease,self.chat,"科研 会话",True)
            local_navigation.acknowledge(project,lease,self.chat,"source_job_1")

    def export(self, **flags):
        options = dict(offline=True,confirm=True,receipt=self.receipt)
        return transfer.export_project(self.source,self.package,self.pid,**(options|flags))

    def accept(self, **flags):
        options = dict(offline=True,confirm=True,receipt=self.receipt)
        return transfer.import_project(self.package,self.target,self.pid,**(options|flags))

    def test_relocated_package_rebuilds_fresh_identity_with_only_plain_history(self):
        (self.source/"数据").mkdir()
        (self.source/"数据"/"空 目录").mkdir()
        (self.source/"数据"/"样本.csv").write_bytes(b"2,3\n")
        old_db = self.db.read_bytes()
        original = transfer.inspect(self.source,offline=True)
        self.assertEqual(self.export(),original)
        self.assertEqual((original["fileCount"],original["chatCount"],original["messageCount"]),(1,2,4))
        self.assertEqual({p.name for p in self.package.iterdir()},{"manifest.json","payload"})
        manifest = (self.package/"manifest.json").read_bytes()
        self.assertEqual(hashlib.sha256(manifest).hexdigest(),original["sha256"])
        for label in (self.chat,"source_job","source-model","source-label",current_sid(),"grants","actor"):
            self.assertNotIn(label.encode(),manifest)
        self.assertFalse((self.package/"payload"/".sciauto").exists())
        self.package = Path(shutil.copytree(self.package,self.target.parent/"转交给新账户"))
        self.receipt = Path(shutil.copyfile(self.receipt,self.receipt.parent/"已接收.json"))
        self.assertEqual(transfer.verify(self.package,receipt=self.receipt),original)
        result = self.accept()
        self.assertNotEqual(result["projectId"],self.pid)
        self.assertEqual(result,dict(original,sourceProjectId=self.pid,projectId=result["projectId"]))
        self.assertEqual((self.target/"数据"/"样本.csv").read_bytes(),b"2,3\n")
        self.assertTrue((self.target/"数据"/"空 目录").is_dir())
        with Project.open(self.target) as restored:
            self.assertEqual(file_owner(restored.path),current_sid())
            self.assertEqual(restored.id,result["projectId"])
            with restored.owner_snapshot() as (lease,db):
                self.assertEqual(lease.generation,1)
                self.assertEqual([tuple(r) for r in db.execute("SELECT * FROM grants")],[(lease.sid,"owner",1)])
                rows = local_navigation.tasks(db,lease.sid,"",lease=lease)
                self.assertEqual([(r["pinned"],r["unread"]) for r in rows],[(True,0),(False,1)])
                self.assertEqual(rows[0]["title"],"科研 会话")
                self.assertNotIn(self.chat,[r["id"] for r in rows])
                self.assertIsNone(db.execute("SELECT 1 FROM jobs WHERE id LIKE 'source%' OR owner_pid IS NOT NULL").fetchone())
                self.assertFalse(any(r["model"] for r in rows))
            self.assertEqual(Jobs(restored,None).history(restored.enter(),rows[0]["id"]),
                             [dict(role="user",content="问题"),dict(role="assistant",content="回复\n测试")])
        self.assertEqual(transfer.inspect(self.target,offline=True)["fileCount"],1)
        self.assertEqual(old_db,self.db.read_bytes())

    def test_receipt_and_consent_required_before_writing(self):
        with self.assertRaises(ValueError):
            transfer.inspect(self.source)
        for flags in (dict(offline=False),dict(confirm=False),dict(receipt=self.target),dict(receipt=None)):
            with self.assertRaises(ValueError):
                self.export(**flags)
            self.assertFalse(self.package.exists())
        self.assertEqual(self.export()["fileCount"],0)
        for flags in (dict(confirm=False),dict(offline=False),dict(receipt=None),dict(receipt=self.package/"manifest.json")):
            with self.assertRaises(ValueError):
                self.accept(**flags)
        with self.assertRaises(ValueError):
            transfer.import_project(self.package,self.target,"0"*32,offline=True,confirm=True,receipt=self.receipt)
        self.assertFalse(self.target.exists())

    def test_existing_directories_and_receipt_are_never_overwritten(self):
        self.export()
        evidence = self.receipt.read_bytes()
        with self.assertRaises(ValueError):
            self.export()
        self.assertEqual(evidence,self.receipt.read_bytes())
        self.target.mkdir()
        with self.assertRaises(ValueError):
            self.accept()
        self.assertEqual(list(self.target.iterdir()),[])

    def test_unknown_state_and_partial_turns_are_not_silently_dropped(self):
        for sql in ("UPDATE jobs SET status='sent'", "UPDATE jobs SET status='failed'",
                    "UPDATE chats SET actor='other'", "INSERT INTO grants VALUES('extra','reader',1)",
                    "DELETE FROM messages WHERE role='user'", "UPDATE messages SET role='tool'",
                    "CREATE TABLE conversation_turns(job TEXT)", "ALTER TABLE chats ADD COLUMN authorization TEXT",
                    "UPDATE messages SET text='password=not-a-real-password'"):
            with self.subTest(sql=sql):
                before = self.db.read_bytes()
                with closing(sqlite3.connect(self.db)) as db, db:
                    db.execute(sql)
                with self.assertRaises(ValueError):
                    self.export()
                self.assertFalse(self.receipt.exists())
                self.assertFalse(self.package.exists())
                self.db.write_bytes(before)

    def test_intercept_instruction_credential_and_hidden_control_paths(self):
        for name in ("AgEnts.md","SCIAuto.md","SKILL.md","Process.md","secrets.json","auth.json",
                     ".env.local",".sciauto-extra","sitecustomize.py","secret.pem","credentials"):
            with self.subTest(name=name):
                item = self.source/name
                item.write_text("synthetic")
                with self.assertRaises(ValueError):
                    self.export()
                self.assertFalse(self.receipt.exists())
                item.unlink()

    def test_a_renamed_credential_is_not_published(self):
        (self.source/"sample.txt").write_bytes(b"."*(1024*1024-3)+b'api_key="synthetic"')
        with self.assertRaisesRegex(ValueError,"凭据"):
            self.export()
        self.assertFalse(self.receipt.exists())
        self.assertFalse(self.package.exists())

    def test_tampering_payload_receipt_or_manifest_blocks_import(self):
        (self.source/"sample.txt").write_bytes(b"proof")
        self.export()
        for item in (self.receipt,self.package/"manifest.json",self.package/"payload"/"sample.txt"):
            baseline = item.read_bytes()
            item.write_bytes(b"{}")
            with self.assertRaises(ValueError):
                self.accept()
            self.assertFalse(self.target.exists())
            item.write_bytes(baseline)
        (self.package/"payload"/"extra.txt").write_bytes(b"unexpected")
        with self.assertRaises(ValueError):
            self.accept()
        self.assertFalse(self.target.exists())

    def test_preexisting_snapshots_are_not_polluted(self):
        self.export()
        self.target = self.package/"payload"/"nested"
        with self.assertRaises(ValueError):
            self.accept()
        self.assertFalse(self.target.exists())

    def test_package_members_cannot_change_during_verification(self):
        self.export()
        original = transfer.members.transfer
        def mutate(*args):
            original(*args)
            (self.package/"payload"/"surprise.txt").write_bytes(b"changed")
        with patch.object(transfer.members,"transfer",side_effect=mutate), self.assertRaises(ValueError):
            transfer.verify(self.package,receipt=self.receipt)

    def test_provenance_cannot_be_silently_discarded(self):
        from workbench.provenance import SCHEMA
        with closing(sqlite3.connect(self.db.parent/"provenance.sqlite3")) as db, db:
            db.executescript(SCHEMA)
            db.execute("INSERT INTO path_ownership VALUES ('raw.txt','protected_raw',NULL,NULL,NULL,1)")
        with self.assertRaisesRegex(ValueError,"溯源"):
            self.export()
        self.assertFalse(self.package.exists())

    def test_local_credential_in_document_blocks_handoff(self):
        (self.source/"public.md").write_text("http://127.0.0.1:8080/#" + "z"*43)
        with self.assertRaisesRegex(ValueError,"凭据"):
            self.export()

    def test_console_validates_receipt_and_returns_sanitized_errors(self):
        def run(*args, expected=0):
            with patch.object(sys,"argv",["transfer",*map(str,args)]), patch.object(sys,"stdout",io.StringIO()) as out:
                self.assertEqual(transfer.main(),expected)
            return json.loads(out.getvalue())
        self.assertEqual(run("inspect",self.source,"--offline")["projectId"],self.pid)
        self.export()
        self.receipt.write_bytes(b"not-valid-private-text")
        error = run("verify",self.package,"--receipt",self.receipt,expected=2)
        self.assertIn("回执",error["error"])
        self.assertNotIn("not-valid-private-text",str(error))

    def test_rejects_changed_receipt_during_staged_import(self):
        self.export()
        original = transfer.history.rebuild
        def swap(*args):
            original(*args)
            self.receipt.write_bytes(b"{}")
        with patch.object(transfer.history,"rebuild",side_effect=swap), self.assertRaises(ValueError):
            self.accept()
        self.assertFalse(self.target.exists())

    def test_confirmed_digest_pins_both_handoffs_before_publication(self):
        first = transfer.inspect(self.source,offline=True)
        (self.source/"new.txt").write_bytes(b"new")
        with self.assertRaisesRegex(ValueError,"摘要"):
            self.export(expected_sha256=first["sha256"])
        self.assertFalse(self.receipt.exists())
        self.assertFalse(self.package.exists())
        confirmed = transfer.inspect(self.source,offline=True)["sha256"]
        self.export(expected_sha256=confirmed)
        with self.assertRaisesRegex(ValueError,"摘要"):
            self.accept(expected_sha256=first["sha256"])
        self.assertFalse(self.target.exists())
        self.assertEqual(self.accept(expected_sha256=confirmed)["sha256"],confirmed)

    def test_incomplete_or_binary_user_content_is_not_silently_transferred(self):
        for content in (b"\xff",b"\0ascii",b"a\x03b",b"abc\xf0\x9f"):
            (self.source/"file.txt").write_bytes(content)
            with self.assertRaisesRegex(ValueError,"UTF-8"):
                self.export()
            self.assertFalse(self.package.exists())
            self.assertFalse(self.receipt.exists())

    def test_rechecks_file_names_and_message_types_even_with_matching_digest(self):
        self.export()
        doc = self.package/"manifest.json"
        for malformed in ("status","seen","turns","name"):
            with self.subTest(malformed=malformed):
                data = json.loads(doc.read_bytes())
                original = doc.read_bytes()
                if malformed=="name":
                    item = self.package/"payload"/"Agents.md"
                    item.write_bytes(b"untrusted")
                    data["files"][item.name] = hashlib.sha256(item.read_bytes()).hexdigest()
                else:
                    data["chats"][0][malformed] = True
                encoded = json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
                doc.write_bytes(encoded)
                proof = json.loads(self.receipt.read_bytes())
                proof.update(sha256=hashlib.sha256(encoded).hexdigest())
                self.receipt.write_bytes(json.dumps(proof,sort_keys=True,separators=(",",":")).encode())
                with self.assertRaises(ValueError):
                    self.accept()
                self.assertFalse(self.target.exists())
                doc.write_bytes(original)

    def test_concurrent_target_creation_preserves_new_owner_data(self):
        self.export()
        publish = transfer.files._publish
        def collide(stage,target,parent):
            target.mkdir()
            (target/"owner.txt").write_bytes(b"untouched")
            publish(stage,target,parent)
        with patch.object(transfer.files,"_publish",side_effect=collide), self.assertRaises(OSError):
            self.accept()
        self.assertEqual((self.target/"owner.txt").read_bytes(),b"untouched")
        self.assertFalse((self.target/".sciauto").exists())

    def test_new_project_does_not_depend_on_a_live_account_profile(self):
        self.export()
        with patch.dict(os.environ,{},clear=True), patch.object(Path,"home",side_effect=RuntimeError("no profile")):
            result = self.accept()
        self.assertEqual(result["messageCount"],4)
        self.assertTrue((self.target/".sciauto"/"project.sqlite3").is_file())

    def test_source_hard_links_are_not_resolved_or_duplicated(self):
        outside = self.source.parent/"outside.txt"
        outside.write_bytes(b"external")
        os.link(outside,self.source/"linked.txt")
        with self.assertRaises(ValueError):
            self.export()
        self.assertFalse(self.package.exists())

    def test_cli_confirmation_receipt_and_utf8_boundaries(self):
        source = b"a"*(1024*1024-1)+"汉字\n".encode()+b"raise RuntimeError('must not execute')"
        (self.source/"普通 代码.py").write_bytes(source)
        def invoke(*args,code=0):
            proc = subprocess.run([sys.executable,"-B","-X","utf8","-m","workbench.project_transfer",*args],
                                  cwd=Path(__file__).resolve().parents[2],capture_output=True,timeout=60)
            self.assertEqual(proc.returncode,code,proc.stderr[-200:] or proc.stdout[-200:])
            row = json.loads(proc.stdout)
            self.assertEqual(row["ok"],code==0)
            return row
        initial = invoke("inspect",self.source,"--offline")
        options = ["--offline","--project-id",self.pid,"--receipt",self.receipt,"--expected-sha256",initial["sha256"]]
        invoke("export",self.source,self.package,*options,code=2)
        self.assertEqual(initial,invoke("export",self.source,self.package,*options,"--confirm"))
        self.assertEqual(initial,invoke("verify",self.package,"--receipt",self.receipt))
        result = invoke("import",self.package,self.target,*options,"--confirm")
        self.assertEqual(result["sourceProjectId"],self.pid)
        self.assertEqual((self.target/"普通 代码.py").read_bytes(),source)
