"""Keep split implementations bound to the public module's live configuration and hooks."""
from types import FunctionType


def bind_modules(namespace, *modules):
    """Prefer explicit facade definitions, then the first definition in import order."""
    for module in modules:
        for name, value in vars(module).items():
            if name.startswith("__") or name in namespace:
                continue
            if isinstance(value, FunctionType) and value.__module__ == module.__name__:
                bound = FunctionType(value.__code__, namespace, value.__name__, value.__defaults__, value.__closure__)
                bound.__kwdefaults__ = value.__kwdefaults__
                bound.__annotations__ = dict(value.__annotations__)
                bound.__qualname__ = value.__qualname__
                bound.__dict__.update(value.__dict__)
                value = bound
            namespace[name] = value
