"""Conservative Python path analysis for the tool permission cascade.

All snippets remain data. Public entry and policy-dependent helpers are functions
so the permissions facade binds them to the same live rules as the other guards.
"""
from __future__ import annotations

import ast
from itertools import product
import os
from pathlib import Path
import re
from string import Formatter as _Formatter


_PY_CHOICES = 16
_PY_PATH_LENGTH = 4096
_PY_EXTRA_MODULES = frozenset({
    "operator", "marshal", "types", "cffi", "timeit", "cProfile", "profile", "shelve", "dill", "cloudpickle",
})
_PY_EXTRA_CALLS = frozenset({
    "methodcaller", "attrgetter", "itemgetter", "partial", "partialmethod", "vars", "globals", "locals",
    "fchdir", "fchmod", "fchown", "ftruncate", "fdopen", "chdir", "chroot", "breakpoint", "format_map",
})
_PY_DECORATORS = frozenset({
    "dataclass", "property", "staticmethod", "classmethod", "lru_cache", "cache", "cached_property",
    "abstractmethod", "contextmanager", "total_ordering", "wraps", "no_grad", "inference_mode", "enable_grad",
    "compile", "jit", "njit", "vectorize", "guvectorize", "vmap", "pmap", "grad", "value_and_grad",
    "fixture", "parametrize", "skip", "skipif", "xfail",
})
_PY_DECORATOR_ROOTS = {"torch", "numba", "jax", "pytest", "functools", "contextlib", "dataclasses", "abc", "typing"}
_PY_OPEN_MODULES = {
    "io", "_io", "_pyio", "gzip", "bz2", "lzma", "tarfile", "zipfile", "builtins",
    "codecs", "dbm", "shelve", "sqlite3", "wave", "fileinput",
}
_PY_RAW_OPEN = {"os", "posix", "nt"}
_PY_OPEN = {"open", "FileIO", "ZipFile", "TarFile"}
_PY_UNPACK = {"extract", "extractall", "unpack_archive"}
_PY_PATH_CTORS = {"Path", "PosixPath", "WindowsPath", "PurePath", "PurePosixPath", "PureWindowsPath", "join"}
_PY_DYNAMIC_NAMES = {
    "eval", "exec", "compile", "__import__", "getattr", "setattr", "delattr", "vars", "globals", "locals",
    "open", "breakpoint", "input",
}
_PY_SAFE_DUNDERS = {
    "__name__", "__doc__", "__version__", "__all__", "__init__", "__new__", "__repr__", "__str__",
    "__len__", "__iter__", "__enter__", "__exit__",
}


class _PyScan:
    """One invocation owns its bindings, aliases and ordered candidate lists."""

    def __init__(self, root):
        self.root = root
        self.env: dict[str, set[str]] = {}
        self.modules: dict[str, str] = {}
        self.functions: dict[str, tuple[str, str]] = {}
        self.tainted: set[str] = set()
        self.writes: list[str] = []
        self.reads: list[str] = []
        self.scripts: list[str] = []
        self.dynamic = False

    def owner(self, node):
        name = node.id if isinstance(node, ast.Name) else ""
        return self.modules.get(name, name)


def _py_unknown():
    return {_UNRESOLVED_MUT_SENTINEL}


def _py_unresolved(values):
    return not values or _UNRESOLVED_MUT_SENTINEL in values or _VAULT_SAFE_GLOB_SENTINEL in values


def _py_cap(value):
    return value if len(value) <= _PY_PATH_LENGTH else _UNRESOLVED_MUT_SENTINEL


def _py_drive(path):
    return len(path) >= 2 and path[1] == ":" and path[0].isalpha()


def _py_pair(left, right):
    if not right:
        return {_py_cap(left)}
    if right.startswith(("~", "\\\\", "//")) or _py_drive(right):
        return {_py_cap(right)}
    if right.startswith(("/", "\\")):
        paths = {_py_cap(right)}
        if _py_drive(left):
            paths.add(_py_cap(left[:2] + "/" + right.lstrip("/\\")))
        return paths
    return {_py_cap(left.rstrip("/\\") + "/" + right if left else right)}


def _py_join(left, right):
    if _py_unresolved(left) or _py_unresolved(right):
        return _py_unknown()
    paths = set()
    for a, b in product(left, right):
        paths.update(_py_pair(a, b))
        if len(paths) > _PY_CHOICES:
            return _py_unknown()
    return paths


