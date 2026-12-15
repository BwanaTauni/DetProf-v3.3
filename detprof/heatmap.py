"""W11: heatmap — тепловая карта HEATMAP.md одним экраном (I-7: пишут команды).

Формат (конституция): штамп устройства + колонки
TAG|NODE|FUNC|MED|MAX|BASE|BUD|VERDICT. Сортировка: худший сверху
(КРАСНЫЙ -> ЖЁЛТЫЙ -> ЗЕЛЁНЫЙ, затем MED по убыванию). BASE = предыдущий
замер того же узла/функции; BUD = бюджет узла из MAP.md (bud:<ms>).
VERDICT: RED скорости только при 2x-провале (bench.speed_verdict).
Источник — config.HEAT_HISTORY (пишет bench). Приёмка: python -m detprof.heatmap.
"""
import platform
import time
from pathlib import Path

from detprof import bench, config

COLOR_WORD = {"GREEN": "ЗЕЛЁНЫЙ", "YELLOW": "ЖЁЛТЫЙ", "RED": "КРАСНЫЙ"}
RANK = {"КРАСНЫЙ": 0, "ЖЁЛТЫЙ": 1, "ЗЕЛЁНЫЙ": 2}
HISTORY = config.HEAT_HISTORY
HEAD = "TAG|NODE|FUNC|MED|MAX|BASE|BUD|VERDICT"


def device_stamp():
    """Штамп устройства: система, процессор, Python — чьи это цифры."""
    return (f"{platform.platform()} | {platform.machine()} | "
            f"Python {platform.python_version()}")


def load_history(path):
    """Прочитать heat_history.tsv -> список записей (словари)."""
    path = Path(path)
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split("\t")
        if len(parts) != 7:
            continue
        ts, node, func, kind, med, mx, n = parts
        rows.append({"ts": ts, "node": node, "func": func, "kind": kind,
                     "med": float(med), "max": float(mx), "n": int(n)})
    return rows


def budgets(root):
    """Бюджеты узлов из MAP.md: {узел: ms|None} (токен bud:<ms>)."""
    mpath = Path(root) / "MAP.md"
    out = {}
    if not mpath.is_file():
        return out
    for line in mpath.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if not parts or parts[0] != "U" or len(parts) < 3:
            continue
        bud = None
        for tok in parts[3:]:
            if tok.startswith("bud:"):
                raw = tok[4:]
                bud = float(raw) if raw not in ("-", "") else None
        out[parts[1]] = bud
        out[Path(parts[2]).stem] = bud
    return out


def _verdict(med, bud, base):
    """Слово-вердикт строки: RED скорости только при 2x-провале (bench)."""
    color, _ = bench.speed_verdict(med, bud=bud, base=base)
    return COLOR_WORD[color]


def render(root):
    """Текст HEATMAP.md: штамп устройства + колонки, худший сверху."""
    rows = load_history(Path(root) / HISTORY)
    bud_of = budgets(root)
    lines = [f"# HEATMAP | {device_stamp()} | {time.strftime('%Y-%m-%dT%H:%M:%S')}",
             HEAD]
    if not rows:
        lines.append("замеров нет — хронометр ждёт боевых узлов")
        return "\n".join(lines) + "\n"
    base_of, cells = {}, []
    for row in rows:
        key = (row["node"], row["func"])
        base = base_of.get(key)
        base_of[key] = row["med"]
        bud = bud_of.get(row["node"])
        cells.append((row, base, bud, _verdict(row["med"], bud, base)))
    cells.sort(key=lambda c: (RANK.get(c[3], 3), -c[0]["med"]))
    for row, base, bud, verdict in cells:
        lines.append(f"{row['kind']}|{row['node']}|{row['func']}|"
                     f"{row['med']:.2f}|{row['max']:.2f}|"
                     f"{f'{base:.2f}' if base is not None else '-'}|"
                     f"{f'{bud:g}' if bud is not None else '-'}|{verdict}")
    return "\n".join(lines) + "\n"


def refresh(root):
    """Переписать HEATMAP.md (только команды, I-7). -> путь файла."""
    path = Path(root) / "HEATMAP.md"
    path.write_text(render(root), encoding="utf-8", newline="\n")
    return path


def selftest():
    """Контрольные значения карты нагрева; возврат — пройденных (всего 7)."""
    import tempfile
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        rep = root / "detprof" / "reports"
        rep.mkdir(parents=True)
        hist = rep / "heat_history.tsv"
        hist.write_text("t1\tcalc\tA\tBENCH\t55.0\t60.0\t8\n"
                        "t2\tcalc\tA\tBENCH\t20.0\t25.0\t8\n"
                        "t3\tcalc\tC\tBENCH\t26.0\t28.0\t8\n",
                        encoding="utf-8", newline="\n")
        rows = load_history(hist)
        results.append(len(rows) == 3 and rows[0]["med"] == 55.0)
        results.append("замеров нет" in render("/nonexistent-heatmap-root"))
        (root / "MAP.md").write_text("U calc src/nodes/calc.py - 9 -> "
                                     "raid:off bud:25 entry:yes nb:-\n",
                                     encoding="utf-8", newline="\n")
        results.append(budgets(root).get("calc") == 25.0)
        text = render(root)
        first = [ln for ln in text.splitlines() if ln.startswith("BENCH")][0]
        results.append(first.startswith("BENCH|calc|A|55.00")
                       and "КРАСНЫЙ" in first)
        results.append("ЖЁЛТЫЙ" in text)  # 26 > bud 25
        results.append("BENCH|calc|A|20.00|25.00|55.00|" in text)  # база
        path = refresh(root)
        results.append(path.is_file() and "HEATMAP" in
                       path.read_text(encoding="utf-8").splitlines()[0])
    return sum(1 for r in results if r)


if __name__ == "__main__":
    ok = selftest()
    print(f"контрольные значения карты нагрева: {ok}/7")
    raise SystemExit(0 if ok == 7 else 20)
