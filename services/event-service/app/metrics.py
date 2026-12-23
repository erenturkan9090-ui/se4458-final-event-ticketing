"""Very small in-process counters, shown at GET /metrics (Prometheus text format)."""
import threading

_lock = threading.Lock()
_counters = {}


def inc(name, amount=1):
    with _lock:
        _counters[name] = _counters.get(name, 0) + amount


def get(name):
    return _counters.get(name, 0)


def render():
    with _lock:
        lines = [f"{name} {value}" for name, value in sorted(_counters.items())]
    return "\n".join(lines) + "\n"
