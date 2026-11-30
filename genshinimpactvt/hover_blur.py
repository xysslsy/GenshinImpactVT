"""Keep the player running while pointer input goes to windows beneath it."""
import ctypes
from ctypes import wintypes

from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QCursor

from .browser import user32


GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x80000
WS_EX_TRANSPARENT = 0x20
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wintypes.LONG
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
user32.SetWindowLongW.restype = wintypes.LONG
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL

BLUR_SCRIPT = r"""
(() => {
  const key = '__genshinimpactvtHoverBlur';
  let state = window[key];
  if (!state) {
    if (!BLUR || !document.documentElement) return;
    const shade = document.createElement('div');
    shade.id = 'genshinimpactvt-hover-blur';
    shade.setAttribute('aria-hidden', 'true');
    shade.style.cssText = 'all:initial!important;position:fixed!important;inset:0!important;' +
      'display:block!important;z-index:2147483647!important;pointer-events:none!important;' +
      'backdrop-filter:blur(6px)!important;background:rgba(0,0,0,.06)!important';
    const style = document.createElement('style');
    style.textContent = 'video:fullscreen{filter:blur(6px)!important}';
    state = window[key] = {enabled:false, apply() {
      shade.remove();
      style.remove();
      if (!state.enabled) return;
      const target = document.fullscreenElement || document.documentElement;
      if (target.tagName === 'VIDEO') document.documentElement.appendChild(style);
      else target.appendChild(shade);
    }};
    document.addEventListener('fullscreenchange', state.apply);
  }
  state.enabled = BLUR;
  state.apply();
})();
"""


def set_transparent(hwnd, enabled):
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    updated = (style | WS_EX_TRANSPARENT) if enabled else (style & ~WS_EX_TRANSPARENT)
    if style != updated:
        ctypes.set_last_error(0)
        if not user32.SetWindowLongW(hwnd, GWL_EXSTYLE, updated):
            error = ctypes.get_last_error()
            if error:
                raise ctypes.WinError(error)


class HoverBlur(QObject):
    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.active = False
        self.hovered = False
        self.targets = (main, main.floating, main.compass, main.desktop_subtitle)
        self.styles = {}
        self.timer = QTimer(self)
        self.timer.setInterval(65)
        self.timer.timeout.connect(self.refresh)
        main.browser.navigated.connect(self.on_navigated)

    def toggle(self):
        self.set_enabled(not self.active)

    def set_enabled(self, enabled):
        if enabled == self.active:
            return
        self.active = enabled
        if enabled:
            self.main.subtitle_editor.finish()
            self.main.compass.cancel_gesture()
            self.refresh()
            if self.active:
                self.timer.start()
        else:
            self.timer.stop()
            for window, (hwnd, was_transparent, opacity) in self.styles.items():
                if user32.IsWindow(hwnd):
                    try:
                        set_transparent(hwnd, was_transparent)
                    except OSError as exc:
                        self.main.error(str(exc))
                if opacity is not None:
                    window.setWindowOpacity(opacity)
            self.styles.clear()
            self.hovered = False
            self.main.window_opacity.set_limit(100)
            self.apply_blur()
        self.main.window_controls.exit_hover_blur.setEnabled(self.active)
        self.main.blur_button.setText('退出虚化穿透' if self.active else '开启虚化穿透')

    def refresh(self):
        main = self.main
        hovered = main.isVisible() and not main.isMinimized() and main.frameGeometry().contains(QCursor.pos())
        # Below 100% Qt keeps the main HWND layered even with the cursor outside.
        main.window_opacity.set_limit(55 if hovered else 99)
        try:
            for window in self.targets:
                if window is not main and not window.isVisible():
                    continue
                hwnd = int(window.winId())
                style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                previous = self.styles.get(window)
                if previous is None or previous[0] != hwnd:
                    opacity = None
                    if window is not main and not (style & WS_EX_LAYERED):
                        opacity = window.windowOpacity()
                        window.setWindowOpacity(.99)
                    self.styles[window] = (hwnd, bool(style & WS_EX_TRANSPARENT), opacity)
                if not (user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_LAYERED):
                    raise OSError('Windows 无法为播放器启用鼠标穿透')
                set_transparent(hwnd, True)
        except OSError as exc:
            self.set_enabled(False)
            main.error(str(exc))
            return
        if hovered != self.hovered:
            self.hovered = hovered
            self.apply_blur()

    def on_navigated(self, *_):
        if self.active:
            self.apply_blur()

    def apply_blur(self):
        try:
            self.main.browser.execute_script(BLUR_SCRIPT.replace('BLUR', 'true' if self.hovered else 'false'))
        except RuntimeError:
            pass  # Reapply after WebView2 finishes navigating.
