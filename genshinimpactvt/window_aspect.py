"""Preserve the aspect ratio of the main application window."""
import math
import json
from ctypes import wintypes

from PySide6.QtCore import QEvent, QObject, QTimer
from .video_aspect import VIDEO_ASPECT_SCRIPT


RATIOS = {'4:3': 4 / 3, '16:9': 16 / 9}
SMART = 'video'


class WindowAspect(QObject):
    def __init__(self, main):
        super().__init__(main)
        self.main = main
        legacy = main.settings.value('playback/view', 'free', type=str)
        mode = main.settings.value('window/aspect', legacy, type=str)
        self.mode = mode if mode in RATIOS or mode == SMART else 'free'
        self.restore_geometry = None
        self.video_ratio = None
        self.video_only = False
        self.video_task = None
        self.video_timer = QTimer(self, interval=300)
        self.video_timer.timeout.connect(self.video_tick)
        main.browser.navigated.connect(self.video_changed)
        if self.mode == SMART:
            self.video_timer.start()
        self.resize_timer = QTimer(self, singleShot=True)
        self.resize_timer.timeout.connect(self.fit_window)
        main.installEventFilter(self)

    def set_mode(self, mode):
        was_smart = self.mode == SMART
        self.mode = mode
        self.restore_geometry = None
        self.main.settings.setValue('window/aspect', mode)
        if was_smart:
            self.video_ratio = None
        if mode == SMART or was_smart:
            self.update_video_mode()
        self.fit_window()

    def set_video_only(self, enabled):
        self.video_only = enabled
        self.update_video_mode()

    def update_video_mode(self):
        active = self.mode == SMART or self.video_only
        self.video_task = None
        self.video_script(active=active)
        if active:
            self.video_timer.start()
        else:
            self.video_timer.stop()

    def ratio(self):
        return self.video_ratio if self.mode == SMART else RATIOS.get(self.mode)

    def video_changed(self, *_):
        if self.mode == SMART or self.video_only:
            self.video_task = None
            self.video_script(active=True)

    def video_script(self, *, active):
        script = VIDEO_ASPECT_SCRIPT.replace('__ACTIVE__', 'true' if active else 'false')
        script = script.replace('__COMPACT__', 'true' if self.main.immersive else 'false')
        script = script.replace('__VIDEO_ONLY__', 'true' if self.video_only else 'false')
        try:
            task = self.main.browser.execute_script(script)
            self.video_task = task if active else None
        except RuntimeError:
            pass

    def video_tick(self):
        task = self.video_task
        if task is not None:
            if not task.IsCompleted:
                return
            try:
                result = json.loads(str(task.Result))
                width, height = result or (0, 0)
                ratio = width / height if width > 0 and height > 0 else None
            except Exception:
                ratio = None
            if self.mode == SMART and ratio and 0.25 <= ratio <= 4:
                if self.video_ratio is None or abs(self.video_ratio - ratio) > .005:
                    self.video_ratio = ratio
                    self.fit_window()
        self.video_script(active=True)

    def eventFilter(self, watched, event):
        if self.ratio() and event.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.WindowStateChange):
            self.resize_timer.start(0)
        return False

    def minimum_frame_width(self, ratio):
        size = self.main.minimumSize().expandedTo(self.main.minimumSizeHint())
        frame = self.main.frameGeometry().size() - self.main.size()
        return max(size.width() + frame.width(), math.ceil((size.height() + frame.height()) * ratio))

    def fit_window(self, *, expand=False):
        main = self.main
        ratio = self.ratio()
        if not ratio or not main.isVisible() or main.isMinimized() or main.isFullScreen():
            return
        if main.isMaximized():
            main.showNormal()
            self.restore_geometry = main.geometry()
            expand = True
        frame = main.frameGeometry()
        margins = frame.size() - main.size()
        area = main.screen().availableGeometry()
        maximum = min(area.width(), math.floor(area.height() * ratio))
        width = max(self.minimum_frame_width(ratio), maximum if expand else min(frame.width(), maximum))
        height = round(width / ratio)
        if (width, height) != (frame.width(), frame.height()):
            main.resize(width - margins.width(), height - margins.height())
        if expand:
            main.move(area.left() + (area.width() - width) // 2, area.top() + (area.height() - height) // 2)
        elif self.mode == SMART:
            x = max(area.left(), min(frame.left(), area.right() + 1 - width))
            y = max(area.top(), min(frame.top(), area.bottom() + 1 - height))
            if (x, y) != (frame.left(), frame.top()):
                main.move(x, y)

    def toggle_maximized(self):
        main = self.main
        if main.isMaximized():
            main.showNormal()
        elif not self.ratio():
            main.showMaximized()
        elif self.restore_geometry is not None:
            geometry, self.restore_geometry = self.restore_geometry, None
            main.setGeometry(geometry)
            self.fit_window()
        else:
            self.restore_geometry = main.geometry()
            self.fit_window(expand=True)

    def handle_native(self, message):
        ratio = self.ratio()
        if not ratio:
            return False
        if message.message == 0x0112 and int(message.wParam) & 0xfff0 == 0xf030:
            QTimer.singleShot(0, self.toggle_maximized)
            return True
        if message.message != 0x0214 or self.main.isFullScreen():
            return False
        # WM_SIZING supplies the entire frame in native pixels.
        bounds = wintypes.RECT.from_address(int(message.lParam))
        edge = int(message.wParam)
        width = round((bounds.bottom - bounds.top) * ratio) if edge in (3, 6) else bounds.right - bounds.left
        minimum = math.ceil(self.minimum_frame_width(ratio) * self.main.devicePixelRatioF())
        width = max(minimum, width)
        height = round(width / ratio)
        self.restore_geometry = None
        if edge in (1, 4, 7):
            bounds.left = bounds.right - width
        else:
            bounds.right = bounds.left + width
        if edge in (3, 4, 5):
            bounds.top = bounds.bottom - height
        else:
            bounds.bottom = bounds.top + height
        return True
