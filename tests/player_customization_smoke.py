"""Exercise playback, overlay gestures and native hit testing with an isolated profile."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main(profile, *, bilibili=False):
    os.environ['LOCALAPPDATA'] = str(profile)
    from PySide6.QtCore import QPoint, QPointF, QSettings, QTimer, Qt
    from PySide6.QtGui import QColor, QImage, QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from genshinimpactvt.compass import HIGHLIGHT_STYLES, direction_highlight
    from genshinimpactvt.episode_keys import KeyData
    from genshinimpactvt.mouse_buttons import MouseData
    from main import Main

    app = QApplication([])
    ole = ctypes.OleDLL('ole32')
    ole.OleInitialize(None)
    data = profile / 'app'
    settings = QSettings(str(data / 'settings.ini'), QSettings.Format.IniFormat)
    for key in ('subtitles/enabled', 'subtitles/auto_on_video', 'mouse/enabled', 'episode_keys/enabled'):
        settings.setValue(key, False)
    settings.setValue('shortcuts/maximize', 'F10')
    settings.setValue('shortcuts/hover_blur', 'Ctrl+Alt+F9')
    if bilibili:
        settings.setValue('browser/last_url', 'https://www.bilibili.com/video/BV1CMHQzsEJV/?p=3')
    settings.sync()
    window = Main(data)
    background_title = f'GenshinImpactVT hit test {os.getpid()}'
    background = None
    user32 = ctypes.WinDLL('user32')
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = wintypes.LPARAM
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.GetCapture.restype = wintypes.HWND
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short

    class MouseInput(ctypes.Structure):
        _fields_ = [('dx', wintypes.LONG), ('dy', wintypes.LONG), ('data', wintypes.DWORD),
                    ('flags', wintypes.DWORD), ('time', wintypes.DWORD), ('extra', ctypes.c_size_t)]

    class Input(ctypes.Structure):
        _fields_ = [('type', wintypes.DWORD), ('mouse', MouseInput)]

    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(Input), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    failures = []
    checks = []

    def check(name, condition):
        if not condition:
            raise AssertionError(name)
        checks.append(name)
        print(name, flush=True)

    def until(predicate, label):
        deadline = time.monotonic() + 12
        while not predicate():
            if time.monotonic() > deadline:
                raise TimeoutError(label)
            yield

    def wait(task):
        yield from until(lambda: task.IsCompleted, 'WebView2 task')
        return task.Result

    def js(script):
        return json.loads(str((yield from wait(window.browser.execute_script(script)))))

    def frame():
        task, stream = window.browser.capture_preview()
        try:
            yield from wait(task)
            return QImage.fromData(bytes(stream.ToArray()))
        finally:
            stream.Dispose()

    def qt_wheel(widget, point, held=True):
        buttons = Qt.MouseButton.LeftButton if held else Qt.MouseButton.NoButton
        event = QWheelEvent(QPointF(point), QPointF(widget.mapToGlobal(point)), QPoint(),
                            QPoint(0, 120), buttons, Qt.KeyboardModifier.NoModifier,
                            Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(widget, event)

    def captured_wheel(widget, cursor, delta):
        gesture = widget.held_wheel
        data = MouseData(wintypes.POINT(cursor.x(), cursor.y()), (delta & 0xffff) << 16, 0, 0, 0)
        assert gesture.handle and gesture._hook(0, 0x020A, ctypes.addressof(data)) == 1
        app.processEvents()

    def release_from_windows(widget):
        with patch('genshinimpactvt.mouse_buttons.user32.CallNextHookEx', return_value=0):
            widget.held_wheel._hook(0, 0x0202, 0)
        app.processEvents()

    def has_ratio(width, height):
        frame = window.frameGeometry()
        return abs(frame.height() - frame.width() * height / width) <= 1

    def press_f10():
        hook = window.episode_keys
        binding = window.shortcuts.bindings['hover_blur']
        hook.bindings[(binding.modifiers, binding.vk)] = 'hover_blur'
        event = KeyData(0x79, 0, 0, 0, 0)
        with patch('genshinimpactvt.shortcuts.user32.GetAsyncKeyState', return_value=0):
            assert hook._hook(0, 0x104, ctypes.addressof(event)) == 1
            assert hook._hook(0, 0x104, ctypes.addressof(event)) == 1
            assert hook._hook(0, 0x105, ctypes.addressof(event)) == 1
        app.processEvents()

    def mouse_input(flags, data=0):
        event = Input(0, MouseInput(0, 0, data & 0xffffffff, flags, 0, 0))
        if user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(event)) != 1:
            raise RuntimeError('Windows rejected the mouse input')

    def drag_through_native_window(hwnd, editor, point, delta_x, delta_y):
        def xy(x, y):
            return ((round(y) & 0xffff) << 16) | (round(x) & 0xffff)

        dpr = editor.devicePixelRatioF()
        x, y = point.x()*dpr, point.y()*dpr
        initial = editor.font_size()
        user32.SendMessageW(hwnd, 0x0201, 1, xy(x, y))
        try:
            yield from until(lambda: editor.offset is not None, 'native window mouse press')
            user32.SendMessageW(hwnd, 0x0200, 1, xy(x + delta_x, y + delta_y))
            yield from until(lambda: editor.anchor is not None, 'native window mouse drag')
            box = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(box))
            user32.SendMessageW(hwnd, 0x020A, (240 << 16) | 1, xy(box.left + x, box.top + y))
            yield from until(lambda: editor.font_size() == initial + 4, 'native window mouse wheel')
        finally:
            user32.SendMessageW(hwnd, 0x0202, 0, xy(x, y))
        yield from until(lambda: editor.offset is None, 'native window mouse release')

    def drag_editor(editor, delta_x, delta_y):
        hwnd = int(editor.winId())
        box = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(box))
        point = editor.caption.geometry().center()
        dpr = editor.devicePixelRatioF()
        grip = wintypes.POINT(box.left + round(point.x()*dpr), box.top + round(point.y()*dpr))
        yield from until(lambda: user32.WindowFromPoint(grip) == hwnd, 'native subtitle editor hit test')
        original = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(original))
        pressed = False
        try:
            if user32.GetAsyncKeyState(1) & 0x8000:
                raise RuntimeError('The mouse is currently in use')
            cursor = wintypes.POINT()
            for _ in range(8):
                if user32.WindowFromPoint(grip) == hwnd and user32.SetCursorPos(grip.x, grip.y):
                    user32.GetCursorPos(ctypes.byref(cursor))
                    if (cursor.x, cursor.y) == (grip.x, grip.y) and user32.WindowFromPoint(cursor) == hwnd:
                        break
                yield
            else:
                print('mouse_input_mode: targeted Win32 messages (cursor unavailable)', flush=True)
                yield from drag_through_native_window(hwnd, editor, point, delta_x, delta_y)
                return
            print('mouse_input_mode: Windows SendInput', flush=True)
            before = editor.pos()
            initial_size = editor.font_size()
            mouse_input(0x0002)
            pressed = True
            yield from until(lambda: editor.offset is not None and user32.GetCapture() == hwnd, 'native mouse capture')
            user32.SetCursorPos(grip.x + delta_x, grip.y + delta_y)
            yield from until(lambda: editor.pos() != before and editor.anchor is not None, 'native mouse drag')
            if user32.GetCapture() != hwnd:
                raise RuntimeError('The test editor lost capture')
            mouse_input(0x0800, 240)
            yield from until(lambda: editor.font_size() == initial_size + 4, 'native mouse wheel')
            mouse_input(0x0004)
            pressed = False
            yield from until(lambda: editor.offset is None and user32.GetCapture() != hwnd, 'native mouse release')
        finally:
            if pressed:
                mouse_input(0x0004)
            user32.SetCursorPos(original.x, original.y)

    def steps():
        nonlocal background
        yield from until(lambda: window.browser._core is not None and not window.browser._loading, 'browser')
        page = window.subtitles.page
        if bilibili:
            yield from guest_video_editor(page)
            return
        window.show_settings_section('window')
        window.aspect_select.setCurrentIndex(window.aspect_select.findData('4:3'))
        check('ordinary_window_immediately_locks_4_3', not window.immersive and has_ratio(4, 3))
        window.aspect_select.setCurrentIndex(window.aspect_select.findData('16:9'))
        check('ordinary_window_immediately_locks_16_9', not window.immersive and has_ratio(16, 9))
        window.resize(820, 600)
        yield from until(lambda: has_ratio(16, 9), 'window aspect after programmatic resize')
        window.media_action('maximize')
        check('maximize_keeps_window_ratio', has_ratio(16, 9))
        window.media_action('maximize')
        check('maximize_restores_previous_window', window.width() == 820 and has_ratio(16, 9))
        hwnd = int(window.winId())
        frame_bounds = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(frame_bounds))
        frame_bounds.right += round(160 * window.devicePixelRatioF())
        sized = user32.SendMessageW(hwnd, 0x0214, 2, ctypes.addressof(frame_bounds))
        check('native_resize_keeps_full_window_16_9', sized == 1 and abs(
            frame_bounds.bottom - frame_bounds.top - (frame_bounds.right - frame_bounds.left) * 9 / 16) <= 1)
        window.enter_mini_player()
        check('compact_window_keeps_same_ratio', window.immersive and has_ratio(16, 9))
        window.aspect_select.setCurrentIndex(window.aspect_select.findData('free'))
        window.resize(480, 300)
        check('free_window_restores_independent_resizing', not has_ratio(16, 9))
        yield from js("""(() => {
          const style=document.createElement('style');
          style.textContent='body{margin:0;max-width:none;overflow:hidden}body>*:not(video){display:none}video{display:block;width:100vw;height:100vh;object-fit:contain;background:#000}';
          document.head.append(style);
          document.querySelector('video').controls=false;
        })()""")
        for _ in range(30):
            if (yield from js("document.querySelector('video').readyState>=2")):
                break
            yield
        else:
            raise TimeoutError('local synthetic video')
        window.aspect_select.setCurrentIndex(window.aspect_select.findData('16:9'))
        check('aspect_does_not_crop_video', (yield from js(
            "getComputedStyle(document.querySelector('video')).objectFit")) == 'contain')
        window.aspect_select.setCurrentIndex(window.aspect_select.findData('video'))
        yield from until(lambda: window.window_aspect.video_ratio is not None, 'landscape video metadata')
        check('smart_mode_matches_landscape', has_ratio(16, 9) and (yield from js(
            "getComputedStyle(document.querySelector('video')).objectFit")) == 'cover')
        yield from js("""(() => {
          const source = document.createElement('canvas');
          source.width = 360; source.height = 640;
          source.getContext('2d').fillRect(0,0,360,640);
          const v = document.querySelector('video');
          v.srcObject = source.captureStream(10);
          v.play().catch(()=>{});
        })()""")
        yield from until(lambda: has_ratio(9, 16), 'portrait video auto aspect')
        for _ in range(15):
            portrait = yield from js("""(() => {
              const v = document.querySelector('video'), r = v.getBoundingClientRect();
              return [v.videoWidth, v.videoHeight, r.width, r.height, innerWidth, innerHeight];
            })()""")
            if portrait[:2] == [360, 640] and all(abs(a-b) <= 1 for a,b in zip(portrait[2:4], portrait[4:])):
                break
            yield
        else:
            raise AssertionError(f'portrait viewport: {portrait}')
        check('smart_mode_follows_portrait', True)
        window.aspect_select.setCurrentIndex(window.aspect_select.findData('16:9'))
        check('leaving_smart_restores_player_styling', (yield from js(
            """(() => {
              const v = document.querySelector('video');
              v.srcObject.getTracks().forEach(t => t.stop());
              v.srcObject = null;
              v.load();
              return getComputedStyle(v).objectFit;
            })()""")) == 'contain')

        compass = window.compass
        north = compass.label_rects()[0][1].center()
        original_size = compass.width()
        qt_wheel(compass, north, held=False)
        check('compass_wheel_requires_hold', compass.width() == original_size)
        cursor = compass.mapToGlobal(north)
        QTest.mousePress(compass, Qt.MouseButton.LeftButton, pos=north)
        captured_wheel(compass, cursor, -480)
        check('compass_text_moves_away_from_cursor_on_shrink',
              not compass.label_rects()[0][1].contains(compass.mapFromGlobal(cursor)))
        captured_wheel(compass, cursor, -240)
        check('compass_wheel_continues_outside_text', compass.width() == original_size - 72
              and window.glow_size.value() == compass.width())
        release_from_windows(compass)
        QTest.mouseRelease(compass, Qt.MouseButton.LeftButton, pos=north)
        qt_wheel(compass, north)
        check('compass_native_release_stops_adjustment', compass.width() == original_size - 72
              and compass.held_wheel.handle is None)
        images = [direction_highlight({'东', '北'}, 160, 160, compass.color, style=value)
                  for value, _ in HIGHLIGHT_STYLES]
        check('four_distinct_direction_styles', window.highlight_style.count() == 4
              and all(a != b for i, a in enumerate(images) for b in images[i + 1:]))
        window.highlight_style.setCurrentIndex(window.highlight_style.findData('beam'))
        check('style_selection_persists', settings.value('compass/highlight_style') == 'beam')

        desktop = window.desktop_subtitle
        editor = window.subtitle_editor
        page.edit_screen_caption.click()
        check('screen_preview_opens_while_display_is_disabled', editor.target == 'desktop'
              and editor.isVisible() and not desktop.isVisible())
        yield from drag_editor(editor, -70, -95)
        screen_position, screen_size = editor.anchor, editor.font_size()
        editor.done.click()
        check('screen_drag_and_size_are_saved', desktop.anchor == screen_position
              and settings.value('subtitles/desktop_position') == screen_position
              and page.desktop_font_size.value() == screen_size and not editor.isVisible())
        check('desktop_caption_lock_restores_click_through',
              desktop.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        page.show_desktop.setChecked(True)
        desktop.set_recognition_enabled(True)
        desktop.set_caption('往东北走', 'dom')
        with patch('genshinimpactvt.enhancements.QColorDialog.getColor', return_value=QColor('#ff8420')):
            page.caption_color.click()
        check('desktop_caption_color', desktop.color.name() == '#ff8420')

        window.subtitle_overlay.set_recognition_enabled(True)
        window.subtitle_overlay.set_caption('往东北走', 'dom')
        check('web_caption_color', (yield from js(
            "getComputedStyle(window.__genshinimpactvtCaptionOverlay.label).color")) == 'rgb(255, 132, 32)')
        yield from js("window.addEventListener('pointerdown', e=>e.stopImmediatePropagation(), true)")
        page.edit_video_caption.click()
        check('native_video_editor_opens_over_webview', editor.target == 'video' and editor.isVisible())
        yield from drag_editor(editor, 55, -65)
        video_position, video_size = editor.anchor, editor.font_size()
        editor.done.click()
        layout = window.subtitle_overlay.layout
        check('video_drag_and_size_are_saved', layout == {'x':video_position.x(),'y':video_position.y(),'size':video_size}
              and json.loads(settings.value('subtitles/video_layout')) == layout)
        web_state = yield from js("""(() => {
            const s=window.__genshinimpactvtCaptionOverlay;
            return [s.appearance.x,s.appearance.y,s.appearance.size,getComputedStyle(s.label).pointerEvents];
        })()""")
        check('saved_video_layout_draws_and_clicks_through', web_state == [layout['x'],layout['y'],layout['size'],'none'])
        page.edit_video_caption.click()
        check('reopening_video_editor_loads_saved_layout', editor.anchor == video_position and editor.font_size() == video_size)
        editor.done.click()

        desktop.set_enabled(True)
        desktop.set_caption('字幕层级测试', 'test')
        from genshinimpactvt.desktop_subtitle import user32 as caption_user32
        main_hwnd, caption_hwnd = int(window.winId()), int(desktop.winId())
        user32.GetForegroundWindow.restype = wintypes.HWND
        foreground = user32.GetForegroundWindow()
        caption_user32.SetWindowPos(main_hwnd, -1, 0, 0, 0, 0, 0x0013)

        def caption_precedes_player():
            candidate = caption_user32.GetWindow(main_hwnd, 3)
            while candidate:
                if candidate == caption_hwnd:
                    return True
                candidate = caption_user32.GetWindow(candidate, 3)
            return False

        yield from until(caption_precedes_player, 'desktop subtitle regains priority')
        check('native_caption_above_topmost_player_without_focus', user32.GetForegroundWindow() == foreground)

        saved = compass.pos() + QPoint(67, 41)
        compass.move(saved)
        yield from until(lambda: settings.value('compass/position') == saved, 'compass position saved before close')
        from genshinimpactvt.compass import Compass
        restored = Compass()
        restored.place_at_startup(settings.value('compass/position'), window.screen())
        check('new_compass_restores_dragged_position', restored.pos() == saved)
        area = window.screen().availableGeometry()
        restored.place_at_startup(area.bottomRight() - QPoint(40, 40), window.screen())
        check('partially_offscreen_saved_position_is_clamped', area.contains(restored.frameGeometry())
              and restored.pos() != area.topLeft()+QPoint(12,12))
        restored.close()

        window.toggle_immersive()
        window.resize(820, 550)
        app.processEvents()
        center = window.browser.mapToGlobal(window.browser.rect().center())
        background = subprocess.Popen([sys.executable, '-c', '''
import sys
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget
app = QApplication([])
window = QWidget(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
window.setAttribute(Qt.WA_ShowWithoutActivating)
window.setWindowTitle(sys.argv[1])
window.setGeometry(int(sys.argv[2])-75, int(sys.argv[3])-50, 150, 100)
window.show()
app.exec()
''', background_title, str(center.x()), str(center.y())], creationflags=subprocess.CREATE_NO_WINDOW)
        yield from until(lambda: user32.FindWindowW(None, background_title), 'background process')
        target = user32.FindWindowW(None, background_title)
        window.set_topmost(True)
        window.raise_()
        main_id = int(window.winId())
        browser_id = window.browser._handle
        bounds = wintypes.RECT()
        user32.GetWindowRect(browser_id, ctypes.byref(bounds))
        point = wintypes.POINT((bounds.left + bounds.right) // 2, (bounds.top + bounds.bottom) // 2)
        hit = lambda: user32.GetAncestor(user32.WindowFromPoint(point), 2)
        check('native_browser_receives_input_before_toggle', hit() == main_id)
        yield from js("""(() => {
          const stripes = document.createElement('div');
          stripes.style.cssText = 'position:fixed;inset:0 0 auto;height:36px;pointer-events:none;z-index:2147483646;' +
            'background:repeating-linear-gradient(90deg,black 0 4px,white 4px 8px)';
          document.documentElement.appendChild(stripes);
        })()""")

        def contrast(image):
            values = [image.pixelColor(x, 16).value() for x in range(25, 85)]
            return max(values) - min(values)

        before = yield from frame()
        check('legacy_hotkey_migrates_to_f10', window.shortcuts.values['hover_blur'] == 'F10'
              and window.shortcuts.values['maximize'] == 'Ctrl+F10')
        with patch('genshinimpactvt.hover_blur.QCursor.pos', return_value=window.frameGeometry().center()) as cursor:
            press_f10()
            try:
                yield from until(lambda: hit() == target, 'separate-process mouse hit test')
            except TimeoutError:
                raise AssertionError(f'hover={window.hover_blur.active}, hit={hit()}, expected={target}')
            check('hover_passes_input_to_another_process', hit() == target)
            check('hover_enables_composited_blur', (yield from js(
                "!!document.getElementById('genshinimpactvt-hover-blur')")) and window.windowOpacity() < .6)
            from genshinimpactvt.hover_blur import GWL_STYLE, WINDOW_FRAME
            check('f10_hides_win32_frame_and_qt_chrome', window.immersive
                  and not caption_user32.GetWindowLongW(main_id, GWL_STYLE) & WINDOW_FRAME
                  and window.browser.size() == window.centralWidget().size())
            check('f10_shows_only_video_content', (yield from js("""(() => {
                const v=document.querySelector('video'), r=v.getBoundingClientRect();
                return getComputedStyle(document.body).visibility==='hidden' &&
                  getComputedStyle(v).visibility==='visible' && Math.abs(r.width-innerWidth)<=1 &&
                  Math.abs(r.height-innerHeight)<=1;
            })()""")))
            check('f10_keeps_desktop_caption_above_player', caption_precedes_player())
            blurred = yield from frame()
            check('blur_changes_composited_pixels', contrast(before) > 220 and contrast(blurred) < 110)
            yield from js("document.querySelector('video').play().catch(()=>{}); true")
            yield from until(lambda: window.hover_blur.hovered, 'hover state')
            yield from js("window.localFrames = 0; const v = document.querySelector('video');"
                          "v.requestVideoFrameCallback(function f(){localFrames++;v.requestVideoFrameCallback(f)}); true")
            for _ in range(20):
                if (yield from js('localFrames')) >= 3:
                    break
                yield
            else:
                raise AssertionError('video stops decoding while blurred')
            check('video_keeps_decoding_while_blurred', True)
            cursor.return_value = window.frameGeometry().topLeft() - QPoint(10, 10)
            yield from until(lambda: not window.hover_blur.hovered, 'mouse leaves window')
            check('leaving_preserves_native_click_through', hit() == target)
            check('leaving_clears_web_blur', not (yield from js("!!document.getElementById('genshinimpactvt-hover-blur')")))
            cursor.return_value = window.frameGeometry().center()
            yield from until(lambda: window.hover_blur.hovered, 'mouse returns to window')
            press_f10()
            yield from until(lambda: hit() == main_id, 'restored main window hit test')
            check('toggle_restores_window_input', not window.hover_blur.active and window.windowOpacity() > .99)
            check('toggle_preserves_hwnds', int(window.winId()) == main_id and window.browser._handle == browser_id)
            check('toggle_removes_web_blur', not (yield from js("!!document.getElementById('genshinimpactvt-hover-blur')")))
            check('f10_restores_original_chrome', not window.immersive
                  and bool(caption_user32.GetWindowLongW(main_id, GWL_STYLE) & WINDOW_FRAME)
                  and (yield from js("getComputedStyle(document.body).visibility")) == 'visible')

    def guest_video_editor(page):
        window.aspect_select.setCurrentIndex(window.aspect_select.findData('video'))
        window.enter_mini_player()
        for _ in range(100):
            state = yield from js("""(() => {
              const player = document.querySelector('.bpx-player-container');
              const v = player?.querySelector('video');
              return location.hostname === 'www.bilibili.com' && v && v.readyState >= 2 &&
                player.getAttribute('data-screen') === 'web' && getComputedStyle(v).objectFit === 'cover';
            })()""")
            if state:
                break
            yield
        else:
            raise TimeoutError('guest Bilibili playback')
        check('guest_bilibili_player_is_ready_and_fills_mini_window', True)
        page.edit_video_caption.click()
        editor = window.subtitle_editor
        yield from until(lambda: editor.video_box is not None and editor.isVisible(), 'Bilibili editor viewport')
        hwnd = int(editor.winId())
        yield from drag_through_native_window(hwnd, editor, editor.caption.geometry().center(), 45, -60)
        editor.done.click()
        position = window.subtitle_overlay.layout
        check('native_drag_and_wheel_saved_on_bilibili_guest_page', position['x'] is not None and position['size'] > 0)
        window.subtitle_overlay.set_recognition_enabled(True)
        window.subtitle_overlay.set_caption('合成字幕位置验证', 'test')
        check('bilibili_uses_saved_layout_for_rendering_test_caption', (yield from js(
            """(() => {
              const state = window.__genshinimpactvtCaptionOverlay;
              return state.label.textContent === '合成字幕位置验证' && state.appearance.x !== null &&
                getComputedStyle(state.label).pointerEvents === 'none';
            })()""")))
        yield from js("const v=document.querySelector('.bpx-player-container video');v.muted=true;v.play().catch(()=>{});true")
        press_f10()
        for _ in range(25):
            video_only = yield from js("""(() => {
                const v=document.querySelector('.bpx-player-container video');
                const r=v.getBoundingClientRect();
                return getComputedStyle(document.body).visibility==='hidden' &&
                  getComputedStyle(v).visibility==='visible' && Math.abs(r.width-innerWidth)<=1 &&
                  Math.abs(r.height-innerHeight)<=1 && !v.paused;
            })()""")
            if video_only:
                break
            yield
        check('f10_video_only_on_bilibili', video_only)
        press_f10()
        check('f10_restores_bilibili_web_player', window.immersive and (yield from js(
            "getComputedStyle(document.body).visibility")) == 'visible')

    iterator = steps()
    timer = QTimer()

    def tick():
        try:
            next(iterator)
            return
        except StopIteration:
            pass
        except Exception as exc:
            failures.append(exc)
        timer.stop()
        hwnd = user32.FindWindowW(None, background_title)
        if hwnd:
            user32.PostMessageW(hwnd, 0x0010, 0, 0)
        window.close()

    timer.timeout.connect(tick)
    timer.start(80)
    app.exec()
    if background is not None:
        try:
            background.wait(timeout=5)
        except subprocess.TimeoutExpired:
            background.terminate()
            background.wait(timeout=5)
    ole.OleUninitialize()
    if failures:
        raise failures[0]
    print(f'{len(checks)} checks passed', flush=True)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='givt-customization-', ignore_cleanup_errors=True) as temp:
        main(Path(temp), bilibili='--bilibili' in sys.argv)
