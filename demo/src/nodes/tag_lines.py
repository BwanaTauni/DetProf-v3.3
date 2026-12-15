"""Узел tag: маркирует строки номерами по порядку, с единицы."""


def run(data):
    """bytes -> bytes: «NN: строка» через LF; пустое — пусто."""
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("tag: ждётся bytes")
    try:
        text = bytes(data).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("tag: не UTF-8") from exc
    lines = [ln for ln in text.split("\n") if ln]
    out = []
    for i, ln in enumerate(lines):
        out.append(f"{i + 1:02d}: {ln}")
    return ("\n".join(out) + "\n" if out else "").encode("utf-8")
