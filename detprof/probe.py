"""Мутационный щуп G3b (v3.3): песочница, таймаут, исключения для 0/1.

На КОПИИ исходника (AST) по ОДНОЙ мутации, до PROBE_MAX на узел:
cmp_swap (<-><=, ==->!=), op_swap (+<->-), not_drop (снятие not),
const_swap (0<->1; НЕ для x[0]/x[1] и границ range). Каждая копия
исполняется в отдельном процессе против golden+poison; зависший мутант
срублен по таймауту и считается убитым. Покрытие = убито/всего; ниже
PROBE_COVERAGE_MIN сборка блокируется. Боевой код не трогается (I-13).
"""
import ast
import copy
import json
import os
import subprocess
import sys
import tempfile
import types
from pathlib import Path

from detprof import config

MUTE_HINTS = {
    "cmp_swap": "равенство на границе не покрыто",
    "op_swap": "результат арифметики не сверен",
    "not_drop": "отрицательная ветка логики не покрыта",
    "const_swap": "нулевой/единичный сценарий не покрыт",
}
CMP_SWAP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE,
            ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq}
OP_SWAP = {ast.Add: ast.Sub, ast.Sub: ast.Add}
SELFTEST_N = 11


def _excluded(node, parent):
    """0/1 не мутируется: индекс x[0]/x[1] и границы range(...) — не сценарий."""
    if isinstance(parent, ast.Subscript) and node is parent.slice:
        return True
    if isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name) \
            and parent.func.id == "range":
        if any(a is node for a in parent.args):
            return True
        return any(k.value is node for k in parent.keywords)
    return False


def _spots(tree):
    """Точки мутации дерева: (вид, индекс узла, индекс операнда) по ast.walk."""
    nodes = list(ast.walk(tree))
    parents = {id(c): n for n in nodes for c in ast.iter_child_nodes(n)}
    out = []
    for wi, node in enumerate(nodes):
        if isinstance(node, ast.Compare):
            for i, op in enumerate(node.ops):
                if type(op) in CMP_SWAP:
                    out.append(("cmp_swap", wi, i))
        if isinstance(node, ast.BinOp) and type(node.op) in OP_SWAP:
            out.append(("op_swap", wi, 0))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            out.append(("not_drop", wi, 0))
        if isinstance(node, ast.Constant) and type(node.value) is int \
                and node.value in (0, 1) \
                and not _excluded(node, parents.get(id(node))):
            out.append(("const_swap", wi, 0))
    return out


def _replace(tree, old, new):
    """Заменить первую ссылку на узел old в дереве (для снятия not)."""
    for parent in ast.walk(tree):
        for field, value in ast.iter_fields(parent):
            if value is old:
                setattr(parent, field, new)
                return True
            if isinstance(value, list):
                for i, item in enumerate(value):
                    if item is old:
                        value[i] = new
                        return True
    return False


def _apply(tree, node, kind, idx):
    """Применить одну мутацию к копии дерева на месте."""
    if kind == "cmp_swap":
        node.ops[idx] = CMP_SWAP[type(node.ops[idx])]()
    elif kind == "op_swap":
        node.op = OP_SWAP[type(node.op)]()
    elif kind == "not_drop":
        _replace(tree, node, node.operand)
    else:
        node.value = 1 - node.value


def mutations(src):
    """AST-мутации: по ОДНОЙ на копию, до PROBE_MAX. -> [(вид, src')]."""
    tree = ast.parse(src)
    out = []
    for kind, wi, idx in _spots(tree)[: config.PROBE_MAX]:
        copy_tree = copy.deepcopy(tree)
        _apply(copy_tree, list(ast.walk(copy_tree))[wi], kind, idx)
        out.append((kind, ast.unparse(copy_tree)))
    return out


def probe(src, kill_check):
    """Щуп: каждая копия против фикстур. kill_check(src') -> True = убит."""
    mutes = mutations(src)
    if not mutes:
        return {"killed": 0, "total": 0, "coverage": None, "hints": [],
                "report": "щуп: мутировать нечего"}
    killed, hints = [], []
    for kind, msrc in mutes:
        if kill_check(msrc):
            killed.append(kind)
        else:
            hints.append(MUTE_HINTS[kind])
    total, k = len(mutes), len(killed)
    coverage = round(100 * k / total)
    return {"killed": k, "total": total, "coverage": coverage,
            "hints": sorted(set(hints)),
            "report": f"щуп: убито {k}/{total}, {coverage}%"}


def blocks_build(result):
    """build обязан стать КРАСНЫМ при покрытии ниже PROBE_COVERAGE_MIN."""
    cov = result["coverage"]
    return cov is not None and cov < config.PROBE_COVERAGE_MIN


