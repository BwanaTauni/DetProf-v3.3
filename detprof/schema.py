"""DetProf v3.1 — мини-DSL схем и валидатор (часть 1 языка контрактов).

Закрытый набор типов (конституция <7_CONTRACTS>), ничего сверх него:
  int|float|str|bool|bytes|path|null|list[T]|dict{имя:схема,...}|T|U
  ограждения: int>=N, int<=N, float>=N, float<=N, str.len<=N, bytes.len<=N
Против тихих сбоев: bool НЕ int; dict без лишних полей; float принимает int;
path = непустая строка. Предикаты/равенство/отказ — см. detprof/rules.py.
Приёмка W03: python -m detprof.schema -> SELFTEST (10 контрольных значений).
"""
import re
import sys

NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def split_top(text, sep=","):
    """Разделение по sep только на верхнем уровне (скобки [] {} не дробятся)."""
    parts, depth, buf = [], 0, ""
    for ch in text:
        if ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append(buf)
            buf = ""
        else:
            buf += ch
    if buf:
        parts.append(buf)
    return [p.strip() for p in parts if p.strip()]


def _num(text, pos):
    m = NUM_RE.match(text, pos)
    if not m:
        raise ValueError(f"ожидалось число в {text!r} @{pos}")
    raw = m.group(0)
    return (float(raw) if "." in raw else int(raw)), m.end()


def _cmps(text, pos):
    lo = hi = None
    while pos < len(text) and text[pos] in "<>":
        op = text[pos:pos + 2]
        if op not in (">=", "<="):
            raise ValueError(f"неизвестное ограждение {op!r} в {text!r}")
        val, pos = _num(text, pos + 2)
        lo, hi = (val, hi) if op == ">=" else (lo, val)
    return lo, hi, pos


def _tail(spec, rest, text):
    if rest.strip():
        raise ValueError(f"мусор после типа: {text!r}")
    return spec


def _atom(text):
    """Атом схемы: примитив с ограждениями | list[T] | dict{имя:схема,...}."""
    text = text.strip()
    if text.startswith("list[") and text.endswith("]"):
        return ("list", parse_spec(text[5:-1]))
    if text.startswith("dict{") and text.endswith("}"):
        fields = {}
        for fdef in split_top(text[5:-1]):
            name, sep, sub = fdef.partition(":")
            if not sep or not name.strip() or not sub.strip():
                raise ValueError(f"поле dict без типа: {fdef!r}")
            fields[name.strip()] = parse_spec(sub)
        return ("dict", fields)
    if text.startswith("str"):
        rest = text[3:]
        if rest.startswith(".nonempty"):
            spec, rest = ("str", 1, None), rest[9:]
        elif rest.startswith(".len<="):
            n, pos = _num(rest, 6)
            spec, rest = ("str", 0, n), rest[pos:]
        else:
            spec, rest = ("str", 0, None), rest
        return _tail(spec, rest, text)
    for prim in ("float", "int"):
        if text.startswith(prim):
            lo, hi, pos = _cmps(text, len(prim))
            return _tail((prim, lo, hi), text[pos:], text)
    if text.startswith("bytes"):
        rest = text[5:]
        if rest.startswith(".len<="):
            n, pos = _num(rest, 6)
            return _tail(("bytes", n), rest[pos:], text)
    for prim in ("bool", "bytes", "path", "null"):
        if text == prim:
            return (prim,)
    raise ValueError(f"неизвестный тип: {text!r}")


def parse_spec(spec):
    """Разбор схемы: атом или union атомов (детерминированно)."""
    atoms = [_atom(a) for a in split_top(spec, "|")]
    return atoms[0] if len(atoms) == 1 else ("union", atoms)


def validate(value, spec):
    """Сверка значения со схемой: [] — валидно, иначе — список ошибок."""
    return _validate(value, parse_spec(spec) if isinstance(spec, str) else spec,
                     "value")


