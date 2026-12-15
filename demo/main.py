"""Демо-утилита «Конвейер строк» (W15): stdin -> cut -> tag -> stdout."""
import importlib.util
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent


def _load(name):
    """Узел конвейера по пути — так модули грузит и сам стенд."""
    spec = importlib.util.spec_from_file_location(
        name, BASE / "src" / "nodes" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    """Сквозной прогон: данные идут через оба узла; версия — в журнал ошибок."""
    version = (BASE / "src" / "assets" / "version.txt").read_text(
        encoding="utf-8").strip()
    sys.stderr.write(f"конвейер {version}\n")
    data = _load("cut_lines").run(sys.stdin.buffer.read())
    sys.stdout.buffer.write(_load("tag_lines").run(data))


if __name__ == "__main__":
    main()
