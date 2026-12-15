"""W06: fixtures — эталоны golden/poison и судья для проверок стенда.

Дерево (конституция <8_FIXTURES>):
  fixtures/golden/<node>/NN.in NN.out manifest.json   — эталонные пары
      manifest.json: {"eq": "<правило>", "eq_per_case": {"NN": "<правило>"}}
      eq: bytes|float_tol[:R]|set|canonical_json; для eq != bytes .in/.out — JSON.
  fixtures/poison/<node>/NN.in manifest.json          — битые пробы
      manifest.json: {"refusals": {"NN": {"type": ..., "msg_prefix": ...}}}
      Проба обязана получить РОВНО этот отказ; молчаливый fallback = RED.
  fixtures/_stand/NN.json  — заведомо НЕВАЛИДНЫЕ кейсы {"id", "spec",
      "value", "why"}; schema.validate обязан их отвергнуть. Кто-то прошёл
      -> стенд сломан (I-12), код 30.

ORIGIN (I-5): эталоны — только из спецификации и примеров заказчика; вывод
кода как источник .out ЗАПРЕЩЁН. Правка фикстур = волна FIXTURE.
"""
import json
import sys
import tempfile
from pathlib import Path

from detprof import rules, schema


def _parsed(raw, rule):
    """Для eq != bytes эталон — JSON-значение; иначе байты как есть."""
    if rule == "bytes":
        return raw
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return raw


def _manifest(path):
    """manifest.json каталога фикстур -> (манифест|None, проблемы)."""
    mpath = path / "manifest.json"
    if not mpath.is_file():
        return None, [f"{path.name}: нет manifest.json"]
    try:
        return json.loads(mpath.read_text(encoding="utf-8")), []
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, [f"{path.name}: manifest.json не читается ({exc})"]


def load_golden(path):
    """Эталонные пары NN.in/NN.out + правило eq из manifest.json."""
    path = Path(path)
    manifest, problems = _manifest(path)
    if manifest is None:
        return [], problems
    cases = []
    eq_default = manifest.get("eq", "bytes")
    per_case = manifest.get("eq_per_case", {})
    for in_file in sorted(path.glob("*.in")):
        name = in_file.stem
        out_file = path / f"{name}.out"
        if not out_file.is_file():
            problems.append(f"{path.name}/{name}: нет .out у эталона")
            continue
        eq = per_case.get(name, eq_default)
        cases.append({"id": name,
                      "input": in_file.read_bytes(),
                      "expected": _parsed(out_file.read_bytes(), eq),
                      "eq": eq})
    return cases, problems


def load_poison(path):
    """Битые пробы NN.in + ожидаемый отказ из manifest.json."""
    path = Path(path)
    manifest, problems = _manifest(path)
    if manifest is None:
        return [], problems
    cases = []
    refusals = manifest.get("refusals", {})
    for in_file in sorted(path.glob("*.in")):
        name = in_file.stem
        ref = refusals.get(name)
        if not isinstance(ref, dict) or "type" not in ref:
            problems.append(f"{path.name}/{name}: в манифесте нет отказа")
            continue
        cases.append({"id": name, "input": in_file.read_bytes(), "refusal": ref})
    return cases, problems


def _judge_golden(golden, run, violations):
    if golden is None:
        return
    if not golden.is_dir():
        violations.append(f"нет каталога эталонов {golden}")
        return
    cases, problems = load_golden(golden)
    violations += problems
    for c in cases:
        try:
            actual = run(c["input"])
        except Exception as exc:
            violations.append(f"эталон {c['id']}: неожиданный отказ "
                              f"{type(exc).__name__}: {exc}")
            continue
        if c["eq"] != "bytes" and isinstance(actual, (bytes, str)):
            raw = actual.encode("utf-8") if isinstance(actual, str) else actual
            actual = _parsed(raw, c["eq"])
        try:
            same = rules.equal(c["expected"], actual, c["eq"])
        except (TypeError, ValueError):
            same = False
        if not same:
            violations.append(f"эталон {c['id']}: расхождение с .out "
                              f"(eq={c['eq']})")


def _judge_poison(poison, run, violations):
    if poison is None:
        return
    if not poison.is_dir():
        violations.append(f"нет каталога проб {poison}")
        return
    cases, problems = load_poison(poison)
    violations += problems
    for c in cases:
        try:
            run(c["input"])
        except Exception as exc:
            if not rules.check_refusal(exc, c["refusal"]):
                violations.append(f"проба {c['id']}: отказ "
                                  f"{type(exc).__name__} не тот, ждали "
                                  f"{c['refusal'].get('type')}")
        else:
            violations.append(f"проба {c['id']}: молчаливый fallback "
                              f"— отказа не было")


