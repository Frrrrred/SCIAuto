"""Collect actual unittest outcomes and in-function line events in a disposable process."""
import dis
import json
from pathlib import Path
import sys
import threading
import unittest


class Counts(unittest.TextTestResult):
    """Keep method outcomes distinct from fixture holders and subtest events."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.outcomes = {}
        self.fixture_events = []
        self.subtests = {"failed":0, "errors":0, "skipped":0}

    def startTest(self, test):
        super().startTest(test)
        self.outcomes[test] = "started"

    def mark(self, test, outcome):
        if test in self.outcomes:
            self.outcomes[test] = outcome
        else:
            self.fixture_events.append(outcome)

    def addSuccess(self, test):
        self.mark(test,"passed"); super().addSuccess(test)

    def addFailure(self, test, err):
        self.mark(test,"failed"); super().addFailure(test,err)

    def addError(self, test, err):
        self.mark(test,"errors"); super().addError(test,err)

    def addSkip(self, test, reason):
        if getattr(test,"test_case",None) in self.outcomes:
            self.subtests["skipped"] += 1
        else:
            self.mark(test,"skipped")
        super().addSkip(test,reason)

    def addExpectedFailure(self, test, err):
        self.mark(test,"expectedFailures"); super().addExpectedFailure(test,err)

    def addUnexpectedSuccess(self, test):
        self.mark(test,"unexpectedSuccesses"); super().addUnexpectedSuccess(test)

    def addSubTest(self, test, subtest, err):
        if err:
            outcome = "failed" if issubclass(err[0],test.failureException) else "errors"
            self.subtests[outcome] += 1
            self.mark(test,outcome)
        super().addSubTest(test,subtest,err)


def main():
    root = Path(sys.argv[1]).resolve()
    report = Path(sys.argv[2])
    sys.path.insert(0, str(root))
    seen = {}
    eligible = set(json.loads(Path(sys.argv[3]).read_text("utf8")))
    codes = {}

    def trace(frame, event, arg):
        code = frame.f_code
        if event == "call":
            if code not in codes:
                if code.co_filename in eligible and code.co_name != "<module>":
                    key = (code.co_filename, code.co_firstlineno, code.co_name)
                    lines = set()
                    line = None
                    for op in dis.get_instructions(code):
                        if op.positions.lineno is not None:
                            line = op.positions.lineno
                        if line and op.opname not in {"RESUME","RETURN_GENERATOR","CACHE","EXTENDED_ARG"}:
                            lines.add(line)
                    codes[code] = seen.setdefault(key, [lines, set()])
                else:
                    codes[code] = None
            return trace if codes[code] is not None else None
        if event == "line" and codes.get(code) is not None:
            codes[code][1].add(frame.f_lineno)
        return trace

    class ProjectLoader(unittest.TestLoader):
        def _find_test_path(self, full_path, pattern, *args, **kwargs):
            path = Path(full_path)
            if path.is_dir() and (path.name in {"venv","node_modules","__pycache__"} or path.name.startswith(".")
                                  or bool(getattr(path.lstat(),"st_file_attributes",0) & 1024) or path.is_symlink() or (path/".sciauto/project.sqlite3").exists()):
                return None, False
            return super()._find_test_path(full_path, pattern, *args, **kwargs)

    suite = ProjectLoader().discover(str(root))
    discovered = suite.countTestCases()
    threading.settrace(trace)
    sys.settrace(trace)
    try:
        result = unittest.TextTestRunner(verbosity=1,resultclass=Counts).run(suite)
    finally:
        sys.settrace(None)
        threading.settrace(None)
    outcomes = list(result.outcomes.values())
    passed = outcomes.count("passed")
    data = {"discovered":discovered, "executed":len(outcomes)-outcomes.count("skipped"),
            "skipped":outcomes.count("skipped"), "failed":outcomes.count("failed"), "errors":outcomes.count("errors"),
            "expectedFailures":outcomes.count("expectedFailures"), "unexpectedSuccesses":outcomes.count("unexpectedSuccesses"),
            "fixtureEvents":result.fixture_events, "subtests":result.subtests, "passedCount":passed,
            "passed":passed > 0 and result.wasSuccessful(),
            "lines":[[f,n,name,sorted(lines),sorted(hits)] for (f,n,name),(lines,hits) in seen.items()]}
    report.write_text(json.dumps(data), encoding="utf8")
    return int(not result.wasSuccessful())


if __name__ == "__main__":
    raise SystemExit(main())
