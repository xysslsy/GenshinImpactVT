"""A click-through desktop caption."""
from ctypes import wintypes

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter
from PySide6.QtWidgets import QWidget
from .browser import user32


user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindow.restype = wintypes.HWND
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL


class DesktopSubtitle(QWidget):
    MIN_FONT_SIZE = 16
    MAX_FONT_SIZE = 56
    DEFAULT_FONT_SIZE = 26
    horizontal_padding = 19
    vertical_padding = 9
    text_flags = int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap)

    def __init__(self, owner):
        # Keep this top-level window independent of the player when it is hidden or minimized.
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowTransparentForInput |
                         Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setWindowTitle('GenshinImpactVT 屏幕字幕')
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.owner = owner
        self.caption = ''
        self.display_enabled = False
        self.recognition_enabled = False
        self.editing = False
        self.anchor = None
        self.color = QColor('#f6f8fa')
        self.caption_font = QFont('Microsoft YaHei UI')
        self.caption_font.setPixelSize(self.DEFAULT_FONT_SIZE)
        self.caption_font.setWeight(QFont.Weight.DemiBold)
        self.layer_timer = QTimer(self, interval=180)
        self.layer_timer.timeout.connect(self.keep_above_player)

    def showEvent(self, event):
        super().showEvent(event)
        self.raise_without_focus()
        self.layer_timer.start()

    def hideEvent(self, event):
        self.layer_timer.stop()
        super().hideEvent(event)

    def raise_without_focus(self):
        hwnd = int(self.winId())
        if user32.IsWindow(hwnd):
            # HWND_TOPMOST, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_NOOWNERZORDER.
            user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0213)

    def keep_above_player(self):
        hwnd = int(self.winId())
        if not user32.IsWindow(hwnd):
            return
        neighbors = (self.owner, getattr(self.owner, 'floating', None), getattr(self.owner, 'compass', None))
        above = {int(widget.winId()) for widget in neighbors if widget and widget.isVisible()}
        seen = set()
        window = user32.GetWindow(hwnd, 3)  # GW_HWNDPREV walks towards the top.
        while window and window not in seen:
            if window in above:
                self.raise_without_focus()
                return
            seen.add(window)
            window = user32.GetWindow(window, 3)

    def follow_player_screen(self):
        self.owner.windowHandle().screenChanged.connect(self.reposition)
        app = QGuiApplication.instance()
        for screen in app.screens():
            self.watch_screen(screen)
        app.screenAdded.connect(self.watch_screen)
        app.screenRemoved.connect(self.reposition)

    def watch_screen(self, screen):
        screen.availableGeometryChanged.connect(self.reposition)

    def set_enabled(self, enabled):
        self.display_enabled = bool(enabled)
        self.refresh()

    def set_font_size(self, size):
        size = max(self.MIN_FONT_SIZE, min(self.MAX_FONT_SIZE, size))
        if size == self.caption_font.pixelSize():
            return
        self.caption_font.setPixelSize(size)
        if self.isVisible():
            self.reposition()
            self.update()

    def set_color(self, color):
        self.color = QColor(color)
        self.update()

    def set_editing(self, editing):
        self.editing = editing
        self.refresh()

    def reset_position(self):
        self.anchor = None
        self.reposition()

    def set_recognition_enabled(self, enabled):
        self.recognition_enabled = bool(enabled)
        if not self.recognition_enabled:
            self.clear()

    def set_caption(self, text, _source):
        self.caption = str(text or '').strip()[:500] if self.recognition_enabled else ''
        self.refresh()

    def clear(self):
        self.set_caption('', '')

    def refresh(self):
        if self.editing or not self.display_enabled or not self.caption:
            self.hide()
            return
        self.reposition()
        self.show()
        self.update()

    def available_area(self):
        screen = self.owner.screen() or QGuiApplication.primaryScreen()
        return screen.availableGeometry() if screen else QRect()

    def reposition(self, *_):
        text = self.caption
        if not self.display_enabled or not text:
            return
        area = self.available_area()
        if area.isEmpty():
            return
        padding_x = 2 * self.horizontal_padding
        padding_y = 2 * self.vertical_padding
        metrics = QFontMetrics(self.caption_font)
        maximum_width = max(1, min(1050, int(area.width() * 0.86) - padding_x))
        line_width = max(metrics.horizontalAdvance(line) for line in text.split('\n'))
        text_width = min(maximum_width, max(1, line_width + 4))
        text_box = metrics.boundingRect(QRect(0, 0, text_width, area.height()), self.text_flags, text)
        bottom_gap = max(12, min(32, area.height() // 30))
        width = text_width + padding_x
        height = min(max(metrics.height(), text_box.height()) + padding_y, area.height() - bottom_gap)
        x = area.x() + (area.width() - width) // 2
        bottom = area.bottom() + 1 - bottom_gap
        if self.anchor is not None:
            x = round(area.x() + self.anchor.x() * area.width() - width / 2)
            bottom = round(area.y() + self.anchor.y() * area.height())
        x = max(area.left(), min(x, area.right() + 1 - width))
        y = max(area.top(), min(bottom - height, area.bottom() + 1 - height))
        self.setGeometry(x, y, width, height)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setFont(self.caption_font)
        text = self.caption
        text_box = self.rect().adjusted(self.horizontal_padding, self.vertical_padding,
                                       -self.horizontal_padding, -self.vertical_padding)
        painter.setPen(QColor(8, 12, 15, 190))
        for dx, dy in ((-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1)):
            painter.drawText(text_box.translated(dx, dy), self.text_flags, text)
        painter.setPen(self.color)
        painter.drawText(text_box, self.text_flags, text)