def judge(golden, poison, run):
    """Судья: run(байты) -> байты|значение|исключение. [] — всё поймано.

    Эталон: выход обязан совпасть с .out по правилу eq (несравнимое —
    расхождение). Проба: отказ ровно тот, что в манифесте; молчание = RED.
    """
    violations = []
    _judge_golden(golden, run, violations)
    _judge_poison(poison, run, violations)
    return violations


def stand_check(root):
    """_stand: каждый кейс обязан быть ОТВЕРГНУТ валидатором.

    Кейс прошёл -> «стенд сломан» (I-12): вызывающий обязан дать код 30.
    """
    d = Path(root) / "fixtures" / "_stand"
    if not d.is_dir():
        return ["fixtures/_stand отсутствует — судья без контроля запрещён"]
    violations = []
    for f in sorted(d.glob("*.json")):
        try:
            case = json.loads(f.read_text(encoding="utf-8"))
            errors = schema.validate(case["value"], case["spec"])
        except Exception as exc:
            violations.append(f"_stand {f.name}: кейс не читается ({exc})")
            continue
        if not errors:
            violations.append(f"стенд сломан: _stand {f.name} прошёл валидацию")
    return violations


def _st_tree(base):
    """Демо-дерево фикстур: эталоны, пробы, один невалидный _stand-кейс."""
    fx = base / "fixtures"
    g = fx / "golden" / "demo"
    p = fx / "poison" / "demo"
    g.mkdir(parents=True)
    p.mkdir(parents=True)
    (fx / "_stand").mkdir()
    (g / "manifest.json").write_text(
        '{"eq": "bytes", "eq_per_case": {"02": "canonical_json"}}',
        encoding="utf-8")
    (g / "01.in").write_bytes(b"alpha")
    (g / "01.out").write_bytes(b"ALPHA")
    (g / "02.in").write_bytes(b'{"b": 2, "a": 1}')
    (g / "02.out").write_bytes(b'{"a": 1, "b": 2}')
    (p / "manifest.json").write_text(
        '{"refusals": {"01": {"type": "ValueError", "msg_prefix": "demo:"}}}',
        encoding="utf-8")
    (p / "01.in").write_bytes(b"boom")
    (fx / "_stand" / "01.json").write_text(
        '{"id": "01", "spec": "int>=0", "value": true, "why": "bool не int"}',
        encoding="utf-8")


def _demo_run(data):
    if data == b"alpha":
        return b"ALPHA"
    if data == b'{"b": 2, "a": 1}':
        return '{"a":1,"b":2}'
    raise ValueError("demo: неизвестный вход")


def selftest():
    """Контрольные значения судьи (приёмка W06): 9."""
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        _st_tree(base)
        g = base / "fixtures" / "golden" / "demo"
        p = base / "fixtures" / "poison" / "demo"
        cases, problems = load_golden(g)
        results.append(not problems and [c["id"] for c in cases] == ["01", "02"]
                       and cases[0]["eq"] == "bytes"
                       and cases[1]["eq"] == "canonical_json")
        pcases, pproblems = load_poison(p)
        results.append(not pproblems
                       and pcases[0]["refusal"]["type"] == "ValueError")
        results.append(judge(g, p, _demo_run) == [])
        (g / "01.out").write_bytes(b"PODMENA")
        v = judge(g, p, _demo_run)
        results.append(any("эталон 01: расхождение" in x for x in v))
        (g / "01.out").write_bytes(b"ALPHA")
        def always_fail(data):
            raise ValueError("demo: взрыв")
        v = judge(g, p, always_fail)
        results.append(any("неожиданный отказ" in x for x in v))
        v = judge(g, p, lambda data: b"silent")
        results.append(any("молчаливый fallback" in x for x in v))
        def wrong_type(data):
            raise KeyError("demo: x")
        v = judge(g, p, wrong_type)
        results.append(any("отказ KeyError не тот" in x for x in v))
        results.append(stand_check(base) == [])
        (base / "fixtures" / "_stand" / "02.json").write_text(
            '{"id": "02", "spec": "int>=0", "value": 5, "why": "валидный"}',
            encoding="utf-8")
        v = stand_check(base)
        results.append(any("стенд сломан" in x for x in v))
    ok = sum(1 for r in results if r)
    print(f"контрольные значения судьи: {ok}/{len(results)}")
    return 0 if ok == len(results) else 20


if __name__ == "__main__":
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
    broken = stand_check(root)
    for line in broken:
        print("КРАСНЫЙ:", line)
    code = selftest()
    if broken:
        raise SystemExit(30)
    raise SystemExit(code)
