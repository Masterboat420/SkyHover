"""Shared look: light glass, one blue accent, Segoe UI Variable, line icons."""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QEasingCurve, QPointF, QPropertyAnimation, QRectF, QSize, Qt, Property
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QIcon, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QAbstractButton, QLabel, QSizePolicy, QWidget

INK = "#14202c"
SOFT = "#46586a"
FAINT = "#5f7183"
ACCENT = "#0a7aff"
ACCENT_TEXT = "#0a62cc"
HELPER = "#7a5cf0"
STOP = "#ff453a"
GOOD = "#1d9b57"
WARN = "#a85a00"
HAIRLINE = "rgba(14, 42, 72, 30)"

_STROKES = {
    "mic": '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/>',
    "check": '<path d="M4.5 12.5l5 5 10-11"/>',
    "go": '<path d="M5 12h14M13 6l6 6-6 6"/>',
    "eye": '<path d="M2.500 12S6 5.500 12 5.500 21.500 12 21.500 12 18 18.500 12 18.500 2.500 12 2.500 12z"/><circle cx="12" cy="12" r="2.800"/>',
    "bolt": '<path d="M13 3L5.500 13.500H12L11 21l7.500-10.500H12z"/>',
    "chart": '<path d="M5 20V11M12 20V4M19 20v-6"/>',
    "plus": '<path d="M12 5.500v13M5.500 12h13"/>',
    "plug": '<path d="M9 3v5M15 3v5M6 8h12v3.500a6 6 0 0 1-12 0zM12 17.500V21"/>',
    "phone": '<rect x="6.5" y="2.5" width="11" height="19" rx="2.6"/><path d="M10.500 18.500h3"/>',
    "replay": '<path d="M4 12a8 8 0 1 0 2.5-5.8M4 4v4.5h4.5"/>',
    "clock": '<circle cx="12" cy="12" r="8.5"/><path d="M12 7v5l3.5 2"/>',
    "slash": '<path d="M15.5 4.5l-7 15"/>',
    "down": '<path d="M7 10l5 5 5-5"/>',
    "up": '<path d="M7 14l5-5 5 5"/>',
    "close": '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
    "alert": '<path d="M12 7v6.5M12 17v.2"/><circle cx="12" cy="12" r="9"/>',
    "settings": '<path d="M4 7h9M18 7h2M4 17h2M11 17h9"/><circle cx="15.5" cy="7" r="2.4"/><circle cx="8.5" cy="17" r="2.4"/>',
    "helper": '<path d="M12 4l6.5 15.5L12 16l-6.5 3.5z"/>',
    "brain": '<path d="M12 5v14M12 7.5C12 5 7 4.5 6.5 8 4 8.500 4 12 5.500 13c-.8 3 2 5.500 6.500 4M12 7.500C12 5 17 4.500 17.500 8 20 8.500 20 12 18.500 13c.8 3-2 5.500-6.500 4"/>',
    "list": '<path d="M8.500 7H20M8.500 12H20M8.500 17H20M4.500 7h.1M4.500 12h.1M4.500 17h.1"/>',
    "key": '<circle cx="8" cy="15.500" r="4"/><path d="M11 12.500L19.500 4M16 7.500l3 3"/>',
    "cursor": '<path d="M6 4l12.500 7.500-5.700 1.300L10 18.500z"/>',
}
_LOGO = (
    '<path d="M12 2l8.500 18.500L12 16z" fill="#1c8fe0"/><path d="M12 2L3.500 20.500 12 16z" fill="#25d0c0"/>'
)


def font(px: float, weight: QFont.Weight = QFont.Weight.Normal, *, display: bool = False) -> QFont:
    f = QFont()
    f.setFamilies([f"Segoe UI Variable {'Display' if display else 'Text'}", "Segoe UI Variable", "Segoe UI"])
    f.setPixelSize(round(px))
    f.setWeight(weight)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


SEMI = QFont.Weight.DemiBold
MEDIUM = QFont.Weight.Medium


@lru_cache(maxsize=128)
def pixmap(name: str, size: int, color: str = INK, stroke: float = 2.0) -> QPixmap:
    """A crisp icon (or the logo) at the screen's scale."""
    body = _LOGO if name == "logo" else _STROKES[name]
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
        f'stroke-width="{0 if name == "logo" else stroke}" stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    )
    ratio = max((s.devicePixelRatio() for s in QGuiApplication.screens()), default=1.0)
    px = QPixmap(round(size * ratio), round(size * ratio))
    px.fill(Qt.GlobalColor.transparent)
    painter = QPainter(px)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    px.setDevicePixelRatio(ratio)
    return px


def icon(name: str, size: int, color: str = INK) -> QIcon:
    return QIcon(pixmap(name, size, color))


class Label(QLabel):
    """Text that shortens with an ellipsis instead of being cut off or widening its window."""

    def __init__(self, text: str = "", px: float = 14, color: str = INK, weight=QFont.Weight.Normal, display=False):
        super().__init__()
        self._full = ""
        self.keep_end = False  # shorten at the start instead
        self.setFont(font(px, weight, display=display))
        self.set_color(color)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def set_color(self, color: str) -> None:
        self.setStyleSheet(f"color: {color}; background: transparent;")

    def setText(self, text: str) -> None:
        self._full = " ".join(text.split())
        self.setAccessibleName(self._full)
        self._elide()

    def full_text(self) -> str:
        return self._full

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        shown = QFontMetrics(self.font()).elidedText(
            self._full, Qt.TextElideMode.ElideLeft if self.keep_end else Qt.TextElideMode.ElideRight, max(0, self.width())
        )
        QLabel.setText(self, shown)
        self.setToolTip(self._full if shown != self._full else "")

    def natural_width(self) -> int:
        return QFontMetrics(self.font()).horizontalAdvance(self._full) + 2


class Switch(QAbstractButton):
    """An on/off switch that animates between its two positions."""

    def __init__(self, checked: bool = False, name: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setAccessibleName(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(QSize(42, 26))
        self._pos = float(checked)
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(130)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._slide)

    def _slide(self, on: bool) -> None:
        self._anim.stop()
        if not self.isVisible():
            self.knob = float(on)
            return
        self._anim.setEndValue(float(on))
        self._anim.start()

    def _get(self) -> float:
        return self._pos

    def _set(self, value: float) -> None:
        self._pos = value
        self.update()

    knob = Property(float, _get, _set)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(1, 1, 40, 24)
        off, on = QColor("#b9c4cf"), QColor(ACCENT)
        t = self._pos
        mix = QColor(*(round(a + (b - a) * t) for a, b in zip(off.getRgb()[:3], on.getRgb()[:3])))
        p.setOpacity(1.0 if self.isEnabled() else 0.45)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(mix)
        p.drawRoundedRect(track, 12, 12)
        p.setBrush(QColor(255, 255, 255))
        p.drawEllipse(QPointF(13 + 16 * t, 13), 9.5, 9.5)
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(10, 122, 255, 120), 2))
            p.drawRoundedRect(QRectF(1, 1, 40, 24), 12, 12)
