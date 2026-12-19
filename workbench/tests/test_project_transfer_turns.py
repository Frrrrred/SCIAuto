"""Exercise the actual tracked desktop turn path without a provider or live account."""
from contextlib import closing, nullcontext
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch

from frontend.tests._paths import ensure_test_paths
ensure_test_paths()
from local_backend import Library
from sciauto.messages import TARGET_MODEL
from workbench import project_recovery, project_transfer
from workbench.models import Catalogue, Endpoint, PublishedModel
from workbench.project import Project
from workbench.jobs import Jobs


class WorkbenchPlainTransfer(TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, HOME=str(base), USERPROFILE=str(base),
                                     SCIAUTO_BLIND_VAULT_DIR=str(base/"vault"), SCIAUTO_PYTHON=sys.executable,
                                     LOCALAPPDATA=str(base/"local"), APPDATA=str(base/"appdata")))
        self.lib = Library(base/"synthetic",[],Endpoint(str(base/"synthetic.exe"),"b"*64,15721))
        model = PublishedModel(TARGET_MODEL,"合成模型")
        self.lib.manager = Mock()
        self.lib.manager.catalogue.return_value = Catalogue(self.lib.endpoint,(42,3),(model,))
        self.lib.manager.connect.side_effect = lambda *a,**kw:nullcontext(object())
        self.lib.manager.admit.side_effect = lambda *a,**kw:nullcontext()
        item = self.lib.create("普通问答")
        self.source, self.pid = Path(item["workdir"]), item["id"]
        self.db = self.source/".sciauto"/"project.sqlite3"
        self.package, self.dest, self.receipt = base/"交接", base/"新工程", base/"独立"/"回执.json"
        self.receipt.parent.mkdir()
        self.cid = self.lib.new_chat(self.pid)["id"]
        version = self.lib.models(self.pid,self.cid)["version"]
        self.lib.choose(self.pid,self.cid,version,TARGET_MODEL)
        options = self.lib.conversation(self.pid,self.cid)["options"]
        self.version, self.model = version, model
        self.send("a",options)

    def send(self, key, options):
        def stream(owner, body, model, send, *args, **kwargs):
            send(lambda:None)
            return "end_turn",[{"type":"text","text":"合成回复"}]
        with patch("workbench.jobs.process_key",return_value=(42,3)), \
                patch("workbench.wire.published",return_value=(self.model,)), \
                patch("workbench.wire.streaming",side_effect=stream):
            result = self.lib.send_turn(self.pid,self.cid,self.version,TARGET_MODEL,key*32,"问题",options,[],None,None,True)
        self.assertEqual(result["status"],"done")

    def acknowledge(self):
        self.assertTrue(self.lib.ack_turn(self.pid,self.cid,"a"*32)["acknowledged"])

    def export(self):
        return project_transfer.export_project(self.source,self.package,self.pid,receipt=self.receipt,
                                               offline=True,confirm=True)

    def test_acknowledged_plain_turn_moves_as_visible_text_only(self):
        self.acknowledge()
        with self.assertRaises(ValueError):
            project_recovery.inspect(self.source,offline=True)
        result = self.export()
        self.assertEqual((result["chatCount"],result["messageCount"]),(1,2))
        data = json.loads((self.package/"manifest.json").read_bytes())
        self.assertEqual(data["chats"],[dict(title=None,pinned=False,seen=0,turns=[["问题","合成回复"]])])
        project_transfer.import_project(self.package,self.dest,self.pid,receipt=self.receipt,offline=True,confirm=True)
        with Project.open(self.dest) as project, project.owner_snapshot() as (lease,db):
            tables = {t for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertFalse(tables & {"send_intents","turn_pending","conversation_turns","chat_review_choice",
                                       "chat_routing","context_generations"})
            chat,model = db.execute("SELECT id,model FROM chats").fetchone()
            self.assertIsNone(model)
            self.assertEqual(Jobs(project,None).history(lease,chat),
                             [dict(role="user",content="问题"),dict(role="assistant",content="合成回复")])

    def test_offered_tool_names_are_not_tool_calls_or_project_data(self):
        self.acknowledge()
        options = {"mode":"solo","effort":"low"}
        self.lib.set_options(self.pid,self.cid,self.version,TARGET_MODEL,options)
        self.send("b",options)
        self.assertTrue(self.lib.ack_turn(self.pid,self.cid,"b"*32)["acknowledged"])
        with closing(sqlite3.connect(self.db)) as db:
            self.assertIn("sciauto_project_info",db.execute("SELECT schemas FROM turn_tool_loads").fetchone()[0])
        self.assertEqual(self.export()["messageCount"],4)
        self.assertNotIn(b"sciauto_project_info",(self.package/"manifest.json").read_bytes())

    def test_other_account_context_is_not_portable(self):
        self.acknowledge()
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE context_generations SET actor='someone-else'")
        with self.assertRaises(ValueError):
            self.export()
        self.assertFalse(self.package.exists())

    def test_unacknowledged_plain_turn_is_not_released(self):
        with self.assertRaisesRegex(ValueError,"确认"):
            self.export()
        self.assertFalse(self.package.exists())

    def test_never_downgrade_structured_hidden_or_tampered_turns_to_plain_history(self):
        self.acknowledge()
        for change in ("files='[{}]'","finished=NULL","blocks='[]'","result='{}'","draft='不同的问题'","files='['",
                       "blocks='[{\"type\":\"thinking\",\"thinking\":\"unshared\"}]'",
                       "blocks='[{\"type\":\"tool_use\",\"name\":\"test\"}]'",
                       "blocks='[{\"type\":\"text\",\"text\":\"合成回复\",\"extra\":true}]'"):
            with self.subTest(change=change):
                with closing(sqlite3.connect(self.db)) as db, db:
                    before = self.db.read_bytes()
                    db.execute("UPDATE conversation_turns SET "+change)
                with self.assertRaises(ValueError):
                    self.export()
                self.assertFalse(self.package.exists())
                self.db.write_bytes(before)
