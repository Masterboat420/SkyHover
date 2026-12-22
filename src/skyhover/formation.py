"""Formation: the lead model's path, with helpers that split off and rejoin it."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QToolTip, QWidget

from .theme import ACCENT, FAINT, HELPER, INK, MEDIUM, SEMI, SOFT, STOP, font

LANES = (-1, 1, -2, 2)
LANE_GAP = 48
MIN_STEP, MAX_STEP = 118.0, 150.0
CURVE = 30.0


@dataclass
class Helper:
    id: int
    model: str
    task: str
    start: int
    lane: int
    end: int | None = None
    ok: bool = True
    text: str = ""


class Flight:
    """What happened in a run, in order. Every step, launch and return takes the next position."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.now = 0
        self.steps: list[tuple[int, str]] = []
        self.helpers: list[Helper] = []

    def step(self, text: str) -> None:
        if self.steps and self.steps[-1][1] == text and self.steps[-1][0] == self.now:
            return
        self.now += 1
        self.steps.append((self.now, text))

    def send(self, id: int, model: str, task: str) -> None:
        start = self.now
        taken = {h.lane for h in self.helpers if h.end is None or h.end > start}
        lane = next((x for x in LANES if x not in taken), LANES[len(self.helpers) % len(LANES)])
        self.helpers.append(Helper(id, model, task, start, lane))

    def finish(self, id: int, ok: bool, text: str) -> None:
        helper = next((h for h in self.helpers if h.id == id and h.end is None), None)
        if helper is None:
            return
        self.now = max(self.now, helper.start) + 1
        helper.end, helper.ok, helper.text = self.now, ok, text

    def running(self) -> list[Helper]:
        return [h for h in self.helpers if h.end is None]


