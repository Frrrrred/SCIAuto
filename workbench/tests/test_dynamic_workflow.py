import json
import sqlite3
import unittest
from types import SimpleNamespace
from workbench import goal_plan as goals, session_plan as plan


class Workflow(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.execute('CREATE TABLE chats(id TEXT PRIMARY KEY,actor TEXT,model TEXT,label TEXT)')
        self.db.execute("INSERT INTO chats VALUES('c','s','m','m')")
        self.lease = SimpleNamespace(sid='s',generation=1)
        self.addCleanup(self.db.close)

    def update(self, steps):
        return plan.update_plan_from_agent(self.db,self.lease,'c',{'steps':steps})

    def human(self, rev, op, **kwargs):
        return plan.save_plan_from_human(self.db,self.lease,'c',expected_revision=rev,op=op,**kwargs)

    def test_collision_reorder_and_approval(self):
        for prefix in ('', 'A'*48):
            entries = [dict(id=prefix+'采集',title='取样'),dict(id=prefix+'复核',title='审核',gate=True)]
            saved=self.update(entries)
            approved=self.human(saved['revision'],'set_status',step_id=entries[1]['id'],status='completed')
            self.assertEqual([x['status'] for x in approved['steps'][:2]],['todo','completed'])
            renamed=self.human(approved['revision'],'rename_step',step_id=entries[1]['id'],step_title='审核新版')
            self.assertEqual(renamed['steps'][1]['status'],'pending_review')
        self.db.execute('DELETE FROM session_plans')
        old=self.update([{'title':'取样'},{'title':'审核','gate':True}])
        new=self.update([{'title':'审核'},{'title':'取样'}])
        self.assertEqual([x['id'] for x in new['steps']], [x['id'] for x in reversed(old['steps'])])
        self.assertEqual([x['gate'] for x in new['steps']],[True,False])
        raw=[dict(new['steps'][0],id='__',status='completed'),dict(new['steps'][1],id='__')]
        self.db.execute('UPDATE session_plans SET steps_json=?',(json.dumps(raw),))
        read=lambda:plan.get_plan(self.db,self.lease,'c')['steps']
        self.assertEqual(read(),read())
        self.assertNotEqual(read()[0]['id'],read()[1]['id'])
        self.assertEqual(read()[0]['status'],'pending_review')
        self.assertEqual(read()[0]['legacyIdentity']['status'],'completed')

    def test_overflow_atomic(self):
        rows=[dict(id=str(i),title=str(i)) for i in range(24)]
        self.update(rows)
        too_many=rows+[dict(id='last',title='审核',gate=True)]
        for op in [lambda:self.update(too_many),lambda:self.human(1,'replace',steps=too_many),
                   lambda:self.human(1,'add_step',step=too_many[-1])]:
            with self.assertRaises(ValueError):
                op()
            self.assertEqual(plan.get_plan(self.db,self.lease,'c')['revision'],1)

    def test_planner_and_retry(self):
        state=dict(objective='read',spec={'workflow':'agent'}, tasks={'a':{'title':'A','after':[]},'b':{'title':'B','after':['a']}},inputs=[],events=[],done=[],pending=[])
        goals.apply_node_action(state,'a','skip')
        goals.apply_node_action(state,'a','retry')
        self.assertEqual(state['pending'],[])
        tools=('sciauto_plan_update','sciauto_search_attachment_chunks','sciauto_ask_question','sciauto_delegate_parallel')
        for tool in tools:
            self.assertIn(tool,goals.model_body(state,'m')['system'])
            self.assertEqual(goals.decode({'tasks':[],'run':[{'id':'a','tool':tool}]}, state)[1][0]['tool'],tool)
        state['spec']={}
        self.assertNotIn('sciauto_plan_update',goals.model_body(state,'m')['system'])
        with self.assertRaises(ValueError):
            goals.decode({'tasks':[],'run':[{'id':'a','tool':tools[0]}]},state)
