"""Transparent eight-way direction cues for the minimap overlay."""
import math
from .subtitle_text import directions
from .mouse_buttons import HeldWheel
from PySide6.QtCore import Qt, QPoint, QPointF, QRect, QRectF, QTimer, QVariantAnimation, QEasingCurve, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

HIGHLIGHT_STYLES = (
    ('rim', '柔光刻线与双箭头'),
    ('arc', '外圈月弧'),
    ('beam', '扇形光束'),
    ('marker', '方向指针'),
)


def direction_angle(active):
    if {'东', '西'} <= active or {'南', '北'} <= active:
        return None
    east = int('东' in active) - int('西' in active)
    north = int('北' in active) - int('南' in active)
    return math.degrees(math.atan2(north, east)) if east or north else None


def active_label_color(color):
    pale = QColor('#f2f7fa')
    return QColor.fromRgbF((color.redF() + 2 * pale.redF()) / 3,
                           (color.greenF() + 2 * pale.greenF()) / 3,
                           (color.blueF() + 2 * pale.blueF()) / 3)


def direction_highlight(active, width, height, color, pixel_ratio=1.0, style='rim'):
    image = QImage(round(width * pixel_ratio), round(height * pixel_ratio),
                   QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(pixel_ratio)
    image.fill(Qt.GlobalColor.transparent)
    angle = direction_angle(active)
    if angle is None:
        return image

    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate(width / 2, height / 2)
    scale = min(width, height) / 320
    painter.scale(scale, scale)
    rim = QRectF(-111, -111, 222, 222)
    segments = ((-42, -26, 7, 170), (-16, 16, 12, 255), (26, 42, 7, 170))
    outline = QColor('#0a2029')

    def pen(ink, line_width, alpha):
        tint = QColor(ink)
        tint.setAlpha(alpha)
        painter.setPen(QPen(tint, line_width, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))

    if style == 'arc':
        arc = (rim, round((angle - 38) * 16), 76 * 16)
        pen(color, 21, 38)
        painter.drawArc(*arc)
        pen(outline, 12, 230)
        painter.drawArc(*arc)
        pen(color.lighter(120), 7, 255)
        painter.drawArc(*arc)
    elif style == 'beam':
        beam = QPainterPath()
        inner = QRectF(-49, -49, 98, 98)
        beam.arcMoveTo(inner, angle - 13)
        beam.arcTo(rim, angle - 32, 64)
        beam.arcTo(inner, angle + 13, -26)
        beam.closeSubpath()
        fill = QColor(color)
        fill.setAlpha(118)
        painter.fillPath(beam, fill)
        pen(color.lighter(120), 3, 225)
        painter.drawPath(beam)
    elif style == 'marker':
        painter.rotate(-angle)
        marker = QPainterPath(QPointF(108, 0))
        marker.lineTo(61, -19)
        marker.lineTo(73, 0)
        marker.lineTo(61, 19)
        marker.closeSubpath()
        pen(outline, 5, 240)
        painter.setBrush(color.lighter(120))
        painter.drawPath(marker)
    else:
        for start, end, line_width, brightness in segments:
            arc = (rim, round((angle + start) * 16), (end - start) * 16)
            # Graduated translucent strokes form a cached halo behind the crisp rim.
            for spread, alpha in ((22, 5), (18, 8), (14, 12), (10, 19), (7, 25)):
                pen(color, line_width + spread, alpha * brightness // 255)
                painter.drawArc(*arc)
            pen(outline, line_width + 4, 215)
            painter.drawArc(*arc)
            pen(color.lighter(120), line_width, brightness)
            painter.drawArc(*arc)

        painter.rotate(-angle)
        for tip, height, brightness in ((36, 9, 255), (50, 7, 185)):
            arrow = QPainterPath()
            arrow.moveTo(tip - 9, -height)
            arrow.lineTo(tip, 0)
            arrow.lineTo(tip - 9, height)
            pen(outline, 7, 230)
            painter.drawPath(arrow)
            pen(color.lighter(120), 3.5, brightness)
            painter.drawPath(arrow)
    painter.end()
    return image


class Compass(QWidget):
    extent_adjusted = Signal(int)
    position_changed = Signal(QPoint)

    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAutoFillBackground(False);self.setStyleSheet('background:transparent;')
        self.resize(240, 240)
        self.color = QColor('#8de7ff')
        self.highlight_style = 'rim'
        self.glow_enabled=True;self.strength=.75;self.hold_seconds=5
        self.active = set()
        self._drag = None
        self._resize_grip = False
        self._wheel_delta = 0
        self.held_wheel = HeldWheel(self)
        self.held_wheel.adjusted.connect(lambda delta: self.resize_with_wheel(delta, QCursor.pos()))
        self.held_wheel.released.connect(self.cancel_gesture)
        self._opacity=0.;self._phase='off'
        self._glow_cache_key=None;self._glow_image=None
        self.animation=QVariantAnimation(self)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.valueChanged.connect(self._animate_opacity)
        self.animation.finished.connect(self._animation_finished)
        self.expiry = QTimer(self); self.expiry.setSingleShot(True)
        self.expiry.timeout.connect(self._fade_out)

    def set_text(self, text):
        active=directions(text)
        if not active: return  # Subtitle gaps must not cancel the last direction cue.
        changed=active!=self.active
        self.active=active
        if self.isVisible() and self.glow_enabled and (changed or self._phase in ('off','out')):
            self._start_animation(0. if changed else self._opacity,1.,160,'in')
        else:
            self.animation.stop();self._opacity=1.;self._phase='hold';self.update()
        self.expiry.start(self.hold_seconds*1000)

    def set_hold_seconds(self, seconds):
        self.hold_seconds=max(1,min(30,int(seconds)))
        if self.expiry.isActive(): self.expiry.start(self.hold_seconds*1000)

    def clear(self):
        self.expiry.stop();self.animation.stop()
        self.active=set();self._opacity=0.;self._phase='off';self.update()

    def _start_animation(self,start,end,duration,phase):
        self.animation.stop();self._phase=phase;self._opacity=start
        self.animation.setDuration(duration);self.animation.setStartValue(start);self.animation.setEndValue(end)
        self.animation.start();self.update()

    def _animate_opacity(self,value):
        self._opacity=float(value);self.update()

    def _animation_finished(self):
        if self._phase=='out':self.clear()
        else:self._phase='hold'

    def _fade_out(self):
        if not self.isVisible() or not self.glow_enabled:
            self.clear();return
        self._start_animation(self._opacity,0.,450,'out')

    def set_glow_enabled(self,enabled):
        self.glow_enabled=bool(enabled)
        if not enabled:
            self.animation.stop();self._opacity=1. if self.active else 0.
            if self._phase=='out':self.clear()
        self.update()

    def set_strength(self,percent):
        self.strength=max(.15,min(1.,percent/100));self.update()

    def set_highlight_style(self, style):
        self.highlight_style = style
        self.update()

    def set_extent(self,size):
        size = max(140, min(420, int(size)))
        if size == self.width():
            return
        center = self.pos() + QPoint(self.width() // 2, self.height() // 2)
        self.resize(size, size)
        area = self.screen().availableGeometry()
        x = max(area.left(), min(center.x() - size // 2, area.right() - size + 1))
        y = max(area.top(), min(center.y() - size // 2, area.bottom() - size + 1))
        self.move(x, y)
        self.update()

    def place_at_startup(self, position, screen):
        if isinstance(position, QPoint):
            saved_frame = QRect(position, self.size())
            areas = [display.availableGeometry() for display in QGuiApplication.screens()]
            def overlap(area):
                visible = area.intersected(saved_frame)
                return visible.width() * visible.height()
            area = max(areas, key=overlap, default=screen.availableGeometry())
            if overlap(area):
                self.move(max(area.left(), min(position.x(), area.right() + 1 - self.width())),
                          max(area.top(), min(position.y(), area.bottom() + 1 - self.height())))
                return
        self.move(screen.availableGeometry().topLeft() + QPoint(12, 12))

    def moveEvent(self, event):
        super().moveEvent(event)
        self.position_changed.emit(self.pos())

    def hideEvent(self,event):
        self.cancel_gesture()
        if self._phase=='out':self.clear()
        else:
            self.animation.stop();self._opacity=1. if self.active else 0.;self._phase='hold' if self.active else 'off'
        super().hideEvent(event)

    def closeEvent(self,event):
        self.clear();super().closeEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self); painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.glow_enabled and self.active and self._opacity>0:
            pixel_ratio = self.devicePixelRatioF()
            key = (tuple(sorted(self.active)), self.width(), self.height(), self.color.rgba(), pixel_ratio,
                   self.highlight_style)
            if key!=self._glow_cache_key:
                self._glow_image = direction_highlight(self.active, self.width(), self.height(), self.color,
                                                       pixel_ratio, self.highlight_style)
                self._glow_cache_key=key
            painter.save();painter.setOpacity(self._opacity * self.strength)
            painter.drawImage(0,0,self._glow_image);painter.restore()
        font = QFont('Microsoft YaHei UI', round(16 * self.width() / 240), QFont.Weight.Bold)
        painter.setFont(font)
        label_tint = active_label_color(self.color)
        for label, rect in self.label_rects():
            painter.setPen(QColor(20, 20, 20, 220))
            painter.drawText(rect.translated(1, 1), Qt.AlignmentFlag.AlignCenter, label)
            painter.setPen(label_tint if label in self.active else QColor('white'))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)

    def label_rects(self):
        w, h = self.width(), self.height()
        label_w, label_h, gap = round(w / 6), round(h * 32 / 240), max(2, round(w / 60))
        x, y = (w - label_w) // 2, (h - label_h) // 2
        return (
            ('北', QRect(x, gap, label_w, label_h)),
            ('南', QRect(x, h - gap - label_h, label_w, label_h)),
            ('西', QRect(gap, y, label_w, label_h)),
            ('东', QRect(w - gap - label_w, y, label_w, label_h)),
        )

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._resize_grip = any(rect.contains(event.position().toPoint()) for _, rect in self.label_rects())
            self._wheel_delta = 0
            if self._resize_grip:
                self.held_wheel.begin()

    def mouseMoveEvent(self, event):
        if self._drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.held_wheel.end(flush=True)
            self.cancel_gesture()

    def cancel_gesture(self):
        self.held_wheel.end()
        self._drag = None
        self._resize_grip = False

    def wheelEvent(self, event):
        if not self._resize_grip:
            event.ignore()
            return
        self.resize_with_wheel(event.angleDelta().y(), event.globalPosition().toPoint())
        event.accept()

    def resize_with_wheel(self, delta, cursor):
        self._wheel_delta += delta
        steps = math.trunc(self._wheel_delta / 120)
        self._wheel_delta -= steps * 120
        if steps:
            size = max(140, min(420, self.width() + steps * 12))
            if size != self.width():
                self.set_extent(size)
                self.extent_adjusted.emit(size)
                self._drag = cursor - self.frameGeometry().topLeft()
