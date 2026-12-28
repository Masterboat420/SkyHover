"""SkyHover's own pointer: it shows where a step happens, while the person's mouse stays where it is.

It is only drawn. Clicks go through it, and it steps aside while a picture of the screen is taken,
so that the model does not see it as part of a program.
"""

from __future__ import annotations

import ctypes
import sys
import threading

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from .rings import to_qt
from .theme import ACCENT

SIZE = 64
TIP = QPointF(22, 20)  # where the point of the arrow is inside the window
GLIDE_MS = 170
PRESS_MS = 320
IDLE_MS = 6000  # then it fades from view until the next step
ASIDE_S = 0.12  # the longest a picture waits for it


class Pointer(QWidget):
    _aside = Signal()

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowTitle("SkyHover pointer")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedSize(SIZE, SIZE)
        self.spot = QPointF(0, 0)  # where the tip is, in Qt's coordinates
        self._press = 1.0  # 0 to 1 while a click spreads
        self._gone = threading.Event()
        self._showing = False  # read from the engine's thread
        self._glide = QVariantAnimation(self)
        self._glide.setDuration(GLIDE_MS)
        self._glide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._glide.valueChanged.connect(self._place)
        self._ring = QVariantAnimation(self)
        self._ring.setDuration(PRESS_MS)
        self._ring.setStartValue(0.0)
        self._ring.setEndValue(1.0)
        self._ring.valueChanged.connect(self._pressing)
        self._rest = QTimer(self)
        self._rest.setSingleShot(True)
        self._rest.timeout.connect(self.leave)
        self._aside.connect(self._step_aside)

    def show_at(self, x: int, y: int, what: str) -> None:
        if what == "gone":
            self.leave()
            return
        target = to_qt(x, y)
        self._glide.stop()
        if self.isVisible() and (target - self.spot).manhattanLength() > 3:
            self._glide.setStartValue(self.spot)
            self._glide.setEndValue(target)
            self._glide.start()
        else:
            self._place(target)
        if what == "click":
            self._ring.stop()
            self._ring.start()
        self.show()
        self._showing = True
        self._rest.start(IDLE_MS)

    def leave(self) -> None:
        self._glide.stop()
        self._ring.stop()
        self._rest.stop()
        self.hide()
        self._showing = False

    def step_aside(self) -> None:
        """Called by the engine's threads right before they take a picture. Returns once it is off the screen."""
        if not self._showing or threading.current_thread() is threading.main_thread():
            return
        self._gone.clear()
        self._aside.emit()
        self._gone.wait(ASIDE_S)

    def _step_aside(self) -> None:
        self.leave()
        if sys.platform == "win32" and QGuiApplication.platformName() == "windows":
            ctypes.WinDLL("dwmapi").DwmFlush()  # until the screen is drawn without it
        self._gone.set()

    def _place(self, spot: QPointF) -> None:
        self.spot = QPointF(spot)
        self.move((self.spot - TIP).toPoint())

    def _pressing(self, value: float) -> None:
        self._press = float(value)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._press < 1.0:
            ring = QColor(ACCENT)
            ring.setAlphaF(0.55 * (1.0 - self._press))
            p.setPen(QPen(ring, 3))
            size = 5 + 13 * self._press
            p.drawEllipse(QRectF(TIP.x() - size, TIP.y() - size, 2 * size, 2 * size))
        arrow = QPainterPath(TIP)
        for x, y in ((0, 25), (6.2, 19.4), (10.6, 28.6), (15, 26.6), (10.8, 17.6), (18.6, 17.2)):
            arrow.lineTo(TIP + QPointF(x, y))
        arrow.closeSubpath()
        p.setPen(QPen(QColor("white"), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(QColor(ACCENT))
        p.drawPath(arrow)
