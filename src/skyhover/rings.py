"""Rings around what SkyHover asks about, over the user's program and without touching it.

Everything drawn here lets clicks, typing and scrolling through to the program beneath. Only the
number badges can be clicked. When the program moves or scrolls the rings go, as they would point
at the wrong place.
"""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Sequence
from ctypes import wintypes

import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QToolButton, QWidget

from .marks import Mark
from .theme import ACCENT, SEMI, font

CHECK_MS = 250
MOVED = 14.0  # mean difference (0..255) of what is inside a ring, once something else is there
BADGE = 36
_FLAGS = Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool


def to_qt(x: float, y: float, screens: Sequence[object] | None = None) -> QPointF:
    """A desktop pixel in Qt's coordinates, which are smaller on screens scaled up in Windows."""
    for screen in screens if screens is not None else QGuiApplication.screens():
        area, ratio = screen.geometry(), screen.devicePixelRatio()  # type: ignore[attr-defined]
        if area.x() <= x < area.x() + area.width() * ratio and area.y() <= y < area.y() + area.height() * ratio:
            return QPointF(area.x() + (x - area.x()) / ratio, area.y() + (y - area.y()) / ratio)
    return QPointF(x, y)


class Badge(QToolButton):
    """A number at the corner of a ring. The only part that takes a click."""

    def __init__(self, number: int, label: str) -> None:
        super().__init__(None)
        self.setWindowFlags(_FLAGS)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(BADGE, BADGE)
        self.number = number
        self.setAccessibleName(f"{number}: {label}" if label else str(number))
        self.setToolTip(label)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor("white"), 2.5))
        p.setBrush(QColor("#0067e0" if self.underMouse() else ACCENT))
        p.drawEllipse(QRectF(2, 2, BADGE - 4, BADGE - 4))
        p.setFont(font(18, SEMI))
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, str(self.number))


