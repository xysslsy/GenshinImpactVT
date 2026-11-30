"""Observe side-button presses without consuming mouse input."""
import ctypes
from ctypes import wintypes
from PySide6.QtCore import QObject, Qt, Signal

user32 = ctypes.WinDLL('user32', use_last_error=True)
HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HANDLE
user32.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL

class MouseData(ctypes.Structure):
    _fields_ = [('pt', wintypes.POINT), ('mouseData', wintypes.DWORD), ('flags', wintypes.DWORD),
                ('time', wintypes.DWORD), ('extra', ctypes.c_size_t)]

class SideButtons(QObject):
    pressed = Signal(int)
    observed = Signal(int, bool)

    def __init__(self, parent=None, *, allow_injected=False):
        super().__init__(parent); self.handle = None; self.allow_injected = allow_injected
        self.callback = HOOKPROC(self._hook)

    def start(self):
        if self.handle: return True
        self.handle = user32.SetWindowsHookExW(14, self.callback, None, 0)
        return bool(self.handle)

    def stop(self):
        if self.handle:
            user32.UnhookWindowsHookEx(self.handle); self.handle = None

    def _hook(self, code, message, pointer):
        if code >= 0 and message == 0x020B:
            event = ctypes.cast(pointer, ctypes.POINTER(MouseData)).contents
            self.process(event)
        return user32.CallNextHookEx(self.handle, code, message, pointer)

    def process(self, event):
        button = (event.mouseData >> 16) & 0xffff
        if button not in (1, 2): return
        self.observed.emit(button, bool(event.flags & 1))
        if self.allow_injected or not (event.flags & 1):
            self.pressed.emit(button)


class HeldWheel(QObject):
    """Route the wheel until the overlay's current left-button gesture ends."""
    adjusted = Signal(int)
    moved = Signal()
    released = Signal()
    _pending = Signal()

    def __init__(self, parent, *, track_motion=False):
        super().__init__(parent)
        self.handle = None
        self.callback = HOOKPROC(self._hook)
        self._held = False
        self._delta = 0
        self._track_motion = track_motion
        self._motion_pending = False
        self._scheduled = False
        self._pending.connect(self._deliver, Qt.ConnectionType.QueuedConnection)

    def begin(self):
        self.end()
        self.handle = user32.SetWindowsHookExW(14, self.callback, None, 0)
        self._held = bool(self.handle)

    def end(self, *, flush=False):
        if self.handle:
            handle, self.handle = self.handle, None
            user32.UnhookWindowsHookEx(handle)
        self._held = False
        delta, self._delta = self._delta, 0
        moved, self._motion_pending = self._motion_pending, False
        if flush and delta:
            self.adjusted.emit(delta)
        if flush and moved:
            self.moved.emit()

    def _hook(self, code, message, pointer):
        motion = message == 0x0200 and self._track_motion
        if code >= 0 and self._held and (motion or message in (0x0202, 0x020A)):
            if message == 0x0202:  # WM_LBUTTONUP ends capture even outside the overlay.
                self._held = False
            elif message == 0x020A:
                data = ctypes.cast(pointer, ctypes.POINTER(MouseData)).contents
                self._delta += ctypes.c_short(data.mouseData >> 16).value
            else:
                self._motion_pending = True
            if not self._scheduled:
                self._scheduled = True
                self._pending.emit()
            if message == 0x020A:
                return 1
        return user32.CallNextHookEx(self.handle, code, message, pointer)

    def _deliver(self):
        self._scheduled = False
        if not self.handle:
            return
        if not self._held:
            self.end(flush=True)
            self.released.emit()
            return
        delta, self._delta = self._delta, 0
        moved, self._motion_pending = self._motion_pending, False
        if delta:
            self.adjusted.emit(delta)
        if moved:
            self.moved.emit()
