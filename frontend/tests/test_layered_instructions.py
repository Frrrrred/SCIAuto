import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from local_backend import Library
from workbench import instruction_layers as layers
from workbench.project import Busy

class LayeredInstructions(unittest.TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.key=self.lib.create("photometry")["id"]
        self.project,self.lease,self.jobs=self.enterContext(self.lib.selected(self.key))
        self.chat=self.jobs.new_chat(self.lease)
        self.other=self.jobs.new_chat(self.lease)
    def test_rule_candidates_match_across_three_readers(self):
        import hashlib
        import os
        from workbench import session_plan
        root = self.project.path
        raw = b"\xef\xbb\xbf" + ("样本\r\n" * 300).encode()
        (root / "CLAUDE.md").write_bytes(raw)
        with TemporaryDirectory() as other:
            specimen = Path(other) / "example.md"
            specimen.write_bytes(b"fixture text")
            os.link(specimen, root / "AGENTS.md")
            (root / "GEMINI.md").write_bytes(b"x" * 65537)
            args = {"action": "snapshot", "chat": self.chat}
            inspected = self.lib.lab_resources(self.key, "r12-rules-inspect", args)
            fast = self.lib.lab_resources(self.key, "r14-context-rail", args)["persona"]
            slow = session_plan.handle_context_rail_op(self.lib, self.key, args)["persona"]
            expected = [
                {"filename": "CLAUDE.md", "ecosystem": "claude-code", "status": "ok",
                 "bytes": len(raw), "preview": raw.decode()[:600], "sha256": hashlib.sha256(raw).hexdigest()},
                {"filename": "AGENTS.md", "ecosystem": "codex", "status": "unavailable"},
                {"filename": "GEMINI.md", "ecosystem": "antigravity", "status": "too_large"},
            ]
            for row in (inspected, fast, slow):
                self.assertEqual(row["externalCandidates"], expected)
                self.assertNotIn("AGENTS.md", [h["path"] for h in row["hits"]])
            self.assertNotIn("fixture text", inspected["rendered"])
            self.assertEqual(self.lib.instruction_defaults(self.project, self.lease)["project"], "")

    def test_rule_size_empty_missing_and_link_status(self):
        import hashlib
        import os
        from workbench import rule_files
        root = self.project.path
        path = root / "AGENTS.md"
        self.assertEqual(layers.preview_external_agent_rules(root), [])
        for data in (b"", b"\xff", b"x" * rule_files.LIMIT):
            path.write_bytes(data)
            entry, = layers.preview_external_agent_rules(root)
            self.assertEqual((entry["bytes"], entry["sha256"], entry["preview"]),
                             (len(data), hashlib.sha256(data).hexdigest(), data.decode("utf-8", "replace")[:600]))
        path.unlink()
        path.mkdir()
        self.assertEqual(rule_files.read(root, path.name), ("unavailable", None))
        path.rmdir()
        (root / "GEMINI.md").write_text("ordinary", encoding="utf-8")
        try:
            path.symlink_to(root / "GEMINI.md")
        except OSError:
            return  # Windows without symlink privilege still exercises the hard-link case separately.
        self.assertEqual(rule_files.read(root, path.name), ("unavailable", None))
        self.assertEqual(layers.preview_external_agent_rules(root)[-1]["preview"], "ordinary")

    def test_rule_bytes_discarded_after_member_change_or_lease_renewal(self):
        import os
        from unittest.mock import patch
        from workbench import rule_files
        root = self.project.path
        path = root / "CLAUDE.md"
        path.write_bytes(b"ordinary")
        real_read = os.read
        def change_during_read(fd, size):
            data = real_read(fd, size)
            if data:
                # POSIX permits a writer to replace a held directory entry.
                if os.name != "nt":
                    path.rename(root / "earlier.md")
                    path.write_bytes(b"revision")
            return data
        with patch.object(rule_files.os, "read", side_effect=change_during_read):
            state, data = rule_files.read(root, path.name, self.project)
        self.assertEqual((state, data), ("ok", b"ordinary") if os.name == "nt" else ("unavailable", None))
        discover = layers.preview_external_agent_rules
        def renew(workspace, project):
            rows = discover(workspace, project)
            with project.transaction(write=True) as db:
                db.execute("UPDATE grants SET generation=generation+1 WHERE sid=?", (self.lease.sid,))
            return rows
        with patch.object(layers, "preview_external_agent_rules", side_effect=renew):
            with self.assertRaises(PermissionError):
                self.lib.lab_resources(self.key, "r12-rules-inspect", {})

    def save(self,version,content):
        return self.lib.save_chat_instructions(self.key,self.chat,version,content)
    def test_empty_conflict_retry_clear_and_isolation(self):
        empty=self.lib.chat_instructions(self.key,self.chat)
        self.assertFalse(empty["exists"])
        first=self.save(empty["version"],"用 S 格式")
        self.assertEqual(first,self.save(empty["version"],"用 S 格式"))
        with self.assertRaises(Busy):self.save(empty["version"],"过时的编辑")
        self.assertEqual("",self.lib.chat_instructions(self.key,self.other)["content"])
        self.assertNotEqual(first["version"],self.save(first["version"],"")["version"])
        with self.assertRaises(PermissionError):self.lib.chat_instructions(self.key,"missing")
    def test_declared_order_and_original_host_only(self):
        self.lib.save_agent_file("absent","主机约定")
        self.lib.save_project_instructions(self.key,"absent","工程约定")
        self.save(self.lib.chat_instructions(self.key,self.chat)["version"],"会话约定")
        self.assertEqual("主机约定\n\n工程约定",self.lib.instructions(self.project,self.lease))
        with self.project.transaction() as db:
            scoped=layers.active(db,self.lease,self.chat,self.jobs.read_layers())
            self.assertEqual(["host","project","chat"],list(scoped))
            system=layers.render(scoped)
            self.assertIn("会话优先于工程，工程优先于主机",system)
            self.assertLess(system.index("工程约定"),system.index("会话约定"))
            other=SimpleNamespace(sid=self.lease.sid,generation=self.lease.generation+1)
            self.assertNotIn("chat",layers.active(db,other,self.chat,{}))
        self.assertEqual("主机约定",layers.render({"host":"主机约定"}))
        self.assertEqual("",layers.render({}))
    def test_unwritten_editor_cannot_write_after_grant_generation_changes(self):
        stamp=self.lib.chat_instructions(self.key,self.chat)["version"]
        renewed=SimpleNamespace(sid=self.lease.sid,generation=self.lease.generation+1)
        with self.project.transaction(write=True) as db,self.assertRaises(Busy):
            layers.save(db,renewed,self.chat,stamp,"stale draft")

    def test_receipt_survives_edits_and_only_decorates_its_turn(self):
        import json
        from workbench.models import Catalogue
        from sciauto.catalog import PublishedModel
        cat=Catalogue(None,None,(PublishedModel("example","Example"),))
        self.jobs.choose(self.lease,self.chat,cat.items[0],cat)
        task=self.jobs.enqueue(self.lease,self.chat,cat,"test")
        with self.project.transaction(write=True) as db:
            layers.record(db,task.id,{"host":"Host setting","chat":"Local preference"})
            layers.save(db,self.lease,self.chat,layers.snapshot(self.lease,self.chat,"")["version"],"Later revision")
            messages=[{"role":"user","content":"test"},{"role":"assistant","turn":task.id}]
            layers.decorate(db,self.other,messages)
            self.assertNotIn("instructionSources",messages[-1])
            layers.decorate(db,self.chat,messages)
            self.assertEqual(["host","chat"],[r["scope"] for r in messages[-1]["instructionSources"]])
            self.assertEqual(layers.fingerprint("Local preference"),messages[-1]["instructionSources"][1]["sha256"])
            self.assertNotIn("instructionSources",messages[0])
            self.assertNotIn("Local preference",json.dumps(messages))
        self.jobs.stop(self.lease,task.id)

    def test_saved_unicode_revision_can_be_used_by_an_existing_editor(self):
        import hashlib,json
        initial=self.lib.chat_instructions(self.key,self.chat)
        self.save(initial["version"],"保留 Å")
        stored=json.dumps([self.lease.sid,self.lease.generation,self.chat,"保留 Å"],ensure_ascii=False).encode("utf-8")
        saved=self.save(hashlib.sha256(stored).hexdigest(),"")
        self.assertFalse(saved["exists"])

    def test_rejected_oversize_and_nul(self):
        for text in ("x"*65537,"a\0b"):
            with self.assertRaises(ValueError):self.save("absent",text)