def _env():
    """Окружение подпроцесса: детерминизм и запрет кэша байткода (I-11)."""
    env = dict(os.environ)
    env["PYTHONHASHSEED"] = "0"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    root = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = root + os.pathsep + env.get("PYTHONPATH", "")
    return env


def _run_mutant(msrc, golden, poison, root, timeout=None):
    """Мутант в песочнице: True = убит (в т.ч. завис и срублен по таймауту)."""
    t = timeout or config.PROBE_TIMEOUT_S
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        (base / "mutant.py").write_text(msrc, encoding="utf-8", newline="\n")
        spec = {"src": str(base / "mutant.py"),
                "golden": str(golden) if golden else None,
                "poison": str(poison) if poison else None}
        (base / "spec.json").write_text(json.dumps(spec), encoding="utf-8",
                                        newline="\n")
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "detprof.probe", "--mutant",
                 str(base / "spec.json")],
                cwd=str(root), env=_env(), capture_output=True, timeout=t)
        except subprocess.TimeoutExpired:
            return True
    if proc.returncode != 0:
        raise RuntimeError(f"щуп: сбой подпроцесса: код {proc.returncode}")
    lines = proc.stdout.decode("utf-8", "replace").strip().splitlines()
    try:
        return bool(json.loads(lines[-1])["killed"])
    except (IndexError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError(f"щуп: сбой подпроцесса: {exc}") from exc


def _mutant_main(spec_path):
    """Подпроцесс мутанта: одна строка JSON в stdout, код выхода всегда 0."""
    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    try:
        msrc = Path(spec["src"]).read_text(encoding="utf-8")
        mod = types.ModuleType("mutant")
        exec(compile(msrc, spec["src"], "exec"), mod.__dict__)
    except Exception:
        print(json.dumps({"killed": True, "why": "crash"}))
        return 0
    run = getattr(mod, "run", None)
    if not callable(run):
        print(json.dumps({"killed": True, "why": "crash"}))
        return 0
    from detprof import fixtures
    golden = Path(spec["golden"]) if spec.get("golden") else None
    poison = Path(spec["poison"]) if spec.get("poison") else None
    violations = fixtures.judge(golden, poison if poison else None, run)
    print(json.dumps({"killed": bool(violations),
                      "why": "violations" if violations else "survived",
                      "violations": len(violations)}))
    return 0


def probe_node(node_path, golden_dir, poison_dir, root, timeout=None):
    """Щуп узла: мутанты исходника против эталонов, каждый в подпроцессе."""
    src = Path(node_path).read_text(encoding="utf-8")

    def kill(msrc):
        return _run_mutant(msrc, golden_dir, poison_dir, root, timeout)

    return probe(src, kill)


def _timeout_probe():
    """Зависший мутант срублен по таймауту -> щуп считает его убитым."""
    with tempfile.TemporaryDirectory() as td:
        golden = Path(td) / "golden"
        golden.mkdir()
        (golden / "manifest.json").write_text('{"eq": "bytes"}\n',
                                             encoding="utf-8", newline="\n")
        (golden / "01.in").write_bytes(b"xy")
        (golden / "01.out").write_bytes(b"xy")
        return _run_mutant("def run(d):\n    while True:\n        pass\n",
                           golden, None, Path.cwd(), timeout=0.5) is True


def selftest():
    """Контрольные значения G3b; возврат — число пройденных (всего 11)."""
    results = []
    src = ("def calc(x, flag):\n    if x < 10:\n"
           "        return x + 1 if not flag else 0\n    return 1\n")
    mutes = mutations(src)
    results.append(mutations(src) == mutes and all(m != src for _, m in mutes))
    results.append(0 < len(mutes) <= config.PROBE_MAX
                   and set(k for k, _ in mutes) <= set(MUTE_HINTS))
    results.append(mutations("y = x[0]\nz = x[1]") == [])
    results.append(mutations("for i in range(5):\n    pass") == [])
    results.append(mutations("for i in range(0, 10):\n    pass") == [])
    results.append([k for k, _ in mutations("y = 0")] == ["const_swap"])
    results.append(probe(src, lambda m: True)["coverage"] == 100)
    res = probe(src, lambda m: False)
    results.append(res["killed"] == 0 and bool(res["hints"]))
    res = probe(src, lambda m: "<=" in m)
    results.append(res["coverage"] == 20 and blocks_build(res))
    results.append(not blocks_build({"coverage": 100}))
    results.append(_timeout_probe())
    return sum(1 for r in results if r)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--mutant"]:
        raise SystemExit(_mutant_main(Path(sys.argv[2])))
    ok = selftest()
    print(f"контрольные значения G3b (щуп): {ok}/{SELFTEST_N}")
    raise SystemExit(0 if ok == SELFTEST_N else 20)
