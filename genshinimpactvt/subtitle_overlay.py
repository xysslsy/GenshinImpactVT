"""Event-driven captions inside WebView2; no extra Qt window or video polling."""
import json

from PySide6.QtCore import QObject
from PySide6.QtGui import QColor


# Runs in the current document. Keep rendering in the browser compositor rather
# than trying to paint a transparent Qt child over the native WinForms HWND.
OVERLAY_SCRIPT = r"""
(() => {
  const text = __CAPTION_JSON__;
  const appearance = __APPEARANCE_JSON__;
  const key = '__genshinimpactvtCaptionOverlay';
  let state = window[key];
  if (!state) {
    const host = document.createElement('div');
    host.id = 'genshinimpactvt-caption-overlay';
    host.setAttribute('aria-hidden', 'true');
    const root = host.attachShadow({mode: 'open'});
    const style = document.createElement('style');
    style.textContent = `
      :host {all:initial;pointer-events:none!important;background:transparent!important;}
      .caption {position:absolute;margin:0;width:max-content;max-width:90%;
        transform:translateX(-50%);
        text-align:center;color:white;background:transparent;white-space:pre-line;
        overflow-wrap:anywhere;font-family:"Microsoft YaHei UI",sans-serif;
        font-weight:600;line-height:1.4;text-shadow:0 1px 3px #000,1px 0 2px #000,
        -1px 0 2px #000,0 -1px 2px #000;pointer-events:none;user-select:none;
        max-height:40%;overflow:hidden;}
    `;
    const label = document.createElement('div');
    label.className = 'caption';
    root.append(style, label);
    const cueStyle = document.createElement('style');
    document.documentElement.appendChild(cueStyle);
    state = {host, label, text:'', video:null, frame:0, track:null,
      tracks:new WeakMap(), appearance};
    window[key] = state;
    const clamp = (n, min, max) => Math.min(max, Math.max(min, n));
    const fontSize = () => state.appearance.size || Math.max(14, Math.min(28, state.video.clientWidth / 32));
    state.layout = () => {
      const a = state.appearance;
      label.style.color = a.color;
      label.style.fontSize = fontSize() + 'px';
      const w = host.clientWidth, h = host.clientHeight;
      const half = label.offsetWidth / 2;
      label.style.left = clamp(w * (a.x ?? .5), half, w - half) + 'px';
      label.style.bottom = h - clamp(h * (a.y ?? .91), label.offsetHeight, h) + 'px';
    };
    state.styleCue = () => {
      const {color, size} = state.appearance;
      const css = `video::cue(.givt-overlay){background:transparent;color:${color};
        text-shadow:0 1px 3px black;${size ? 'font-size:'+size+'px;' : ''}}`;
      if (cueStyle.textContent !== css) cueStyle.textContent = css;
    };
    state.hideTrack = () => {
      if (state.track) {
        // Disabled tracks may expose cues as null; clear while hidden first.
        state.track.mode = 'hidden';
        for (const cue of Array.from(state.track.cues || [])) state.track.removeCue(cue);
        state.track.mode = 'disabled';
      }
    };
    state.place = () => {
      state.frame = 0;
      if (!state.text) {host.remove();state.hideTrack();return;}
      const videos = Array.from(document.querySelectorAll('video')).filter(v => {
        const r = v.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && getComputedStyle(v).visibility !== 'hidden';
      });
      const v = videos.sort((a,b) => b.clientWidth*b.clientHeight-a.clientWidth*a.clientHeight)[0];
      if (state.video !== v) {
        state.hideTrack();state.track = state.tracks.get(v) || null;state.resize.disconnect();
        if (state.video) state.video.removeEventListener('loadedmetadata', state.schedule);
        state.video = v;
        if (v) {state.resize.observe(v);v.addEventListener('loadedmetadata', state.schedule);}
      }
      if (!v) {host.remove();return;}
      const fs = document.fullscreenElement;
      // A video element itself cannot display DOM children. Use a dedicated cue
      // track only for that native fullscreen case, excluded by our reader.
      if (fs === v) {
        host.remove();
        if (!state.track) {
          state.track = v.addTextTrack('subtitles', 'GenshinImpactVT overlay', 'zh');
          state.tracks.set(v,state.track);
        }
        window.__genshinimpactvtCaptionTrack = state.track;
        state.track.mode = 'hidden';
        const safeText = '<c.givt-overlay>'+state.text.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')+'</c>';
        const {x, y} = state.appearance;
        const line = y === null ? -3 : clamp(y * 100, 5, 97);
        const position = clamp((x ?? .5) * 100, 5, 95);
        const previous = state.track.cues[0];
        if (!previous || previous.text !== safeText || previous.line !== line || previous.position !== position) {
          state.hideTrack();
          const cue = new VTTCue(0, 1e10, safeText);
          cue.snapToLines = y === null;
          cue.line = line;
          cue.position = position;
          cue.size = 2 * Math.min(position, 100 - position);
          state.track.addCue(cue);
        }
        state.track.mode = 'showing';return;
      }
      state.hideTrack();
      const parent = fs || document.documentElement;
      if (host.parentNode !== parent) parent.appendChild(host);
      const r = v.getBoundingClientRect();
      const left = Math.max(0,r.left), top = Math.max(0,r.top);
      const width = Math.max(0,Math.min(innerWidth,r.right)-left);
      const height = Math.max(0,Math.min(innerHeight,r.bottom)-top);
      host.style.cssText = `all:initial;display:block;position:fixed;left:${left}px;top:${top}px;
        width:${width}px;height:${height}px;z-index:2147483647;pointer-events:none;
        background:transparent;border:0;margin:0;padding:0;overflow:hidden;`;
      state.layout();
    };
    state.schedule = () => {
      if (state.text && !state.frame) state.frame = requestAnimationFrame(state.place);
    };
    state.resize = new ResizeObserver(state.schedule);
    addEventListener('resize',state.schedule);
    addEventListener('scroll',state.schedule,true);
    document.addEventListener('fullscreenchange',state.schedule);
    // All listeners/observers are document-scoped and disappear on navigation.
  }
  state.appearance = appearance;
  state.styleCue();
  state.text = text;
  state.label.textContent = state.text;
  if (!state.text) {
    if (state.frame) cancelAnimationFrame(state.frame);
    state.frame = 0;state.resize.disconnect();
    if (state.video) state.video.removeEventListener('loadedmetadata',state.schedule);
    state.video = null;
    state.host.remove();state.hideTrack();
  } else state.place();
  return true;
})()
"""


