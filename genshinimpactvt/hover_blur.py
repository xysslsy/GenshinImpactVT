"""Keep the player running while pointer input goes to windows beneath it."""
import ctypes
from ctypes import wintypes

from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QCursor

from .browser import user32


GWL_EXSTYLE = -20
GWL_STYLE = -16
WINDOW_FRAME = 0x00C00000 | 0x00040000  # WS_CAPTION | WS_THICKFRAME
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


def set_style_bits(hwnd, index, mask, value):
    style = user32.GetWindowLongW(hwnd, index)
    updated = (style & ~mask) | value
    if updated != style:
        ctypes.set_last_error(0)
        if not user32.SetWindowLongW(hwnd, index, updated):
            error = ctypes.get_last_error()
            if error:
                raise ctypes.WinError(error)
    return style & mask


def set_transparent(hwnd, enabled):
    set_style_bits(hwnd, GWL_EXSTYLE, WS_EX_TRANSPARENT, WS_EX_TRANSPARENT if enabled else 0)


def apply_frame(hwnd, bits):
    old = set_style_bits(hwnd, GWL_STYLE, WINDOW_FRAME, bits)
    # Recalculate the non-client area without recreating the HWND hosting WebView2.
    if not user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0037):
        set_style_bits(hwnd, GWL_STYLE, WINDOW_FRAME, old)
        raise ctypes.WinError(ctypes.get_last_error())


class HoverBlur(QObject):
    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.active = False
        self.hovered = False
        self.targets = (main, main.floating, main.compass, main.desktop_subtitle)
        self.styles = {}
        self.original_view = None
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
            try:
                self.show_video_only()
            except OSError as exc:
                self.set_enabled(False)
                self.main.error(str(exc))
                return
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
            self.restore_view()
        self.main.window_controls.exit_hover_blur.setEnabled(self.active)
        self.main.blur_button.setText('退出虚化穿透' if self.active else '开启虚化穿透')

    def show_video_only(self):
        main = self.main
        hwnd = int(main.winId())
        frame = user32.GetWindowLongW(hwnd, GWL_STYLE) & WINDOW_FRAME
        compact = main._fullscreen_restore_immersive
        if compact is None:
            compact = main.immersive
        self.original_view = (compact, main.stack.currentIndex(), main.floating.isVisible(), frame)
        if not main.immersive:
            main.toggle_immersive()
        main.select(0)
        main.floating.hide()
        apply_frame(hwnd, 0)
        main.window_aspect.set_video_only(True)

    def restore_view(self):
        if self.original_view is None:
            return
        main = self.main
        compact, page, controls, frame = self.original_view
        self.original_view = None
        main.window_aspect.set_video_only(False)
        try:
            apply_frame(int(main.winId()), frame)
        except OSError as exc:
            main.error(str(exc))
        if main._fullscreen_restore_immersive is not None:
            main._fullscreen_restore_immersive = compact
        elif main.immersive != compact:
            main.toggle_immersive()
        main.select(page)
        if controls and not getattr(main, '_closing', False):
            main.floating.show()
        if main.desktop_subtitle.isVisible():
            main.desktop_subtitle.raise_without_focus()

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
