from unittest import TestCase
from unittest.mock import Mock,patch
from types import SimpleNamespace
import json
import time
from workbench import notebook_widget_channel as channel, notebook_widgets as widgets
from workbench.plot_data import DataError

class WidgetReplies(TestCase):
    def test_snapshot_binding_and_errors(self):
        client=Mock()
        ids=["d","s","l"]
        states=[("DropdownModel",dict(index=1,_options_labels=["A","B"])),("IntSliderModel",dict(value=2,min=0,max=4,step=1)),("LabelModel",dict(value="9"))]
        models={key:{"model_name":kind,"state":state} for key,(kind,state) in zip(ids,states)}
        raw=json.dumps({"names":{key:"v"+key for key in ids},"models":models})
        client.execute.return_value="req"
        def reply(expr):
            return {"parent_header":{"msg_id":"req"},"content":{"user_expressions":{"views":expr}}}
        good=reply({"status":"ok","data":{"text/plain":repr(raw)}})
        client.get_shell_msg.side_effect=[{"parent_header":{"msg_id":"other"}},good]
        data=channel.inspect_views(client,ids)
        self.assertEqual([c["value"] for c in data["controls"]],[1,2,"9"])
        self.assertIn("get_ipython()",client.execute.call_args.kwargs["user_expressions"]["views"])
        for bad in [{"status":"error"},{"status":"ok","data":{"text/plain":"x"*170000}}]:
            client.get_shell_msg.side_effect=[reply(bad)]
            with self.assertRaises(ValueError):channel.inspect_views(client,ids)
        self.assertEqual(channel.inspect_views(client,[]),{})
        with self.assertRaises(TimeoutError):channel.receive(None,"req",0)

    def test_matches_update_parent_and_observed_value(self):
        client=Mock()
        client.session.msg.return_value={"header":{"msg_id":"u"}}
        item={"id":"s","value":1}
        cmd={"target":"s","expected":item,"ids":["s"],"value":2,"trait":"value"}
        before={"controls":[item]}
        after={"controls":[dict(item,value=2)]}
        def message(mid,kind,state):
            return dict(parent_header={"msg_id":mid},msg_type=kind,content=state)
        stream=message("u","stream",dict(text="computed"))
        client.get_iopub_msg.side_effect=[message("old","status",dict(execution_state="idle")),stream,message("u","status",dict(execution_state="idle"))]
        capture=Mock()
        with patch.object(channel,"inspect_views",side_effect=[before,after]):
            self.assertEqual(channel.sync_widget(client,cmd,capture),after)
        capture.take.assert_called_once_with(stream)
        client.shell_channel.send.assert_called_once()
        with patch.object(channel,"inspect_views",return_value=after),self.assertRaises(channel.WidgetStateError):
            channel.sync_widget(client,cmd,capture)
        self.assertEqual(client.shell_channel.send.call_count,1)

    def test_state_dependencies_and_export_validation(self):
        state={"a":{"state":{"children":["IPY_MODEL_b"]}},"b":{"state":{"parent":"IPY_MODEL_a"}},"x":{"state":{}}}
        self.assertEqual(set(widgets.dependencies([{"id":"a"}],state)),{"a","b"})
        for name in ["class","bad.name","_hidden"]:
            with self.assertRaises(DataError):
                widgets.selection_lines({"name":name,"type":"IntSliderModel","value":1})
        ctl={"name":"site","type":"DropdownModel","value":None,"options":["01","1"]}
        self.assertEqual(widgets.selection_lines(ctl),["site.index = None"])
        with self.assertRaises(DataError):
            widgets.selection_lines(dict(ctl,value="0"))
        self.assertFalse(widgets.in_bounds(dict(type="IntSliderModel",min=0,max=4,step=0),1))


class Driver(TestCase):
    def test_rejected_change_and_parameter_error(self):
        from workbench import notebook_bridge as driver
        client=Mock()
        command=dict(op="widget",count=9,name="site",target="s",trait="index",value=1)
        with patch.object(driver,"send") as send,patch.object(driver,"sync_widget",side_effect=ValueError("stale")):
            driver.deliver(client,command)
            self.assertEqual(send.call_args.kwargs["status"],"stale")
        with patch.object(driver,"send") as send,patch.object(driver,"sync_widget",return_value={"controls":[]}):
            driver.deliver(client,command)
            self.assertEqual(send.call_args.kwargs["input"]["value"],1)
        client.execute_interactive.side_effect=[{"content":{"status":"ok","execution_count":3}},{"content":{"status":"error","ename":"ValueError","evalue":"changed","traceback":[]}}]
        with patch.object(driver,"send") as send:
            driver.deliver(client,dict(op="restore",source="display(site)",settings="site.index=1"))
        self.assertEqual(send.call_args.kwargs["count"],3)
        self.assertEqual(send.call_args.kwargs["outputs"][0]["ename"],"ValueError")
        with patch.object(driver,"inspect_views",side_effect=ValueError("too large")):
            result={"status":"ok"};driver.record_views(client,["s"],result)
            self.assertEqual(result["widgetWarning"],"too large")
