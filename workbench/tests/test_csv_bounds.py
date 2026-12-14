import unittest
from decimal import Decimal
from workbench.csv_figure import read_column, selected


class CsvBounds(unittest.TestCase):
    def test_row_bounds_include_both_endpoints(self):
        for n in (1,256):
            self.assertEqual([Decimal(2)]*n,read_column("x\n"+"2\n"*n,"x"))
        for n in (0,257):
            with self.assertRaises(ValueError):
                read_column("x\n"+"2\n"*n,"x")

    def test_selection_is_exactly_one_current_csv(self):
        file={"name":"data.CSV","text":"x\n2"}
        args={"attachment":"data.CSV","column":"x"}
        self.assertIs(file,selected([file],args))
        for items in ([],[file,file],[{"name":"other.csv","text":"x\n1"}]):
            with self.assertRaises(ValueError):
                selected(items,args)
