"""Working ahead: a request is prepared while the user may still be speaking.

A held run reads the screen and asks the model, but waits before its first effect. It is
then released (the user meant exactly that) or dropped (they kept talking). Everything it
would have shown or logged is kept back until it is released.
"""

from __future__ import annotations

import asyncio
import contextvars
import re
from dataclasses import fields
from typing import Any, Callable

HOLD_LIMIT_S = 8.0

current: contextvars.ContextVar["HeldRun | None"] = contextvars.ContextVar("skyhover_held_run", default=None)


def same_words(a: str, b: str) -> bool:
    def words(text: str) -> list[str]:
        return re.findall(r"\w+", text.lower())

    return words(a) == words(b) != []


class HeldRun:
    def __init__(self, text: str, callbacks_type: type) -> None:
        self.text = text
        self.released = False
        self.dropped = False
        self.provider: Any = None
        self.future: Any = None
        self.finished = asyncio.Event()
        self._go = asyncio.Event()
        self._kept: list[Callable[[], None]] = []

        def _keep(name: str) -> Callable[..., None]:
            return lambda *args: self._kept.append(lambda: getattr(self.target(), name)(*args))

        self.target: Callable[[], Any] = lambda: None
        self.callbacks = callbacks_type(**{f.name: _keep(f.name) for f in fields(callbacks_type) if f.name not in ("on_approval", "on_choice")})

    def keep(self, action: Callable[[], None]) -> None:
        self._kept.append(action)

    def release(self) -> None:
        """Show what was kept back, in order, and let the run act. Runs on the engine's loop."""
        if self.dropped:
            return
        self.released = True
        kept, self._kept = self._kept, []
        for action in kept:
            action()
        self._go.set()

    async def wait(self) -> None:
        if not self.released:
            await self._go.wait()


async def go_ahead() -> None:
    """Wait here until the current run may have an effect. Immediate for ordinary runs."""
    run = current.get()
    if run is not None:
        await run.wait()
