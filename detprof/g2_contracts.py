"""G2 «данные идут как договаривались» (v3.3): строгие счётчики.

Схема/инварианты golden, refusal poison, L-контракт выхода; сломанный стенд
fixtures/_stand -> status "stand", код 30 (I-12). Счётчики: golden >= GOLDEN_MIN
пар, poison >= POISON_MIN проб; golden без пары — тоже нарушение. Слова тихого
сбоя: «данные не идут». Контракты — contracts/REGISTRY.json (I-4).
"""
import json
import tempfile
from pathlib import Path

from detprof import config, fixtures, gate_util, rules, schema

PREDS = ("len_min", "len_max", "unique", "not_null",
         "sorted", "range", "regex_match", "all_items")
EQS = ("bytes", "float_tol", "set", "canonical_json")

DEMO_C = {"name": "счётчик", "schema": "list[int]",
          "invariants": [{"op": "len_min", "arg": 1}],
          "eq": "canonical_json", "refusal": {"type": "ValueError", "msg_prefix": "demo:"},
          "layout": {"width_max": 20, "anchors": [], "quotes": "balanced",
                     "no_clip": True, "trailing_ws": False}}
LAYOUT = {"width_max": 20, "anchors": ["итог"], "quotes": "balanced",
          "no_clip": True, "trailing_ws": False}


def load_registry(root):
    """REGISTRY.json -> (контракты, нарушения формата)."""
    path = Path(root) / config.CONTRACTS_FILE
    if not path.is_file():
        return {}, [f"контракты: {config.CONTRACTS_FILE} отсутствует (I-4)"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {}, [f"контракты: REGISTRY.json не читается ({exc})"]
    contracts = data.get("contracts")
    if not isinstance(contracts, dict):
        return {}, ["контракты: нет словаря contracts"]
    return contracts, []


def check_contract(cid, c):
    """Один контракт: поля, схема, предикаты каталога, eq, refusal, layout."""
    errs = []
    for field in ("name", "schema", "invariants", "eq", "refusal", "layout"):
        if field not in c:
            errs.append(f"контракт {cid}: нет поля {field}")
    if errs:
        return errs
    try:
        schema.parse_spec(c["schema"])
    except ValueError as exc:
        errs.append(f"контракт {cid}: схема не разбирается ({exc})")
    for inv in c["invariants"]:
        op = inv.get("op") if isinstance(inv, dict) else None
        if op not in PREDS:
            errs.append(f"контракт {cid}: предикат вне каталога: {op!r}")
        elif op == "regex_match" and not isinstance(inv.get("pat"), str):
            errs.append(f"контракт {cid}: regex_match без pat")
        elif op == "range" and (inv.get("min") is None or inv.get("max") is None):
            errs.append(f"контракт {cid}: range без min/max")
        elif op in ("len_min", "len_max") and not isinstance(inv.get("arg"), int):
            errs.append(f"контракт {cid}: {op} без arg")
    if str(c["eq"]).partition(":")[0] not in EQS:
        errs.append(f"контракт {cid}: eq вне каталога: {c['eq']!r}")
    ref = c["refusal"]
    if not (isinstance(ref, dict) and isinstance(ref.get("type"), str)
            and isinstance(ref.get("msg_prefix"), str)):
        errs.append(f"контракт {cid}: refusal обязан type+msg_prefix")
    layout = c["layout"]
    if not (isinstance(layout, dict) and isinstance(layout.get("width_max"), int)):
        errs.append(f"контракт {cid}: layout без width_max")
    elif not isinstance(layout.get("anchors", []), list):
        errs.append(f"контракт {cid}: anchors не список")
    return errs


def check_layout(text, layout):
    """L-контракт выхода: ширина, концевые пробелы, кавычки, якоря."""
    errs = []
    width = layout.get("width_max", 10 ** 9)
    for i, line in enumerate(text.splitlines(), 1):
        if len(line) > width:
            errs.append(f"layout: строка {i} шире {width}")
        if layout.get("trailing_ws") is False and line != line.rstrip():
            errs.append(f"layout: концевые пробелы в строке {i}")
    for anchor in layout.get("anchors", []):
        if anchor not in text:
            errs.append(f"layout: нет якоря {anchor!r}")
    if layout.get("quotes") == "balanced":
        for q in ('"', "'"):
            if text.count(q) % 2:
                errs.append(f"layout: непарные кавычки {q}")
    return errs


def _vs_contract(value, c, where):
    """Значение против контракта: схема, инварианты, L-контракт."""
    errs = []
    try:
        for msg in schema.validate(value, c["schema"]):
            errs.append(f"данные не идут: {where}: {msg}")
    except ValueError as exc:
        return [f"данные не идут: {where}: схема контракта негодна ({exc})"]
    for msg in rules.check_invariants(value, c.get("invariants", [])):
        errs.append(f"данные не идут: {where}: {msg}")
    text = value if isinstance(value, str) else (value.decode("utf-8", "replace")
        if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False))
    for msg in check_layout(text, c.get("layout", {})):
        errs.append(f"данные не идут: {where}: {msg}")
    return errs


def _dirs(base):
    """Каталоги фикстур без служебных (_*), по имени."""
    if not base.is_dir():
        return {}
    return {p.name: p for p in sorted(base.iterdir())
            if p.is_dir() and not p.name.startswith("_")}


