"""Permission-cascade inputs from Python source. The snippets are parsed, never executed."""
import os
from pathlib import Path
import tempfile
import unittest

from workbench import tool_permissions as perms

UNKNOWN = perms._UNRESOLVED_MUT_SENTINEL
SAFE_GLOB = perms._VAULT_SAFE_GLOB_SENTINEL
extract = perms._extract_python_mutated_paths


class PythonPathAnalysis(unittest.TestCase):
    def paths(self, source, writes=(), reads=(), scripts=(), **options):
        with self.subTest(source=source[:100]):
            result = extract(source, **options)
            self.assertIsNotNone(result)
            for values, expected in zip((result[0], result[3], result[2]), (writes, reads, scripts)):
                self.assertCountEqual(values, expected)

    def test_invalid_source_and_package_candidates(self):
        self.assertIsNone(extract("def broken("))
        self.assertEqual(extract("from . import data", cur_rel_dir="lab"),
                         ([], ["lab/__init__.py", "lab/data.py", "lab/data/__init__.py", "lab/data/__main__.py"], [], []))
        self.paths("from ... import data", [UNKNOWN], [UNKNOWN])

    def test_read_write_modes_and_both_open_forms(self):
        for code in ("open('a')", "open(file='a', mode='rb')", "Path('a').open('r')", "io.open('a', 'rt')"):
            self.paths(code, reads=["a"])
        for code in ("open('a', mode='wb')", "Path('a').open('r+')", "ZipFile(name='a', mode='x')",
                     "gzip.open(filename='a', mode='at')", "o = 'r' if ok else 'w'; open('a', o)",
                     "open('a', mode)", "open('a', **opts)"):
            self.paths(code, ["a"], ["a"])
        self.paths("os.open('a', 0)", ["a", UNKNOWN], ["a"])
        self.paths("from os import open as fd; fd(path='a', flags=0)", ["a", UNKNOWN], ["a"])
        self.paths("obj.open('a','w')", ["a", UNKNOWN], ["a", UNKNOWN])
        self.paths("open(file='a', opener=custom)", [UNKNOWN], ["a", UNKNOWN])

    def test_argument_kinds_survive_aliases(self):
        self.paths("import os as o; m = o; m.rename(src='old',dst='new')", ["old", "new"])
        self.paths("from os import rename as r; r('old',dst='new')", [UNKNOWN,"old","new"])
        self.paths("from shutil import copyfile as cp; cp('a','b')", ["b"], ["a"])
        self.paths("shutil.copytree(src='x',dst='y')", ["y"], ["x"])
        self.paths("from os import remove; remove(path='a')", ["a"])
        self.paths("Path('a').replace(target='b')", ["a","b"])
        self.paths("Path('a').write_text('content')", ["a"])
        self.paths("os.makedirs(*paths)", [UNKNOWN, UNKNOWN])
        self.paths("archive.extractall()", [UNKNOWN], [UNKNOWN])

    def test_read_and_export_methods(self):
        self.paths("pd.read_csv(filepath_or_buffer='a'); Path('b').read_bytes()", reads=["a","b"])
        self.paths("pd.read_table(**opts)", reads=[UNKNOWN])
        for code in ("df.to_csv(path_or_buf='x')", "fig.savefig(fname='x')", "torch.save(model, 'x')",
                     "np.save(file='x')", "json.dump(data, fp='x')", "sqlite3.connect(database='x')"):
            self.paths(code, ["x"])
        self.paths("df.to_excel(**opts)", [UNKNOWN, UNKNOWN])

    def test_dynamic_references_are_conservative(self):
        for code in ("reader = open", "reader = obj.read_text", "from shutil import copy; f = copy",
                     "other = obj.__class__", "import os; callback(os)", "run_task()()", "import marshal",
                     "from functools import partial", "import yaml as y; y.load(f)", "pickle.loads(data)",
                     "class A(metaclass=M): pass", "@factory(f())\ndef task(): pass", "exec(code)",
                     "class A:\n def fn(self): pass\nobj.fn()", "class A: name = 'x'\nvar = obj.name"):
            self.paths(code, [UNKNOWN], [UNKNOWN])
        self.paths("@dataclass\nclass R: pass\n@pytest.mark.skipif(False)\ndef task(): pass")
        self.paths("exec(open('helper.py').read())", reads=["helper.py"], scripts=["helper.py"])
        self.paths("compile(Path('helper.py').read_text(), 'f', 'exec')", reads=["helper.py"], scripts=["helper.py"])

    def test_fixed_point_and_unresolved_bindings(self):
        self.paths("q=p\np='a'\nopen(q, 'w')", ["a",UNKNOWN], ["a",UNKNOWN])
        self.paths("p='a'\ndef f(): open(p)\np='b'", reads=["a","b"])
        self.paths("p: str='a'\nopen(p if test else 'b')", reads=["a","b"])
        self.paths("open(q:='a');open(q)", reads=[UNKNOWN,"a"])
        for code in ("def f(x): open(x)", "try: pass\nexcept OSError as x: open(x)",
                     "match obj:\n case [x,*y]: open(x); open(y)", "match obj:\n case {**x}: open(x)",
                     "with thing as x: open(x)", "x,y=pair;open(x)"):
            self.paths(code, reads=[UNKNOWN]*code.count("open("))
        self.paths("a='x';a+='y';open(a)", reads=["x"+"y"*n for n in range(6)] + [UNKNOWN])

    def test_literals_and_path_composition(self):
        for expr, expected in (("Path('d')/'b'", ["d/b"]), ("Path('d').joinpath('x','b').as_posix()", ["d/x/b"]),
                               ("Path('C:/d', '/b')", ["/b","C:/b"]), ("os.path.join('d', 'D:/b')", ["D:/b"]),
                               ("Path('d','')", ["d"]), ("Path()", ["."]), ("b'abc'", ["abc"]),
                               ("os.fspath(Path('x'))", ["x"]), ("2*'x' + 'b'*3", ["xxbbb"]),
                               ("'/'.join(('d','b'))", ["d/b"]), ("'x%s%s' % ('a', 'b')", ["xab"]),
                               ("'x%s' % 3", ["x3"]), ("'{}/{}.{ext}'.format('d','a',ext='csv')", ["d/a.csv"]),
                               ("f'd/{1}.csv'", ["d/1.csv"]), ("'x'*4097", [UNKNOWN]),
                               ("'{0.x}'.format(a)", [UNKNOWN]), ("'{}.{}'.format('x')", [UNKNOWN]),
                               ("'%d' % 'x'", [UNKNOWN]), ("'x'+q", [UNKNOWN]), ("Path(*parts)", [UNKNOWN])):
            self.paths(f"open({expr})", reads=expected)
        self.paths("open(os.path.expanduser('~/x'))", reads={"~/x", os.path.expanduser("~/x")})

    def test_format_widths_and_literal_fields(self):
        self.paths("open('%1000000s' % 'x')", reads=[UNKNOWN])
        self.paths("open('%%1000000s-%s' % 'x')", reads=["%1000000s-x"])
        self.paths("open('{:>{w}}'.format('x',w='1000000'))", reads=[UNKNOWN])
        self.paths("open('{:>{w}}'.format('x',w='3'))", reads=["  x"])
        self.paths("open('{:>12}'.format('x'))", reads=[" "*11 + "x"])
        self.paths("open('20261213-{}'.format('x'))", reads=["20261213-x"])

    def test_fstring_paths_use_the_rendered_filename(self):
        for expr, expected in (
                ("f'plot-{7:03d}.png'", "plot-007.png"),
                ("f'plot-{-7:03d}.png'", "plot--07.png"),
                ("f'{3.14159:.2f}.csv'", "3.14.csv"),
                ("f'file-{7:0{3}d}'", "file-007"),
                ('f"item-{\'a\'!r}"', "item-'a'"),
                ('f"{\'π\'!a}"', "'\\u03c0'"),
                ('f"{b\'x\'!s}"', "b'x'"),
                ("f'{9:.1f}'", "9.0"),
                ("f'{7:s}'", UNKNOWN),
                ("f'{3:1000000d}'", UNKNOWN),
                ("f'{7:0{width}d}'", UNKNOWN),
        ):
            self.paths(f"open({expr}, 'w')", [expected], [expected])
        self.paths("def name(n): open(f'plot-{n:03d}.png', 'w')", [UNKNOWN], [UNKNOWN])
        self.paths("n=7 if cond else '7'; open(f'plot-{n!r}.png')", reads=[UNKNOWN])

    def test_deep_source_cannot_interrupt_permission_analysis(self):
        # A recursion limit in parsing or in expression analysis is an uninspectable script.
        self.assertIsNone(extract("open(" + "+".join(["'x'"]*2400) + ", 'w')"))

    def test_finite_iterables_and_limits(self):
        self.paths("[open(x) for x in ['a', 'b']]", reads=["a","b"])
        self.paths("for n in range(2,-1,-1): open(f'{n}.csv')", reads=["2.csv","1.csv","0.csv"])
        for expr in ("other", "range(0)", "range(1,2,0)", "range(17)", "range(33)", "[*xs]", "range(True)",
                     "range(10_000_000_000_000_000_000)"):
            self.paths(f"for part in {expr}: open(str(part), 'w')", [UNKNOWN], [UNKNOWN])

    def test_glob_limits_and_placeholder_handling(self):
        from workbench.provenance import BLIND_PLACEHOLDER_BYTES
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (root/"raw").mkdir()
        (root/"raw"/"held.csv").write_bytes(BLIND_PLACEHOLDER_BYTES)
        (root/".sciauto").mkdir()
        (root/".sciauto"/"private.csv").touch()
        code = "for p in Path('.').rglob('*.csv'): open(p)"
        options = dict(ws_root=root, allow_vault_placeholder_glob=True)
        self.paths(code, reads=[UNKNOWN], ws_root=root)
        self.paths(code, reads=[SAFE_GLOB], **options)
        (root/"raw"/"free.csv").touch()
        self.paths(code, reads=["raw/free.csv"], **options)
        self.paths("import glob as g\nfor p in g.glob('raw/*.csv'): open(p)", reads=["raw/free.csv"], **options)
        for pattern in ("../*.csv", "", "/not-local/*.csv"):
            self.paths(f"for p in Path('.').glob({pattern!r}): open(p)", reads=[UNKNOWN], **options)
        for i in range(17):
            (root/f"sample{i}.csv").touch()
        self.paths(code, reads=[UNKNOWN], **options)
