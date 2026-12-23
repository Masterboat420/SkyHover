"""Let a persistent CLI session finish a turn after SkyHover stopped listening.

A task ends at `done`, usually a moment before the CLI reports its result. Closing
the process there would make the next task pay for a cold start, so the rest of the
turn is read and dropped in the background instead.
"""

from __future__ import annotations

import asyncio
import json
from typing import Callable

DRAIN_TIMEOUT_S = 10.0  # a reply still running this long after `done` is abandoned
SETTLE_TIMEOUT_S = 5.0  # a new turn waits this long before giving up the session and its context


class DrainMixin:
    """For warm sessions with `proc`, `turns` and `close()`."""

    _drain_task: asyncio.Task | None = None

    def start_drain(self, is_result: Callable[[dict], bool]) -> None:
        """`is_result` also counts what the reply used, which is only known at its end."""
        self.turns += 1
        self._drain_task = asyncio.get_running_loop().create_task(self._drain(self.proc, is_result))

    async def _drain(self, proc, is_result: Callable[[dict], bool]) -> None:
        async def _read() -> bool:
            while raw := await proc.stdout.readline():
                try:
                    event = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if isinstance(event, dict) and is_result(event):
                    return True
            return False

        finished = False
        try:
            finished = await asyncio.wait_for(_read(), timeout=DRAIN_TIMEOUT_S)
        except Exception:
            pass
        if not finished and self.proc is proc:
            await self.close()

    async def settle(self) -> None:
        """Wait for a running drain. If it is slow, drop the process rather than the user's time."""
        task = self._drain_task
        if task is None or task.done() or task.get_loop() is not asyncio.get_running_loop():
            return
        # asyncio.wait does not cancel the drain when the caller is cancelled (Esc×2).
        _done, pending = await asyncio.wait({task}, timeout=SETTLE_TIMEOUT_S)
        if pending:
            await self.close()

    async def cancel_drain(self) -> None:
        task, self._drain_task = self._drain_task, None
        if task is None or task.done() or task is asyncio.current_task():
            return
        if task.get_loop() is asyncio.get_running_loop():
            task.cancel()
            await asyncio.wait({task})