def _py_path(scan, parts):
    result = _py_values(scan, parts[0])
    if _py_unresolved(result):
        return _py_unknown()
    for arg in parts[1:]:
        result = _py_join(result, _py_values(scan, arg))
        if _UNRESOLVED_MUT_SENTINEL in result:
            return _py_unknown()
    return result


def _py_glob_files(paths, root, hooks, is_link):
    from workbench.provenance import BLIND_PLACEHOLDER_BYTES as placeholder

    matched = set()
    for index, path in enumerate(paths):
        if index >= 128 or is_link(path):
            return _py_unknown()
        rel = hooks._rel_under_root_ci_safe(path, root)
        if not rel or rel[0].lower() == ".sciauto":
            continue
        if path.is_file() and path.stat().st_size == len(placeholder) and path.read_bytes() == placeholder:
            continue
        matched.add("/".join(rel))
        if len(matched) > _PY_CHOICES:
            return _py_unknown()
    return matched or {_VAULT_SAFE_GLOB_SENTINEL}


def _py_glob(root, base, pattern, recursive):
    if root is None or not pattern or ".." in base or ".." in pattern or pattern.startswith(("/", "\\")):
        return _py_unknown()
    from workbench import hooks
    from workbench.event_log import is_reparse_or_link

    try:
        folder = root / base.replace("\\", "/").strip("/")
        if is_reparse_or_link(folder) or not folder.exists():
            return {_VAULT_SAFE_GLOB_SENTINEL}
        folder = Path(hooks._strip_win32_extended_prefix(str(folder.resolve())))
        if hooks._rel_under_root_ci_safe(folder, root) is None:
            return _py_unknown()
        paths = folder.rglob(pattern) if recursive else folder.glob(pattern)
        return _py_glob_files(paths, root, hooks, is_reparse_or_link)
    except (OSError, ValueError, NotImplementedError):
        # pathlib rejects empty, malformed or absolute patterns on different Python versions.
        return _py_unknown()


def _py_glob_call(scan, fn, arg):
    module_call = fn.attr == "glob" and scan.owner(fn.value) == "glob"
    base = {"."} if module_call else _py_values(scan, fn.value)
    pattern = _py_values(scan, arg)
    if len(base) != 1 or len(pattern) != 1 or _py_unresolved(base) or _py_unresolved(pattern):
        return _py_unknown()
    return _py_glob(scan.root, next(iter(base)), next(iter(pattern)), fn.attr == "rglob")


def _py_literal(value):
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("utf-8", errors="surrogateescape")
    return {_py_cap(str(value))} if isinstance(value, (str, int, float)) else set()


def _py_concat(left, right, op):
    if _py_unresolved(left) or _py_unresolved(right) or len(left)*len(right) > _PY_CHOICES:
        return set()
    if isinstance(op, ast.Div):
        return _py_join(left, right)
    return {_py_cap(a+b) for a, b in product(left, right)}


def _py_repeat(scan, node):
    for count, arg in ((node.left, node.right), (node.right, node.left)):
        if isinstance(count, ast.Constant) and isinstance(count.value, int) and 0 <= count.value <= _PY_PATH_LENGTH:
            values = _py_values(scan, arg)
            if _py_unresolved(values):
                break
            return {v*count.value if len(v)*count.value <= _PY_PATH_LENGTH else _UNRESOLVED_MUT_SENTINEL
                    for v in values}
    return _py_unknown()


def _py_fstring_field(scan, field):
    # The binding table stores spellings, so it cannot distinguish 7 from "7".
    # Only literal values retain enough type information for conversions or padding.
    if not isinstance(field.value, (ast.Constant, ast.UnaryOp)):
        if field.conversion == -1 and field.format_spec is None:
            return _py_values(scan, field.value)
        return _py_unknown()
    specs = _py_values(scan, field.format_spec) if field.format_spec is not None else {""}
    if _py_unresolved(specs):
        return _py_unknown()
    formatter = _PyPathFormatter()
    try:
        value = ast.literal_eval(field.value)
        if field.conversion != -1:
            value = formatter.convert_field(value, chr(field.conversion))
        return {_py_cap(formatter.format_field(value, spec)) for spec in specs}
    except (ValueError, TypeError, OverflowError):
        return _py_unknown()