class SubtitleOverlay(QObject):
    def __init__(self, browser, parent=None, *, settings=None):
        super().__init__(parent)
        self.browser = browser
        self.enabled = False
        self.visible = True
        self.current = ''
        self.source = ''
        self.last_error = ''
        self.settings = settings
        self.color = '#f6f8fa'
        self.editing = False
        self.layout = {'x': None, 'y': None, 'size': 0}
        browser.loading.connect(self.clear)
        if settings is not None:
            try:
                saved_layout = json.loads(settings.value('subtitles/video_layout', ''))
            except (TypeError, ValueError):
                saved_layout = None
            self.read_layout(saved_layout)

    def read_layout(self, data):
        try:
            x, y, size = data['x'], data['y'], data['size']
        except (TypeError, KeyError):
            return False
        for value in (x, y):
            if value is not None and (type(value) not in (int, float) or not 0 <= value <= 1):
                return False
        if type(size) is not int or (size != 0 and not 12 <= size <= 64):
            return False
        self.layout = {'x': x, 'y': y, 'size': size}
        return True

    def save_layout(self, anchor, size):
        layout = {'x': anchor.x() if anchor is not None else None,
                  'y': anchor.y() if anchor is not None else None, 'size': size}
        if self.settings is not None and self.read_layout(layout):
            self.settings.setValue('subtitles/video_layout', json.dumps(self.layout))

    def set_editing(self, editing):
        self.editing = editing
        self.render()

    def set_color(self, color):
        self.color = QColor(color).name()
        self.render()

    def reset_layout(self):
        self.layout = {'x': None, 'y': None, 'size': 0}
        if self.settings is not None:
            self.settings.remove('subtitles/video_layout')
        self.render()

    def clear(self):
        self.set_caption('', '')

    def set_recognition_enabled(self, enabled):
        self.enabled = bool(enabled)
        if not self.enabled:
            self.clear()

    def set_visible(self, visible):
        self.visible = bool(visible)
        self.render()

    def set_caption(self, text, source):
        self.current = str(text or '').strip()[:500] if self.enabled else ''
        self.source = str(source or '') if self.current else ''
        self.render()

    def render(self):
        text = self.current if self.enabled and self.visible and not self.editing else ''
        appearance = dict(self.layout, color=self.color)
        script = OVERLAY_SCRIPT.replace('__APPEARANCE_JSON__', json.dumps(appearance))
        script = script.replace('__CAPTION_JSON__', json.dumps(text, ensure_ascii=True))
        try:
            self.browser.execute_script(script)
            self.last_error = ''
        except RuntimeError as exc:
            # No live document during initialization, navigation or shutdown.
            self.last_error = str(exc)
