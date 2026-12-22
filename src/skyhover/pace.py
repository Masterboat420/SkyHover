"""How long a job has taken and about how much is left, from the steps that are really done."""

from __future__ import annotations

import time
from typing import Callable

PRIOR_WEIGHT = 1.5  # how many finished steps the pace of earlier jobs counts for
MIN_STEP_S, MAX_STEP_S = 2.0, 1200.0


def clock_text(seconds: float) -> str:
    whole = int(seconds)
    return f"{whole // 3600}:{whole % 3600 // 60:02}:{whole % 60:02}" if whole >= 3600 else f"{whole // 60}:{whole % 60:02}"


def left_text(seconds: float) -> str:
    """Rounded, because it is an estimate."""
    if seconds < 50:
        return "under a minute left"
    minutes = round(seconds / 60)
    if minutes < 10:
        return f"about {max(1, minutes)} min left"
    if minutes < 55:
        return f"about {round(minutes / 5) * 5} min left"
    hours = round(minutes / 30) / 2
    return f"about {hours:g} {'hour' if hours == 1 else 'hours'} left"


class Pace:
    def __init__(self, now: Callable[[], float] = time.monotonic) -> None:
        self._now = now
        self.start()

    def start(self, usual: float = 0.0) -> None:
        """`usual`: seconds a step took in earlier jobs with this model, or 0."""
        self._began = self._step_began = self._now()
        self._usual = usual
        self._took: list[float] = []
        self._done: int | None = None
        self.total = 0
        self._paused_at: float | None = None

    def plan(self, done: int, total: int) -> None:
        """The plan changed. Steps finished before this run do not count towards the pace."""
        now = self._now()
        if self._done is None:
            self._step_began = now if done == 0 else self._began  # writing the plan is not a step
        elif done > self._done:
            each = (now - self._step_began) / (done - self._done)
            self._took += [min(MAX_STEP_S, max(MIN_STEP_S, each))] * (done - self._done)
            self._step_began = now
        self._done, self.total = done, total

    def hold(self, on: bool) -> None:
        """Waiting for the user's answer is not working time."""
        now = self._now()
        if on and self._paused_at is None:
            self._paused_at = now
        elif not on and self._paused_at is not None:
            waited = now - self._paused_at
            self._began += waited
            self._step_began += waited
            self._paused_at = None

    def elapsed(self) -> float:
        return (self._paused_at or self._now()) - self._began

    def share(self) -> float | None:
        """How much of the plan is done, 0 to 1."""
        return self._done / self.total if self.total and self._done is not None else None

    def step_seconds(self) -> float:
        """Typical seconds per step, or 0 if there is nothing to go by yet."""
        weight = PRIOR_WEIGHT if self._usual else 0.0
        count = weight + len(self._took)
        return (self._usual * weight + sum(self._took)) / count if count else 0.0

    def left(self) -> float | None:
        """Estimated seconds until the plan is done, or None while there is no basis for one."""
        each = self.step_seconds()
        if not each or not self.total or self._done is None or self._done >= self.total:
            return None
        on_this = (self._paused_at or self._now()) - self._step_began
        # A step that overruns is probably a slow one: expect some more of it, not zero.
        this = max(each - on_this, 0.35 * on_this, 0.25 * each)
        return this + each * (self.total - self._done - 1)

    def learned(self) -> float:
        """What to remember for the next job."""
        return round(self.step_seconds(), 1) if self._took else self._usual

    def text(self) -> str:
        left = self.left()
        if left is not None:
            return f"{clock_text(self.elapsed())}  ·  {left_text(left)}"
        # A plan without a finished step: say why there is no estimate
        waiting = self.total and self._done is not None and self._done < self.total
        return clock_text(self.elapsed()) + ("  ·  time left after this step" if waiting else "")