def _py_strings(scan, parts, separators):
    if _py_unresolved(separators):
        return _py_unknown()
    result = {""}
    for index, part in enumerate(parts):
        values = _py_fstring_field(scan, part) if isinstance(part, ast.FormattedValue) else _py_values(scan, part)
        if _py_unresolved(values) or len(result)*len(separators)*len(values) > _PY_CHOICES:
            return _py_unknown()
        result = {_py_cap(a + (sep if index else "") + b) for a, sep, b in product(result, separators, values)}
    return result


def _py_combinations(scan, args):
    count = 1
    groups = []
    for arg in args:
        values = _py_values(scan, arg)
        count *= len(values)
        if _py_unresolved(values) or count > _PY_CHOICES:
            return []
        groups.append(values)
    return list(product(*groups))


def _py_percent(scan, node):
    templates = _py_values(scan, node.left)
    if _py_unresolved(templates):
        return set()
    if isinstance(node.right, ast.Tuple):
        args = _py_combinations(scan, node.right.elts) if node.right.elts else []
    else:
        args = _py_values(scan, node.right)
        if _py_unresolved(args):
            return _py_unknown()
    return {_py_render(t, a) for t, a in product(templates, args)} or _py_unknown()


def _py_format(scan, call):
    templates = _py_values(scan, call.func.value)
    keys = [kw.arg for kw in call.keywords]
    args = _py_combinations(scan, [*call.args, *(kw.value for kw in call.keywords)])
    if _py_unresolved(templates) or not args or len(templates)*len(args) > _PY_CHOICES:
        return _py_unknown()
    n = len(call.args)
    return {_py_render(t, a[:n], dict(zip(keys, a[n:]))) for t, a in product(templates, args)}


class _PyPathFormatter(_Formatter):
    def format_field(self, value, spec):
        # Nested specifiers have already resolved. Bound widths before allocating padding.
        if re.search(r"[^\D0]\d{4}", spec):
            raise ValueError("Path format too wide")
        return format(value, spec)


def _py_render(template, args, kwargs=None):
    try:
        if kwargs is None:
            if re.search(r"%[-+# 0]*[1-9]\d{4}", template.replace("%%", "")):
                return _UNRESOLVED_MUT_SENTINEL
            return _py_cap(template % args)
        if re.search(r"\{[^}]*[\[.]", template):
            return _UNRESOLVED_MUT_SENTINEL
        return _py_cap(_PyPathFormatter().vformat(template, args, kwargs))
    except (IndexError, KeyError, ValueError, TypeError, OverflowError):
        return _UNRESOLVED_MUT_SENTINEL


def _py_binary(scan, node):
    if isinstance(node.op, (ast.Add, ast.Div)):
        return _py_concat(_py_values(scan, node.left), _py_values(scan, node.right), node.op)
    if isinstance(node.op, ast.Mult):
        return _py_repeat(scan, node)
    if isinstance(node.op, ast.Mod):
        return _py_percent(scan, node)
    return set()


def _py_conditional(scan, node):
    yes, no = _py_values(scan, node.body), _py_values(scan, node.orelse)
    if _py_unresolved(yes) or _py_unresolved(no) or len(yes)+len(no) > _PY_CHOICES:
        return _py_unknown()
    return yes | no


def _py_values(scan, node):
    if isinstance(node, ast.Constant):
        return _py_literal(node.value)
    if isinstance(node, ast.Name):
        return scan.env.get(node.id, set())
    if isinstance(node, ast.JoinedStr):
        return _py_strings(scan, node.values, {""})
    if isinstance(node, ast.BinOp):
        return _py_binary(scan, node)
    if isinstance(node, ast.IfExp):
        return _py_conditional(scan, node)
    if isinstance(node, ast.Call):
        return _py_call_value(scan, node)
    return set()


def _py_unpack(call):
    return any(isinstance(a, ast.Starred) for a in call.args) or any(kw.arg is None for kw in call.keywords)


