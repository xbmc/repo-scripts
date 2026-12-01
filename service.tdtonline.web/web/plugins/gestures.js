/* Complemento de TDT Online: volumen y brillo con el dedo.
 *
 * Sobre el vídeo o la radio (también a pantalla completa), deslizar el dedo hacia arriba o hacia abajo en
 * la mitad derecha sube o baja el volumen, y en la mitad izquierda, el brillo; un indicador enseña cuánto.
 * En la app de Android son el volumen multimedia y el brillo de la pantalla (solo el de la app: el del
 * sistema no se toca), por el puente TDTAndroid; la pantalla completa del vídeo de la app es nativa y allí
 * los gestos los hace la propia app (GestureFrame, que se enciende con setGestures). En el navegador son el
 * volumen del reproductor y un oscurecido de la imagen: la web no puede cambiar el brillo de la pantalla.
 *
 * Se apunta en window.tdtPlugins antes de que cargue app.js. Mismo estilo que app.js: sin módulos ni
 * sintaxis reciente.
 */
(function () {
  'use strict';

  var KEY = 'tdtonline:gestures';
  var ICON = 'static/plugins/gestures.svg';
  var MIN_DIM = 0.15;  // En el navegador, lo más oscuro que queda la imagen
  var tdt = null;
  var bridge = window.TDTAndroid || null;
  var native = !!(bridge && bridge.setMediaVolume && bridge.setScreenBrightness);
  var drag = null;
  var hud = null;
  var hudTimer = 0;
  var dim = 1;  // Brillo en el navegador, de 0 a 1
  var touchedBrightness = false;

  function wanted() { return tdt.readStore(KEY) !== '0'; }  // Activado mientras no se apague
  function active() { return tdt.installed('gestures') && wanted(); }
  // La app tiene que saberlo para la pantalla completa nativa; al quitarlo, el brillo vuelve al del sistema
  function sync() {
    var on = active();
    if (bridge && bridge.setGestures) {
      try { bridge.setGestures(on); } catch (e) { /* Sin puente */ }
    }
    if (!on) resetBrightness();
  }
  function setOn(on) {
    tdt.writeStore(KEY, on ? '1' : '0');
    sync();
    tdt.toast(tdt.tr(on ? 'Volumen y brillo con el dedo, activado' : 'Volumen y brillo con el dedo, apagado'));
  }
  function resetBrightness() {
    dim = 1;
    document.documentElement.classList.remove('gst-dim');
    if (native && touchedBrightness) {
      try { bridge.setScreenBrightness(-1); } catch (e) { /* Sin puente */ }
    }
    touchedBrightness = false;
  }

  // Dónde se puede hacer el gesto: el reproductor del canal o lo que esté a pantalla completa, con un vídeo
  // o un audio dentro. La ventana pequeña no (allí el dedo la mueve) y los iframes no avisan de los toques
  function surface(target) {
    if (!target || !target.closest) return null;
    var full = document.fullscreenElement || document.webkitFullscreenElement || null;
    var el = target.closest('#stage');
    if (!el && full && (full === target || full.contains(target))) el = full;
    if (!el || el.closest('.mini')) return null;
    var media = el.tagName === 'VIDEO' || el.tagName === 'AUDIO' ? el : el.querySelector('video, audio');
    return media ? { el: el, media: media } : null;
  }

  function clamp(v) { return Math.max(0, Math.min(1, v)); }
  function readLevel(volume, media) {
    if (native) {
      try {
        var v = volume ? bridge.mediaVolume() : bridge.screenBrightness();
        if (v >= 0) return v;
      } catch (e) { /* Sin puente: como en el navegador */ }
    }
    if (volume) return media.muted ? 0 : media.volume;
    return dim;
  }
  function writeLevel(volume, media, level) {
    if (volume) {
      if (native) {
        try { bridge.setMediaVolume(level); } catch (e) { /* Sin puente */ }
        if (level > 0 && media.muted) media.muted = false;
        return;
      }
      media.volume = level;
      media.muted = level === 0;
      return;
    }
    touchedBrightness = true;
    if (native) {
      try { bridge.setScreenBrightness(Math.max(0.01, level)); return; } catch (e) { /* Sin puente */ }
    }
    dim = level;
    var root = document.documentElement;
    root.style.setProperty('--gst-dim', String(MIN_DIM + (1 - MIN_DIM) * level));
    root.classList.toggle('gst-dim', level < 1);
  }

  // El indicador: un icono, una barra y el tanto por ciento, en el lado del gesto
  var VOLUME_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 9v6h4l5 5V4L7 9H3zm13.5 3A4.5 4.5 0 0 0 14 8v8a4.5 4.5 0 0 0 2.5-4zM14 3.2v2.1a7 7 0 0 1 0 13.4v2.1a9 9 0 0 0 0-17.6z"/></svg>';
  var MUTE_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 9v6h4l5 5V4L7 9H3zm13.6 3 2.7-2.7-1.4-1.4-2.7 2.7-2.7-2.7-1.4 1.4 2.7 2.7-2.7 2.7 1.4 1.4 2.7-2.7 2.7 2.7 1.4-1.4z"/></svg>';
  var LIGHT_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10zm-1-6h2v3h-2zm0 19h2v3h-2zM1 11h3v2H1zm19 0h3v2h-3zM4.2 5.6l1.4-1.4 2.1 2.1-1.4 1.4zm12.1 12.1 1.4-1.4 2.1 2.1-1.4 1.4zM4.2 18.4l2.1-2.1 1.4 1.4-2.1 2.1zM16.3 6.3l2.1-2.1 1.4 1.4-2.1 2.1z"/></svg>';
  function showHud(where, volume, level) {
    if (!hud) {
      hud = document.createElement('div');
      hud.className = 'gst-hud';
      hud.innerHTML = '<span class="gst-ico"></span><span class="gst-bar"><i></i></span><b></b>';
    }
    // Dentro de lo que está a pantalla completa (si no es el propio vídeo, que no admite nada dentro)
    var host = where.tagName === 'VIDEO' || where.tagName === 'AUDIO' ? document.body : where;
    if (hud.parentNode !== host) host.appendChild(hud);
    var pct = Math.round(level * 100);
    hud.classList.toggle('left', !volume);
    hud.querySelector('.gst-ico').innerHTML = volume ? (pct === 0 ? MUTE_ICON : VOLUME_ICON) : LIGHT_ICON;
    hud.querySelector('i').style.height = pct + '%';
    hud.querySelector('b').textContent = pct + ' %';
    hud.setAttribute('aria-label', tdt.tr(volume ? 'Volumen: {pct} %' : 'Brillo: {pct} %', { pct: pct }));
    hud.classList.add('show');
    clearTimeout(hudTimer);
  }
  function hideHud() {
    clearTimeout(hudTimer);
    hudTimer = setTimeout(function () { if (hud) hud.classList.remove('show'); }, 700);
  }

  function onStart(event) {
    drag = null;
    if (event.touches.length !== 1 || !active()) return;
    var place = surface(event.target);
    if (!place) return;
    var t = event.touches[0];
    var box = place.el.getBoundingClientRect();
    if (box.height < 80) return;
    drag = { place: place, x: t.clientX, y: t.clientY, height: box.height, volume: t.clientX - box.left > box.width / 2, going: false, from: 0 };
  }
  function onMove(event) {
    if (!drag) return;
    if (event.touches.length !== 1) { drag = null; return; }
    var t = event.touches[0];
    var dx = t.clientX - drag.x, dy = t.clientY - drag.y;
    if (!drag.going) {
      if (Math.abs(dy) < 16) return;
      if (Math.abs(dx) > Math.abs(dy) * 0.7) { drag = null; return; }  // Más de lado que vertical: no es un gesto
      drag.going = true;
      drag.y = t.clientY;
      drag.from = readLevel(drag.volume, drag.place.media);
    }
    event.preventDefault();  // Sin desplazar la página
    var level = clamp(drag.from - (t.clientY - drag.y) / (drag.height * 0.75));
    writeLevel(drag.volume, drag.place.media, level);
    showHud(drag.place.el, drag.volume, level);
  }
  function onEnd(event) {
    if (drag && drag.going) {
      if (event.cancelable) event.preventDefault();  // Que el gesto no cuente como un toque en el vídeo
      hideHud();
    }
    drag = null;
  }

  (window.tdtPlugins = window.tdtPlugins || []).push({
    id: 'gestures',
    name: 'Volumen y brillo con el dedo',
    icon: ICON,
    note: 'Sobre el vídeo o la radio, también a pantalla completa: desliza el dedo hacia arriba o hacia abajo en la mitad derecha para el volumen y en la mitad izquierda para el brillo.',
    options: [{
      id: 'on',
      title: 'Gestos de volumen y brillo',
      note: native ? 'Cambian el volumen multimedia y el brillo de la pantalla mientras usas la app (el brillo del sistema no se toca).' :
        'Cambian el volumen del reproductor y oscurecen la imagen: el navegador no deja cambiar el brillo de la pantalla.',
      get: function () { return wanted(); },
      set: setOn,
    }],
    init: function (api) {
      tdt = api;
      document.addEventListener('touchstart', onStart, { passive: true });
      document.addEventListener('touchmove', onMove, { passive: false });
      document.addEventListener('touchend', onEnd, { passive: false });
      document.addEventListener('touchcancel', onEnd, { passive: false });
      // Al entrar en pantalla completa (la de la app es nativa) y al volver a la app, por si ha cambiado
      document.addEventListener('fullscreenchange', sync);
      document.addEventListener('webkitfullscreenchange', sync);
      document.addEventListener('visibilitychange', function () { if (!document.hidden) sync(); });
      setTimeout(sync, 0);
      return {};
    },
  });
})();
