"""W05: maplib — исполняемая карта MAP.md (парсер + сверка с графом импортов).

Контракт с надсмотрщиком G1: check_drift(root) -> (нарушения, замечания).

Синтаксис MAP.md:
  U <узел> <путь> <пломба> <loc> -> ... nb:<соседи|->  — узел графа;
      nb: = прямое соседство (лёгкая причина): импорт в любую сторону.
  E <узел> <узел> [<вес>|skip] # причина               — направленная
      причина (тяжёлая); вес=skip — гипотеза, ещё не доказана.
  # — комментарий.

Дрейф = красный: реальный импорт не описан в карте; nb- или E-ребро на
неизвестный узел; nb-ребро не подтверждается импортами; loc узла не
совпадает с фактическим числом строк файла. Мёртвый путь узла (файл
исчез) и устаревшая шапка loc=N/80 = жёлтое замечание (устаревание).
"""
from __future__ import annotations

import ast
from pathlib import Path

MAP_FILE = "MAP.md"


def parse_map(text):
    """Разобрать MAP.md -> (узлы, рёбра, замечания к синтаксису)."""
    nodes, edges, notes = {}, [], []
    for ln, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        tag = parts[0]
        if tag == "U":
            if len(parts) < 3:
                notes.append(f"MAP:{ln}: неполная U-строка")
                continue
            nid, path = parts[1], parts[2]
            nb = set()
            loc = None
            for tok in parts[3:]:
                if tok.startswith("nb:"):
                    nb = {t for t in tok[3:].split(",") if t and t != "-"}
                elif tok.isdigit():
                    loc = int(tok)
            if nid in nodes:
                notes.append(f"MAP:{ln}: дубль узла {nid}")
            nodes[nid] = {"path": path, "nb": nb, "loc": loc}
        elif tag == "E":
            if len(parts) < 3:
                notes.append(f"MAP:{ln}: неполная E-строка")
                continue
            weight = "-"
            if len(parts) > 3 and not parts[3].startswith("#"):
                weight = parts[3]
            edges.append((parts[1], parts[2], weight))
        else:
            notes.append(f"MAP:{ln}: неизвестный тег {tag!r}")
    return nodes, edges, notes


def collect_imports(tree):
    """Модули, которые дерево импортирует, строками через точку."""
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
            mods.update(f"{n.module}.{a.name}" for a in n.names)
            mods.add(n.module)
    return mods


def find_drift(nodes, edges, imports):
    """Сверить карту с импортами. imports: {узел: {узел}}.

    -> (нарушения, замечания); любой дрейф — нарушение (красный).
    """
    violations, notes = [], []
    known = set(nodes)
    adj = {frozenset((s, d)) for s, d, _ in edges}
    for s, d, _ in edges:
        for e in (s, d):
            if e not in known:
                violations.append(f"дрейф карты: E {s}->{d}: неизвестный узел {e}")
    real = set()
    for src, deps in imports.items():
        for dep in deps:
            pair = frozenset((src, dep))
            real.add(pair)
            declared = (dep in nodes.get(src, {}).get("nb", set())
                        or src in nodes.get(dep, {}).get("nb", set())
                        or pair in adj)
            if not declared:
                violations.append(f"дрейф карты: импорт {src}->{dep} не описан")
    for nid, n in nodes.items():
        for dep in n.get("nb", set()):
            pair = frozenset((nid, dep))
            if dep not in known:
                violations.append(f"дрейф карты: nb {nid}-{dep}: неизвестный узел {dep}")
            elif pair not in real and pair not in adj:
                violations.append(f"дрейф карты: nb {nid}-{dep} не подтверждён")
    return violations, notes


def _head_notes(text):
    """Шапка MAP: loc=N/80 против факта. Устаревание = жёлтое."""
    lines = text.splitlines()
    head = lines[0] if lines else ""
    if "loc=" not in head:
        return []
    try:
        claimed = int(head.split("loc=")[1].split("/")[0])
    except (ValueError, IndexError):
        return ["шапка MAP: loc не разбирается"]
    if claimed != len(lines):
        return [f"шапка MAP: loc={claimed}, факт {len(lines)}"]
    return []


