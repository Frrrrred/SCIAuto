import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch
from workbench import panel_code as code
import local_panel_model as model


class PanelGuards(unittest.TestCase):
    def test_consecutive_large_abscissas_keep_their_points_and_centered_residuals(self):
        from decimal import Decimal
        rows=[["9007199254740992","10"],["9007199254740993","11"],["9007199254740994","13"]]
        data=code.series(rows,{"slope":"1.5","intercept":"-1.351079888211e16"},{"x":"x","y":"y","xUnit":"","yUnit":""})
        self.assertEqual([r[0] for r in rows],[str(v[0]) for v in data["series"]["observed"]])
        residuals=[Decimal(str(y)) for x,y in data["series"]["residual"]]
        for actual,sixths in zip(residuals,[1,-2,1]):
            self.assertLess(abs(actual*6-sixths),Decimal("1e-20"))

    def test_legacy_read_checks_geometry_and_finite_residuals(self):
        from local_panel_figures import check_legacy_values
        exact=code.series([["1","2"],["2","4"],["3","6"]],{},{"x":"x","y":"y","xUnit":"","yUnit":""})
        from copy import deepcopy
        check_legacy_values(exact,deepcopy(exact))
        for series,value in (("observed",12),("residual",7)):
            wrong=deepcopy(exact)
            wrong["series"][series][0][1]=value
            with self.assertRaises(ValueError):check_legacy_values(exact,wrong)

    def test_limits_and_rendered_semantics(self):
        for box in ({},dict(x=-1,y=0,width=50,height=25),dict(x=2,y=0,width=0,height=30),
                    dict(x=600,y=0,width=60,height=30),dict(x=9,y=240,width=50,height=30)):
            with self.subTest(box=box),self.assertRaises(ValueError):code.selection("A-x",box)
        for line in ['axis("A", "x", 14)','axis("A", "x", 49)','axis("B", "x", 22)','bad']:
            with self.subTest(line=line),self.assertRaises(ValueError):code.patch_source(code.INITIAL,"A-x",line)
        for size in (15,48):
            line=f'axis("A", "x", {size})'
            self.assertIn(line,code.patch_source(code.INITIAL,"A-x",line))
        old='<svg><text id="A-x" font-size="14">x</text><circle cx="1"/></svg>'
        new=old.replace("14","22")
        code.only_font(old,new,"A-x",22)
        for bad in (new.replace('cx="1"','cx="2"'),new.replace("22","21"),new.replace("A-x","B-x")):
            with self.subTest(bad=bad),self.assertRaises(ValueError):code.only_font(old,bad,"A-x",22)

    def test_one_completed_model_edit_uses_guard_and_selected_model(self):
        library=Mock()
        choice=SimpleNamespace(id="selected",display_name="model")
        catalogue=library.manager.catalogue.return_value
        catalogue.match.return_value=choice
        owner=SimpleNamespace()
        library.manager.connect.return_value=nullcontext(owner)
        sent=[]
        def guard(send=None):
            if send:send()
        def stream(conn,body,model,dispatch,receipt,publish,check):
            self.assertIs(conn,owner)
            self.assertEqual(1024,body["max_tokens"])
            check();dispatch(lambda:sent.append(body))
            receipt.usage={"output_tokens":10}
            return "end_turn",[{"type":"text","text":'{"line":"new line"}'}]
        with patch.object(model,"process_key",return_value=catalogue.process),patch.object(model.wire,"streaming",side_effect=stream):
            line,meta=model.propose(library,("selected","model"),code.INITIAL,{"target":"A-x","note":"调大"},guard)
        self.assertEqual(("new line","selected",1),(line,meta["model"],len(sent)))
        with self.assertRaises(ValueError):model.response("max_tokens",[],choice,Mock())
        with self.assertRaises(ValueError):model.response("end_turn",[dict(type="text",text="{}")],choice,Mock())
