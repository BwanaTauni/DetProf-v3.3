"""W13: build — сборка релиза: dist/, ассеты, дымовой, BUILDINFO.

Сборка только при G1,G2,G5=ok, G4!=red и покрытии щупа >= PROBE_COVERAGE_MIN;
упаковка src/+entry+ассеты -> dist/ (I-2); дымовой golden E2E против dist/
ИЗ ВРЕМЕННОЙ ПАПКИ; BUILDINFO (версия, дата, SEAL-ID, SHA-256). Пустой
src/ -> "BLOCKED: NO_RELEASE_TARGET" (жёлтый, код 10); ON_FAIL ->
dist/BROKEN.txt. Эталоны E2E: config.E2E_IN/E2E_OUT. Приёмка: build.
"""
import hashlib
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from detprof import bench, config, fixtures, gate_util, heatmap, seals, wavelock


def map_meta(root):
    """Карта сборки: (entry из шапки MAP, ассеты из A-строк)."""
    entry, assets = None, []
    mpath = Path(root) / "MAP.md"
    if not mpath.is_file():
        return entry, assets
    lines = mpath.read_text(encoding="utf-8").splitlines()
    val = (lines[0].split("entry=")[1].split("|")[0].strip()
           if "entry=" in lines[0] else "")
    entry = val if val not in ("-", "") else None
    for line in lines:
        parts = line.split()
        if parts and parts[0] == "A" and len(parts) >= 2:
            assets.append(parts[1])
    return entry, assets


def check_assets(root):
    """Манифест ассетов: путь безопасен и каждый файл на месте."""
    root, bad = Path(root), []
    for rel in map_meta(root)[1]:
        path = Path(rel)
        if path.is_absolute() or ".." in path.parts:
            bad.append(f"недопустимый путь ассета: {rel}")
        elif not (root / path).is_file():
            bad.append(f"ассет отсутствует: {rel}")
    return bad