def _py_method_value(scan, call):
    fn, args = call.func, call.args
    single = len(args) == 1 and not call.keywords
    if fn.attr in ("glob", "rglob") and single:
        return _py_glob_call(scan, fn, args[0])
    if fn.attr == "join" and single:
        seq = args[0]
        if not isinstance(seq, (ast.List, ast.Tuple)) or not 1 <= len(seq.elts) <= _PY_CHOICES:
            return _py_unknown()
        return _py_strings(scan, seq.elts, _py_values(scan, fn.value))
    if fn.attr == "format":
        return _py_format(scan, call)
    if fn.attr == "joinpath":
        if not 1 <= len(args) <= 8 or call.keywords:
            return _py_unknown()
        return _py_path(scan, [fn.value, *args])
    if fn.attr == "as_posix" and not args and not call.keywords:
        return _py_values(scan, fn.value) or _py_unknown()
    return None


def _py_expand(values):
    paths = set()
    for value in values:
        if _py_unresolved({value}):
            paths.add(_UNRESOLVED_MUT_SENTINEL)
        else:
            paths.update((_py_cap(value), _py_cap(os.path.expanduser(value))))
    return paths or _py_unknown()


def _py_call_value(scan, call):
    if _py_unpack(call):
        return _py_unknown()
    fn = call.func
    if isinstance(fn, ast.Attribute):
        result = _py_method_value(scan, call)
        if result is not None:
            return result
        name = fn.attr
    else:
        name = fn.id if isinstance(fn, ast.Name) else ""
    name = scan.functions.get(name, ("", name))[1]
    if name in _PY_PATH_CTORS:
        if call.keywords or len(call.args) > 8:
            return _py_unknown()
        if not call.args:
            return {"."} if name != "join" else _py_unknown()
        return _py_path(scan, call.args)
    if name in ("expanduser", "str", "fspath") and len(call.args) == 1 and not call.keywords:
        values = _py_values(scan, call.args[0])
        return _py_expand(values) if name == "expanduser" else values or _py_unknown()
    return set()


def _py_integer(node):
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        if isinstance(node.operand, ast.Constant) and isinstance(node.operand.value, int):
            return -node.operand.value


def _py_range(args):
    numbers = [_py_integer(arg) for arg in args]
    if not 1 <= len(numbers) <= 3 or None in numbers or numbers[2:] == [0]:
        return _py_unknown()
    # Slice before len: Python ranges can exceed platform ssize_t.
    values = range(*numbers)[:33]
    return {str(i) for i in values} if 0 < len(values) <= 32 else _py_unknown()


def _py_iter(scan, node):
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        if not 1 <= len(node.elts) <= 32 or any(isinstance(e, ast.Starred) for e in node.elts):
            return _py_unknown()
        result = set()
        for elt in node.elts:
            values = _py_values(scan, elt)
            result.update(_py_unknown() if _py_unresolved(values) else values)
        return result
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name) and node.func.id == "range" and not node.keywords:
            return _py_range(node.args)
        if isinstance(node.func, ast.Attribute) and node.func.attr in ("glob", "rglob"):
            return _py_values(scan, node) or _py_unknown()
    return _py_unknown()


def _py_safe_decorator(node):
    if isinstance(node, ast.Call):
        for part in ast.walk(node):
            if isinstance(part, ast.Call) and part is not node:
                return False
            if isinstance(part, ast.Name) and part.id in ("exec", "eval", "compile", "__import__", "open"):
                return False
        node = node.func
    if isinstance(node, ast.Name):
        return node.id in _PY_DECORATORS
    if not isinstance(node, ast.Attribute):
        return False
    if isinstance(node.value, ast.Name) and node.attr in ("setter", "deleter"):
        return True
    root = node.value
    while isinstance(root, ast.Attribute):
        root = root.value
    return node.attr in _PY_DECORATORS and isinstance(root, ast.Name) and root.id in _PY_DECORATOR_ROOTS


def _py_class(scan, node):
    if node.keywords:
        scan.dynamic = True
    for stmt in node.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scan.tainted.add(stmt.name)
        else:
            scan.tainted.update(n.id for n in ast.walk(stmt) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))


def _py_scope(scan, node):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        if not all(map(_py_safe_decorator, node.decorator_list)):
            scan.dynamic = True
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        args = node.args
        for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg):
            if arg:
                scan.env[arg.arg] = _py_unknown()
    elif isinstance(node, ast.ClassDef):
        _py_class(scan, node)
    elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
        scan.env[node.name] = _py_unknown()
    elif isinstance(node, ast.MatchMapping) and node.rest:
        scan.env[node.rest] = _py_unknown()


