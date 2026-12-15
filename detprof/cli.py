"""DetProf v3.3 — CLI: диспетчер команд стенда (команд ровно ШЕСТЬ).

brief <путь...> [--type ТИП] | run | bench [узел] | seal --approve | build | restore
Каждая команда: печатает вердикт цветом первым словом; пишет
detprof/reports/RESULT.json; возвращает код: 0 ЗЕЛЁНЫЙ | 10 ЖЁЛТЫЙ |
20 КРАСНЫЙ (в т.ч. ошибка целевого кода) | 30 стенд сломан (предполётная
проверка, битый харнесс, падение рубежа-стенда).
Рубежи run: detprof.g1_integrity|g2_contracts|bench|g5_seams с run_gate(root),
каждый в изоляции. Бэкенды: detprof.<cmd>.cmd(root, ns); restore -> detprof.wavelock.
"""
import argparse
import importlib
import json
import sys
import time
import traceback
import types
from datetime import datetime, timezone
from pathlib import Path

from detprof import config, seals as seals_mod

COLOR_WORD = {"GREEN": "ЗЕЛЁНЫЙ", "YELLOW": "ЖЁЛТЫЙ", "RED": "КРАСНЫЙ"}
EXIT_OF = {"GREEN": config.EXIT_GREEN, "YELLOW": config.EXIT_YELLOW,
           "RED": config.EXIT_RED}
WORST = {"GREEN": 0, "YELLOW": 1, "RED": 2}
GATE_MODULES = [("G1", "detprof.g1_integrity"), ("G2", "detprof.g2_contracts"),
                ("G4", "detprof.bench"), ("G5", "detprof.g5_seams")]
PREFLIGHT_CMDS = ("brief", "run", "bench", "build")