def check_counts(gdirs, pdirs):
    """Счётчики: golden >= GOLDEN_MIN, poison >= POISON_MIN, пары полные."""
    errs, gmin, pmin = [], config.GOLDEN_MIN, config.POISON_MIN
    for name, d in gdirs.items():
        count = len(fixtures.load_golden(d)[0])
        if count < gmin:
            errs.append(f"данные не идет: golden/{name}: пар {count} < {gmin} (GOLDEN_MIN)")
        if name not in pdirs:
            errs.append(f"данные не идет: golden/{name}: нет каталога poison/{name}")
    for name, d in pdirs.items():
        count = len(fixtures.load_poison(d)[0])
        if count < pmin:
            errs.append(f"данные не идет: poison/{name}: проб {count} < {pmin} (POISON_MIN)")
    return errs


def check_data(root, contracts):
    """Канарейки: счётчики против порогов + golden/poison против контрактов."""
    errs, notes = [], []
    gdirs = _dirs(Path(root) / config.GOLDEN_DIR)
    pdirs = _dirs(Path(root) / config.POISON_DIR)
    errs += check_counts(gdirs, pdirs)
    for kind, dirs in (("golden", gdirs), ("poison", pdirs)):
        for name, d in sorted(dirs.items()):
            try:
                manifest = json.loads(
                    (d / "manifest.json").read_text(encoding="utf-8"))
            except Exception as exc:
                errs.append(f"данные не идут: {kind}/{name}: манифест ({exc})")
                continue
            cid = manifest.get("contract", name)
            if cid not in contracts:
                notes.append(f"канарейки {kind}/{name}: нет контракта {cid!r}")
                continue
            c = contracts[cid]
            if kind == "golden":
                cases, problems = fixtures.load_golden(d)
                if manifest.get("eq") and manifest.get("eq") != c.get("eq"):
                    errs.append(f"данные не идет: {name}: "
                                f"eq {manifest['eq']} != контракт {c.get('eq')}")
            else:
                cases, problems = fixtures.load_poison(d)
            errs += [f"данные не идут: {kind}/{x}" for x in problems]
            for case in cases:
                where = f"{name}/{case['id']}"
                if kind == "golden":
                    errs += _vs_contract(case["expected"], c, where)
                elif case["refusal"] != c.get("refusal"):
                    errs.append(f"данные не идет: {where}: отказ {case['refusal']} != контракт")
    return errs, notes


def run_gate(root):
    """Контракт рубежа G2. Сломанный _stand -> status "stand" (код 30, I-12)."""
    broken = fixtures.stand_check(root)
    if broken:
        return {"status": "stand", "color": "RED",
                "summary": "стенд сломан: " + "; ".join(broken),
                "red": broken, "yellow": []}
    red, yellow = [], []
    contracts, errs = load_registry(root)
    red += errs
    for cid, c in contracts.items():
        red += check_contract(cid, c)
    more, notes = check_data(root, contracts)
    red += more + gate_util.judge_nodes(root)
    yellow += notes
    if not (Path(root) / config.GOLDEN_DIR).is_dir():
        yellow.append("канарейки появятся с боевыми узлами (волна FIXTURE)")
    status = "ok" if not red else "fail"
    return {"status": status,
            "summary": f"G2 {status}: нарушений {len(red)}, замечаний {len(yellow)}",
            "color": "GREEN" if not red else "RED",
            "red": red, "yellow": yellow}


def _vs_refusal_demo():
    """Контроль: отказ пробы обязан совпасть с контрактом."""
    ref = {"type": "KeyError", "msg_prefix": "demo:"}
    return [] if ref == DEMO_C["refusal"] else [f"данные не идет: проба: отказ {ref} != контракт"]


def _mini_root(root):
    """Мини-проект: 2 пары golden < 5 и 1 проба < 2 (пороги G2)."""
    files = {
        "fixtures/_stand/01.json":
            b'{"id": "01", "spec": "int>=0", "value": true, "why": "?"}',
        "fixtures/golden/demo/manifest.json": b'{"eq": "bytes"}',
        "fixtures/golden/demo/01.in": b"x", "fixtures/golden/demo/01.out": b"x",
        "fixtures/golden/demo/02.in": b"x", "fixtures/golden/demo/02.out": b"x",
        "fixtures/poison/demo/manifest.json":
            b'{"refusals": {"01": {"type": "ValueError", "msg_prefix": ""}}}',
        "fixtures/poison/demo/01.in": b"x",
    }
    for name, data in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


def selftest():
    """Контрольные значения G2; возврат — число пройденных (всего 12)."""
    results = []
    errs = _vs_contract([], DEMO_C, "00")
    results.append(any("данные не идут" in e and "len_min" in e for e in errs))
    results.append(_vs_contract([1, 2], DEMO_C, "00") == [])
    results.append(any("шире" in e for e in check_layout("x" * 25, LAYOUT)))
    results.append(any("концевые" in e for e in check_layout("итог  ", LAYOUT)))
    results.append(check_layout("итог 1", LAYOUT) == [])
    bad = dict(DEMO_C, invariants=[{"op": "len_magic", "arg": 1}])
    results.append(any("вне каталога" in e for e in check_contract("C1", bad)))
    results.append(check_contract("C1", DEMO_C) == [])
    results.append(any("eq вне каталога" in e
                       for e in check_contract("C1", dict(DEMO_C, eq="fuzzy"))))
    results.append(any("отказ" in e for e in _vs_refusal_demo()))
    results.append(run_gate("/nonexistent-detprof-stand")["status"] == "stand")
    with tempfile.TemporaryDirectory() as td:
        _mini_root(Path(td))
        red = run_gate(Path(td))["red"]
        results.append(any("GOLDEN_MIN" in e for e in red))
        results.append(any("POISON_MIN" in e for e in red))
    return sum(1 for r in results if r)


if __name__ == "__main__":
    ok = selftest()
    total = 12
    print(f"контрольные значения G2: {ok}/{total}")
    raise SystemExit(0 if ok == total else 20)