def _py_dynamic_module(module):
    return module in _PY_DYN_EXEC_MODULES or module in _PY_EXTRA_MODULES


def _py_import(scan, node):
    if isinstance(node, ast.Import):
        for alias in node.names:
            module = alias.name.split(".", 1)[0]
            scan.modules[alias.asname or module] = module
            scan.dynamic |= _py_dynamic_module(module)
        return
    owner = (node.module or "").split(".", 1)[0]
    scan.dynamic |= _py_dynamic_module(owner)
    for alias in node.names:
        scan.functions[alias.asname or alias.name] = (owner, alias.name)
        if alias.name in _PY_DYN_EXEC_MODULES or alias.name in _PY_DYN_EXEC_CALLS or alias.name in _PY_EXTRA_CALLS:
            scan.dynamic = True


def _py_bind(scan, target, values):
    if isinstance(target, ast.Name):
        merged = scan.env.get(target.id, set()) | (values or _py_unknown())
        scan.env[target.id] = _py_unknown() if len(merged) > _PY_CHOICES else merged
        return
    for part in ast.walk(target):
        if isinstance(part, ast.Name):
            scan.env[part.id] = scan.env.get(part.id, set()) | _py_unknown()
        elif isinstance(part, ast.Attribute):
            scan.tainted.add(part.attr)


def _py_assign(scan, node):
    values = _py_values(scan, node.value)
    for target in node.targets:
        if isinstance(node.value, ast.Name) and node.value.id in scan.modules and isinstance(target, ast.Name):
            scan.modules[target.id] = scan.modules[node.value.id]
        _py_bind(scan, target, values)


def _py_augmented(scan, node):
    target = node.target
    if not isinstance(target, ast.Name) or not isinstance(node.op, (ast.Add, ast.Div)):
        return _py_bind(scan, target, set())
    current = scan.env.get(target.id, _py_unknown())
    more = _py_concat(current, _py_values(scan, node.value), node.op)
    if more:
        _py_bind(scan, target, more)
    else:
        scan.env[target.id] = current | _py_unknown()


def _py_binding(scan, node):
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        _py_import(scan, node)
    elif isinstance(node, ast.Assign):
        _py_assign(scan, node)
    elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)):
        _py_bind(scan, node.target, _py_values(scan, node.value))
    elif isinstance(node, ast.AugAssign):
        _py_augmented(scan, node)
    elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
        _py_bind(scan, node.target, _py_iter(scan, node.iter))
    elif isinstance(node, (ast.With, ast.AsyncWith)):
        for item in node.items:
            if item.optional_vars is not None:
                _py_bind(scan, item.optional_vars, set())


def _py_converge(scan, nodes):
    """Bindings include loop back-edges and forward references. Never mutate a bound set in place."""
    bindings = [n for n in nodes if isinstance(n, (ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign,
                ast.NamedExpr, ast.AugAssign, ast.For, ast.AsyncFor, ast.comprehension, ast.With, ast.AsyncWith))]
    for _ in range(5):
        before = (scan.env.copy(), scan.modules.copy(), scan.functions.copy(), scan.tainted.copy())
        for node in bindings:
            _py_binding(scan, node)
        if (scan.env, scan.modules, scan.functions, scan.tainted) == before:
            return
    for name, values in scan.env.items():
        if values != before[0].get(name):
            scan.env[name] = values | _py_unknown()


def _py_guarded(module, name, guarded):
    return _py_dynamic_module(module) or name in guarded or name.startswith("read_")


def _py_attribute_ref(scan, node, direct, guarded):
    if node.attr.startswith("__") and node.attr not in _PY_SAFE_DUNDERS:
        return True
    if node in direct or not isinstance(node.ctx, ast.Load):
        return False
    return node.attr in scan.tainted or _py_guarded(scan.owner(node.value), node.attr, guarded)


def _py_name_ref(scan, node, allowed, guarded):
    if node.id in _PY_DYNAMIC_NAMES:
        return True
    if node.id in scan.functions:
        return _py_guarded(*scan.functions[node.id], guarded)
    return node.id in scan.modules and node not in allowed


