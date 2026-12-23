"""How much SkyHover asks of the AI models: counted on this PC, by day, purpose and model.

Services count differently, and plans do not say how much of a limit one request takes. So requests
and tokens are kept for every model, and a price only where the service itself reports one. No
request, answer or picture is stored here, only numbers.
"""

from __future__ import annotations

import contextlib
import contextvars
import datetime
import json
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

DAYS_KEPT = 60
KINDS = {"jobs": "Jobs you ask for", "helpers": "Helpers", "scheduled": "Scheduled jobs", "watch": "Watch and power mode"}
BY_ITSELF = ("scheduled", "watch")  # what nobody asked for just now, and so has a daily limit


@dataclass
class Count:
    requests: int = 0
    sent: int = 0  # tokens to the model, those it remembered included
    written: int = 0  # tokens from the model
    price: float = 0.0  # US dollars, as reported by the service

    def add(self, other: "Count") -> "Count":
        return Count(self.requests + other.requests, self.sent + other.sent, self.written + other.written, self.price + other.price)


class UsageLog:
    """Safe to use from any thread."""

    def __init__(self, path: Path, today: Callable[[], datetime.date] = datetime.date.today) -> None:
        self.path = path
        self._today = today
        self._lock = threading.Lock()
        self._days: dict[str, dict[str, Count]] = {}  # day -> "kind|model" -> count
        self.on_change: Callable[[], None] = lambda: None
        with contextlib.suppress(OSError, ValueError, TypeError, AttributeError, LookupError):
            raw = json.loads(path.read_text(encoding="utf-8"))
            self._days = {str(day): {str(k): Count(int(v[0]), int(v[1]), int(v[2]), float(v[3])) for k, v in rows.items()} for day, rows in raw.items()}

    def add(self, kind: str, model: str, *, requests: int = 1, sent: int = 0, written: int = 0, price: float = 0.0) -> None:
        with self._lock:
            day = self._days.setdefault(self._today().isoformat(), {})
            key = f"{kind}|{model}"
            day[key] = day.get(key, Count()).add(Count(requests, max(0, sent), max(0, written), max(0.0, price)))
            oldest = (self._today() - datetime.timedelta(days=DAYS_KEPT)).isoformat()
            self._days = {d: rows for d, rows in self._days.items() if d >= oldest}
            self._save()
        self.on_change()

    def _save(self) -> None:
        with contextlib.suppress(OSError):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({d: {k: [c.requests, c.sent, c.written, round(c.price, 6)] for k, c in rows.items()} for d, rows in self._days.items()}), encoding="utf-8")
            tmp.replace(self.path)

    def clear(self) -> None:
        with self._lock:
            self._days = {}
            self._save()
        self.on_change()

    def rows(self, days: int = 1) -> list[tuple[str, str, Count]]:
        """(kind, model, count) over the last `days` days, today included. Most used first."""
        since = (self._today() - datetime.timedelta(days=days - 1)).isoformat()
        out: dict[str, Count] = {}
        with self._lock:
            for day, rows in self._days.items():
                if day >= since:
                    for key, count in rows.items():
                        out[key] = out.get(key, Count()).add(count)
        found = [(*key.split("|", 1), count) for key, count in out.items()]
        return sorted(found, key=lambda r: -r[2].requests)  # type: ignore[arg-type, return-value]

    def total(self, days: int = 1, kinds: tuple[str, ...] = ()) -> Count:
        out = Count()
        for kind, _model, count in self.rows(days):
            if not kinds or kind in kinds:
                out = out.add(count)
        return out

    def left_today(self, limit: int) -> int:
        """Requests SkyHover may still make by itself today. `limit` 0 means no limit."""
        return 10**9 if limit <= 0 else max(0, limit - self.total(1, BY_ITSELF).requests)


# Where the requests of the current task are counted, and as what
_counting: contextvars.ContextVar[tuple[UsageLog, str] | None] = contextvars.ContextVar("skyhover_usage", default=None)


@contextlib.contextmanager
def counted_as(log: UsageLog | None, kind: str) -> Iterator[None]:
    """Everything asked of a model in here, and in tasks started from here, counts as `kind`."""
    token = _counting.set((log, kind) if log is not None else None)
    try:
        yield
    finally:
        with contextlib.suppress(ValueError):  # closed from another task
            _counting.reset(token)


def begin(log: UsageLog, kind: str) -> None:
    """The same for the rest of the current asyncio task."""
    _counting.set((log, kind))


def record(model: str, *, sent: int | None = 0, written: int | None = 0, price: float | None = 0.0) -> None:
    """One request to a model was answered."""
    if (where := _counting.get()) is not None:
        where[0].add(where[1], model, sent=int(sent or 0), written=int(written or 0), price=float(price or 0.0))


def record_timing(provider: object) -> None:
    """The same for providers that only keep their last numbers."""
    timing = getattr(provider, "timing", None)
    record(str(getattr(provider, "name", "") or "model"), sent=getattr(timing, "input_tokens", 0), written=getattr(timing, "output_tokens", 0))


def tokens(n: int) -> str:
    return f"{n / 1_000_000:.1f} million" if n >= 1_000_000 else f"{n / 1000:.0f} thousand" if n >= 1000 else str(n)


def describe(count: Count) -> str:
    """`12 requests, 48 thousand tokens, about $0.05`"""
    if not count.requests:
        return "Nothing yet"
    parts = [f"{count.requests} request{'s' if count.requests != 1 else ''}"]
    if count.sent + count.written:
        parts.append(f"{tokens(count.sent + count.written)} tokens")
    if count.price >= 0.005:
        parts.append(f"about ${count.price:.2f} at list price")
    return ", ".join(parts)