class FormationView(QWidget):
    def __init__(self, flight: Flight, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.flight = flight
        self.lead_name = ""
        self.active = False
        self.holding = False
        self.setMouseTracking(True)
        self.setMinimumHeight(232)
        self._shown_now = 0.0
        self._dash = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._advance)

    def refresh(self, *, instant: bool = False) -> None:
        if instant or not self.isVisible():
            self._shown_now = float(self.flight.now)
        elif not self._timer.isActive():
            self._timer.start()
        self.update()

    def showEvent(self, event) -> None:
        self._shown_now = float(self.flight.now)
        self._timer.start()

    def hideEvent(self, event) -> None:
        self._timer.stop()

    def _advance(self) -> None:
        gap = self.flight.now - self._shown_now
        self._shown_now = float(self.flight.now) if abs(gap) < 0.01 else self._shown_now + gap * 0.18
        if self.active and not self.holding:
            self._dash -= 0.35
        elif gap == 0:
            self._timer.stop()
        self.update()

    # Geometry -----------------------------------------------------------------

    @property
    def lead_x(self) -> float:
        return self.width() * 0.60

    def _step(self) -> float:
        return min(MAX_STEP, max(MIN_STEP, (self.lead_x - 24) / max(1.0, self._shown_now + 0.35)))

    def x_of(self, position: float) -> float:
        return self.lead_x - 22 - (self._shown_now - position) * self._step()

    def launch_x(self, h: Helper) -> float:
        """Where a helper leaves the main path: in the gap after its step, clear of the labels."""
        return min(self.x_of(h.start) + self._step() / 2 - CURVE / 2, self.lead_x - 26)

    def _lane_y(self, lane: int) -> float:
        return self.height() / 2 + lane * LANE_GAP

    def helper_tip(self, h: Helper) -> QPointF:
        """Where a running helper's arrow is: further along for the lanes nearest the lead."""
        return QPointF(self.lead_x + (26 if abs(h.lane) == 1 else -6), self._lane_y(h.lane))

    # Painting -----------------------------------------------------------------

    @staticmethod
    def _arrow(p: QPainter, tip: QPointF, size: float, light: str, dark: str) -> None:
        x, y, s = tip.x(), tip.y(), size
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(light))
        p.drawPolygon(QPolygonF([QPointF(x, y), QPointF(x - s * 1.85, y - s * 0.85), QPointF(x - s * 1.4, y)]))
        p.setBrush(QColor(dark))
        p.drawPolygon(QPolygonF([QPointF(x, y), QPointF(x - s * 1.85, y + s * 0.85), QPointF(x - s * 1.4, y)]))

    @staticmethod
    def _text(p: QPainter, rect: QRectF, text: str, align=Qt.AlignmentFlag.AlignLeft) -> None:
        shown = QFontMetrics(p.font()).elidedText(text, Qt.TextElideMode.ElideRight, int(rect.width()))
        p.drawText(rect, int(align | Qt.AlignmentFlag.AlignVCenter), shown)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, mid, lead = self.width(), self.height() / 2, self.lead_x

        # What is still ahead
        ahead = QPen(QColor(20, 32, 44, 95), 2.4, Qt.PenStyle.CustomDashLine, Qt.PenCapStyle.RoundCap)
        ahead.setDashPattern([0.1, 3.4])
        ahead.setDashOffset(self._dash)
        p.setPen(ahead)
        if self.active:
            p.drawLine(QPointF(lead + 12, mid), QPointF(w - 24, mid))

        for h in self.flight.helpers:
            self._paint_helper(p, h)

        # The lead's own path
        start = max(24.0, min(self.x_of(0) - 40, lead - 60))
        glow = QLinearGradient(start, 0, lead, 0)
        glow.setColorAt(0, QColor(10, 122, 255, 70))
        glow.setColorAt(1, QColor(ACCENT))
        p.setPen(QPen(QBrush(glow), 4.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(start, mid), QPointF(lead - 16, mid))
        self._arrow(p, QPointF(lead + 8, mid), 14, "#25d0c0", "#1c8fe0")

        for h in self.flight.helpers:
            if h.end is not None and self.x_of(h.end) > start:
                p.setPen(QPen(QColor(255, 255, 255), 2))
                p.setBrush(QColor(HELPER if h.ok else STOP))
                p.drawEllipse(QPointF(self.x_of(h.end), mid), 6, 6)

        step = self._step()
        last = self.flight.steps[-1][0] if self.flight.steps else None
        for position, text in self.flight.steps:
            x = self.x_of(position)
            if x < start - 1:
                continue
            current = position == last and self.active
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255))
            if not current:
                p.drawEllipse(QPointF(x, mid), 2.2, 2.2)
            p.setFont(font(13, SEMI if current else MEDIUM))
            p.setPen(QColor(INK if current else SOFT))
            half = step / 2 - CURVE / 2 - 2
            left = max(8.0, x - half)
            flags = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap
            box = QRectF(left, mid + 10, 2 * half, 34)  # two lines
            if p.boundingRect(box, int(flags), text).height() > box.height():
                text = QFontMetrics(p.font()).elidedText(text, Qt.TextElideMode.ElideRight, int(3.4 * half))
            p.drawText(box, int(flags), text)
        p.setFont(font(13, SEMI))
        p.setPen(QColor(INK))
        self._text(p, QRectF(lead + 16, mid - 24, 150, 18), self.lead_name)

    def _paint_helper(self, p: QPainter, h: Helper) -> None:
        mid, y = self.height() / 2, self._lane_y(h.lane)
        x0 = self.launch_x(h)
        color = QColor(HELPER if h.ok else STOP)
        path = QPainterPath(QPointF(x0, mid))
        path.cubicTo(QPointF(x0 + CURVE * 0.6, mid), QPointF(x0 + CURVE * 0.4, y), QPointF(x0 + CURVE, y))
        up = h.lane < 0
        if h.end is None:
            tip = self.helper_tip(h)
            path.lineTo(QPointF(tip.x() - 14, y))
        else:
            x1 = self.x_of(h.end)
            path.lineTo(QPointF(x1 - CURVE, y))
            path.cubicTo(QPointF(x1 - CURVE * 0.4, y), QPointF(x1 - CURVE * 0.6, mid), QPointF(x1, mid))
            color.setAlpha(150)
        p.save()
        p.setClipRect(QRectF(16, 0, self.width() - 16, self.height()))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(color, 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPath(path)
        p.restore()
        if h.end is None:
            self._arrow(p, tip, 9, "#a08bff", HELPER)
            room = self.width() - tip.x() - 26
            p.setFont(font(13, SEMI))
            p.setPen(QColor(INK))
            name = QFontMetrics(p.font()).horizontalAdvance(h.model) + 7
            self._text(p, QRectF(tip.x() + 9, y - 10, room, 20), h.model)
            p.setFont(font(13))
            p.setPen(QColor(SOFT))
            if room - name > 30:
                self._text(p, QRectF(tip.x() + 9 + name, y - 10, room - name, 20), h.task)
            return
        left, right = max(18.0, x0 + CURVE * 0.6), self.x_of(h.end) - CURVE * 0.6
        if right - left > 44:
            p.setFont(font(12.5))
            p.setPen(QColor(FAINT))
            self._text(p, QRectF(left, y - 21 if up else y + 3, right - left, 18), h.task)

    # Details on hover ---------------------------------------------------------

    def helper_at(self, pos: QPointF) -> Helper | None:
        for h in reversed(self.flight.helpers):
            right = self.width() if h.end is None else self.x_of(h.end)
            if self.launch_x(h) <= pos.x() <= right and abs(pos.y() - self._lane_y(h.lane)) <= 20:
                return h
        return None

    def mouseMoveEvent(self, event) -> None:
        h = self.helper_at(event.position())
        if h is None:
            QToolTip.hideText()
            event.ignore()
            return
        status = "Still working" if h.end is None else h.text[:500]
        QToolTip.showText(event.globalPosition().toPoint(), f"{h.model}: {h.task}\n\n{status}", self)