class Rings(QWidget):
    picked = Signal(int)  # counts from 0
    gone = Signal()  # the program moved, so the rings were taken away

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowTitle("SkyHover rings")
        self.setWindowFlags(_FLAGS | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.marks: list[Mark] = []
        self.places: list[QRectF] = []  # in Qt's coordinates
        self.badges: list[Badge] = []
        self.hidden_from_recordings = False
        self.on_windows = lambda hwnds: None  # told which windows are ours, so that they are never used as targets
        self._hwnd, self._window = 0, (0, 0, 0, 0)
        self._seen: list[np.ndarray] = []
        self._timer = QTimer(self)
        self._timer.setInterval(CHECK_MS)
        self._timer.timeout.connect(self._check)

    def show_marks(self, marks: Sequence[Mark], hwnd: int = 0) -> None:
        self.clear()
        if not marks:
            return
        self.marks = list(marks)
        self.places = []
        for m in self.marks:
            a, b = to_qt(m.x, m.y), to_qt(m.x + m.w - 1, m.y + m.h - 1)
            self.places.append(QRectF(a, b).normalized().adjusted(-5, -5, 5, 5))
        screen = QGuiApplication.screenAt(self.places[0].center().toPoint()) or QGuiApplication.primaryScreen()
        self.setGeometry(screen.geometry())
        self._hwnd, self._window = hwnd, _window_rect(hwnd)
        self.show()
        if len(self.marks) > 1:
            area = screen.geometry()
            for n, (m, place) in enumerate(zip(self.marks, self.places)):
                badge = Badge(n + 1, m.label)
                at = place.topLeft().toPoint() - QPoint(BADGE // 2, BADGE // 2)
                badge.move(max(area.left(), min(at.x(), area.right() - BADGE)), max(area.top(), min(at.y(), area.bottom() - BADGE)))
                badge.clicked.connect(lambda _c=False, i=n: self.picked.emit(i))
                badge.show()
                self.badges.append(badge)
        self._protect()
        self.on_windows(self.hwnds())
        self._seen = []
        self._timer.start()

    def hwnds(self) -> list[int]:
        return [int(w.winId()) for w in (self, *self.badges)]

    def clear(self) -> None:
        self._timer.stop()
        for badge in self.badges:
            badge.hide()
            badge.deleteLater()
        self.badges, self.marks, self.places = [], [], []
        self.on_windows([])
        self.hide()

    def _protect(self) -> None:
        if self.hidden_from_recordings and sys.platform == "win32" and QGuiApplication.platformName() == "windows":
            for hwnd in self.hwnds():
                ctypes.WinDLL("user32").SetWindowDisplayAffinity(wintypes.HWND(hwnd), 0x11)

    # Still in the right place? ------------------------------------------------------------------

    def _check(self) -> None:
        if self._hwnd and _window_rect(self._hwnd) != self._window:
            self._lost()
            return
        now = self._look()
        if not now:
            return
        if not self._seen:
            self._seen = now  # the first look, once the rings themselves are drawn
        elif any(float(np.abs(a - b).mean()) > MOVED for a, b in zip(self._seen, now)):
            self._lost()

    def _look(self) -> list[np.ndarray]:
        """What is inside each ring, tiny and grey."""
        if sys.platform != "win32" or QGuiApplication.platformName() != "windows":
            return []
        try:
            import mss
            from PIL import Image

            out = []
            with mss.mss() as grab:
                for m in self.marks:
                    shot = grab.grab({"left": m.x, "top": m.y, "width": max(4, m.w), "height": max(4, m.h)})
                    small = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX").convert("L").resize((32, 16))
                    out.append(np.asarray(small, np.float32))
            return out
        except Exception:
            return []

    def _lost(self) -> None:
        self.clear()
        self.gone.emit()

    def paintEvent(self, event) -> None:
        if not self.places:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        origin = QPointF(self.geometry().topLeft())
        around = QPainterPath()
        around.addRect(QRectF(self.rect()))
        holes = QPainterPath()
        for place in self.places:
            holes.addRoundedRect(place.translated(-origin), 12, 12)
        p.fillPath(around.subtracted(holes), QColor(12, 20, 34, 70))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for place in self.places:
            here = place.translated(-origin)
            for width, alpha in ((13, 34), (9, 60)):  # a soft glow, so it shows on blue too
                p.setPen(QPen(QColor(255, 255, 255, alpha * 2), width))
                p.drawRoundedRect(here, 12, 12)
            p.setPen(QPen(QColor(ACCENT), 3.5))
            p.drawRoundedRect(here, 12, 12)
        if len(self.places) == 1 and self.marks[0].label:
            self._tag(p, self.places[0].translated(-origin), self.marks[0].label)

    def _tag(self, p: QPainter, ring: QRectF, text: str) -> None:
        p.setFont(font(15, SEMI))
        width = min(self.width() - 20.0, p.fontMetrics().horizontalAdvance(text) + 28.0)
        x = max(8.0, min(ring.left(), self.width() - width - 8))
        y = ring.bottom() + 10 if ring.bottom() + 50 < self.height() else ring.top() - 42
        box = QRectF(x, max(4.0, y), width, 32)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(ACCENT))
        p.drawRoundedRect(box, 16, 16)
        p.setPen(QColor("white"))
        p.drawText(box.adjusted(12, 0, -12, 0), Qt.AlignmentFlag.AlignCenter, p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(width - 24)))


def _window_rect(hwnd: int) -> tuple[int, int, int, int]:
    if not hwnd or sys.platform != "win32":
        return 0, 0, 0, 0
    rect = wintypes.RECT()
    ctypes.WinDLL("user32").GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def clear_spot(size: QRectF, now: QPointF, area: QRect, avoid: Sequence[QRectF]) -> QPointF:
    """Where a panel of this size hides none of `avoid`: its top left corner, as near to `now` as it goes."""
    w, h, gap = size.width(), size.height(), 12.0
    middle = area.x() + (area.width() - w) / 2
    left, right = area.x() + gap, area.x() + area.width() - w - gap
    top, bottom = area.y() + gap, area.y() + area.height() - h - gap
    spots = [now, QPointF(middle, bottom), QPointF(middle, top), QPointF(left, bottom), QPointF(right, bottom), QPointF(left, top), QPointF(right, top)]
    spots += [QPointF(left, area.y() + (area.height() - h) / 2), QPointF(right, area.y() + (area.height() - h) / 2)]

    def _covered(at: QPointF) -> float:
        panel = QRectF(at.x() - 8, at.y() - 8, w + 16, h + 16)
        return sum((both := panel.intersected(place)).width() * both.height() for place in avoid if panel.intersects(place))

    return min(spots, key=_covered)  # the first of the best
