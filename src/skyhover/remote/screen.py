"""The live picture: one display, sent as pictures of only the part that changed."""

from __future__ import annotations

import io
import struct
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw

CELL = 32  # changes are found in squares of this many pixels
HEAD = struct.Struct(">BIHHHHB")  # kind, number, x, y, width, height, last part of this picture
KEEP_WHOLE = 0.55  # above this share of changed cells, one picture of everything is smaller


@dataclass(frozen=True)
class Quality:
    width: int  # the picture is made this wide at most
    jpeg: int
    fps: float


QUALITIES = {"saver": Quality(960, 42, 3.0), "normal": Quality(1600, 60, 10.0), "sharp": Quality(3840, 78, 12.0)}


@dataclass(frozen=True)
class Monitor:
    id: int
    left: int
    top: int
    width: int
    height: int
    main: bool = False

    @property
    def area(self) -> tuple[int, int, int, int]:
        return self.left, self.top, self.width, self.height


def monitors() -> list[Monitor]:
    from freefall.capture.displays_win import list_displays

    return [
        Monitor(int(d.display_id), int(d.x), int(d.y), int(d.width_pt), int(d.height_pt), bool(d.is_main)) for d in list_displays()
    ]


def changed_boxes(before: np.ndarray | None, now: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Rectangles (left, top, right, bottom) that cover everything that changed."""
    height, width = now.shape[:2]
    if before is None or before.shape != now.shape:
        return [(0, 0, width, height)]
    different = np.any(before != now, axis=2)
    if not different.any():
        return []
    rows, cols = -(-height // CELL), -(-width // CELL)
    padded = np.zeros((rows * CELL, cols * CELL), dtype=bool)
    padded[:height, :width] = different
    cells = padded.reshape(rows, CELL, cols, CELL).any(axis=(1, 3))
    if cells.mean() > KEEP_WHOLE:
        return [(0, 0, width, height)]
    boxes: list[list[int]] = []
    for row in np.flatnonzero(cells.any(axis=1)):
        hit = np.flatnonzero(cells[row])
        left, right = int(hit[0]), int(hit[-1]) + 1
        last = boxes[-1] if boxes else None
        # Join with the band above when that sends little that did not change
        if last and last[3] == row and (max(right, last[2]) - min(left, last[0])) <= 1.5 * max(right - left, last[2] - last[0]):
            last[0], last[2], last[3] = min(left, last[0]), max(right, last[2]), int(row) + 1
        else:
            boxes.append([left, int(row), right, int(row) + 1])
    if len(boxes) > 6:
        boxes = [[min(b[0] for b in boxes), boxes[0][1], max(b[2] for b in boxes), boxes[-1][3]]]
    return [(left * CELL, top * CELL, min(right * CELL, width), min(bottom * CELL, height)) for left, top, right, bottom in boxes]


class Grabber:
    """Pictures of a monitor. Belongs to the thread that uses it."""

    def __init__(self) -> None:
        self._mss = None

    def grab(self, monitor: Monitor) -> Image.Image:
        import mss

        if self._mss is None:
            self._mss = mss.mss()
        shot = self._mss.grab({"left": monitor.left, "top": monitor.top, "width": monitor.width, "height": monitor.height})
        return Image.frombuffer("RGB", shot.size, shot.bgra, "raw", "BGRX", 0, 1)


class Stream(threading.Thread):
    """Watches one monitor for one phone. The next picture waits until the phone has drawn the last
    one, so a slow connection gets fewer pictures instead of old ones."""

    def __init__(
        self,
        send: Callable[[bytes], None],
        tell: Callable[[dict], None],
        *,
        find: Callable[[], list[Monitor]] = monitors,
        grab: Callable[[Monitor], Image.Image] | None = None,
        cover: Callable[[], list[tuple[int, int, int, int]]] = lambda: [],
        pointer: Callable[[], tuple[int, int]] = lambda: (0, 0),
    ) -> None:
        super().__init__(name="skyhover-phone-screen", daemon=True)
        self._send, self._tell, self._find, self._cover, self._pointer = send, tell, find, cover, pointer
        self._grab = grab
        self._stop_now, self._wake = threading.Event(), threading.Event()
        self._drawn = threading.Event()
        self._drawn.set()
        self._monitor_id = 0
        self._quality = QUALITIES["normal"]
        self._again = True
        self.on = False
        self.monitor: Monitor | None = None
        self._number = 0

    def show(self, *, on: bool, monitor: int | None = None, quality: str | None = None) -> None:
        if monitor is not None:
            self._monitor_id = monitor
        if quality in QUALITIES:
            self._quality = QUALITIES[quality]
        self.on, self._again = on, True
        self._drawn.set()
        self._wake.set()

    def drawn(self, number: int) -> None:
        if number == self._number:
            self._drawn.set()

    def hurry(self) -> None:
        """Something was just clicked or typed: look now."""
        self._wake.set()

    def stop(self) -> None:
        self._stop_now.set()
        self._wake.set()
        self._drawn.set()

    def _choose(self) -> Monitor | None:
        found = self._find()
        if not found:
            return None
        return next((m for m in found if m.id == self._monitor_id), None) or next((m for m in found if m.main), found[0])

    def _covered(self, picture: Image.Image, monitor: Monitor) -> Image.Image:
        """Hide windows that hold passwords."""
        for left, top, right, bottom in self._cover():
            box = (left - monitor.left, top - monitor.top, right - monitor.left, bottom - monitor.top)
            if box[2] > 0 and box[3] > 0 and box[0] < monitor.width and box[1] < monitor.height:
                ImageDraw.Draw(picture := picture.copy()).rectangle(box, fill=(58, 66, 76))
        return picture

    def run(self) -> None:
        before: np.ndarray | None = None
        shown: tuple[Monitor, int, int] | None = None
        spot: tuple[int, int] | None = None
        grab = self._grab or Grabber().grab
        looked = 0.0
        while not self._stop_now.is_set():
            if not self.on:
                before = shown = spot = None
                self._wake.wait()
                self._wake.clear()
                continue
            if not self._drawn.wait(timeout=8.0):  # the phone is gone or very slow: start again with a whole picture
                self._again = True
            if self._stop_now.is_set():
                return
            began = time.monotonic()
            try:
                if self._again or self.monitor is None or began - looked > 3.0:
                    looked, self.monitor = began, self._choose()
                    if self._again:
                        before, self._again = None, False
                monitor = self.monitor
                if monitor is None:
                    raise OSError("no display")
                picture = self._covered(grab(monitor), monitor)
            except Exception:
                before = shown = self.monitor = None  # the screen is locked, or a display was unplugged
                self._wait(1.0)
                continue
            if monitor.width > self._quality.width:
                height = round(monitor.height * self._quality.width / monitor.width)
                picture = picture.resize((self._quality.width, height), Image.Resampling.BILINEAR, reducing_gap=1.5)
            if (monitor, *picture.size) != shown:
                shown, before = (monitor, *picture.size), None
                self._tell({"t": "screen", "w": picture.width, "h": picture.height, "monitor": monitor.id})
            now = np.asarray(picture)
            boxes = changed_boxes(before, now)
            before = now
            if (at := self._pointer()) != spot:
                spot = at
                self._tell({"t": "pointer", "x": round((at[0] - monitor.left) / monitor.width, 5), "y": round((at[1] - monitor.top) / monitor.height, 5)})
            if boxes:
                self._drawn.clear()
                self._number = (self._number + 1) % 2**32
                for n, box in enumerate(boxes, 1):
                    data = io.BytesIO()
                    picture.crop(box).save(data, "JPEG", quality=self._quality.jpeg)
                    self._send(HEAD.pack(1, self._number, box[0], box[1], box[2] - box[0], box[3] - box[1], n == len(boxes)) + data.getvalue())
            self._wait(max(0.0, 1 / self._quality.fps - (time.monotonic() - began)))

    def _wait(self, seconds: float) -> None:
        self._wake.wait(timeout=seconds)
        self._wake.clear()
