"""Multi-monitor transparent click-through overlay for target hints and floating status toasts."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

from freefall.types import DisplayGeometry

from .engine import OverlayShape

_COLORS = {
    "cyan": QColor(34, 211, 238),
    "amber": QColor(251, 191, 36),
    "emerald": QColor(52, 211, 153),
    "red": QColor(248, 113, 113),
    "violet": QColor(167, 139, 250),
}


class ScreenOverlay(QWidget):
    """Frameless always-on-top click-through annotation + toast layer on the target monitor."""

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._shapes: list[OverlayShape] = []
        self._toast: tuple[str, str] | None = None
        self._target_display: DisplayGeometry | None = None

        self._clear_timer = QTimer(self)
        self._clear_timer.setSingleShot(True)
        self._clear_timer.timeout.connect(self.clear_shapes)

        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._clear_toast)

        self._fit_screen()

    def set_target_display(self, display: DisplayGeometry | None) -> None:
        self._target_display = display
        self._fit_screen()

    def _fit_screen(self) -> None:
        if self._target_display is not None:
            d = self._target_display
            self.setGeometry(QRect(int(d.x), int(d.y), int(d.width_pt), int(d.height_pt)))
            return
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.geometry())

    def show_shape(self, shape: OverlayShape, auto_clear_ms: int = 3200) -> None:
        if shape.kind == "clear":
            self.clear_shapes()
            return
        self._fit_screen()
        self._shapes.append(shape)
        if len(self._shapes) > 6:
            self._shapes = self._shapes[-6:]
        self.show()
        self.update()
        self._clear_timer.start(auto_clear_ms)

    def show_toast(self, text: str, color: str = "cyan", duration_ms: int = 2600) -> None:
        clean = " ".join(text.strip().split())[:120]
        if not clean:
            return
        self._fit_screen()
        self._toast = (clean, color)
        self.show()
        self.update()
        self._toast_timer.start(duration_ms)

    def _clear_toast(self) -> None:
        self._toast = None
        self.update()
        if not self._shapes:
            self.hide()

    def clear_shapes(self) -> None:
        self._shapes.clear()
        self.update()
        if self._toast is None:
            self.hide()

    def paintEvent(self, event) -> None:
        if not self._shapes and self._toast is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        origin = self.geometry().topLeft()
        font = QFont("Segoe UI", 10, QFont.Weight.DemiBold)
        painter.setFont(font)

        for s in self._shapes:
            col = _COLORS.get(s.color, _COLORS["cyan"])
            fill = QColor(col.red(), col.green(), col.blue(), 38)
            pen = QPen(col, 2.5)
            painter.setPen(pen)

            if s.kind == "dot":
                cx = s.x - origin.x()
                cy = s.y - origin.y()
                painter.setBrush(fill)
                painter.drawEllipse(QPointF(cx, cy), 22, 22)
                painter.setBrush(col)
                painter.drawEllipse(QPointF(cx, cy), 5, 5)
                if s.label:
                    self._draw_label(painter, cx + 28, cy - 12, s.label, col)
            elif s.kind == "box":
                rect = QRectF(s.x - origin.x(), s.y - origin.y(), s.w, s.h)
                dashed = QPen(col, 2.5, Qt.PenStyle.DashLine)
                painter.setPen(dashed)
                painter.setBrush(fill)
                painter.drawRoundedRect(rect, 8, 8)
                if s.label:
                    self._draw_label(painter, rect.left(), max(8, rect.top() - 26), s.label, col)
            elif s.kind == "arrow":
                p1 = QPointF(s.x - origin.x(), s.y - origin.y())
                p2 = QPointF(s.x2 - origin.x(), s.y2 - origin.y())
                painter.drawLine(p1, p2)
                painter.setBrush(col)
                painter.drawEllipse(p2, 6, 6)
                if s.label:
                    self._draw_label(painter, p2.x() + 10, p2.y() - 12, s.label, col)

        if self._toast is not None:
            txt, color_name = self._toast
            col = _COLORS.get(color_name, _COLORS["cyan"])
            toast_font = QFont("Segoe UI", 11, QFont.Weight.DemiBold)
            painter.setFont(toast_font)
            fm = painter.fontMetrics()
            w = min(self.width() - 40, fm.horizontalAdvance(txt) + 32)
            h = fm.height() + 16
            x = (self.width() - w) / 2.0
            y = 22.0
            rect = QRectF(x, y, w, h)
            painter.setPen(QPen(col, 1.5))
            painter.setBrush(QColor(15, 20, 30, 232))
            painter.drawRoundedRect(rect, h / 2.0, h / 2.0)
            painter.setPen(QColor(240, 246, 255))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, txt)

    @staticmethod
    def _draw_label(painter: QPainter, x: float, y: float, text: str, col: QColor) -> None:
        fm = painter.fontMetrics()
        w = fm.horizontalAdvance(text) + 16
        h = fm.height() + 8
        rect = QRectF(x, y, w, h)
        painter.setPen(QPen(col, 1.2))
        painter.setBrush(QColor(15, 20, 30, 225))
        painter.drawRoundedRect(rect, 6, 6)
        painter.setPen(QColor(240, 246, 255))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
