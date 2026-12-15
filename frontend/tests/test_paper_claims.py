"""Offline provenance hints from verified native statistics, never generated edits."""
from unittest import TestCase
from unittest.mock import patch

import local_paper_claims as claims


def figure(key="a",after="3",**stats):
    return dict(id=key*32, path=key+".csv", adopted=dict(id=key.upper()*32),
                stats=[dict(name="slope",before="2",after=after),dict(name="n",before=3,after=3),
                       *[dict(name=k,before=v[0],after=v[1]) for k,v in stats.items()]])


def scan(text,kind="typ",files=None,charts=None):
    return claims.review(kind,text,dict(entry="main."+kind,files=files or {}),charts or [figure()])


class Claims(TestCase):
    def test_labels_decimal_values_and_record_positions_are_conservative(self):
        result=scan("Study 2 in 2024.\n回归斜率为 2.00；样本量为 3。\nSlope = 2e0.\n"
                    "slope = 20; slope = 2.3; slope = -2; slope = 2%; slope = 2,000.\n"
                    "drug_slope = 2 // slope = 2\n#image(\"slope=2.svg\")\n")
        self.assertEqual(result["count"],2)
        self.assertFalse(result["partial"])
        self.assertEqual([h["line"] for h in result["hits"]],[2,3])
        first=result["hits"][0]
        self.assertEqual((first["file"],first["where"],first["metric"]),("main.typ","body","slope"))
        self.assertEqual((first["literal"],first["before"],first["after"]),("2.00","2","3"))
        self.assertEqual(first["figureId"],"a"*32)

    def test_caption_table_and_supplement_exclude_code_comments_and_bib(self):
        result=scan("\n".join(["// slope=2","/* slope=2 */","```","slope=2","```",
            "#figure(image(\"chart.svg\"), caption: [Slope = 2])","#table(columns: 2, [Slope], [2])"]),
            files={"supp.typ":"Slope was 2","refs.bib":"Slope=2","other.csv":"Slope=2"})
        self.assertEqual([(h["file"],h["line"],h["where"]) for h in result["hits"]],
                         [("main.typ",6,"caption"),("main.typ",7,"table"),("supp.typ",1,"body")])

    def test_tex_multi_file_and_group_ambiguity(self):
        charts=[figure(**{"x=1 · mean":("0.25","0.3")}),figure("b","5")]
        result=scan("\\caption{Slope $=2$} % slope=2\n\\begin{tabular}{cc}\nSlope & 2.0 \\\\\n\\end{tabular}",
            "tex",{"notes.tex":"均值 = 0.25\n\\begin{verbatim}\nslope=2\n\\end{verbatim}"},charts)
        self.assertEqual(result["count"],5)
        self.assertEqual({h["where"] for h in result["hits"]},{"caption","table","body"})
        self.assertEqual({h["after"] for h in result["hits"] if h["line"]==3},{"3","5"})
        self.assertEqual(result["hits"][-1]["metric"],"x=1 · mean")
        self.assertTrue(result["hits"][0]["ambiguous"])

    def test_one_manual_source_per_occurrence_with_original_column_numbers(self):
        line='#image("x.svg") Slope = 2, slope = 2.'
        charts=[figure(),figure("b","4")]
        report=scan(line,charts=charts)
        self.assertEqual([r["column"] for r in report["hits"]],[line.index("2")+1]*2+[line.rindex("2")+1]*2)
        updates=[dict(originalId=c["id"],figureId=c["adopted"]["id"],dataPath=c["path"],
                      version="c"*32,dataSha256="a"*64) for c in charts]
        with self.assertRaises(ValueError):
            claims.bind(report,updates,[0,1])
        for bad in (True, -1, len(report["hits"])):
            with self.subTest(index=bad), self.assertRaises(ValueError):
                claims.bind(report,updates,[bad])
        self.assertEqual(claims.bind(report,updates,[0])[0]["after"],"3")
        chosen=claims.bind(report,updates,[1,2])
        self.assertEqual([hit["after"] for hit in chosen],["4","3"])
        with self.assertRaises(ValueError):
            claims.bind(report,updates[:1],[1])

    def test_no_literal_prefix_of_an_expression_or_range(self):
        for value in ("2e-5", "2 × 10^−3", r"2 \times 10^{-3}", r"2\,\%", "2/3", "2 - 4",
                      "2–4", "2^2", r"2 \cdot 10", "2 * 10", "2 ≤ 3", "2.0 × 10"):
            with self.subTest(value=value):
                self.assertEqual(scan("Slope = "+value, "tex")["count"],0)
        self.assertEqual(scan("Slope = 2. Slope = 2 ± 0.1")["count"],2)

    def test_no_invention_when_numbers_are_unlabelled_unchanged_or_rounded(self):
        result=scan("slope = 3, n = 3, R² = 0.96, p = 0.012, figure 2.",charts=[
            figure(r2=("0.963","0.917"),intercept=(None,"1"))])
        self.assertEqual(result["count"],0)
        self.assertEqual(scan("Slope = 2",charts=[figure(after="2.00")])["count"],0)

    def test_scan_and_display_budget_are_separate_and_explicit(self):
        with patch.object(claims,"MAX_HITS",1):
            review=scan("slope = 2\n"*3)
            self.assertEqual((review["count"],len(review["hits"])),(3,1))
            self.assertTrue(review["truncated"])
        self.assertFalse(scan("\n"*150000)["partial"])
        self.assertTrue(scan("\n"*150001)["partial"])
        with patch.object(claims,"MAX_CHARS",12):
            self.assertFalse(scan("x"*12)["partial"])
            self.assertTrue(scan("x"*8,files={"supp.typ":"x"*5})["partial"])
            self.assertTrue(scan("x"*24+"\nslope=2")["partial"])
