import unittest


import test_session_turns
from workbench import tool_permissions


class RoleToolHistory(unittest.TestCase):
    def test_reopened_child_keeps_job_model_and_denial_outside_message_history(self):
        f=test_session_turns.ConversationTurns()
        f.setUp()
        self.addCleanup(f.doCleanups)
        key,parent=f.scope
        profile=f.lib.save_subagent(key,None,None,dict(name="测量",description="数值",prompt="核对",skills=[],mcpServers=[]))
        child=f.lib.delegate(key,parent,"f"*32,profile["filename"],profile["version"],"同一任务")["id"]
        with f.lib.selected(key) as (p,lease,_),p.transaction(write=True) as db:
            who=tool_permissions.scope(child,lease)
            db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES(?,?,?,?,?,?,?)",
                       ("child-job",child,lease.sid,lease.generation,"historical-model","历史模型","failed"))
            tool_permissions.set_policy(db,who,"sciauto_csv_summary","deny",0)
            tool_permissions.request(db,who,"child-job","s","sciauto_csv_summary",{"column":"signal"})
            db.execute("UPDATE chats SET model='different' WHERE id=?",(child,))
        session=f.lib.conversation(key,child)
        row,=session["toolPermissions"]["calls"]
        self.assertEqual(("denied","child-job","historical-model"),(row["status"],row["job"],row.get("model")))
        self.assertEqual("测量",session["assignment"]["name"])
        self.assertFalse(session["messages"])
        self.assertEqual([],f.lib.conversation(key,parent)["toolPermissions"]["calls"])