def now_iso() -> str:
    """Момент события в ISO-8601 (детерминизм формата, I-11)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def verdict(color: str, status: str, summary: str, next_: str,
            warnings: list | None = None, gates: dict | None = None,
            stand: bool = False) -> dict:
    """Словарь вердикта команды — единая форма для RESULT.json и печати."""
    return {"color": color, "status": status, "summary": summary, "next": next_,
            "warnings": warnings or [], "gates": gates or {}, "stand": stand}


def current_seal_id(root: Path) -> str:
    """Текущий SEAL-ID из SEALS.json; '-' — пломб ещё нет."""
    path = root / config.SEALS_FILE
    if not path.is_file():
        return "-"
    try:
        return str(seals_mod.load_manifest(path).get("seal_id", "-"))
    except ValueError:
        return "?"


def write_result(root: Path, cmd: str, v: dict, wall_ms: int) -> None:
    """Запись RESULT.json (I-7: пишут только команды стенда)."""
    payload = {"cmd": cmd, "ts": now_iso(), "seal_id": current_seal_id(root),
               "gates": v["gates"], "color": v["color"], "status": v["status"],
               "next": v["next"], "warnings": v["warnings"], "wall_ms": wall_ms}
    path = root / config.REPORTS_DIR / "RESULT.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8", newline="\n")


def ensure_status(root: Path) -> None:
    """Каркас STATUS.md: создаётся один раз, дальше журнал ведут команды (I-7)."""
    path = root / config.STATUS_FILE
    if path.is_file():
        return
    lines = [f"# STATUS | DetProf v{config.VERSION} | project={root.resolve().name}"
             f" | SEAL-ID={current_seal_id(root)}",
             "STATE=- | LAST=- | WAIT=«Дальше»",
             "GATES - | HEAT:- | MAP:-",
             "## LOG (append-only; строка = волна; правка руками запрещена I-7)",
             ""]
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def entry_diff(prev: dict, new: dict) -> list[str]:
    """Список изменений пломб для отчёта: добавлено/изменено/удалено."""
    lines = [f"+ {rel}" for rel in sorted(set(new) - set(prev))]
    lines += [f"- {rel}" for rel in sorted(set(prev) - set(new))]
    lines += [f"~ {rel}" for rel in sorted(set(prev) & set(new))
              if prev[rel] != new[rel]]
    return lines


def cmd_seal(root: Path, approve: bool) -> dict:
    """seal --approve: ЕДИНСТВЕННАЯ перепечатка пломб (только после «Одобряю»)."""
    if not approve:
        return verdict("RED", "OK",
                       "печать пломб требует флага --approve (после «Одобряю»)",
                       "«Одобряю пломбы» -> seal --approve")
    old = current_seal_id(root)
    path = root / config.SEALS_FILE
    try:
        prev = seals_mod.load_manifest(path).get("entries", {}) if path.is_file() else {}
    except ValueError:
        prev = {}
    manifest = seals_mod.build_manifest(root, config.DEFAULT_INCLUDE,
                                        config.DEFAULT_EXCLUDE,
                                        project=root.resolve().name)
    seals_mod.save_manifest(path, manifest)
    diff = entry_diff(prev, manifest["entries"])
    new, n = manifest["seal_id"], len(manifest["entries"])
    return verdict("GREEN", "OK",
                   f"пломбы перепечатаны: {old} -> {new} (файлов: {n})",
                   "заказчик записывает SEAL-ID в журнал вне рабочей папки",
                   diff[:12] if diff else ["изменений нет"])


def worst(colors: list[str]) -> str:
    """Худший цвет побеждает (агрегация вердиктов рубежей)."""
    return max(colors, key=lambda c: WORST[c]) if colors else "GREEN"


def _one_gate(gid: str, mod_name: str, root: Path) -> tuple:
    """Один рубеж в изоляции: (статус, цвет, заметки, предупреждения, stand)."""
    try:
        mod = importlib.import_module(mod_name)
    except Exception:
        traceback.print_exc()
        return "stand", "RED", [f"{gid} stand: {mod_name} не импортируется"], [], True
    fn = getattr(mod, "run_gate", None)
    if fn is None:
        return "stand", "RED", [f"{gid} stand: нет run_gate в {mod_name}"], [], True
    try:
        res = fn(root)
    except Exception as exc:
        traceback.print_exc()
        last = traceback.format_exc().strip().splitlines()[-1]
        return ("error", "RED", [f"{gid} error: {type(exc).__name__}: {exc}"],
                [last], False)
    status = res.get("status", "?")
    return (status, res.get("color", "YELLOW"),
            [f"{gid} {status}: {res.get('summary', '')}"], [], status == "stand")


def cmd_run(root: Path) -> dict:
    """run: прогон рубежей G1..G5; каждый рубеж изолирован от остальных."""
    gates, colors, notes, warnings, stand = {}, [], [], [], False
    for gid, mod_name in GATE_MODULES:
        status, color, more, warns, is_stand = _one_gate(gid, mod_name, root)
        gates[gid] = status
        colors.append(color)
        notes += more
        warnings += warns
        stand = stand or is_stand
    color = "RED" if stand or "error" in gates.values() else worst(colors)
    return verdict(color, "STAND" if stand else "OK",
                   "; ".join(notes) or "нет отклика рубежей",
                   "см. статусы рубежей в gates", warnings, gates, stand=stand)


def preflight(root: Path) -> list[str]:
    """Предполётная проверка стенда: причины поломки (пусто = стенд цел)."""
    try:
        from detprof import fixtures
    except Exception as exc:
        return [f"detprof.fixtures не импортируется: {type(exc).__name__}: {exc}"]
    reasons = list(fixtures.stand_check(root))
    path = root / config.SEALS_FILE
    if path.is_file():
        try:
            seals_mod.load_manifest(path)
        except ValueError as exc:
            reasons.append(f"SEALS.json повреждён: {exc}")
    return reasons


def build_parser() -> argparse.ArgumentParser:
    """Разбор командной строки: ровно 6 команд, у каждой — свои аргументы."""
    ap = argparse.ArgumentParser(prog="python -m detprof", description=(
        f"DetProf v{config.VERSION} — стенд верификации ({config.COMMAND_COUNT} команд)"))
    ap.add_argument("--root", default=".", help="корень проекта (по умолчанию .)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("brief", help="билет волны + открытие билета-замка")
    p.add_argument("paths", nargs="+", help="пути волны (в фазе 1 — один)")
    p.add_argument("--type", default="CODE", help="тип волны (по умолчанию CODE)")
    sub.add_parser("run", help="рубежи G1..G5 + RESULT.json + STATUS")
    p = sub.add_parser("bench", help="замеры скорости, обновляет HEATMAP")
    p.add_argument("node", nargs="?", default=None)
    p = sub.add_parser("seal", help="перепечатка пломб (только после «Одобряю»)")
    p.add_argument("--approve", action="store_true")
    sub.add_parser("build", help="сборка dist/ + дымовой прогон")
    sub.add_parser("restore", help="«Откат»: возврат файлов билета к snapshot")
    return ap


def _brief_ns(ns: argparse.Namespace) -> types.SimpleNamespace:
    """Адаптер для старого brief.py: в фазе 1 — один путь на билет."""
    return types.SimpleNamespace(paths=ns.paths, node=ns.paths[0],
                                 type=ns.type, root=ns.root)


def dispatch(ns: argparse.Namespace, root: Path) -> dict:
    """Маршрутизация: seal/run — здесь; прочие команды — бэкенд detprof.<cmd>."""
    if ns.cmd == "seal":
        return cmd_seal(root, ns.approve)
    if ns.cmd == "run":
        return cmd_run(root)
    mod_name = "detprof.wavelock" if ns.cmd == "restore" else f"detprof.{ns.cmd}"
    try:
        mod = importlib.import_module(mod_name)
    except Exception:
        traceback.print_exc()
        return verdict("RED", "BROKEN", f"харнесс повреждён: {mod_name}",
                       "волна REPAIR по detprof", stand=True)
    fn = getattr(mod, "cmd", None)
    if fn is None:
        return verdict("RED", "BROKEN",
                       f"бэкенд '{ns.cmd}' без точки входа cmd(root, ns)",
                       "волна REPAIR по detprof", stand=True)
    arg = _brief_ns(ns) if ns.cmd == "brief" else ns
    try:
        return fn(root, arg)
    except Exception as exc:
        traceback.print_exc()
        last = traceback.format_exc().strip().splitlines()[-1]
        return verdict("RED", "ERROR",
                       f"ошибка выполнения: {type(exc).__name__}: {exc}",
                       "исправить ошибку в целевом коде или сообщить заказчику",
                       warnings=[last])


def main(argv: list[str] | None = None) -> int:
    """Точка входа CLI: вердикт -> печать + RESULT.json + код выхода."""
    t0 = time.perf_counter()
    ns = build_parser().parse_args(argv)
    root = Path(ns.root)
    ensure_status(root)
    reasons = preflight(root) if ns.cmd in PREFLIGHT_CMDS else []
    if reasons:
        v = verdict("RED", "BROKEN", "стенд сломан: " + "; ".join(reasons),
                    "волна REPAIR по detprof", stand=True)
    else:
        v = dispatch(ns, root)
    wall = int((time.perf_counter() - t0) * 1000)
    write_result(root, ns.cmd, v, wall)
    print(f"{COLOR_WORD[v['color']]}. {v['summary']} | следующее: {v['next']}")
    if v["warnings"]:
        print("предупреждения: " + "; ".join(v["warnings"]))
    return config.EXIT_STAND if v.get("stand") else EXIT_OF[v["color"]]


if __name__ == "__main__":
    sys.exit(main())
