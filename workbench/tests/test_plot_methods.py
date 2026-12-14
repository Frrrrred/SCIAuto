import unittest
from workbench import plot_data,science_plot

SPEC=dict(x="time",y="signal",method="ols",xUnit="s",yUnit="mV")


class PlotMethods(unittest.TestCase):
    def test_paired_regression_and_data_revision(self):
        def result(values):return science_plot.calculate(list(zip([1,2,3,4],values)),SPEC)
        a,graph=result([2,4,5,9])
        b,revised=result([2,4,5,11])
        self.assertEqual(("2.2","-0.5"),(a["slope"],a["intercept"]))
        self.assertAlmostEqual(121/130,float(a["r2"]))
        self.assertAlmostEqual(2.8,float(b["slope"]))
        self.assertNotEqual(graph,revised)
        self.assertEqual((a,graph),result([2,4,5,9]))

    def test_missing_insufficient_and_degenerate_data(self):
        for data in ([],[(0,1)],[(0,1),(1,2)],[(1,1),(1,2),(1,3)],[(1,2),(2,None),(3,7)],[(1,2),(2,"NaN"),(3,7)]):
            with self.subTest(data=data),self.assertRaises(plot_data.DataError):science_plot.calculate(data,SPEC)
        with self.assertRaisesRegex(plot_data.DataError,"每组"):
            science_plot.calculate([(1,1),(2,2)],SPEC|{"method":"mean-sd"})
        self.assertIsNone(science_plot.calculate([(1,9),(2,9),(3,9)],SPEC)[0]["r2"])

    def test_input_validation(self):
        for content in [b"",b"x,x\n1,2",b"x,y\n1",b"x,y\n"+b"1,2\n"*257,b"\xff"]:
            with self.assertRaises(plot_data.DataError):plot_data.read_csv(content,[])
        with self.assertRaises(plot_data.DataError):plot_data.read_sav(b"not SPSS",[])
        with self.assertRaises(plot_data.DataError):plot_data.read_csv(b"x,y\n1,2",["x","z"])
        with self.assertRaises(plot_data.DataError):science_plot.options(SPEC|{"x":"signal"})
        with self.assertRaises(plot_data.DataError):science_plot.options(SPEC|{"method":"other"})
        self.assertEqual("3",science_plot.calculate([(2,2),(2,4)],SPEC|{"method":"mean-sd"})[0]["groups"][0]["mean"])
