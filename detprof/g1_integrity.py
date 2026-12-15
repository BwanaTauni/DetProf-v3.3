"""DetProf v3.1 — рубеж G1: целостность, линт, граница волны.

Проверки (конституция <10_GATES>, G1):
  [пломбы]   MODIFIED/DELETED/UNTRACKED по SEALS.json; нет пломб -> замечание;
  [лимиты]   файл <=250 строк (WARN с 230), ширина <=100, функция <=40;
  [импорты]  только stdlib по sys.stdlib_module_names (I-1); src не импортирует
             detprof (I-3); регистр путей локальных импортов (Windows/Termux);
  [кодировка] open/read_text/write_text без encoding=; записи без newline= (I-10);
  [билет]    граница волны (I-13) — подключается с W14 (detprof.wavelock);
  [карта]    «исполняемая карта» — подключается с W05 (detprof.maplib).
Контракты подключений: wavelock.check_boundary(root) и maplib.check_drift(root)
обе возвращают (список_нарушений, список_замечаний).
Вердикт: run_gate(root) -> {"status": "ok|fail|skip", "summary", "color"}.
"""
import ast
import importlib.util
import sys
from pathlib import Path

from detprof import config
from detprof import seals as seals_mod

SCAN_TOPS = ("src", "detprof", "demo")


def _py_files(root: Path):
    """Все .py под наблюдением: src/, detprof/, demo/ (без detprof/reports/)."""
    out = []
    for top in SCAN_TOPS:
        base = root / top
        if base.is_dir():
            out += [p for p in sorted(base.rglob("*.py"))
                    if not p.relative_to(root).as_posix()
                    .startswith(config.REPORTS_DIR)]
    return out


def _local_tops(root: Path):
    """Локальные корневые пакеты/модули (чужих импортов среди них нет)."""
    tops = {p.name for p in root.iterdir()
            if p.is_dir() and any(p.rglob("*.py"))}
    return tops | {p.stem for p in root.glob("*.py")}


def check_seals(root: Path):
    """[пломбы] Сверка SEALS.json с фактом; пломб ещё нет -> замечание."""
    path = root / config.SEALS_FILE
    if not path.is_file():
        return [], ["пломбы ещё не установлены (первый seal — W07)"]
    try:
        bad = seals_mod.verify(root, seals_mod.load_manifest(path))
    except ValueError as exc:
        return [f"[пломбы] {exc}"], []
    red = [f"[пломбы] {kind}: {rel}"
           for kind in ("MODIFIED", "DELETED", "UNTRACKED") for rel in bad[kind]]
    return red, []


def check_limits(root: Path, scanned: dict):
    """[лимиты] 250 строк (WARN с 230), ширина 100, функция 40 (оправдание)."""
    red, yellow = [], []
    for rel, (text, tree) in scanned.items():
        lines = text.splitlines()
        if tree is None:
            continue
        if len(lines) > config.FILE_MAX_LINES:
            red.append(f"[лимиты] {rel}: строк {len(lines)} > {config.FILE_MAX_LINES}")
        elif len(lines) > config.FILE_WARN_LINES:
            yellow.append(f"[лимиты] {rel}: почти полон ({len(lines)} строк)")
        over = [i for i, t in enumerate(lines, 1)
                if len(t) > config.FILE_MAX_COLS]
        for i in over[:3]:
            red.append(f"[лимиты] {rel}:{i}: ширина {len(lines[i - 1])} > "
                       f"{config.FILE_MAX_COLS}")
        for fn in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
            size = fn.end_lineno - fn.lineno + 1
            if size > config.FUNC_MAX_LINES:
                yellow.append(f"[лимиты] {rel}:{fn.name}: функция {size} строк "
                              f"(оправдать в отчёте)")
    return red, yellow


def _case_check(root: Path, parts, rel: str, lineno: int):
    """[импорты] Регистр пути: компонент существует именно в этом регистре."""
    cur = root
    for part in parts:
        if not cur.is_dir():
            return []
        entries = {e.name for e in cur.iterdir()}
        hit = part if part in entries else None
        if hit is None and part + ".py" in entries:
            hit = part + ".py"
        if hit is None:
            low = {n.lower(): n for n in entries}
            hint = low.get(part.lower()) or low.get((part + ".py").lower())
            return [f"[импорты] регистр {rel}:{lineno}: {part} -> {hint}"] if hint \
                else []
        cur = cur / hit
    return []