def pack(root):
    """Упаковка src/ + entry + ассеты -> dist/ (I-2: только источник)."""
    root, dist = Path(root), Path(root) / config.BUILD_DIR
    if dist.exists():
        shutil.rmtree(dist)
    shutil.copytree(root / "src", dist / "src",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    entry, assets = map_meta(root)
    for rel in [entry, *assets]:
        src = root / rel if rel else None
        if rel and src.is_file() and not rel.startswith("src/"):
            (dist / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dist / rel)
    return dist


def check_dist(dist, entry, assets=()):
    """В dist/ только src/**, entry, MAP-ассеты и служебные файлы."""
    allowed = {"BUILDINFO.txt", "BROKEN.txt", entry, *assets}
    bad = []
    for p in dist.rglob("*"):
        rel = p.relative_to(dist).as_posix()
        if p.is_dir() or rel in allowed:
            continue
        if not rel.startswith("src/"):
            bad.append(f"лишнее в dist: {rel}")
    return bad


def smoke_dist(dist, root, entry):
    """Дымовой: golden E2E против dist/ ИЗ ВРЕМЕННОЙ ПАПКИ. -> нарушения."""
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "dist"
        shutil.copytree(dist, work)
        try:
            proc = subprocess.run(
                [sys.executable, str(work / entry)],
                input=(Path(root) / config.E2E_IN).read_bytes(),
                capture_output=True, timeout=config.SMOKE_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return [f"дымовой: тайм-аут {config.SMOKE_TIMEOUT_S}s"]
        if proc.returncode != 0:
            return [f"дымовой: dist/ падает, код {proc.returncode}"]
        exp = (Path(root) / config.E2E_OUT).read_bytes()
        if hashlib.sha256(proc.stdout).digest() != hashlib.sha256(exp).digest():
            return ["дымовой: вывод dist/ != golden E2E"]
    return []


def buildinfo(root, dist):
    """BUILDINFO.txt: версия, дата, SEAL-ID, SHA-256 каждого файла."""
    seal_id = "-"
    if (Path(root) / config.SEALS_FILE).is_file():
        try:
            seal_id = str(seals.load_manifest(
                Path(root) / config.SEALS_FILE).get("seal_id", "-"))
        except ValueError:
            seal_id = "ПОВРЕЖДЁН"
    lines = [f"version: DetProf-v{config.VERSION}",
             f"built: {time.strftime('%Y-%m-%dT%H:%M:%S')}",
             f"seal_id: {seal_id}"]
    files = sorted(p for p in dist.rglob("*")
                   if p.is_file() and p.name != "BUILDINFO.txt")
    for p in files:
        rel = p.relative_to(dist).as_posix()
        lines.append(f"sha256 {hashlib.sha256(p.read_bytes()).hexdigest()} {rel}")
    (dist / "BUILDINFO.txt").write_text("\n".join(lines) + "\n",
                                        encoding="utf-8", newline="\n")
    return seal_id, len(files)


def preconditions(root):
    """Общие изолированные рубежи; отдельно вернуть факт поломки стенда."""
    bad, stand = [], False
    gates = (("G1", "detprof.g1_integrity"), ("G2", "detprof.g2_contracts"),
             ("G4", "detprof.bench"), ("G5", "detprof.g5_seams"),
             ("G3b", "detprof.gate_util"))
    for gid, module in gates:
        status, color, notes, _warnings, broken = gate_util.isolated_gate(
            gid, module, root)
        stand = stand or broken
        if color == "RED" or status in ("error", "fail", "stand"):
            bad.extend(notes)
    return bad, stand


def cmd(root, ns):
    """Команда build: собрать dist/ или честно заблокировать."""
    root = Path(root)
    src, entry = root / "src", map_meta(root)[0]
    if not src.is_dir() or not any(src.rglob("*.py")) or not entry:
        return {"color": "YELLOW", "status": "BLOCKED: NO_RELEASE_TARGET",
                "summary": "BLOCKED: NO_RELEASE_TARGET — нечего собирать "
                           "(пустой src/ или нет entry)",
                "next": "сборка — когда в src/ появятся боевые модули",
                "warnings": [], "gates": {}}
    red = check_assets(root)
    checks, stand = preconditions(root)
    red += checks
    if red:
        return {"color": "RED", "status": "BROKEN_STAND" if stand else "BLOCKED",
                "summary": "сборка заблокирована: " + red[0],
                "next": "см. предупреждения", "warnings": red, "gates": {},
                "stand": stand}
    dist = pack(root)
    red = check_dist(dist, entry, map_meta(root)[1])
    red += smoke_dist(dist, root, entry)
    if red:
        (dist / "BROKEN.txt").write_text("\n".join(red), encoding="utf-8",
                                         newline="\n")
        return {"color": "RED", "status": "BROKEN_BUILD",
                "summary": "дымовой/манифест провалены — dist помечен битым",
                "next": "см. предупреждения (дистрибутив не отдаётся)",
                "warnings": red, "gates": {}}
    seal_id, nfiles = buildinfo(root, dist)
    return {"color": "GREEN", "status": "OK",
            "summary": f"сборка готова: файлов {nfiles}, SEAL-ID {seal_id}",
            "next": "см. dist/ и BUILDINFO.txt", "warnings": [], "gates": {}}


def _w(root, rel, data):
    """Записать файл мини-проекта, создавая каталоги."""
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        p.write_bytes(data)
    else:
        p.write_text(data, encoding="utf-8", newline="\n")


def _mini(root):
    """Мини-боевой проект для самопроверки сборки (строгий счётчик G2)."""
    _w(root, "contracts/REGISTRY.json", '{"v": 3, "contracts": {}}')
    _w(root, "fixtures/_stand/01.json",
       '{"id": "01", "spec": "int>=0", "value": true, "why": "bool"}')
    _w(root, str(Path(config.E2E_IN).parent / "manifest.json"), "{}")
    _w(root, config.E2E_IN, b"hi\n")
    _w(root, config.E2E_OUT, b"ECHO:hi\n")
    _w(root, "src/core/engine.py", "VERSION = 1\n")
    _w(root, "assets/logo.txt", "logo")
    _w(root, "main.py", "import sys\ndata = sys.stdin.read()\n"
                        "sys.stdout.write('ECHO:' + data)\n")
    _w(root, "MAP.md", "# MAP v3 | project=demo | entry=main.py | loc=2/80\n"
                       "A assets/logo.txt used:main\n")
    _w(root, f"{config.GOLDEN_DIR}/demo/manifest.json", '{"eq": "bytes"}')
    for i, (a, b) in enumerate((("xy", "xyab"), ("ab", "abab"), ("cd", "cdab"),
                                ("ef", "efab"), ("gh", "ghab")), 1):
        _w(root, f"{config.GOLDEN_DIR}/demo/{i:02d}.in", a.encode())
        _w(root, f"{config.GOLDEN_DIR}/demo/{i:02d}.out", b.encode())
    _w(root, f"{config.POISON_DIR}/demo/manifest.json",
       '{"refusals": {"01": {"type": "TypeError", "msg_prefix": ""}, '
       '"02": {"type": "TypeError", "msg_prefix": ""}}}')
    _w(root, f"{config.POISON_DIR}/demo/01.in", b"boom")
    _w(root, f"{config.POISON_DIR}/demo/02.in", b"bang")


def selftest():
    """Контрольные значения сборки; возврат — пройденных (всего 7)."""
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _mini(root)
        wavelock.open_ticket(root, "SELFTEST", ["."])
        (root / "assets" / "logo.txt").unlink()
        results.append(any("ассет отсутствует" in x for x in check_assets(root)))
        (root / "assets" / "logo.txt").write_text("logo", encoding="utf-8",
                                                    newline="\n")
        res = cmd("/nonexistent-build-root", None)
        results.append(res["status"] == "BLOCKED: NO_RELEASE_TARGET")
        res = cmd(root, None)
        results.append(res["color"] == "GREEN" and (root / "dist").is_dir())
        (root / "dist" / "extra.txt").write_text("x", encoding="utf-8",
                                                 newline="\n")
        results.append(any("лишнее в dist" in x
                           for x in check_dist(root / "dist", "main.py")))
        info = (root / "dist" / "BUILDINFO.txt").read_text(encoding="utf-8")
        results.append("seal_id:" in info and "sha256 " in info)
        (Path(root) / config.E2E_OUT).write_bytes(b"WRONG")
        results.append(any("дымовой" in x
                           for x in smoke_dist(root / "dist", root, "main.py")))
        hang = root / "dist" / "hang.py"
        hang.write_text("while True:\n    pass\n", encoding="utf-8", newline="\n")
        old_timeout = config.SMOKE_TIMEOUT_S
        config.SMOKE_TIMEOUT_S = 0.1
        try:
            timeout_red = smoke_dist(root / "dist", root, "hang.py")
        finally:
            config.SMOKE_TIMEOUT_S = old_timeout
        results.append(any("тайм-аут" in x for x in timeout_red))
        _w(root, "src/nodes/demo.py", "def run(x):\n    return x + b'ab'\n")
        result = gate_util.probe_coverage(root)
        results.append(not result["red"] and any(
            "убито 1/1" in n for n in result["notes"]))
    return sum(1 for r in results if r)


if __name__ == "__main__":
    ok = selftest()
    print(f"контрольные значения сборки: {ok}/8")
    raise SystemExit(0 if ok == 8 else 20)
