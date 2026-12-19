"""Regenerate with python -B -m release.tests.test_science_selection --generate."""
import ast
import json
from pathlib import Path
import sys
import tempfile
from unittest import TestCase


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "release/desktop/science_bundle.py"
OUTPUT = ROOT / "sciauto/science_selection.py"


def generate():
    """Select the transitive top-level dependencies of the read-only entry point."""
    source = SOURCE.read_text(encoding="utf8")
    nodes = ast.parse(source).body
    definitions = {}
    for node in nodes:
        if isinstance(node, (ast.ImportFrom, ast.Import)):
            for alias in node.names:
                definitions[alias.asname or alias.name] = node
        elif isinstance(node, ast.FunctionDef):
            definitions[node.name] = node
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            definitions[node.targets[0].id] = node
    selected = set()
    todo = [definitions["desktop_python"]]
    while todo:
        node = todo.pop()
        if node not in selected:
            selected.add(node)
            todo.extend(definitions[n.id] for n in ast.walk(node)
                        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in definitions)
    lines = source.splitlines()
    output = ['"""Generated read-only subset of release/desktop/science_bundle.py. Do not edit.',
              '', 'Regenerate with python -B -m release.tests.test_science_selection --generate.', '"""', '']
    for node in nodes:
        if node in selected:
            if isinstance(node, ast.FunctionDef):
                output.extend(["", ""])
            output.extend(lines[node.lineno - 1:node.end_lineno])
    return "\n".join(output) + "\n"


class ScienceSelection(TestCase):
    def test_reader_is_exact_generated_subset(self):
        self.assertEqual(OUTPUT.read_text(encoding="utf8"), generate())

    def test_no_selection_bound_selection_and_failed_health(self):
        from release.desktop import science_bundle as original
        from sciauto import science_selection as reader
        state = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        with self.subTest("missing"):
            self.assertIsNone(reader.desktop_python(state))
            self.assertEqual(list(state.iterdir()), [])
        folder = state / "science" / "env-0123456789abcdef"
        python = folder / original.INTERPRETER
        python.parent.mkdir(parents=True)
        python.write_bytes(b"stand-in")
        (folder / "pyvenv.cfg").write_bytes(b"test")
        (folder / original.READY).write_bytes(b"{}")
        (folder / original.LOCK).write_bytes(b"{}")
        entry = dict(id=folder.name, sha256=original._sha(b"{}"), stamp=original._stamp(folder))
        pointer = state / original._ACTIVE
        pointer.write_bytes(json.dumps(entry).encode())
        self.assertEqual(reader.desktop_python(state), str(python))
        health = folder.parent / original._health_name(entry)
        health.write_bytes(b"false")
        self.assertEqual(reader.desktop_python(state), "")
        health.write_bytes(b"true")
        self.assertEqual(reader.desktop_python(state), str(python))
        python.write_bytes(b"changed")
        self.assertEqual(reader.desktop_python(state), "")
        pointer.write_bytes(b"null")
        self.assertIsNone(reader.desktop_python(state))


if __name__ == "__main__" and sys.argv[1:] == ["--generate"]:
    OUTPUT.write_text(generate(), encoding="utf8", newline="\n")