def check_imports(root: Path, scanned: dict):
    """[импорты] stdlib-only (I-1), направление src->detprof (I-3), регистр."""
    red, stdlib = [], sys.stdlib_module_names
    tops = _local_tops(root)
    for rel, (_text, tree) in scanned.items():
        if tree is None:
            continue
        for node in ast.walk(tree):
            paths = []
            if isinstance(node, ast.Import):
                paths = [a.name.split(".") for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                base = (node.module or "").split(".")
                paths = [base] + [base + [a.name] for a in node.names]
            for parts in paths:
                top = parts[0]
                if not top or top in stdlib:
                    continue
                if top not in tops:
                    red.append(f"[импорты] внешняя зависимость {rel}:{node.lineno}"
                               f": {top} (I-1)")
                    continue
                if rel.startswith("src/") and top == "detprof":
                    red.append(f"[импорты] src->detprof {rel}:{node.lineno} (I-3)")
                red += _case_check(root, parts, rel, node.lineno)
    return red, []


def _io_mode(node: ast.Call, name: str):
    """Режим файлового вызова: строка режима или None (по умолчанию 'r')."""
    args = node.args
    if isinstance(node.func, ast.Attribute) and name == "open":
        args = node.args[:1]      # Path.open(mode, ...)
    elif name == "open":
        args = node.args[1:2]     # open(file, mode, ...)
    else:
        args = []
    for cand in list(args) + [k.value for k in node.keywords if k.arg == "mode"]:
        if isinstance(cand, ast.Constant) and isinstance(cand.value, str):
            return cand.value
    return None


def check_encoding(root: Path, scanned: dict):
    """[кодировка] encoding= обязателен (кроме 'b'); записи — ещё и newline=."""
    red = []
    for rel, (_text, tree) in scanned.items():
        if tree is None:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else (
                fn.attr if isinstance(fn, ast.Attribute) else "")
            if name not in ("open", "read_text", "write_text"):
                continue
            mode = (_io_mode(node, name) or "r")
            if "b" in mode:
                continue
            kws = {k.arg for k in node.keywords}
            if "encoding" not in kws:
                red.append(f"[кодировка] {rel}:{node.lineno}: {name} без "
                           f"encoding= (I-10)")
            if any(c in mode for c in "wax+") and "newline" not in kws:
                red.append(f"[кодировка] {rel}:{node.lineno}: запись без "
                           f"newline= (I-10)")
    return red, []


def check_ticket(root: Path):
    """[билет] Граница волны (I-13); до W14 проверка не собрана."""
    if importlib.util.find_spec("detprof.wavelock") is None:
        return [], ["[билет] граница волны: проверка появится с W14"]
    from detprof import wavelock
    return wavelock.check_boundary(root)


def check_map(root: Path):
    """[карта] Сверка MAP.md с импортами; до W05 проверка не собрана."""
    if importlib.util.find_spec("detprof.maplib") is None:
        return [], ["[карта] сверка с кодом появится с W05"]
    from detprof import maplib
    return maplib.check_drift(root)


def run_gate(root):
    """Вердикт G1 для detprof.cli.run: {status, summary, color}."""
    root = Path(root)
    scanned, red, yellow = {}, [], []
    for path in _py_files(root):
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            red.append(f"[синтаксис] {rel}: строка {exc.lineno}")
            tree = None
        scanned[rel] = (text, tree)
    for check in (check_seals, check_ticket, check_map):
        r, y = check(root)
        red, yellow = red + r, yellow + y
    for check in (check_limits, check_imports, check_encoding):
        r, y = check(root, scanned)
        red, yellow = red + r, yellow + y
    color = "RED" if red else ("YELLOW" if yellow else "GREEN")
    first = "; ".join(red[:3])
    summary = (f"нарушений {len(red)}, замечаний {len(yellow)}, "
               f"файлов {len(scanned)}")
    if first:
        summary += " | первые: " + first
    return {"status": "fail" if red else "ok", "summary": summary,
            "color": color, "red": red, "yellow": yellow}


if __name__ == "__main__":
    result = run_gate(Path.cwd())
    print(result["color"], result["summary"])
    sys.exit(0 if result["status"] == "ok" else config.EXIT_RED)
