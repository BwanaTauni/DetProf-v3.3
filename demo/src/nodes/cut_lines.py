"""Узел cut: режет пустые строки и комментарии, держит строку <= MAX."""
MAX = 200


def run(data):
    """bytes -> bytes: чистые строки через LF; мусор за борт, длинное — отказ."""
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("cut: ждётся bytes")
    try:
        text = bytes(data).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("cut: не UTF-8") from exc
    out = []
    for line in text.split("\n"):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if len(s) > MAX:
            raise ValueError("cut: строка длиннее лимита")
        out.append(s)
    return ("\n".join(out) + "\n" if out else "").encode("utf-8")
