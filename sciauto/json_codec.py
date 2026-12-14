"""Unambiguous JSON for local requests and durable project state."""
import json
import math


def _finite_number(text):
    number = float(text)
    if not math.isfinite(number):
        raise ValueError("非有限数值")
    return number


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("JSON 字段重复")
    return result


def strict_loads(raw):
    try:
        return json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_finite_number, parse_float=_finite_number)
    except RecursionError as exc:
        raise ValueError("JSON 嵌套过深") from exc
