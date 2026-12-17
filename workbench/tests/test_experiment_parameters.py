"""Only parse source strings. No scientific scripts, jobs or project files are opened."""
import math
from unittest import TestCase

from release.tests.candidate_session import program
from workbench import experiment_parameters as params
from workbench import experiment_snapshot


class Parameters(TestCase):
    def rejected(self, code, changes):
        with self.assertRaises(ValueError) as caught:
            params.replace(code, changes)
        self.assertNotIn("PRIVATE_MARKER", str(caught.exception))

    def test_candidate_session_threshold_rewrites_only_the_selected_literal(self):
        source = program("variant_run", 3)["args"]["code"]
        expected = program("variant_run", 2)["args"]["code"]
        self.assertEqual(params.parameters(source), {"threshold": 3})
        changed = params.replace(source, {"threshold": 2})
        self.assertEqual(changed, expected)
        self.assertEqual(params.parameters(changed), {"threshold": 2})
        self.assertEqual(params.replace(changed, {"threshold": 3}), source)

    def test_preserves_utf8_byte_positions_line_endings_and_comments(self):
        for separator in ("\n", "\r\n", "\r"):
            before = separator.join([
                '# threshold = 3, seed = 1',
                '标题 = "λ 🔬 seed=1"; seed: int = (1); alpha = -2.5e-5  # α',
                'message = "threshold = 3"; threshold = (',
                '    +3  # keep me',
                '); shuffle = False',
                'print("PRIVATE_MARKER", threshold)',
            ])
            expected = before.replace("= (1)", "= (2000)").replace("-2.5e-5", "0.75")
            expected = expected.replace("+3  #", "-7  #").replace("shuffle = False", "shuffle = True")
            changes = dict(shuffle=True, seed=2000, threshold=-7, alpha=0.75)
            with self.subTest(separator=repr(separator)):
                self.assertEqual(params.replace(before, changes), expected)
                self.assertEqual(params.parameters(expected), changes)
                self.assertEqual(params.parameters(before), experiment_snapshot._parameters(before))

    def test_only_existing_allowlisted_scalar_declarations_and_no_execution(self):
        code = ("raise AssertionError('the script ran')\n"
                "lr: float = 0.002\nthreshold = -1\nshuffle = False\n"
                "epochs = n + 1\nbatch_size = int(10)\nseed = value = 4\n"
                "random_state = '7'\nsteps: int\nobj.normalize = True\n"
                "if flag:\n    patience = 5\n"
                "def train():\n    momentum = 0.9\n"
                "extra = 33\n")
        self.assertEqual(params.parameters(code), dict(lr=0.002, threshold=-1, shuffle=False))
        self.assertEqual(params.replace(code, dict(lr=0.005)), code.replace("0.002", "0.005"))
        for key in ("epochs", "batch_size", "seed", "random_state", "steps", "normalize", "patience",
                    "momentum", "extra", "PRIVATE_MARKER"):
            with self.subTest(key=key):
                self.rejected(code, {key: 5})

    def test_ambiguous_bindings_including_non_store_names_are_not_editable(self):
        conflicts = (
            "seed=1", "seed += 1", "del seed", "if ok:\n    seed = 2",
            "def f():\n    global seed\n    seed = 2", "def seed(): pass", "class seed: pass",
            "def f(seed): pass", "for seed in xs: pass", "with resource as seed: pass",
            "x = [seed for seed in xs]", "if (seed := 3): pass",
            "import math as seed", "import seed.module", "from m import seed", "from m import *",
            "try: pass\nexcept Exception as seed: pass", "match x:\n    case seed: pass",
            "match x:\n    case [*seed]: pass", "match x:\n    case {**seed}: pass",
            "globals()['seed']=9", "locals().update(seed=4)", "exec('seed=5')",
            "import builtins\nbuiltins.exec('seed=3')", "from builtins import exec as mutate\nmutate('seed=3')",
            "from builtins import globals as namespace\nnamespace()['seed']=3",
            "ｓｅｅｄ = 2",
        )
        for other in conflicts:
            code = "seed = 1\n" + other
            with self.subTest(other=other):
                self.assertEqual(params.parameters(code), {})
                self.rejected(code, dict(seed=2))

    def test_reject_loss_of_precision_non_finite_values_and_unsafe_expressions(self):
        for literal in ("1e309", "-1e999", "1e-9999", "0e99999999999999999999999999999",
                        "0.100000000000000001", "9007199254740993.0", "- (2)",
                        str(2**53), str(-2**53), "None", "'1'", "not False", "~1", "1j", "(1,)", "-True",
                        "-(  # PRIVATE_MARKER\n    1)", "3 if enabled else 4"):
            with self.subTest(literal=literal):
                code = "threshold = " + literal
                self.assertEqual(params.parameters(code), {})
                self.rejected(code, dict(threshold=2))
        self.assertEqual(params.parameters("ｓｅｅｄ = 4"), {})
        self.assertEqual(params.parameters("threshold = 1_000; lr = 1.0e-3"), dict(threshold=1000, lr=0.001))

    def test_duplicate_names_do_not_hide_independent_values(self):
        source = "seed = 2; lr = 1.25; seed = 5; note = 'exec'  # eval"
        self.assertEqual(params.parameters(source), {"lr":1.25})
        self.assertEqual(params.replace(source, {"lr":2.0}), source.replace("1.25","2.0"))
        self.rejected(source, {"lr":2.0,"seed":4})

    def test_plain_json_types_only_no_coercion_partial_application_or_injection(self):
        source = "seed=1; shuffle=False; lr=0.1"
        class Special(int):
            def __repr__(self):
                raise AssertionError("must not format arbitrary values")
        for changes in (None, [], {}, [("seed", 2), ("seed", 3)], {"missing": 3, "seed": 2},
                        {"seed": True}, {"seed": 1.5}, {"shuffle": 1}, {"lr": False},
                        {"seed": 2**53}, {"seed": -2**53}, {"seed": Special(2)},
                        {"lr": math.inf}, {"lr": -math.inf}, {"lr": math.nan},
                        {"seed": [1]}, {"seed": {"value": 2}}, {"seed": "1; PRIVATE_MARKER()"}):
            with self.subTest(kind=type(changes).__name__):
                self.rejected(source, changes)
        self.assertEqual(params.replace(source, {"seed": 2**53-1}), source.replace("seed=1", f"seed={2**53-1}"))
        self.rejected(source, {"seed": 3, "lr": 0.1})
        self.rejected(source, {"lr": 2})

    def test_raw_json_is_exact_and_preserves_the_original_kind(self):
        code = "threshold=3; lr=0.2; normalize=False"
        raw = {"threshold": "2", "lr":"2", "normalize":"true"}
        parsed = params.parse_changes(code, raw)
        self.assertEqual(parsed, dict(threshold=2, lr=2.0, normalize=True))
        for key, kind in (("threshold", int), ("lr", float), ("normalize", bool)):
            self.assertIs(type(parsed[key]), kind)
        self.assertEqual(params.replace(code, parsed), "threshold=2; lr=2.0; normalize=True")
        self.assertEqual(params.parse_changes(code, {"lr":"-2.2500E-03"}), {"lr": -0.00225})
        self.assertEqual(params.parse_changes("shuffle=True", {"shuffle":"false"}), {"shuffle":False})

    def test_raw_json_rejects_precision_loss_type_confusion_and_unchanged_fields(self):
        code = "seed=1; shuffle=False; lr=0.1"
        invalid = {
            "seed": ("1", "false", "2.0", "2e0", "9007199254740992", "02", "-01", 2),
            "shuffle": ("0", "1", "True", "false", True, "yes"),
            "lr": ("0.10", "1e-999", "-1e309", "9007199254740993", "0.10000000000000001",
                   "2.000000000000000001", "nan", "NaN", "Infinity", "-Infinity", " 2", "2\n",
                   "2 ", "+2", ".5", "2.", "1_000", "0xA", "null", "{}", "[]", '"2"', "true", 2.0),
            "PRIVATE_MARKER": ("4",)
        }
        for name, values in invalid.items():
            for value in values:
                with self.subTest(name=name, raw=value), self.assertRaises(ValueError):
                    params.parse_changes(code, {name:value})
        for request in (None, {}, [], [("seed","2"), ("seed","3")], {"seed":"2", "lr":"0.1"}):
            with self.subTest(request=request), self.assertRaises(ValueError):
                params.parse_changes(code, request)

    def test_malformed_source_does_not_disclose_input(self):
        for code in ("seed = (PRIVATE_MARKER", "seed = 1\x00", b"seed=1", None, "seed='\ud800'"):
            self.rejected(code, {"seed": 2})
