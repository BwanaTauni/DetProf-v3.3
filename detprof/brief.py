"""W14: brief — печать билета волны (<=25 строк) + открытие билета-замка.

Команда brief <путь...> [type]: печатает билет (что можно править, что
нельзя, как откатиться) и открывает замок wave.json через wavelock —
только явные пути файлов (каталоги, .. и служебные файлы запрещены),
MAP.md добавляется сам. Приёмка: run без билета -> RED «нет билета»;
правка вне allow -> RED «вне билета»; restore байт-в-байт.
"""
from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import types
from pathlib import Path

from detprof import config, seals, wavelock


def ticket_text(wave, type_, allow, snap_n, back_n, seal):
    """Строки билета: строго <= BRIEF_MAX_LINES (константа 25)."""
    return [f"БИЛЕТ-ЗАМОК | волна {wave} | тип {type_}",
            f"SEAL-ID: {seal} | снимок: {snap_n} файлов | backup: {back_n} копий",
            "МОЖНО править (только это):",
            *[f"  + {a}" for a in allow],
            "НЕЛЬЗЯ: всё остальное — «вне билета» -> КРАСНЫЙ в run (I-13)",
            "Каталоги, пути через .. и служебные файлы запрещены.",
            "«Откат»: python -m detprof restore — всегда разрешён, без одобрения;",
            "возвращает файлы байт-в-байт; билет остаётся открытым.",
            "Каждая операция начинается с нового brief; правка -> run -> отчёт."]


def _seal(root):
    """SEAL-ID для билета; '-' — пломб ещё нет."""
    path = Path(root) / config.SEALS_FILE
    if not path.is_file():
        return "-"
    try:
        return str(seals.load_manifest(path).get("seal_id", "-"))
    except ValueError:
        return "?"


def cmd(root, ns):
    """brief <путь...> [type]: вердикт-словарь + печать билета (<=25 строк)."""
    root = Path(root)
    paths = list(getattr(ns, "paths", None)
                 or ([ns.node] if getattr(ns, "node", None) else []))
    type_ = getattr(ns, "type", None) or "CODE"
    allow, errs = wavelock.validate_allow(paths)
    if errs:
        return {"color": "RED", "status": "OK",
                "summary": "билет отклонён: " + errs[0],
                "next": "укажите 1-2 явных пути файлов (каталоги и .. "
                        "запрещены), MAP.md добавляется сам",
                "warnings": errs, "gates": {}}
    t = wavelock.open_ticket(root, f"{type_}:{','.join(allow)}", allow)
    lines = ticket_text(t["wave"], type_, allow,
                        len(t["snapshot"]), len(t["backed"]), _seal(root))
    print("\n".join(lines))
    return {"color": "GREEN", "status": "OK",
            "summary": f"билет-замок открыт: {t['wave']} (allow: {', '.join(allow)})",
            "next": "правка только allow-файлов; «Откат» — restore",
            "warnings": [], "gates": {}}


def selftest():
    """Контрольные значения билета; возврат — пройденных (всего 7)."""
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name in ("x.py", "y.py", "demo/a.py"):
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text("A\n", encoding="utf-8", newline="\n")
        a, e = wavelock.validate_allow(["x.py"], root)
        results.append(e == [] and a == ["x.py", "MAP.md"])
        a, e = wavelock.validate_allow(["x.py", "y.py", "MAP.md"], root)
        results.append(e == [] and a == ["x.py", "y.py", "MAP.md"])
        results.append(bool(wavelock.validate_allow(["demo"], root)[1]))
        results.append(bool(wavelock.validate_allow(["demo/../x.py"], root)[1]))
        _, e = wavelock.validate_allow(["x.py", "y.py", "demo/a.py"], root)
        results.append(any("не больше" in x for x in e))
        ns = types.SimpleNamespace(paths=["x.py"], type="CODE")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            v = cmd(root, ns)
        t = wavelock.load_ticket(root)
        results.append(v["color"] == "GREEN" and t is not None
                       and t["backed"] == ["x.py"])
        (root / "x.py").write_text("B\n", encoding="utf-8", newline="\n")
        results.append(wavelock.check_boundary(root)[0] == [])
    return sum(1 for r in results if r)


if __name__ == "__main__":
    ok = selftest()
    print(f"контрольные значения билета: {ok}/7")
    sys.exit(0 if ok == 7 else 20)
