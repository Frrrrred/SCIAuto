import unittest
from workbench import data_clean as clean

FIELDS=[dict(name="light",storage="double",missing=[[90,99],[999,999]]),
        dict(name="tag",storage="string",missing=[["NA","NA"]])]
ROWS=[[i+1,v,t] for i,(v,t) in enumerate(zip([1,90,99,999,None,89,100],["01","1","NA","0","NA","","x"]))]

class Cleaning(unittest.TestCase):
    def step(self, rows, action, field="light", value=None):
        return clean.transform(FIELDS,rows,dict(action=action,field=field,value=value,reason="合成比较"))

    def test_recode_exclude_impute(self):
        recoded,changed=self.step(ROWS,"recode")
        self.assertEqual(changed,[2,3,4]);self.assertEqual([r[1] for r in recoded],[1,None,None,None,None,89,100])
        excluded,changed=self.step(recoded,"exclude","tag")
        self.assertEqual(changed,[3,5]);self.assertEqual([r[0] for r in excluded],[1,2,4,6,7])
        filled,changed=self.step(excluded,"impute",value=0)
        self.assertEqual(changed,[2,4]);self.assertEqual([r[1] for r in filled],[1,0,0,89,100])
        self.assertEqual(ROWS[1:4],[[2,90,"1"],[3,99,"NA"],[4,999,"0"]])

    def test_distinct_raw_strings_and_invalid_replacements(self):
        recoded,changed=self.step(ROWS,"recode","tag")
        self.assertEqual(changed,[3,5]);self.assertEqual([r[2] for r in recoded],["01","1",None,"0",None,"","x"])
        for value in ("89",False,float("inf"),None,90,99,999):
            with self.subTest(value=value),self.assertRaises(ValueError):self.step(ROWS,"impute",value=value)
        with self.assertRaises(ValueError):self.step(ROWS,"impute","tag","NA")
        with self.assertRaises(ValueError):self.step(ROWS,"exclude","absent")
        with self.assertRaises(ValueError):self.step(ROWS,"drop")
        with self.assertRaises(ValueError):clean.validate_reason("  ")
