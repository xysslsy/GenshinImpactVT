"""Read the current video's own dimensions and fill its player in smart mode."""
from .bilibili_subtitles import MEDIA_CONTEXT


VIDEO_ASPECT_SCRIPT = r"""
(() => {
  const active = __ACTIVE__, compact = __COMPACT__, videoOnly = __VIDEO_ONLY__;
  const key = '__givtVideoAspect';
  const doc = document.documentElement;
  if (!doc) return null;
  if (!active && !window[key]) return null;
  const state = window[key] ||= {video:null, entered:null, style:null};
  const restore = () => {
    const player = state.entered;
    state.entered = null;
    if (player?.isConnected && player.getAttribute('data-screen') === 'web')
      player.querySelector('.bpx-player-ctrl-web')?.click();
  };
  if (!active || !compact) restore();
  let video = null;
  // Make replacement media visible for the same selection logic used by subtitles.
  doc.removeAttribute('data-givt-video-only');
  if (active) {
    const getContext = __MEDIA_CONTEXT__;
    try { video = getContext()?.element ?? null; } catch {}
  }
  if (state.video !== video) {
    state.video?.removeAttribute('data-givt-fill');
    state.video?.removeAttribute('data-givt-fill-viewport');
    state.video = video;
  }
  if (!video) {
    if (!active) { state.style?.remove(); state.style = null; }
    return null;
  }
  if (!state.style) {
    state.style = document.createElement('style');
    state.style.textContent = `
      video[data-givt-fill] { object-fit:cover!important; object-position:center!important; }
      video[data-givt-fill-viewport] { position:fixed!important; inset:0!important;
        width:100vw!important; height:100vh!important; max-width:none!important;
        max-height:none!important; margin:0!important; z-index:2147483646!important; }
      html[data-givt-video-only] { overflow:hidden!important; background:#000!important; }
      html[data-givt-video-only] body,
      html[data-givt-video-only] body * { visibility:hidden!important; }
      html[data-givt-video-only] video[data-givt-fill],
      html[data-givt-video-only] #genshinimpactvt-caption-overlay,
      html[data-givt-video-only] #genshinimpactvt-hover-blur { visibility:visible!important; }
    `;
    document.documentElement.appendChild(state.style);
  }
  if (!video.hasAttribute('data-givt-fill')) video.setAttribute('data-givt-fill', '');
  const bili = /(^|\.)bilibili\.com$/.test(location.hostname);
  const fullscreen = document.fullscreenElement;
  video.toggleAttribute('data-givt-fill-viewport', (videoOnly || (compact && !bili)) && !fullscreen);
  if (compact && bili && !fullscreen) {
    const player = video.closest('.bpx-player-container');
    const button = player?.querySelector('.bpx-player-ctrl-web');
    if (button && player !== state.entered && player.getAttribute('data-screen') === 'normal') {
      button.click();
      state.entered = player;
    }
  }
  doc.toggleAttribute('data-givt-video-only', videoOnly);
  return [video.videoWidth, video.videoHeight];
})();
""".replace('__MEDIA_CONTEXT__', MEDIA_CONTEXT)
