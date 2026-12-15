"""Общие помощники рубежей и журнала команд DetProf."""
import importlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import traceback
from datetime import datetime, timezone
from pathlib import Path

from detprof import config, probe


def isolated_gate(gid, mod_name, root):
    """Один рубеж в изоляции: статус, цвет, заметки, предупреждения, стенд."""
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


def probe_coverage(root):
    """Единый расчёт G3b для run и build: агрегированное покрытие щупа."""
    root = Path(root)
    red, notes, total, killed = [], [], 0, 0
    nodes = root / config.NODES_DIR
    for path in sorted(nodes.glob("*.py")) if nodes.is_dir() else []:
        golden = root / config.GOLDEN_DIR / path.stem
        if not golden.is_dir():
            continue
        poison = root / config.POISON_DIR / path.stem
        result = probe.probe_node(
            path, golden, poison if poison.is_dir() else None, root)
        total += result["total"]
        killed += result["killed"]
        notes.append(f"{path.stem}: {result['report']}")
        notes.extend(f"{path.stem}: подсказка: {hint}"
                     for hint in result["hints"])
    coverage = round(100 * killed / total) if total else None
    if total and 100 * killed / total < config.PROBE_COVERAGE_MIN:
        red.append(f"щуп: покрытие {killed}/{total} < "
                   f"{config.PROBE_COVERAGE_MIN}% — сборка заблокирована")
    return {"red": red, "notes": notes, "total": total,
            "killed": killed, "coverage": coverage}


def run_gate(root):
    """Рубеж G3b: ниже порога — красный, отсутствие проб — жёлтый пропуск."""
    result = probe_coverage(root)
    if not result["total"]:
        return {"status": "skip", "color": "YELLOW",
                "summary": "G3b skip: нет узлов с эталонами и изменениями кода"}
    summary = (f"G3b: щуп убил {result['killed']}/{result['total']}, "
               f"покрытие {result['coverage']}%")
    if result["red"]:
        return {"status": "fail", "color": "RED",
                "summary": summary + "; " + result["red"][0]}
    return {"status": "ok", "color": "GREEN", "summary": summary}


def record_run(root, verdict):
    """Добавить запуск в STATUS и обновить тепловую карту (только команда)."""
    path = Path(root) / config.STATUS_FILE
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    gates = ",".join(f"{key}:{value}" for key, value in verdict["gates"].items())
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(f"RUN | {timestamp} | {verdict['color']} | {gates}\n")
    from detprof import heatmap
    heatmap.refresh(root)


def _judge_child(spec):
    """Подпроцесс: загрузить один узел и прогнать golden+poison через judge."""
    source = Path(spec["src"])
    try:
        loader = importlib.util.spec_from_file_location("target_node", source)
        module = importlib.util.module_from_spec(loader)
        loader.loader.exec_module(module)
        run = getattr(module, "run", None)
        if not callable(run):
            return ["нет вызываемой функции run"]
        from detprof import fixtures
        poison = Path(spec["poison"]) if spec.get("poison") else None
        return fixtures.judge(Path(spec["golden"]), poison, run)
    except Exception as exc:
        return [f"судья/узел завершился исключением: {type(exc).__name__}: {exc}"]


def judge_nodes(root):
    """Проверить узлы по фикстурам в отдельных процессах с тайм-аутом."""
    root = Path(root)
    nodes = root / config.NODES_DIR
    failures = []
    env = os.environ.copy()
    env.update(PYTHONHASHSEED="0", PYTHONDONTWRITEBYTECODE="1")
    repo = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = repo + os.pathsep + env.get("PYTHONPATH", "")
    for source in sorted(nodes.glob("*.py")) if nodes.is_dir() else []:
        golden = root / config.GOLDEN_DIR / source.stem
        if not golden.is_dir():
            continue
        poison = root / config.POISON_DIR / source.stem
        spec = {"src": str(source.resolve()), "golden": str(golden.resolve()),
                "poison": str(poison.resolve()) if poison.is_dir() else None}
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "judge.json"
            path.write_text(json.dumps(spec), encoding="utf-8", newline="\n")
            try:
                proc = subprocess.run(
                    [sys.executable, "-m", "detprof.gate_util", "--judge",
                     str(path)], cwd=str(root), env=env, capture_output=True,
                    timeout=config.PROBE_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                failures.append(f"{source.stem}: judge тайм-аут "
                                f"({config.PROBE_TIMEOUT_S}s)")
                continue
        if proc.returncode:
            failures.append(f"{source.stem}: подпроцесс judge, код {proc.returncode}")
            continue
        try:
            data = json.loads(proc.stdout.decode("utf-8", "replace")
                              .strip().splitlines()[-1])
            failures.extend(f"{source.stem}: {item}" for item in data["violations"])
        except (IndexError, ValueError, KeyError, TypeError) as exc:
            failures.append(f"{source.stem}: ответ judge не JSON ({exc})")
    return failures


def _judge_main(path):
    """CLI дочернего судьи: одна JSON-строка для родительского процесса."""
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    print(json.dumps({"violations": _judge_child(spec)}, ensure_ascii=False))
    return 0


if __name__ == "__main__" and sys.argv[1:2] == ["--judge"]:
    raise SystemExit(_judge_main(sys.argv[2]))
