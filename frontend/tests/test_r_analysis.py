import json
import os
import unittest
from unittest.mock import patch
from workbench import r_analysis as engine


class RKernel(unittest.TestCase):
    def test_editable_source_only_in_user_cell(self):
        code='cat(sum(rows$light, na.rm=TRUE))'
        payload=[["light","tag"],[3,4],[[None,"01"],[7.0,None]],{},["double","string"]]
        with patch.object(engine.python_analysis,"execute_kernel",return_value={"status":"ok"}) as call:
            self.assertEqual(engine.run(payload,code,lambda:None),{"status":"ok"})
        request,_,image=call.call_args.args
        self.assertEqual(image,engine.IMAGE);self.assertEqual(request["kernel"],"ir")
        self.assertEqual(request["code"],code);self.assertNotIn(code,request["setup"])

    @unittest.skipUnless(os.environ.get("SCIAUTO_VERIFY_R")=="1","需要任务专用的 R 镜像")
    def test_numeric_and_character_na_blank_and_leading_zero(self):
        data=[["n","tag","absent"],[2,5],[[None,"01",None],[8.0,None,None]],{},["double","string","string"]]
        code='stopifnot(is.double(rows$n), is.na(rows$n[1]), identical(rows$tag[1],"01"), is.character(rows$absent), all(is.na(rows$absent)), identical(row_ids,c(2L,5L)))\ncat(sum(rows$n,na.rm=TRUE))'
        result=engine.run(data,code,lambda:None)
        self.assertEqual(result["status"],"ok",result);self.assertEqual(result["output"]["stdout"],"8")
        self.assertTrue(result["kernelExited"]);self.assertIn("IRkernel",result["packages"])
