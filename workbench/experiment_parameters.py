"""Derive a Python recipe by editing only approved top-level literal byte spans."""
import ast
from collections import Counter
from decimal import Decimal, InvalidOperation
import json
import re
from typing import NamedTuple

from . import experiment_comparison as comparison, experiment_snapshot as snapshot


_INVALID = "参数必须是已声明、可精确表示且类型不变的新数值或布尔值。"
_JSON = re.compile(r"true|false|-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?")
_NAMESPACE = frozenset(("globals", "locals", "vars", "exec", "eval", "__dict__"))
_NAMED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler, ast.MatchAs, ast.MatchStar)


class _Literal(NamedTuple):
    value: int | float | bool
    start: int
    end: int


def _binding(node):
    # Python also binds names without a Name(Store) node, e.g. imports,
    # exception cleanup, function parameters and structural pattern matches.
    if isinstance(node, ast.alias):
        if node.name in _NAMESPACE:
            return "*"  # An aliased namespace writer hides which names can change.
        return node.asname or node.name.partition(".")[0]
    if isinstance(node, ast.arg):
        return node.arg
    if isinstance(node, ast.MatchMapping):
        return node.rest
    if isinstance(node, _NAMED):
        return node.name
    return None


def _bindings(tree):
    counts = Counter()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if node.id in _NAMESPACE:
                return {}
            if not isinstance(node.ctx, ast.Load):
                counts[node.id] += 1
        elif isinstance(node, ast.Attribute) and node.attr in _NAMESPACE:
            return {}
        else:
            name = _binding(node)
            if name == "*":
                return {}
            if name:
                counts[name] += 1
    return counts


def _exact(text, value):
    # Decimal comparison with the shortest round-trip spelling catches
    # truncation such as 0.10000000000000001 -> 0.1, including underflow to zero.
    if not comparison.is_parameter(value):
        return False
    if type(value) is not float:
        return True
    try:
        return Decimal(text) == Decimal(repr(value))
    except InvalidOperation:
        return False


def _span(raw, starts, expr):
    value = snapshot._literal(expr)
    if value is None or expr.lineno != expr.end_lineno:
        return None
    if isinstance(expr, ast.UnaryOp) and expr.operand.col_offset != expr.col_offset + 1:
        return None  # Never consume parentheses or trivia inside a signed expression.
    offset = starts[expr.lineno - 1]
    start, end = offset + expr.col_offset, offset + expr.end_col_offset
    if _exact(raw[start:end].decode(), value):
        return _Literal(value, start, end)
    return None


def _declared(tree, raw):
    counts = _bindings(tree)
    # AST column offsets are UTF-8 byte offsets, even after non-ASCII text.
    starts = [0, *(match.end() for match in re.finditer(rb"\r\n?|\n", raw))]
    for statement in tree.body:
        name = snapshot._assignment_name(statement)
        if name not in comparison.PARAMETERS or counts.get(name) != 1:
            continue
        target = statement.target if isinstance(statement, ast.AnnAssign) else statement.targets[0]
        line = starts[target.lineno - 1]
        if raw[line + target.col_offset:line + target.end_col_offset] != name.encode():
            continue  # Do not offer Unicode aliases normalized by the Python parser.
        literal = _span(raw, starts, statement.value)
        if literal is not None:
            yield name, literal


def _inspect(code):
    if type(code) is not str:
        raise ValueError(_INVALID)
    try:
        raw = code.encode()
        return raw, dict(_declared(ast.parse(code), raw))
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        raise ValueError(_INVALID) from None


def parameters(code):
    """Return the editable subset of the existing snapshot parameter vocabulary."""
    _, literals = _inspect(code)
    return {name: item.value for name, item in literals.items()}


def _parse(text, original):
    if type(text) is not str or not _JSON.fullmatch(text):
        raise ValueError(_INVALID)
    value = json.loads(text)
    if not _exact(text, value):
        raise ValueError(_INVALID)
    if type(original) is float and type(value) is int:
        return float(text)
    return value


def _new_value(old, value):
    if type(value) is not type(old) or not comparison.is_parameter(value) or value == old:
        raise ValueError(_INVALID)
    return value


def _changes(literals, request, *, raw=False):
    if type(request) is not dict or not request:
        raise ValueError(_INVALID)
    result = {}
    for key, payload in request.items():
        if type(key) is not str or key not in literals:
            raise ValueError(_INVALID)
        old = literals[key].value
        result[key] = _new_value(old, _parse(payload, old) if raw else payload)
    return result


def parse_changes(code, raw):
    """Validate original JSON spellings before a browser or decoder can round them."""
    _, literals = _inspect(code)
    return _changes(literals, raw, raw=True)


def replace(code, changes):
    """Return a new string. No execution, formatting, path rewriting or file access."""
    source, literals = _inspect(code)
    values = _changes(literals, changes)
    for name in sorted(values, key=lambda key: literals[key].start, reverse=True):
        item = literals[name]
        source = source[:item.start] + repr(values[name]).encode() + source[item.end:]
    return source.decode()
