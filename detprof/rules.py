"""DetProf v3.1 — правила языка контрактов: 8 предикатов, 4 равенства, отказ.

Часть 2 языка контрактов (конституция <7_CONTRACTS>), закрытый набор:
  ПРЕДИКАТЫ: len_min len_max unique not_null sorted range regex_match all_items
             формат: {"op":..., "field":..., аргументы}
  EQ-ПРАВИЛА: bytes | float_tol[:R] | set | canonical_json
  ОТКАЗ (refusal): {"type": "<ИмяИсключения>", "msg_prefix": "<префикс>"}
Уточнение семантики all_items: элемент не None; с полем "spec" — сверяется
с под-схемой (detprof.schema.validate). regex_match = re.fullmatch.
Схемы и валидатор — detprof/schema.py. Приёмка: python -m detprof.rules.
"""
import json
import re
import sys

from detprof.schema import validate


def check_invariants(value, invariants):
    """8 предикатов каталога; ошибки — списком, [] — всё выполняется."""
    errs = []
    for inv in invariants or []:
        errs += _pred(value, inv)
    return errs


def _rows(value):
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _fval(item, inv):
    field = inv.get("field")
    return item.get(field) if field and isinstance(item, dict) else item


def _pred(value, inv):
    """Один предикат каталога; неизвестное имя -> ошибка, не исключение."""
    op, rows = inv.get("op"), _rows(value)
    field = inv.get("field")
    if op == "len_min":
        bad = len(rows) < inv["arg"]
        return [f"len_min({inv['arg']}): длина {len(rows)}"] if bad else []
    if op == "len_max":
        measured = value if isinstance(value, (str, bytes, bytearray)) else rows
        length = len(measured)
        bad = length > inv["arg"]
        return [f"len_max({inv['arg']}): длина {length}"] if bad else []
    if op == "unique":
        keys = [_fval(r, inv) for r in rows]
        dup = sorted({repr(k) for k in keys if keys.count(k) > 1})
        return [f"unique({field}): дубли {dup}"] if dup else []
    if op == "not_null":
        bad = [i for i, r in enumerate(rows) if _fval(r, inv) is None]
        return [f"not_null({field}): None в строках {bad}"] if bad else []
    if op == "sorted":
        keys = [_fval(r, inv) for r in rows]
        ok = keys == sorted(keys)
        return [] if ok else [f"sorted({field}): порядок нарушен"]
    if op == "range":
        lo, hi = inv.get("min"), inv.get("max")
        bad = [i for i, r in enumerate(rows) if not (lo <= _fval(r, inv) <= hi)]
        return [f"range({field}, {lo}..{hi}): вне диапазона {bad}"] if bad else []
    if op == "regex_match":
        bad = [i for i, r in enumerate(rows)
               if re.fullmatch(inv["pat"], str(_fval(r, inv))) is None]
        return [f"regex_match({field}): не совпали {bad}"] if bad else []
    if op == "all_items":
        bad = [i for i, r in enumerate(rows)
               if r is None or (inv.get("spec") and validate(r, inv["spec"]))]
        return [f"all_items: битые элементы {bad}"] if bad else []
    return [f"неизвестный предикат: {op!r}"]


def _as_bytes(value):
    raw = value.encode("utf-8") if isinstance(value, str) else bytes(value)
    return raw.replace(b"\r\n", b"\n")


def _tol_eq(a, b, rel):
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= max(1e-12, rel * max(abs(a), abs(b)))
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_tol_eq(x, y, rel) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_tol_eq(a[k], b[k], rel) for k in a)
    return a == b


def _canon(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def equal(expected, actual, rule):
    """Равенство по правилу: bytes | float_tol[:R] | set | canonical_json."""
    name, _, arg = rule.partition(":")
    if name == "bytes":
        return _as_bytes(expected) == _as_bytes(actual)
    if name == "canonical_json":
        return _canon(expected) == _canon(actual)
    if name == "set":
        try:
            return {_canon(x) for x in expected} == {_canon(x) for x in actual}
        except TypeError:
            return False
    if name == "float_tol":
        return _tol_eq(expected, actual, float(arg) if arg else 1e-9)
    raise ValueError(f"неизвестное правило равенства: {rule!r}")


def check_refusal(exc, refusal):
    """Отказ по контракту: тип исключения И префикс сообщения совпали."""
    return (type(exc).__name__ == refusal.get("type")
            and str(exc).startswith(refusal.get("msg_prefix", "")))


# Самопроверка W03 (бонус к 10 контрольным из schema.py). Ожидания — здесь.
CHECKS = [
    ("float_tol: 0.1+0.2 ~ 0.3",
     equal(0.1 + 0.2, 0.3, "float_tol")),
    ("canonical_json: порядок ключей не важен",
     equal({"a": 1, "b": 2}, {"b": 2, "a": 1}, "canonical_json")),
    ("set: [1,2] == [2,1]",
     equal([1, 2], [2, 1], "set")),
    ("unique: дубль id пойман",
     bool(check_invariants([{"id": 1}, {"id": 1}],
                           [{"op": "unique", "field": "id"}]))),
    ("refusal: ValueError + префикс 'empty'",
     check_refusal(ValueError("empty rows"),
                   {"type": "ValueError", "msg_prefix": "empty"})),
]


def selftest():
    """Бонус-приёмка: eq-правила, предикаты, контракт отказа."""
    fails = [name for name, ok in CHECKS if not ok]
    print(f"бонус eq/pred/refusal: {len(CHECKS) - len(fails)}/{len(CHECKS)}"
          f"; фейлы: {fails or 'нет'}")
    return 30 if fails else 0


if __name__ == "__main__":
    sys.exit(selftest())