def _py_dynamic_refs(scan, nodes, calls):
    direct = {call.func for call in calls}
    allowed = {n.value for n in nodes if isinstance(n, ast.Attribute)}
    allowed.update(n.value for n in nodes if isinstance(n, ast.Assign) and isinstance(n.value, ast.Name)
                   and all(isinstance(t, ast.Name) for t in n.targets))
    guarded = (_PY_DYN_EXEC_CALLS | _PY_EXTRA_CALLS | _PY_SINGLE_TARGET_FUNCS | _PY_BOTH_TARGET_FUNCS
               | _PY_DEST_ARG1_FUNCS | _PY_SELF_MUTATE_METHODS | _PY_EXPORT_ARG0_METHODS | _PY_OPEN | _PY_UNPACK
               | {"save", "dump", "loads", "load", "Unpickler", "format", "format_map", "timeit", "repeat"})
    for node in nodes:
        if isinstance(node, ast.Attribute) and _py_attribute_ref(scan, node, direct, guarded):
            return True
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node not in direct:
            if _py_name_ref(scan, node, allowed, guarded):
                return True
    return False


def _py_keyword(call, *names):
    return next((kw.value for kw in call.keywords if kw.arg in names), None)


def _py_arg(call, index, *names):
    return call.args[index] if len(call.args) > index else _py_keyword(call, *names)


def _py_targets(scan, expr):
    return _py_values(scan, expr) or _py_unknown()


def _py_write_mode(scan, node, unpack):
    if unpack or node is None:
        return unpack
    modes = _py_values(scan, node)
    return _py_unresolved(modes) or any(set("wax+").intersection(mode) for mode in modes)


def _py_open_target(scan, target, mode, unpack):
    paths = _py_targets(scan, target)
    scan.reads.extend(paths)
    if _py_write_mode(scan, mode, unpack):
        scan.writes.extend(paths)


def _py_open(scan, call, owner, name, method, unpack):
    if owner in _PY_RAW_OPEN and (method or name == "open"):
        target = call.args[0] if call.args and not unpack else _py_keyword(call, "path")
        _py_open_target(scan, target, None, True)
        scan.writes.append(_UNRESOLVED_MUT_SENTINEL)
        return
    receiver = method and name == "open" and owner not in _PY_OPEN_MODULES
    keys = ("file", "filename", "name") if method else ("file", "name")
    # An unknown receiver may implement either a module-style open or Path.open.
    if not receiver or len(call.args) >= 2 or _py_keyword(call, *keys) is not None:
        _py_open_target(scan, _py_arg(call, 0, *keys), _py_arg(call, 1, "mode"), unpack)
    if receiver:
        _py_open_target(scan, call.func.value, _py_arg(call, 0, "mode"), unpack)


def _py_archive_or_dynamic(scan):
    scan.writes.append(_UNRESOLVED_MUT_SENTINEL)
    scan.reads.append(_UNRESOLVED_MUT_SENTINEL)


def _py_path_args(scan, call, *keywords):
    for expr in call.args[:2]:
        scan.writes.extend(_py_targets(scan, expr))
    for key in keywords:
        expr = _py_keyword(call, key)
        if expr is not None:
            scan.writes.extend(_py_targets(scan, expr))


def _py_writer(scan, call, owner, name, method, unpack):
    if method and name in _PY_SELF_MUTATE_METHODS:
        if unpack:
            scan.writes.append(_UNRESOLVED_MUT_SENTINEL)
        if owner not in _PY_RAW_OPEN and owner != "shutil":
            scan.writes.extend(_py_targets(scan, call.func.value))
        if name not in ("write_text", "write_bytes"):
            _py_path_args(scan, call, "src", "dst", "path", "target")
    elif name in _PY_BOTH_TARGET_FUNCS:
        if unpack or (len(call.args) < 2 and not (_py_keyword(call, "src") and _py_keyword(call, "dst"))):
            scan.writes.append(_UNRESOLVED_MUT_SENTINEL)
        _py_path_args(scan, call, "src", "dst")
    else:
        spec = _py_output_arg(owner, name, method)
        if spec is None:
            return
        if unpack:
            scan.writes.append(_UNRESOLVED_MUT_SENTINEL)
        if name in _PY_DEST_ARG1_FUNCS:
            scan.reads.extend(_py_targets(scan, _py_arg(call, 0, "src")))
        scan.writes.extend(_py_targets(scan, _py_arg(call, *spec)))


