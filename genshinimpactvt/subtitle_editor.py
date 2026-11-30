"""An ordinary native mouse target for editing either subtitle placement."""
import json
import math

from PySide6.QtCore import QPoint, QPointF, QRect, Qt, QTimer
from PySide6.QtGui import QCursor, QFont, QFontMetrics
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from .desktop_subtitle import DesktopSubtitle
from .mouse_buttons import HeldWheel


VIDEO_BOUNDS = """
(() => {
  const videos = [...document.querySelectorAll('video')].filter(v => {
    const r = v.getBoundingClientRect();
    return r.width && r.height && getComputedStyle(v).visibility !== 'hidden';
  }).sort((a,b) => b.clientWidth*b.clientHeight-a.clientWidth*a.clientHeight);
  const r = videos[0]?.getBoundingClientRect();
  if (!r) return null;
  return [Math.max(0,r.left), Math.max(0,r.top), Math.min(innerWidth,r.right),
          Math.min(innerHeight,r.bottom), innerWidth, innerHeight];
})()
"""


class SubtitleEditor(QWidget):
    def __init__(self, main):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint)
        self.main = main
        self.target = None
        self.anchor = None
        self.font_value = 0
        self.area = QRect()
        self.video_box = None
        self.task = None
        self.offset = None
        self.wheel_delta = 0
        self.changed = False
        self.caption = QLabel()
        self.caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.caption.setWordWrap(True)
        self.caption.setTextFormat(Qt.TextFormat.PlainText)
        self.caption.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.done = QPushButton('完成')
        self.done.setCursor(Qt.CursorShape.ArrowCursor)
        self.done.clicked.connect(self.finish)
        self.setObjectName('subtitleEditor')
        self.setStyleSheet('QWidget#subtitleEditor { background:#202733; border:1px solid #a9bfff; } '
                           'QPushButton { background:#394965; color:white; padding:3px 10px; }')
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 5, 10, 6)
        layout.setSpacing(3)
        layout.addWidget(self.done, alignment=Qt.AlignmentFlag.AlignRight)
        layout.addWidget(self.caption)
        self.timer = QTimer(self, interval=200)
        self.timer.timeout.connect(self.refresh_area)
        self.held_wheel = HeldWheel(self, track_motion=True)
        self.held_wheel.moved.connect(lambda: self.drag_to(QCursor.pos()))
        self.held_wheel.adjusted.connect(self.resize_from_wheel)
        self.held_wheel.released.connect(self.end_drag)

    def start(self, target):
        self.finish()
        self.main.hover_blur.set_enabled(False)
        self.target = target
        self.changed = False
        self.video_box = self.task = None
        if target == 'desktop':
            subtitle = self.main.desktop_subtitle
            self.anchor = subtitle.anchor
            self.font_value = subtitle.caption_font.pixelSize()
            sample, color = subtitle.caption, subtitle.color.name()
            title = '屏幕字幕编辑'
        else:
            subtitle = self.main.subtitle_overlay
            layout = subtitle.layout
            self.anchor = None if layout['x'] is None or layout['y'] is None else QPointF(layout['x'], layout['y'])
            self.font_value = layout['size']
            sample, color = subtitle.current, subtitle.color
            title = '视频内字幕编辑'
            self.main.select(0)
        subtitle.set_editing(True)
        self.setWindowTitle(title)
        self.caption.setText(' '.join(sample.split())[:80] if sample else '拖动字幕预览')
        self.caption.setStyleSheet(f'color:{color};')
        self.refresh_area()
        self.timer.start()

    def finish(self):
        if self.target is None:
            return
        self.end_drag(flush=True)
        self.timer.stop()
        self.hide()
        if self.target == 'desktop':
            subtitle = self.main.desktop_subtitle
            if self.changed:
                subtitle.anchor = self.anchor
                self.main.settings.setValue('subtitles/desktop_position', self.anchor)
                self.main.subtitles.page.desktop_font_size.setValue(self.font_value)
        else:
            subtitle = self.main.subtitle_overlay
            if self.changed:
                subtitle.save_layout(self.anchor, self.font_value)
        self.target = None
        self.task = self.video_box = None
        subtitle.set_editing(False)

    def refresh_area(self):
        if self.target == 'desktop':
            area = self.main.desktop_subtitle.available_area()
        else:
            browser = self.main.browser
            if not browser.isVisible() or self.main.isMinimized():
                self.end_drag(flush=True)
                self.hide()
                return
            area = QRect(browser.mapToGlobal(QPoint()), browser.size())
            task = self.task
            if task is not None and task.IsCompleted:
                try:
                    self.video_box = json.loads(str(task.Result))
                except Exception:
                    self.video_box = None
                self.task = None
            if self.task is None:
                try:
                    self.task = browser.execute_script(VIDEO_BOUNDS)
                except RuntimeError:
                    pass
            if self.video_box:
                left, top, right, bottom, width, height = self.video_box
                if width and height and right > left and bottom > top:
                    sx, sy = area.width() / width, area.height() / height
                    area = QRect(area.x() + round(left*sx), area.y() + round(top*sy),
                                 round((right-left)*sx), round((bottom-top)*sy))
        if area.isEmpty():
            return
        was_visible = self.isVisible()
        if self.offset is None and (area != self.area or not was_visible):
            self.area = area
            self.place()
        if not was_visible:
            self.show()
            self.raise_()

    def font_size(self):
        return self.font_value or max(14, min(28, round(self.area.width() / 32)))

    def place(self):
        area = self.area
        font = QFont('Microsoft YaHei UI')
        font.setPixelSize(self.font_size())
        self.caption.setFont(font)
        metrics = QFontMetrics(font)
        width = min(area.width(), max(150, min(round(area.width()*.9),
                                                metrics.horizontalAdvance(self.caption.text()) + 20)))
        self.resize(width, max(self.layout().heightForWidth(width), self.minimumSizeHint().height()))
        if self.anchor is None:
            gap = max(12, min(32, area.height() // 30)) if self.target == 'desktop' else area.height() * .09
            x, y = area.center().x() - self.width() / 2, area.bottom() + 1 - gap - self.height()
        else:
            x = area.x() + self.anchor.x() * area.width() - self.width() / 2
            y = area.y() + self.anchor.y() * area.height() - self.height()
        self.move(self.clamp_position(QPoint(round(x), round(y))))

    def clamp_position(self, pos):
        area = self.area
        return QPoint(max(area.left(), min(pos.x(), area.right() + 1 - self.width())),
                      max(area.top(), min(pos.y(), area.bottom() + 1 - self.height())))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.target:
            self.offset = event.globalPosition().toPoint() - self.pos()
            self.wheel_delta = 0
            self.grabMouse()
            self.held_wheel.begin()
            event.accept()

    def mouseMoveEvent(self, event):
        self.drag_to(event.globalPosition().toPoint())

    def drag_to(self, cursor):
        if self.offset is None:
            return
        pos = self.clamp_position(cursor - self.offset)
        if pos == self.pos():
            return
        self.move(pos)
        area = self.area
        self.anchor = QPointF((pos.x() - area.x() + self.width()/2) / area.width(),
                              (pos.y() - area.y() + self.height()) / area.height())
        self.changed = True

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.end_drag(flush=True)

    def end_drag(self, *, flush=False):
        self.held_wheel.end(flush=flush)
        self.offset = None
        if QWidget.mouseGrabber() is self:
            self.releaseMouse()

    def wheelEvent(self, event):
        if self.offset is None:
            event.ignore()
            return
        self.resize_from_wheel(event.angleDelta().y())
        event.accept()

    def resize_from_wheel(self, delta):
        self.wheel_delta += delta
        steps = math.trunc(self.wheel_delta / 120)
        self.wheel_delta -= steps * 120
        if not steps or self.offset is None:
            return
        minimum, maximum = ((DesktopSubtitle.MIN_FONT_SIZE, DesktopSubtitle.MAX_FONT_SIZE)
                            if self.target == 'desktop' else (12, 64))
        self.font_value = max(minimum, min(maximum, self.font_size() + steps*2))
        self.changed = True
        self.place()
        self.offset = QCursor.pos() - self.pos()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.finish()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        self.finish()
        event.accept()
