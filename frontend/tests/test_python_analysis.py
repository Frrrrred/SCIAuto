import unittest
from workbench import analysis_driver as driver


class KernelOutput(unittest.TestCase):
    def test_user_line_is_bound_to_actual_cell(self):
        trace=["Cell In[4], line 3\n    ...","Cell In[4], line 2, in calculate()","File other.py:97","NameError: x"]
        self.assertEqual(2,driver.user_line(trace,4))
        self.assertIsNone(driver.user_line(trace,5))
        self.assertIsNone(driver.user_line(["Cell In[None], line 3"],None))
        self.assertEqual(7,driver.user_line(["  Cell In[1], line 7\n    if"],1))

    def test_limit_and_two_output_channels(self):
        capture=driver.Capture()
        capture.take({"msg_type":"stream","content":{"name":"stdout","text":"a"}})
        capture.take({"msg_type":"stream","content":{"name":"stderr","text":"b"}})
        capture.take({"msg_type":"display_data","content":{"data":{"text/plain":"3"}}})
        self.assertEqual(capture.text(),{"stdout":"a","stderr":"b","display":"3"})
        self.assertFalse(capture.truncated)
        capture.take({"msg_type":"stream","content":{"name":"stdout","text":"x"*(driver.MAX_TEXT+1)}})
        self.assertTrue(capture.truncated);self.assertLessEqual(sum(map(len,capture.text().values())),driver.MAX_TEXT)

    def test_kernel_initialization_and_exception_reply(self):
        from unittest.mock import Mock,patch
        self.enterContext(patch.object(driver,"version",return_value="test-version"))
        client=Mock()
        client.execute_interactive.side_effect=[{"content":{"status":"ok"}},{"content":{"status":"error","execution_count":1,
            "ename":"NameError","evalue":"bad","traceback":["Cell In[1], line 3"]}}]
        req={"data":[["n"],[2],[[8]],{}],"code":"missing"}
        result=driver.run_cell(client,req)
        self.assertEqual(result["error"]["line"],3)
        self.assertEqual(client.execute_interactive.call_args.args[0],"missing")
        namespace={};exec(driver.setup(req["data"]),namespace)
        self.assertEqual(namespace["rows"],[{"n":8}]);self.assertEqual(namespace["row_ids"],[2])
        client.execute_interactive.side_effect=[{"content":{"status":"error"}}]
        with self.assertRaisesRegex(ValueError,"初始化"):driver.run_cell(client,req)

    def test_pinned_kernel_standalone_code(self):
        import os
        if os.environ.get("SCIAUTO_VERIFY_COLUMN_KERNEL")!="1":self.skipTest("需要登记的离线内核")
        from workbench.python_analysis import run
        r=run([[],[],[],{}],"import statistics\nprint(statistics.median([3,9,4]))",lambda:None)
        self.assertEqual(r["output"]["stdout"],"4\n");self.assertTrue(r["kernelExited"])