def _py_output_arg(owner, name, method):
    if method and name in _PY_EXPORT_ARG0_METHODS:
        return 0, "path_or_buf", "fname", "file", "excel_writer"
    if method and name == "save":
        return (1, "f", "fp") if owner in ("torch", "Image") else (0, "file", "fname", "fp")
    if method and name == "dump" and owner in ("pickle", "json", "yaml", "toml", "joblib"):
        return 1, "fp", "file", "filename"
    if name in _PY_SINGLE_TARGET_FUNCS:
        return 0, "path", "name", "database"
    if name in _PY_DEST_ARG1_FUNCS:
        return 1, "dst"


def _py_script(scan, source):
    if not isinstance(source, ast.Call) or not isinstance(source.func, ast.Attribute):
        return set()
    reader = source.func.value
    if source.func.attr in ("read_text", "read_bytes"):
        return _py_values(scan, reader)
    if source.func.attr == "read" and isinstance(reader, ast.Call) and reader.args:
        if isinstance(reader.func, ast.Name) and reader.func.id == "open":
            return _py_values(scan, reader.args[0])
    return set()


def _py_dynamic_call(owner, name):
    if _py_dynamic_module(owner) or name in _PY_DYN_EXEC_CALLS or name in _PY_EXTRA_CALLS:
        return True
    if owner in ("pickle", "_pickle", "marshal", "dill", "cloudpickle"):
        return name in ("load", "loads", "Unpickler")
    return owner == "yaml" and name in ("load", "unsafe_load", "full_load", "load_all", "unsafe_load_all")


def _py_record_script(scan, source):
    files = _py_script(scan, source)
    if _py_unresolved(files):
        scan.dynamic = True
    else:
        scan.scripts.extend(files)


def _py_call(scan, call):
    fn = call.func
    method = isinstance(fn, ast.Attribute)
    unpack = _py_unpack(call)
    if _py_keyword(call, "opener", "dir_fd", "src_dir_fd", "dst_dir_fd") is not None:
        scan.dynamic = True
    if method:
        owner, name = scan.owner(fn.value), fn.attr
        if name in scan.tainted or name.startswith("__"):
            scan.dynamic = True
            return
    elif isinstance(fn, ast.Name):
        if fn.id in scan.env or fn.id in scan.tainted:
            scan.dynamic = True
        owner, name = scan.functions.get(fn.id, ("", fn.id))
        if name in ("exec", "eval", "compile") and not owner and call.args and not unpack:
            return _py_record_script(scan, call.args[0])
    else:
        scan.dynamic = True
        return
    _py_effect(scan, call, owner, name, method, unpack)


def _py_effect(scan, call, owner, name, method, unpack):
    if _py_dynamic_call(owner, name):
        scan.dynamic = True
    elif name in _PY_UNPACK:
        _py_archive_or_dynamic(scan)
    elif name in _PY_OPEN:
        _py_open(scan, call, owner, name, method, unpack)
    elif method and name.startswith("read_"):
        target = (call.func.value if name in ("read_text", "read_bytes") else
                  _py_arg(call, 0, "filepath_or_buffer", "io", "path", "file", "fname"))
        scan.reads.extend(_py_unknown() if unpack else _py_targets(scan, target))
    else:
        _py_writer(scan, call, owner, name, method, unpack)


def _extract_python_mutated_paths(
    py_src: str,
    *,
    cur_rel_dir: str = "",
    ws_root: Path | None = None,
    allow_vault_placeholder_glob: bool = False,
) -> tuple[list[str], list[str], list[str], list[str]] | None:
    try:
        root = ws_root if allow_vault_placeholder_glob else None
        return _py_inspect(ast.parse(py_src), cur_rel_dir, root)
    except (SyntaxError, RecursionError):
        # The caller treats uninspectable source as unresolved for both reads and writes.
        return None


def _py_inspect(tree, cur_rel_dir, root):
    scan = _PyScan(root)
    imports, scan.dynamic = _extract_py_import_cands(tree, cur_rel_dir)
    nodes = tuple(ast.walk(tree))
    calls = [n for n in nodes if isinstance(n, ast.Call)]
    for node in nodes:
        _py_scope(scan, node)
    _py_converge(scan, nodes)
    if not scan.dynamic:
        scan.dynamic = _py_dynamic_refs(scan, nodes, calls)
    for call in calls:
        _py_call(scan, call)
    if scan.dynamic:
        _py_archive_or_dynamic(scan)
    return scan.writes, imports, scan.scripts, scan.reads