def _loc_check(root, nodes):
    """loc узла против фактического числа строк файла. Расхождение = дрейф."""
    violations, notes = [], []
    for nid, n in nodes.items():
        path = root / n["path"]
        if not path.exists():
            notes.append(f"мёртвый путь узла {nid}: {n['path']}")
            continue
        if n.get("loc") is None:
            continue
        try:
            fact = len(path.read_text(encoding="utf-8").splitlines())
        except (OSError, UnicodeDecodeError):
            continue
        if fact != n["loc"]:
            violations.append(f"дрейф карты: loc узла {nid}: "
                              f"в карте {n['loc']}, факт {fact}")
    return violations, notes


def check_drift(root):
    """G1-контракт: (нарушения, замечания) по MAP.md проекта root."""
    root = Path(root)
    mpath = root / MAP_FILE
    if not mpath.exists():
        return ["дрейф карты: MAP.md отсутствует (карта обязательна)"], []
    text = mpath.read_text(encoding="utf-8")
    nodes, edges, notes = parse_map(text)
    notes = _head_notes(text) + notes
    violations, dead = _loc_check(root, nodes)
    notes += dead
    idx = {n["path"]: nid for nid, n in nodes.items()}
    imports = {}
    for nid, n in nodes.items():
        path = root / n["path"]
        if not path.is_file() or path.suffix != ".py":
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError) as exc:
            violations.append(f"дрейф карты: {n['path']} не читается ({exc})")
            continue
        deps = set()
        for mod in collect_imports(tree):
            for cand in ("/".join(mod.split(".")) + ".py",
                         "/".join(mod.split(".")) + "/__init__.py"):
                if cand in idx:
                    deps.add(idx[cand])
        imports[nid] = deps
    drift, _ = find_drift(nodes, edges, imports)
    return violations + drift, notes


def selftest():
    """Контрольные значения: синтаксис карты и три класса дрейфа."""
    results = []
    nodes, edges, notes = parse_map(
        "# заголовок\n"
        "U a src/a.py - 10 -> raid:off bud:- entry:no nb:b\n"
        "U b src/b.py - 5 -> raid:off bud:- entry:no nb:-\n"
        "E a b 2 # причина\n")
    results.append(set(nodes) == {"a", "b"} and nodes["a"]["nb"] == {"b"}
                   and nodes["b"]["nb"] == set()
                   and edges == [("a", "b", "2")] and notes == [])
    nodes2, edges2, _ = parse_map(
        "U a src/a.py - 1 -> raid:off bud:- entry:no nb:-\n"
        "U b src/b.py - 1 -> raid:off bud:- entry:no nb:-\n")
    v, _ = find_drift(nodes2, edges2, {"a": {"b"}, "b": set()})
    results.append(any("a->b не описан" in x for x in v))
    nodes3, edges3, _ = parse_map(
        "U a src/a.py - 1 -> raid:off bud:- entry:no nb:b\n"
        "U b src/b.py - 1 -> raid:off bud:- entry:no nb:-\n")
    v, _ = find_drift(nodes3, edges3, {"a": set(), "b": set()})
    results.append(any("не подтверждён" in x for x in v))
    v, _ = find_drift(nodes3, [("a", "z", "-")], {"a": set(), "b": set()})
    results.append(any("E a->z" in x and "неизвестный узел" in x for x in v))
    nodes3["a"]["nb"] = {"zzz"}
    v, _ = find_drift(nodes3, edges3, {"a": set(), "b": set()})
    results.append(any("неизвестный узел zzz" in x for x in v))
    ok = sum(1 for r in results if r)
    print(f"контрольные значения карты: {ok}/{len(results)}")
    return 0 if ok == len(results) else 20


if __name__ == "__main__":
    raise SystemExit(selftest())
