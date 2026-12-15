"""Хронометр G4 (v3.3): замеры в изолированных процессах.

Каждый узел меряется BENCH_RUNS раз в ОТДЕЛЬНОМ процессе против эталонных
входов golden (детерминизм: PYTHONHASHSEED=0, без кэша байткода). Метрика:
медиана + максимум (p95 ЗАПРЕЩЁН). RED ТОЛЬКО при med > RED_FACTOR*bud ИЛИ
> RED_FACTOR*base (speed_verdict). Замер, не уложившийся во время, — падение
замера (RuntimeError). История — config.HEAT_HISTORY; рисунок — heatmap.
Приёмка: python -m detprof.bench.
"""
import importlib.util
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from detprof import config

SELFTEST_N = 11


def stats(times):
    """Метрика G4: медиана + максимум. Перцентили (p95) ЗАПРЕЩЁНЫ."""
    xs = sorted(times)
    return {"med": statistics.median(xs), "max": xs[-1], "n": len(xs)}


def speed_verdict(med, bud=None, base=None):
    """RED ТОЛЬКО при med > 2*bud или 2*base; превышение в пределах 2x -> жёлтое."""
    if bud is not None and med > config.RED_FACTOR * bud:
        return "RED", f"медленнее бюджета в {med / max(bud, 1e-9):.1f}x"
    if base is not None and med > config.RED_FACTOR * base:
        return "RED", f"медленнее базы в {med / max(base, 1e-9):.1f}x"
    if (bud is not None and med > bud) or (base is not None and med > base):
        return "YELLOW", "медленнее ориентира (без блокировки)"
    return "GREEN", "в бюджете"


def log_heat(root, node, func, kind, st):
    """Строка в heat_history.tsv (сырые замеры; рисунок — heatmap)."""
    path = Path(root) / config.HEAT_HISTORY
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\t{node}\t{func}"
                 f"\t{kind}\t{st['med']:.3f}\t{st['max']:.3f}\t{st['n']}\n")


def _env():
    """Окружение подпроцесса: детерминизм и запрет кэша байткода (I-11)."""
    env = dict(os.environ)
    env["PYTHONHASHSEED"] = "0"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    root = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = root + os.pathsep + env.get("PYTHONPATH", "")
    return env


def _load(path):
    """Загрузить модуль узла из файла (имя модуля уникально по пути)."""
    spec = importlib.util.spec_from_file_location(f"node_{path.stem}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_node(argv):
    """Дочерний замер: один прогон run() по всем входам -> {"ms": ...}."""
    mod = _load(Path(argv[0]))
    data = [Path(a).read_bytes() for a in argv[1:]]
    t0 = time.perf_counter()
    for one in data:
        mod.run(one)
    print(json.dumps({"ms": (time.perf_counter() - t0) * 1000.0}))
    return 0


def measure(node_path, inputs, root, timeout=None):
    """Замер узла: BENCH_RUNS изолированных процессов -> {med, max, n}."""
    node, t = Path(node_path), timeout or config.BENCH_TIMEOUT_S
    times = []
    for _ in range(config.BENCH_RUNS):
        argv = [sys.executable, "-m", "detprof.bench", "--run-node",
                str(node), *map(str, inputs)]
        try:
            proc = subprocess.run(argv, cwd=str(root), env=_env(),
                                  capture_output=True, timeout=t)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"замер не уложился в {t}s: {node.name}")
        if proc.returncode != 0:
            raise RuntimeError(f"замер упал: {node.name} -> код {proc.returncode}")
        try:
            times.append(json.loads(proc.stdout.decode("utf-8"))["ms"])
        except (ValueError, KeyError) as exc:
            raise RuntimeError(f"замер: подпроцесс молвил не JSON ({exc})")
    return stats(times)


def _base_of(hist, stem):
    """Последний замер (stem,run) из истории — база сравнения."""
    prev = [r["med"] for r in hist if r["node"] == stem and r["func"] == "run"]
    return prev[-1] if prev else None


def _worse(a, b):
    """Худший из двух цветов."""
    rank = {"GREEN": 0, "YELLOW": 1, "RED": 2}
    return a if rank[a] >= rank[b] else b


def verdict(worst, status, summary, nxt):
    """Итог команды в формате пульта."""
    return {"color": worst, "status": status, "summary": summary,
            "next": nxt, "warnings": [], "gates": {}}


