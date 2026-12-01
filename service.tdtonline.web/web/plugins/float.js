/* Complemento de TDT Online: ventanas flotantes.
 *
 * Ventana pequeña: al salir del canal, lo que se ve u oye sigue en una esquina mientras se busca otro.
 * Se mueve el mismo reproductor (con su conexión de hls.js), sin cortarlo: el navegador no pausa un
 * vídeo que se mueve de sitio dentro de la página en un solo paso. Los iframes (YouTube, webs) sí se
 * recargan. En la app de Android, android.js le añade la ventana flotante del sistema (imagen en imagen).
 *
 * Se apunta en window.tdtPlugins antes de que cargue app.js, que le pasa lo que necesita (tdt) y lo
 * avisa con los ganchos que devuelve init. Sin este archivo, al salir de un canal se para.
 * Mismo estilo que app.js: sin módulos ni sintaxis reciente.
 */
(function () {
  'use strict';

  var MINI_KEY = 'tdtonline:mini';
  var MINI_BOX_KEY = 'tdtonline:mini-box';  // Dónde se dejó la ventana pequeña y su ancho
  var tdt = null;

  function miniWanted() { return tdt.readStore(MINI_KEY) !== '0'; }  // Activada mientras no se quite
  function setMini(on) {
    tdt.writeStore(MINI_KEY, on ? '1' : '0');
    tdt.savePref('mini', on);
    if (!on) closeMini();
    tdt.toast(tdt.tr(on ? 'Al salir del canal seguirá en pequeño' : 'Al salir del canal se para'));
  }

  function dockMini(channel, stage) {
    var h = tdt.h, tr = tdt.tr, player = tdt.player;
    var hash = tdt.channelHash(channel.id, player.mode);
    var box = document.createElement('div');
    box.className = 'mini' + (player.mode === 'radio' ? ' radio' : '');
    box.innerHTML = '<div class="mini-head">' + tdt.logoTile(channel) +
      '<a class="mini-info" href="' + h(hash) + '" title="' + tr('Volver al canal') + '"><b>' + h(channel.n) + '</b><span class="mini-now"></span></a>' +
      '<a class="mini-btn" href="' + h(hash) + '" aria-label="' + tr('Ampliar') + '" title="' + tr('Ampliar') + '"><svg class="mini-ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M21 11V3h-8l3.29 3.29-10 10L3 13v8h8l-3.29-3.29 10-10z"/></svg></a>' +
      '<button type="button" class="mini-btn" data-mini-close aria-label="' + tr('Cerrar') + '" title="' + tr('Cerrar') + '">×</button></div>';
    document.body.appendChild(box);  // Primero en la página y luego el reproductor dentro: si no, se pausa
    box.insertBefore(stage, box.firstChild);
    // Sin los controles del vídeo, como la ventana flotante de Android: si no, se quedan el dedo y no se
    // puede arrastrar ni pellizcar desde el vídeo. Un toque en él pausa o sigue (miniGesture)
    var miniVideo = stage.querySelector('video');
    if (miniVideo) miniVideo.controls = false;
    var miniAudio = stage.querySelector('audio');
    if (miniAudio && stage.querySelector('.viz-box')) miniAudio.controls = false;  // Con efectos, como la tele
    document.body.classList.add('has-mini');
    player.mini = { el: box, channel: channel, mode: player.mode };
    setupMiniBox(box);
    nowLine();
  }
  // Lo que se emite ahora en el canal de la ventana pequeña
  function nowLine() {
    var mini = tdt.player.mini;
    if (!mini) return;
    var info = tdt.current(mini.channel);
    var line = mini.el.querySelector('.mini-now');
    if (line) line.textContent = info ? info.event[2] : '';
  }

  // La ventana pequeña, como la flotante de Android: se mueve arrastrándola por cualquier sitio
  // (también el vídeo) y cambia de tamaño pellizcando con dos dedos o con el asa de arriba (con
  // ratón). La altura sigue al vídeo. Sin moverla está en la esquina de abajo a la derecha; si se
  // mueve, queda donde se deja y se recuerda en este navegador
  function setupMiniBox(box) {
    var grip = document.createElement('span');
    grip.className = 'mini-grip';
    grip.title = tdt.tr('Cambiar el tamaño');
    box.appendChild(grip);
    var saved = null;
    try { saved = JSON.parse(tdt.readStore(MINI_BOX_KEY) || 'null'); } catch (e) { /* Valor antiguo */ }
    if (saved && saved.w > 0) box.style.width = Math.round(saved.w) + 'px';
    if (saved && typeof saved.x === 'number' && typeof saved.y === 'number') placeMini(box, saved.x, saved.y);
    else gripSide(box);
    box.addEventListener('pointerdown', function (e) {
      if (e.target.closest('.mini-grip, button, .mini-btn')) return;
      miniGesture(box, e);
    });
    grip.addEventListener('pointerdown', function (e) { miniDrag(box, e, true); });
    box.addEventListener('dragstart', function (e) { e.preventDefault(); });
  }
  function saveBox(box) {
    var now = box.getBoundingClientRect();
    tdt.writeStore(MINI_BOX_KEY, JSON.stringify({ x: now.left, y: now.top, w: now.width }));
  }
  // Dentro de la pantalla; el asa va en la esquina de arriba que mira hacia el centro
  function placeMini(box, x, y) {
    var w = box.offsetWidth, hgt = box.offsetHeight;
    x = Math.max(0, Math.min(x, window.innerWidth - w));
    y = Math.max(0, Math.min(y, window.innerHeight - hgt));
    box.style.left = Math.round(x) + 'px';
    box.style.top = Math.round(y) + 'px';
    box.style.right = 'auto';
    box.style.bottom = 'auto';
    gripSide(box);
  }
  function gripSide(box) {
    var r = box.getBoundingClientRect();
    box.classList.toggle('grip-right', r.left + r.width / 2 < window.innerWidth / 2);
  }
  // El clic que llega al soltar no abre el canal ni pausa el vídeo
  function swallowClick(box) {
    var stop = function (event) { event.preventDefault(); event.stopPropagation(); };
    box.addEventListener('click', stop, true);
    setTimeout(function () { box.removeEventListener('click', stop, true); }, 0);
  }
  function miniDrag(box, e, resize) {
    if (e.button || e.target.closest('button')) return;
    e.preventDefault();
    var r = box.getBoundingClientRect();
    var sx = e.clientX, sy = e.clientY, moved = false;
    var right = box.classList.contains('grip-right');
    function move(ev) {
      var dx = ev.clientX - sx, dy = ev.clientY - sy;
      if (!moved && Math.abs(dx) + Math.abs(dy) < 6) return;  // Un toque sigue siendo un toque
      moved = true;
      box.classList.add('moving');
      if (!resize) { placeMini(box, r.left + dx, r.top + dy); return; }
      // Crece hacia el asa: el borde de abajo y el lado contrario se quedan donde estaban
      // Cuenta el eje en el que más se ha movido el asa (lo vertical, a escala de un vídeo 16:9)
      var grow = Math.abs(dx) >= Math.abs(dy) * 16 / 9 ? dx * (right ? 1 : -1) : -dy * 16 / 9;
      var w = Math.max(200, Math.min(r.width + grow, window.innerWidth - 8));
      box.style.width = Math.round(w) + 'px';
      placeMini(box, right ? r.left : r.right - w, r.bottom - box.offsetHeight);
    }
    function up() {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
      window.removeEventListener('pointercancel', up);
      box.classList.remove('moving');
      if (!moved) return;
      saveBox(box);
      swallowClick(box);
    }
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
    window.addEventListener('pointercancel', up);
  }
  function distance(a, b) { return Math.sqrt((b.x - a.x) * (b.x - a.x) + (b.y - a.y) * (b.y - a.y)); }
  // Arrastrar con un dedo (o el ratón) y pellizcar con dos. Un toque sin moverse sigue siendo un toque:
  // en el vídeo, sus controles; en el nombre, volver al canal
  function miniGesture(box, e) {
    if (e.pointerType === 'mouse' && e.button) return;
    var g = box.gesture;
    if (!g) {
      g = box.gesture = { pointers: {}, moved: false };
      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
      window.addEventListener('pointercancel', onUp);
    }
    // Con ratón, en la barra, que no seleccione texto; en el vídeo se deja (sus controles)
    if (e.pointerType === 'mouse' && !e.target.closest('.stage')) e.preventDefault();
    g.pointers[e.pointerId] = { x: e.clientX, y: e.clientY };
    restart(g);
    function list() { return Object.keys(g.pointers).map(function (k) { return g.pointers[k]; }); }
    // Desde dónde se cuenta: al empezar y cada vez que se pone o se quita un dedo (sin saltos)
    function restart(gesture) {
      var r = box.getBoundingClientRect();
      var p = list();
      gesture.rect = r;
      gesture.start = p.map(function (q) { return { x: q.x, y: q.y }; });
      gesture.dist = p.length > 1 ? Math.max(1, distance(p[0], p[1])) : 0;
    }
    function onMove(ev) {
      if (!g.pointers[ev.pointerId]) return;
      g.pointers[ev.pointerId] = { x: ev.clientX, y: ev.clientY };
      var p = list(), r = g.rect;
      if (p.length > 1 && g.start.length > 1) {  // Pellizcar: crece o se encoge desde su centro
        var scale = distance(p[0], p[1]) / g.dist;
        var w = Math.max(200, Math.min(r.width * scale, window.innerWidth - 8));
        if (!g.moved && Math.abs(w - r.width) < 6) return;
        g.moved = true;
        box.classList.add('moving');
        box.style.width = Math.round(w) + 'px';
        placeMini(box, r.left + r.width / 2 - w / 2, r.top + r.height / 2 - box.offsetHeight / 2);
        return;
      }
      var dx = p[0].x - g.start[0].x, dy = p[0].y - g.start[0].y;
      if (!g.moved && Math.abs(dx) + Math.abs(dy) < 8) return;
      g.moved = true;
      box.classList.add('moving');
      placeMini(box, r.left + dx, r.top + dy);
    }
    function onUp(ev) {
      if (!g.pointers[ev.pointerId]) return;
      delete g.pointers[ev.pointerId];
      if (list().length) { restart(g); return; }  // Queda un dedo: sigue moviendo desde donde está
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onUp);
      box.gesture = null;
      box.classList.remove('moving');
      if (!g.moved) {
        // Un toque en el vídeo o en los efectos de la radio (sin controles en la ventana pequeña): pausa o sigue
        var video = ev.target && ev.target.closest && ev.target.closest('video');
        if (!video && ev.target && ev.target.closest && ev.target.closest('.viz-box')) video = box.querySelector('audio');
        if (video && box.contains(video) && !video.controls) {
          if (video.paused) { var attempt = video.play(); if (attempt && attempt.catch) attempt.catch(function () { /* Sin permiso */ }); }
          else video.pause();
        }
        return;
      }
      saveBox(box);
      swallowClick(box);
    }
  }
  function closeMini() {
    var mini = tdt.player.mini;
    if (!mini) return;
    tdt.stopPlayer();
    tdt.player.mini = null;
    if (mini.el.parentNode) mini.el.parentNode.removeChild(mini.el);
    document.body.classList.remove('has-mini');
  }
  // El canal de la ventana pequeña vuelve a su página con el mismo reproductor
  function undockMini(channel) {
    var mini = tdt.player.mini;
    if (!mini || mini.channel.id !== channel.id || mini.mode !== tdt.state.mode) return null;
    tdt.player.mini = null;
    document.body.classList.remove('has-mini');
    return mini;
  }

  (window.tdtPlugins = window.tdtPlugins || []).push({
    id: 'float',
    name: 'Ventanas flotantes',
    note: 'Lo que ves u oyes sigue en una ventana aparte mientras haces otra cosa.',
    options: [{
      id: 'mini',
      title: 'Seguir viendo en pequeño',
      note: 'Al salir de un canal, sigue en una ventana pequeña en una esquina mientras buscas otro, también al pasar de TV a Radio. Se mueve arrastrándola y cambia de tamaño pellizcando. Tócala para volver al canal.',
      noteKodi: 'Se guarda en Kodi para todos los navegadores.',
      get: function () { return miniWanted(); },
      set: setMini,
    }],
    init: function (api) {
      tdt = api;
      document.addEventListener('click', function (event) {
        if (event.target.closest && event.target.closest('[data-mini-close]')) closeMini();
      });
      // La app de Android, al volver de su ventana flotante: la pequeña, donde estaba aquella (píxeles de la página)
      window.tdtMiniPlace = function (x, y, w) {
        var box = tdt.player.mini && tdt.player.mini.el;
        if (!box || !isFinite(x) || !isFinite(y) || !isFinite(w)) return;
        box.style.width = Math.round(Math.max(200, Math.min(w, window.innerWidth - 8))) + 'px';
        placeMini(box, x, y);
        saveBox(box);
      };
      // Si la ventana del navegador se encoge, la pequeña no se queda fuera
      window.addEventListener('resize', function () {
        var box = tdt.player.mini && tdt.player.mini.el;
        if (!box) return;
        if (box.offsetWidth > window.innerWidth - 8) box.style.width = Math.max(200, window.innerWidth - 8) + 'px';
        if (box.style.left) placeMini(box, box.offsetLeft, box.offsetTop);
      });
      return {
        // Al salir del canal: se lleva el reproductor a la ventana pequeña (true) o deja que se pare
        leave: function (channel, stage) {
          if (!miniWanted()) return false;
          dockMini(channel, stage);
          return true;
        },
        resume: undockMini,
        close: closeMini,
        nowTick: nowLine,
        // Preferencias que llegan del servidor (en Kodi, las mismas en todos los navegadores)
        prefs: function (prefs) {
          if (typeof prefs.mini === 'boolean') tdt.writeStore(MINI_KEY, prefs.mini ? '1' : '0');
        },
      };
    },
  });
})();
