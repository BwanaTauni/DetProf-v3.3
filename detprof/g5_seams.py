"""W12: g5_seams — рубеж G5: матрица стыков «лоскутного одеяла».

Конституция G5: прогон 1 (цепочка победителей) + k (поочерёдная подмена
каждого RAID-узла на alt; при k>4 — только узлы с менявшимися
контрактами); на каждом шве сверка промежуточного контракта по eq;
сквозной вывод: байтовое равенство с golden E2E (по хэшу) + L-контракт
(ширина, якоря колонок, баланс кавычек, запрет обрезки, LF, UTF-8).
status:stale на любом ребре MAP -> G5 обязан перепроверить этот стык.
ON_FAIL: стоп, RED, именование стыка и первого расхождения. Канон
фикстур цепочки: fixtures/golden/<node>/e2e.in + e2e.out (сквозные).
Приёмка W12: python -m detprof.g5_seams.
"""
import hashlib
import importlib.util
from pathlib import Path

from detprof import g2_contracts as g2
from detprof import rules, schema


def _load(path):
    """Загрузить модуль узла из файла (имя модуля уникально по пути)."""
    spec = importlib.util.spec_from_file_location(f"seam_{path.stem}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def stale_edges(root):
    """Рёбра MAP со status:stale — их швы G5 обязан перепроверить."""
    mpath = Path(root) / "MAP.md"
    out = []
    if not mpath.is_file():
        return out
    for line in mpath.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if parts and parts[0] == "E" and "status:stale" in parts:
            out.append(f"{parts[1]}->{parts[2]}")
    return out


def seam_check(data, contract, where):
    """Шов: значение против контракта (схема + eq-правило). -> нарушения."""
    errs = []
    for msg in schema.validate(data, contract.get("schema", "str")):
        errs.append(f"шов {where}: {msg}")
    exp = contract.get("expected")
    eq = contract.get("eq", "bytes")
    if exp is not None:
        try:
            same = rules.equal(exp, data, eq)
        except (TypeError, ValueError):
            same = False
        if not same:
            errs.append(f"шов {where}: расхождение по eq ({eq}): "
                        f"ожидалось {exp!r}, получено {data!r}")
    return errs


def lcheck(raw, layout):
    """L-контракт вывода: UTF-8/LF, ширина, якоря колонок (no_clip), кавычки."""
    errs = []
    try:
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        text.encode("utf-8")
    except UnicodeError:
        return ["L: вывод не UTF-8"]
    if "\r" in text:
        errs.append("L: CRLF в выводе (только LF)")
    width = layout.get("width_max", 10 ** 9)
    anchors = layout.get("anchors", [])
    for i, line in enumerate(text.splitlines(), 1):
        if len(line) > width:
            errs.append(f"L: строка {i} шире {width}")
        missing = [a for a in anchors if a not in line]
        if missing:
            errs.append(f"L: no_clip — обрезка строки {i} (нет {missing})")
    if layout.get("quotes", "balanced") == "balanced":
        for q in ('"', "'"):
            if text.count(q) % 2:
                errs.append(f"L: непарные кавычки {q}")
    return errs


def run_matrix(chain, alts, seams, e2e, changed=None):
    """Прогон 1+k: цепочка победителей + подмены. -> (нарушения, имена прогонов).

    chain: [(имя, fn)]; alts: {имя: fn}; seams: {имя: контракт};
    e2e: {"input", "expected"|None, "layout"}; при k>4 и changed — только
    подмены узлов из changed (менявшиеся контракты).
    """
    if len(alts) > 4 and changed is not None:
        alts = {k: v for k, v in alts.items() if k in changed}
    runs = [("winners", list(chain))]
    for name, alt in sorted(alts.items()):
        variant = [(n, alt if n == name else fn) for n, fn in chain]
        runs.append((f"alt:{name}", variant))
    violations, names = [], []
    for run_name, nodes in runs:
        names.append(run_name)
        data = e2e["input"]
        for name, fn in nodes:
            data = fn(data)
            if name in seams:
                violations += seam_check(data, seams[name],
                                         f"{run_name}/{name}")
        out = data if isinstance(data, bytes) else str(data).encode("utf-8")
        exp = e2e.get("expected")
        if exp is not None and hashlib.sha256(out).digest() != \
                hashlib.sha256(exp).digest():
            violations.append(f"сквозной вывод {run_name}: хэш != golden E2E")
        violations += lcheck(out, e2e.get("layout", {}))
    return violations, names


def _e2e_fixture(root, node):
    """Сквозная фикстура цепочки: e2e.in/e2e.out узла-финиша."""
    gdir = Path(root) / "fixtures" / "golden" / node
    inp = (gdir / "e2e.in").read_bytes() if (gdir / "e2e.in").is_file() else b""
    out = (gdir / "e2e.out").read_bytes() if (gdir / "e2e.out").is_file() else None
    return {"input": inp, "expected": out, "layout": {}}


def run_gate(root):
    """G5: матрица стыков; пока узлов нет — SKIP с записью."""
    root = Path(root)
    stale = stale_edges(root)
    nodes_dir = root / "src" / "nodes"
    nodes = sorted(nodes_dir.glob("*.py")) if nodes_dir.is_dir() else []
    if not nodes:
        note = (f"перепроверка stale-рёбер: {', '.join(stale)}" if stale
                else "матрица 1+k зашьётся с боевыми узлами")
        return {"status": "skip",
                "summary": "G5 skip: стыков нет (лоскутное одеяло — с боевыми узлами)",
                "color": "GREEN", "red": [], "yellow": [note]}
    contracts, _ = g2.load_registry(root)
    raid_dir = Path(__file__).resolve().parent / "raid"
    chain, alts, seams = [], {}, {}
    for p in nodes:
        name = p.stem
        chain.append((name, _load(p).run))
        alt = raid_dir / f"{name}_alt.py"
        if alt.is_file():
            alts[name] = _load(alt).run
        if name in contracts:
            seams[name] = contracts[name]
    red, _ = run_matrix(chain, alts, seams, _e2e_fixture(root, chain[-1][0]))
    status = "ok" if not red else "fail"
    return {"status": status, "color": "GREEN" if not red else "RED",
            "summary": f"G5 {status}: нарушений {len(red)}",
            "red": red,
            "yellow": [f"перепроверка stale-рёбер: {', '.join(stale)}"]
            if stale else []}


def selftest():
    """Контрольные значения G5; возврат — пройденных (всего 10)."""
    results = []
    fmt = lambda x: f"{x:.1f}"
    alt_bad = lambda x: f"{x:.1f}".replace(".", ",")
    chain = [("fin", fmt)]
    seams = {"fin": {"schema": "str", "eq": "bytes", "expected": "3.0"}}
    e2e = {"input": 3.0, "expected": b"3.0", "layout": {}}
    v, names = run_matrix(chain, {"fin": alt_bad}, seams, e2e)
    results.append(any("шов alt:fin/fin" in x and "eq" in x for x in v))
    v, _ = run_matrix([("fin", lambda x: "Итог | 42.0")], {},
                      {"fin": {"schema": "str", "eq": "bytes",
                               "expected": "Итог | 42.0"}},
                      {"input": 1,
                       "expected": "Итог | 42.0".encode("utf-8"),
                       "layout": {"anchors": ["ms"], "width_max": 100,
                                  "quotes": "balanced"}})
    results.append(any("no_clip" in x for x in v))
    v, _ = run_matrix(chain, {}, seams, e2e)
    results.append(v == [])
    v, _ = run_matrix(chain, {}, seams, dict(e2e, expected=b"9.9"))
    results.append(any("golden E2E" in x for x in v))
    results.append(any("LF" in x for x in lcheck(b"a\r\nb", {})))
    results.append(any("кавычки" in x for x in lcheck('a "b', {})))
    results.append(any("шире" in x for x in lcheck("abcdef", {"width_max": 3})))
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "MAP.md").write_text(
            "# m\nE a b 2 # x status:stale\n", encoding="utf-8")
        results.append(stale_edges(tmp) == ["a->b"])
    alts = {f"u{i}": (lambda x: x) for i in range(5)}
    _, names = run_matrix([("u0", lambda x: x)], alts,
                          {}, {"input": 1, "expected": None, "layout": {}},
                          changed={"u0"})
    results.append(len(names) == 2)
    res = run_gate("/nonexistent-g5-root")
    results.append(res["status"] == "skip")
    return sum(1 for r in results if r)


if __name__ == "__main__":
    ok = selftest()
    print(f"контрольные значения G5 (стыки): {ok}/10")
    raise SystemExit(0 if ok == 10 else 20)