def cmd(root, ns):
    """Команда bench: замеры боевых узлов по эталонным входам."""
    root = Path(root)
    sel = str(getattr(ns, "node", "") or "")
    nodes = sorted((root / config.NODES_DIR).glob("*.py"))
    if sel:
        nodes = [p for p in nodes if sel in p.name]
    golden = root / config.GOLDEN_DIR
    nodes = [p for p in nodes if any((golden / p.stem).glob("*.in"))]
    from detprof import heatmap
    if not nodes:
        heatmap.refresh(root)
        return verdict("YELLOW", "PENDING",
                       "замерять нечего: нет узлов с эталонами",
                       "замеры — с боевыми узлами и их эталонами")
    buds = heatmap.budgets(root)
    hist = heatmap.load_history(Path(root) / config.HEAT_HISTORY)
    notes, worst = [], "GREEN"
    for node in nodes:
        stem, inputs = node.stem, sorted((golden / node.stem).glob("*.in"))
        base = _base_of(hist, stem)
        st = measure(node, inputs, root)
        log_heat(root, stem, "run", "BENCH", st)
        bud = buds.get(stem)
        color, why = speed_verdict(st["med"], bud=bud, base=base)
        worst = _worse(worst, color)
        notes.append(f"{stem}: med {st['med']:.2f}ms, база {base}, "
                     f"бюджет {bud} — {why}")
    heatmap.refresh(root)
    return verdict(worst, "OK", "; ".join(notes), "см. HEATMAP.md")


def run_gate(root):
    """G4: последние замеры против бюджета MAP; без замеров -> skip."""
    from detprof import heatmap
    root = Path(root)
    rows = heatmap.load_history(Path(root) / config.HEAT_HISTORY)
    if not rows:
        return {"status": "skip", "color": "YELLOW",
                "summary": "G4 skip: замеров ещё нет"}
    buds, grouped = heatmap.budgets(root), {}
    for r in rows:
        grouped.setdefault((r["node"], r["func"]), []).append(r)
    red, hot, cool = [], [], []
    for key in sorted(grouped):
        hist = grouped[key]
        last, base = hist[-1], (hist[-2]["med"] if len(hist) > 1 else None)
        bud = buds.get(key[0])
        v, why = speed_verdict(last["med"], bud=bud, base=base)
        line = f"{key[0]}/{key[1]}: мед {last['med']:.3f}ms / бюджет {bud} — {why}"
        (red if v == "RED" else hot if v == "YELLOW" else cool).append(line)
    if red:
        return {"status": "fail", "color": "RED",
                "summary": f"G4 fail: {len(red)}: " + "; ".join(red[:2])}
    if hot:
        return {"status": "ok", "color": "YELLOW",
                "summary": f"G4 ok: {len(hot)}: " + "; ".join(hot[:2])}
    return {"status": "ok", "color": "GREEN",
            "summary": f"G4 ok: замеров {len(cool)} — все в бюджете"}


def _tmp_node(root):
    """Мини-узел для замера: run возвращает вход как есть."""
    node = root / "mini.py"
    node.write_text("def run(data):\n    return data\n",
                    encoding="utf-8", newline="\n")
    (root / "01.in").write_bytes(b"a")
    (root / "02.in").write_bytes(b"b")
    return node


def _gate_cases(root):
    """run_gate: GREEN в бюджете, RED в 2x, YELLOW с превышением."""
    rep = root / "detprof" / "reports"
    rep.mkdir(parents=True, exist_ok=True)
    (root / "MAP.md").write_text("U demo demo.py - 1 -> raid:off bud:10.0 entry:no nb:-\n",
                                encoding="utf-8", newline="\n")
    hist = rep / "heat_history.tsv"
    out = []
    for med, want in ((5.0, "GREEN"), (25.0, "RED"), (15.0, "YELLOW")):
        hist.write_text(f"t1\tdemo\trun\tBENCH\t{med}\t6.0\t5\n",
                        encoding="utf-8", newline="\n")
        out.append(run_gate(root)["color"] == want)
    return out


def selftest():
    """Контрольные значения хронометра; возврат — число пройденных (всего 11)."""
    results = []
    st = stats([4.0, 1.0, 3.0, 2.0])
    results.append(st == {"med": 2.5, "max": 4.0, "n": 4})
    results.append(speed_verdict(90.0, bud=100.0)[0] == "GREEN"
                   and speed_verdict(150.0, bud=100.0)[0] == "YELLOW")
    results.append(speed_verdict(210.0, bud=100.0)[0] == "RED"
                   and speed_verdict(30.0, base=10.0)[0] == "RED")
    env = _env()
    results.append(env["PYTHONHASHSEED"] == "0"
                   and env["PYTHONDONTWRITEBYTECODE"] == "1")
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        node = _tmp_node(root)
        st = measure(node, [root / "01.in", root / "02.in"], root)
        results.append(st["n"] == 5 and st["med"] > 0)
        bad = root / "bad.py"
        bad.write_text("def run(data):\n    while True:\n        pass\n",
                       encoding="utf-8", newline="\n")
        try:
            measure(bad, [root / "01.in"], root, timeout=0.5)
            results.append(False)
        except RuntimeError as exc:
            results.append("не уложился" in str(exc))
        results.append(run_gate(root)["status"] == "skip")
        results += _gate_cases(root)
        res = cmd(root, None)
        results.append(res["color"] == "YELLOW")
    return sum(1 for r in results if r)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--run-node"]:
        raise SystemExit(_run_node(sys.argv[2:]))
    ok = selftest()
    print(f"контрольные значения хронометра: {ok}/{SELFTEST_N}")
    raise SystemExit(0 if ok == SELFTEST_N else 20)
