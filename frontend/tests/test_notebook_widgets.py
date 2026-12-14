import unittest
from workbench import notebook_widgets as widgets
from workbench.plot_data import DataError
from workbench.project import Busy

SLIDER=dict(id="b"*32,name="cut",type="IntSliderModel",description="阈值",value=2,min=0,max=10,step=2,disabled=False)
DROP=dict(id="a"*32,name="site",type="DropdownModel",description="站点",value=1,options=["屋顶","地面"],disabled=False)
LABEL=dict(id="c"*32,name="answer",type="LabelModel",description="",value="42",disabled=False)
STATE=dict(controls=[DROP,SLIDER,LABEL],models={})
CELL={"source":"pass","id":"cell","outputs":[],"execution_count":7,"metadata":{"sciauto":{"epoch":"now","widgets":STATE}}}


class WidgetProtocol(unittest.TestCase):
    def command(self, model=SLIDER["id"], value=4, epoch="now"):
        return widgets.update(CELL,{"epoch":epoch,"model":model,"value":value},"now")

    def test_change_is_bound_to_live_epoch_cell_and_domain(self):
        msg=self.command()
        self.assertEqual((msg["target"],msg["trait"],msg["value"],msg["count"]),(SLIDER["id"],"value",4,7))
        self.assertEqual(self.command(DROP["id"],0)["trait"],"index")
        for model,value in [(DROP["id"],2),(SLIDER["id"],3),(SLIDER["id"],12),(SLIDER["id"],True),(LABEL["id"],1),("foreign",0)]:
            with self.assertRaises(DataError):self.command(model,value)
        with self.assertRaises(Busy):self.command(epoch="old")

    def test_inclusive_endpoints_and_slider_step_origin(self):
        for value in (1,4,7):
            self.assertTrue(widgets.in_bounds(dict(SLIDER,min=1,max=7,step=3),value))
        self.assertTrue(widgets.in_bounds(dict(SLIDER,step=1),10))
        for value in (-2,2,5,10):
            self.assertFalse(widgets.in_bounds(dict(SLIDER,min=1,max=7,step=3),value))

    def test_replay_uses_stable_names_and_only_selected_values(self):
        source=widgets.parameters(CELL)
        self.assertIn("site.index = 1",source)
        self.assertIn("cut.value = 2",source)
        self.assertNotIn("answer.value",source)
        self.assertNotIn(SLIDER["id"],source)
        self.assertEqual(widgets.execution({"source":"x=2","metadata":{}}),"x=2")
