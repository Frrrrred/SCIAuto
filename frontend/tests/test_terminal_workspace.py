from concurrent.futures import ThreadPoolExecutor
import time
import unittest
from uuid import uuid4

from local_terminal import Terminals
from workbench.project import Busy


class TerminalWorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.terms = Terminals()
        self.addCleanup(self.terms.close_all)

    def rows(self):
        return self.terms.workspace(80,24)["sessions"]

    def test_single_first_shell_and_idempotent_creation(self):
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _:self.rows(),range(2)))
        self.assertEqual(results[0],results[1])
        a, = results[0]
        token = uuid4().hex
        b = self.terms.create(token,80,24)["session"]
        self.assertEqual(b,self.terms.create(token,80,24)["session"])
        self.assertEqual([a["id"],b],[r["id"] for r in self.rows()])
        self.assertNotEqual(*[r["number"] for r in self.rows()])
        self.terms.close(b);self.terms.close(a["id"])
        self.assertEqual([],self.rows())

    def test_order_and_rejected_moves_preserve_members(self):
        first, = self.rows()
        a=first["id"]
        b,c=[self.terms.create(uuid4().hex,80,24)["session"] for _ in range(2)]
        for _ in range(2):
            self.terms.reorder(c,None)
            self.assertEqual([c,a,b],[x["id"] for x in self.rows()])
        self.terms.reorder(c,a)
        self.assertEqual([a,c,b],[x["id"] for x in self.rows()])
        self.terms.reorder(a,b)
        self.assertEqual([c,b,a],[x["id"] for x in self.rows()])
        with self.assertRaises(KeyError): self.terms.reorder(a,"gone")
        with self.assertRaises(KeyError): self.terms.reorder("gone",None)
        with self.assertRaises(ValueError): self.terms.reorder(a,a)
        self.assertEqual([c,b,a],[x["id"] for x in self.rows()])

    def test_reattach_keeps_shell_replays_and_resumes_input(self):
        first, = self.rows()
        key=first["id"]
        old=self.terms.attach(key)
        self.terms.write(old["connection"],1,"set SCI_TOKEN=terminal-proof\r")
        self.terms.detach(old["connection"])
        with self.assertRaises(KeyError): self.terms.write(old["connection"],2,"echo stale\r")
        current=self.terms.attach(key)
        self.assertEqual(1,current["sequence"])
        self.assertNotEqual(old["connection"],current["connection"])
        self.terms.write(current["connection"],2,"echo LIVE-%SCI_TOKEN%\r")
        self.assertIn("LIVE-terminal-proof",self.until(current["connection"],"LIVE-terminal-proof")["text"])
        self.assertEqual(2,self.terms.write(current["connection"],2,"echo LIVE-%SCI_TOKEN%\r")["sequence"])
        with self.assertRaises(Busy):self.terms.write(current["connection"],2,"echo different\r")
        next_view=self.terms.attach(key)
        self.terms.detach(current["connection"])
        with self.assertRaises(KeyError): self.terms.read(current["connection"],0)
        self.assertIn("LIVE-terminal-proof",self.terms.read(next_view["connection"],0)["text"])
        self.terms.close(key)
        with self.assertRaises(KeyError): self.terms.attach(key)

    def test_ended_shell_can_be_attached_at_new_window_size(self):
        first, = self.rows()
        key=first["id"]
        old=self.terms.attach(key)["connection"]
        self.terms.write(old,1,"exit\r")
        self.terms.detach(old)
        link=self.terms.attach(key)["connection"]
        deadline=time.monotonic()+8
        while not self.terms.read(link,0)["closed"] and time.monotonic()<deadline:
            time.sleep(.05)
        self.assertTrue(self.terms.read(link,0)["closed"])
        self.assertEqual({"cols":90,"rows":30},self.terms.resize(link,90,30))
        self.assertEqual(key,self.rows()[0]["id"])

    def test_skipped_or_conflicting_sequence_is_never_written(self):
        first, = self.rows()
        connection=self.terms.attach(first["id"])["connection"]
        with self.assertRaises(Busy):self.terms.write(connection,2,"echo out-of-order\r")
        current=self.terms.attach(first["id"])
        self.assertEqual(0,current["sequence"])

    def until(self,key,needle):
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            result=self.terms.read(key,0)
            if needle in result["text"]:return result
            time.sleep(.05)
        self.fail("未收到实际 shell 输出")
