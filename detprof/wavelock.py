"""W14: wavelock — билет-замок: wave.json, snapshot, backup, «Откат» (I-13).

brief открывает билет (allow + snapshot + backup); G1 зовёт check_boundary
-> (нарушения, заметки); restore возвращает allow-файлы байт-в-байт и пишет
ОТКАТ в STATUS (I-7). validate_allow: явные пути файлов; каталоги, точки и
служебные файлы (STATUS.md, SEALS.json, detprof/reports/...) не правятся.
"""
import json
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from detprof import config, seals

EXTRA_EXCLUDE = ["SEALS.json", ".git"]  # пишет seal --approve (машиночитаемое)


def _ts() -> str:
    """Момент события в ISO-8601 (I-11)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def norm_allow(allow) -> list[str]:
    """Пути allow: POSIX, без завершающего слэша."""
    return [str(a).replace("\\", "/").rstrip("/") for a in allow]


def match(rel: str, allow: list[str]) -> bool:
    """Файл входит в allow (точный путь, поддерево каталога или весь корень)."""
    return any(a in (".", "") or rel == a or rel.startswith(a + "/")
               for a in allow)


def tracked(root) -> dict[str, str]:
    """Снимок дерева: путь -> пломба; машиночитаемое не отслеживается (I-7)."""
    return seals.compute_entries(Path(root), ["."],
                                 config.DEFAULT_EXCLUDE + EXTRA_EXCLUDE)


def load_ticket(root):
    """Активный билет-замок (wave.json) | None."""
    path = Path(root) / config.WAVE_TICKET
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def allow_files(root, allow: list[str]) -> list[str]:
    """Существующие файлы под allow-путями; машиночитаемое недопустимо (I-7)."""
    root = Path(root)
    skip = config.DEFAULT_EXCLUDE + EXTRA_EXCLUDE
    out = []
    for p in sorted(root.rglob("*")):
        if p.is_file():
            rel = p.relative_to(root).as_posix()
            if match(rel, allow) and not seals.is_excluded(rel, skip):
                out.append(rel)
    return out


def validate_allow(paths, root=None):
    """Явные пути волны -> (allow, ошибки); каталоги и хвости запрещены."""
    root, skip = Path(root or "."), config.DEFAULT_EXCLUDE + EXTRA_EXCLUDE
    errors, explicit = [], []
    for raw in paths:
        rel = str(raw).strip().replace("\\", "/")
        while rel.startswith("./"):
            rel = rel[2:]
        if not rel:
            errors.append("пустой путь волны")
        elif rel.startswith("/") or (len(rel) > 1 and rel[1] == ":"):
            errors.append(f"абсолютный путь запрещён: {raw}")
        elif any(s in ("..", ".") for s in rel.split("/")):
            errors.append(f"путь с . или .. запрещён: {raw}")
        elif rel.endswith("/") or (root / rel).is_dir():
            errors.append(f"каталог запрещён: {raw}")
        elif seals.is_excluded(rel, skip):
            errors.append(f"служебный файл не правится по билету: {rel}")
        elif rel not in explicit:
            explicit.append(rel)
    explicit = [p for p in explicit if p != "MAP.md"]
    if len(explicit) > config.WAVE_MAX_FILES:
        errors.append(f"не больше {config.WAVE_MAX_FILES} файлов на волну")
    return explicit + ["MAP.md"], errors


def open_ticket(root, wave, allow):
    """Открыть билет-замок: wave.json (allow, snapshot) + backup копии."""
    root = Path(root)
    allow = norm_allow(allow)
    snap = tracked(root)
    bdir = root / config.BACKUP_DIR
    if bdir.exists():
        shutil.rmtree(bdir)
    backed = []
    for rel in allow_files(root, allow):
        dst = bdir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / rel, dst)
        backed.append(rel)
    ticket = {"wave": wave, "opened": _ts(), "allow": allow,
              "snapshot": snap, "backed": backed}
    path = root / config.WAVE_TICKET
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ticket, ensure_ascii=False, indent=1) + "\n",
                    encoding="utf-8", newline="\n")
    return ticket


def check_boundary(root):
    """Граница волны (I-13): (нарушения, заметки) — контракт G1."""
    root = Path(root)
    ticket = load_ticket(root)
    if ticket is None:
        return ["нет билета: волна не открыта (python -m detprof brief ...)"], []
    cur, snap = tracked(root), ticket.get("snapshot", {})
    allow = ticket.get("allow", [])
    violations = []
    for rel in sorted(set(cur) | set(snap)):
        if cur.get(rel) == snap.get(rel) or match(rel, allow):
            continue
        kind = ("новый" if rel not in snap else "удалён" if rel not in cur else "изменён")
        violations.append(f"вне билета: {rel} ({kind})")
    notes = [f"билет {ticket['wave']} открыт: allow {len(allow)}, снимок {len(snap)} файлов"]
    if violations:
        notes.append("при «вне билета» доступен «Откат» (restore)")
    return violations, notes


def do_restore(root):
    """«Откат»: allow-файлы к backup байт-в-байт; идемпотентно; без билета — None."""
    root = Path(root)
    ticket = load_ticket(root)
    if ticket is None:
        return None
    bdir, backed = root / config.BACKUP_DIR, set(ticket.get("backed", []))
    fixed = removed = 0
    for rel in sorted(backed):
        src, dst = bdir / rel, root / rel
        if not src.is_file():
            continue
        if not dst.is_file() or src.read_bytes() != dst.read_bytes():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            fixed += 1
    for rel in allow_files(root, ticket.get("allow", [])):
        if rel not in backed:
            (root / rel).unlink()
            removed += 1
    return {"wave": ticket.get("wave"), "fixed": fixed, "removed": removed}


def _log_restore(root, res):
    """Пометка ОТКАТ в STATUS (журнал команд, I-7)."""
    path = Path(root) / config.STATUS_FILE
    if path.is_file():
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(f"ОТКАТ | {_ts()} | волна {res['wave']} | "
                     f"возвращено {res['fixed']}, удалено {res['removed']}\n")


def cmd(root, ns):
    """Команда «Откат»: вердикт-словарь (контракт диспетчера)."""
    res = do_restore(root)
    if res is None:
        return {"color": "YELLOW", "status": "OK",
                "summary": "откатывать нечего: билет-замок не открыт",
                "next": "brief -> открыть волну; «Откат» всегда разрешён",
                "warnings": [], "gates": {}}
    _log_restore(root, res)
    return {"color": "GREEN", "status": "OK",
            "summary": (f"откат выполнен: возвращено {res['fixed']}, "
                        f"удалено {res['removed']} (билет {res['wave']})"),
            "next": "файлы вернулись к snapshot; билет остаётся открытым",
            "warnings": [], "gates": {}}


def selftest():
    """Контрольные значения замка; возврат — пройденных (всего 14)."""
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for rel, data in (("demo/a.py", b"A1\n"), ("notes.txt", b"N\n"),
                          ("del.txt", b"D\n"), ("STATUS.md", b"J\n")):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(data)
        results.append(any("нет билета" in x for x in check_boundary(root)[0]))
        t = open_ticket(root, "CODE:demo", ["demo", "MAP.md", "STATUS.md"])
        results.append(t["backed"] == ["demo/a.py"])   # STATUS.md не берётся
        (root / "demo" / "a.py").write_bytes(b"CHANGED\n")
        v, _ = check_boundary(root)
        results.append(v == [])                    # правка В allow — разрешена
        for rel, data in (("notes.txt", b"X\n"), ("new.txt", b"NEW\n")):
            (root / rel).write_bytes(data)
            v, _ = check_boundary(root)
            results.append(any(f"вне билета: {rel}" in x for x in v))
        (root / "del.txt").unlink()
        results.append(any("вне билета: del.txt (удалён)" in x
                           for x in check_boundary(root)[0]))
        (root / "demo" / "new2.py").write_bytes(b"NN\n")
        res = do_restore(root)
        results.append(res["fixed"] == 1 and res["removed"] == 1)
        results.append((root / "demo" / "a.py").read_bytes() == b"A1\n"
                       and not (root / "demo" / "new2.py").exists()
                       and (root / "STATUS.md").exists())
        results.append(do_restore(root) == {"wave": "CODE:demo", "fixed": 0, "removed": 0})
        a, e = validate_allow(["demo/a.py", "notes.txt", "MAP.md"], root)
        results.append(e == [] and a == ["demo/a.py", "notes.txt", "MAP.md"])
        for raw, word in (("demo", "каталог"), ("demo/../x.py", "запрещён"),
                          ("a.py b.py c.py", "не больше"), ("STATUS.md", "служебный")):
            results.append(any(word in x for x in validate_allow(raw.split(), root)[1]))
    return sum(1 for r in results if r)


if __name__ == "__main__":
    ok = selftest()
    print(f"контрольные значения замка: {ok}/14")
    sys.exit(0 if ok == 14 else 1)