def _validate(value, spec, path):
    kind = spec[0]
    if kind == "union":
        for alt in spec[1]:
            if not _validate(value, alt, path):
                return []
        return [f"{path}: не подходит ни одному варианту union"]
    if kind == "null":
        return [] if value is None else [f"{path}: ждётся null"]
    if kind == "bool":
        return [] if type(value) is bool else [f"{path}: ждётся bool"]
    if kind == "int":
        return _range(value, spec, path, "int") if type(value) is int \
            else [f"{path}: ждётся int"]
    if kind == "float":
        ok = not isinstance(value, bool) and isinstance(value, (int, float))
        return _range(value, spec, path, "float") if ok \
            else [f"{path}: ждётся float"]
    if kind == "str":
        return _str(value, spec, path)
    if kind == "bytes":
        if not isinstance(value, (bytes, bytearray)):
            return [f"{path}: ждётся bytes"]
        maximum = spec[1] if len(spec) > 1 else None
        if maximum is not None and len(value) > maximum:
            return [f"{path}: bytes длиннее {maximum}"]
        return []
    if kind == "path":
        ok = isinstance(value, str) and bool(value)
        return [] if ok else [f"{path}: ждётся path (непустая строка)"]
    if kind == "list":
        if not isinstance(value, list):
            return [f"{path}: ждётся list"]
        errs = []
        for i, item in enumerate(value):
            errs += _validate(item, spec[1], f"{path}[{i}]")
        return errs
    if kind == "dict":
        return _dict(value, spec[1], path)
    raise ValueError(f"повреждённая схема: {spec!r}")


def _range(value, spec, path, name):
    _, lo, hi = spec
    if lo is not None and value < lo:
        return [f"{path}: {name} < {lo}"]
    if hi is not None and value > hi:
        return [f"{path}: {name} > {hi}"]
    return []


def _str(value, spec, path):
    if not isinstance(value, str):
        return [f"{path}: ждётся str"]
    _, minlen, maxlen = spec
    if len(value) < minlen:
        return [f"{path}: строка короче {minlen}"]
    if maxlen is not None and len(value) > maxlen:
        return [f"{path}: строка длиннее {maxlen}"]
    return []


def _dict(value, fields, path):
    if not isinstance(value, dict):
        return [f"{path}: ждётся dict"]
    errs = []
    for name, sub in fields.items():
        if name not in value:
            errs.append(f"{path}.{name}: поле отсутствует")
        else:
            errs += _validate(value[name], sub, f"{path}.{name}")
    errs += [f"{path}.{n}: лишнее поле" for n in value if n not in fields]
    return errs


# SELFTEST W03 — спецификация приёмки: (схема, значение, ожидание True=валидно).
SELFTEST = [
    ("int>=0", 5, True),
    ("int>=0", -5, False),                      # ниже ограждения
    ("list[dict{id:int, val:float>=0}]", [{"id": 1, "val": 0.5}], True),
    ("list[dict{id:int, val:float>=0}]", [{"id": 1, "val": -0.5}], False),
    ("str.nonempty", "x", True),
    ("str.nonempty", "", False),                # пустая строка
    ("str.len<=3", "abc", True),
    ("str.len<=3", "abcd", False),
    ("bytes.len<=3", b"abc", True),
    ("bytes.len<=3", b"abcd", False),
    ("int|str", "ok", True),
    ("int|str", 1.5, False),                    # float не входит в union
    ("dict{a:int}", {"a": 1, "b": 2}, False),   # лишнее поле
    ("bool", True, True),
]


def selftest():
    """Приёмка W03: 10 контрольных значений, вердикты == ожиданиям SELFTEST."""
    fails = [i for i, (sp, v, want) in enumerate(SELFTEST, 1)
             if (not validate(v, sp)) != want]
    total = len(SELFTEST)
    print(f"контрольные значения: {total - len(fails)}/{total}"
          f"; фейлы: {fails or 'нет'}")
    return 30 if fails else 0


if __name__ == "__main__":
    sys.exit(selftest())
