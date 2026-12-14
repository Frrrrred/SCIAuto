from workbench.tests.lease_fixtures import expire_fixture, grant_fixture, lease_fixture
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from local_backend import Library
from workbench.project import AccessDenied, Busy
from workbench import memory_policy as policy
import local_memory_auto as auto


class AutomaticMemory(TestCase):
    def setUp(self):
        self.library=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.key=self.library.create("synthetic")["id"]
        self.project,self.lease,self.jobs=self.enterContext(self.library.selected(self.key))
        self.fields=dict(title="甲",description="校正",body="数值规则",type="reference")
        self.row=self.library.save_memory(self.key,None,None,self.fields)
        self.enterContext(patch("local_memory_search.matching",side_effect=lambda q,rows:(rows,"")))

    def select(self,text="校正",room=4096):
        return auto.select(self.project,self.lease,text,room)

    def set_flag(self,row,active):
        filename=row["filename"] if row else ""
        state=self.library.memory_policy(self.key)
        revision=state["notes"].get(filename,{}).get("revision",0) if row else state["project"]["revision"]
        return self.library.set_memory_policy(self.key,filename,row and row["version"],revision,active)

    def render(self,claims):
        with self.project.transaction() as db:
            return policy.context(db,self.lease,claims)

    def test_consent_is_bound_to_current_revision(self):
        self.assertEqual([],self.select())
        self.set_flag(self.row,True)
        claims=self.select()
        self.assertEqual(len(claims),1)
        self.assertIn("数值规则",self.render(claims))
        self.assertNotIn("数值规则",str(claims))
        self.assertEqual(self.select("请使用甲"),[])
        self.assertEqual(self.select(room=3),[])
        changed=self.library.save_memory(self.key,self.row["filename"],self.row["version"],self.fields|{"body":"新规则"})
        with self.assertRaises(AccessDenied):self.render(claims)
        self.assertEqual([],self.select())
        self.set_flag(changed,True)
        self.assertIn("新规则",self.render(self.select()))
        self.library.drop_memory(self.key,changed["filename"],changed["version"])
        self.assertEqual([],self.select())

    def test_business_write_rechecks_even_after_request_assembly(self):
        from contextlib import nullcontext
        from unittest.mock import Mock
        from workbench.models import Catalogue, PublishedModel
        self.set_flag(self.row,True)
        model=PublishedModel("local-model","local")
        cat=Catalogue(self.library.endpoint,(1,1),(model,))
        chat=self.jobs.new_chat(self.lease,model)
        turn={"draft":"校正","files":[],"memorySources":self.select()}
        task=self.jobs.enqueue(self.lease,chat,cat,"校正",turn=turn)
        self.assertIn("数值规则",self.render(task.turn["memorySources"]))
        write=Mock()
        with patch.object(self.jobs.manager,"admit",return_value=nullcontext()):
            self.set_flag(self.row,False)
            with self.assertRaises(AccessDenied):
                self.jobs._send(task,write,business=True)
        write.assert_not_called()
        self.assertFalse(task.receipt.write_attempted)
        self.jobs.stop(self.lease,task.id)

    def test_saved_sources_decorate_only_the_corresponding_reply(self):
        from workbench.models import Catalogue, PublishedModel
        self.set_flag(self.row,True)
        sources=self.select()
        model=PublishedModel("local-model","local")
        chat=self.jobs.new_chat(self.lease,model)
        turn={"draft":"校正","files":[],"memorySources":sources}
        task=self.jobs.enqueue(self.lease,chat,Catalogue(self.library.endpoint,(1,1),(model,)),"校正",turn=turn)
        assistant={"role":"assistant","turn":task.id}
        user={"role":"user","turn":task.id}
        unrelated={"role":"assistant","turn":"other"}
        with self.project.transaction() as db:
            policy.decorate(db,chat,[user,assistant,unrelated])
        self.assertEqual(assistant["memorySources"],sources)
        self.assertNotIn("memorySources",user)
        self.assertNotIn("memorySources",unrelated)
        self.jobs.stop(self.lease,task.id)

    def test_bounded_whole_notes_and_count(self):
        rows=[self.library.save_memory(self.key,None,None,self.fields|{"title":str(i)}) for i in range(4)]
        for row in rows:self.set_flag(row,True)
        size=len(policy.block(rows[0]).encode())
        self.assertEqual(len(self.select(room=size)),1)
        self.assertEqual(len(self.select(room=size-1)),0)
        self.assertEqual(len(self.select(room=4*size)),3)

    def test_grants_are_private_and_do_not_survive_project_revocation(self):
        sid="S-1-5-21-1234-2345-3456-7000"
        self.set_flag(self.row,True)
        grant_fixture(self.project, self.lease,sid,"editor")
        member=lease_fixture(self.project, sid)
        self.addCleanup(self.project.leave,member)
        def select(lease):return auto.select(self.project,lease,"校正",4096)
        self.assertEqual(select(member),[])
        with self.project.transaction(write=True) as db:
            self.project.authorize(db,member,"write")
            policy.change(db,member,self.row["filename"],self.row["version"],0,True)
        self.assertEqual(len(select(member)),1)
        expire_fixture(self.project, self.lease,sid)
        with self.assertRaises(AccessDenied):select(member)
        grant_fixture(self.project, self.lease,sid,"editor")
        fresh=lease_fixture(self.project, sid)
        self.addCleanup(self.project.leave,fresh)
        self.assertEqual(select(fresh),[])
        self.assertEqual(len(self.select()),1)

    def test_stale_note_permission_update_fails(self):
        self.set_flag(self.row,True)
        changed=self.library.save_memory(self.key,self.row["filename"],self.row["version"],self.fields)
        with self.assertRaises(Busy):
            self.set_flag(self.row,False)
        self.set_flag(changed,True)
        self.assertEqual(len(self.select()),1)

    def test_pause_reenable_never_revives_queued_claims(self):
        self.set_flag(self.row,True)
        claims=self.select()
        self.set_flag(None,False)
        self.assertEqual(self.select(),[])
        self.set_flag(None,True)
        with self.assertRaises(AccessDenied):self.render(claims)
        claims=self.select()
        self.set_flag(self.row,False)
        self.set_flag(self.row,True)
        with self.assertRaises(AccessDenied):self.render(claims)
        with self.assertRaises(Busy):
            self.library.set_memory_policy(self.key,self.row["filename"],self.row["version"],0,False)
