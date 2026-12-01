/* Complemento de TDT Online: efectos de la radio.
 *
 * En vez de solo la barra de audio, barras de luces que se mueven con el sonido. Se analiza el audio de
 * verdad (Web Audio) cuando el navegador lo deja: si llega de la misma web (a través de Kodi o de la
 * app) o con hls.js. Las emisoras que no lo dejan (casi todas, si van directas: no mandan cabeceras
 * CORS) se simulan. Ligero: un lienzo pequeño, 30 imágenes por segundo como mucho, nada con la página
 * oculta o en pausa (ni siquiera requestAnimationFrame). Con pantalla completa para la emisora.
 *
 * Se apunta en window.tdtPlugins antes de que cargue app.js, que le pasa lo que necesita (tdt) y lo
 * avisa con los ganchos que devuelve init. Sin este archivo, la radio va con su barra de audio.
 * Mismo estilo que app.js: sin módulos ni sintaxis reciente.
 */
(function () {
  'use strict';

  var VIZ_KEY = 'tdtonline:viz';  // En este navegador: gasta algo de batería
  var STYLE_KEY = 'tdtonline:viz-style';  // Barras, ondas, círculo, pulso o aleatorio (en este navegador)
  var tdt = null;
  var viz = { audio: null, canvas: null, box: null, ctx: null, analyser: null, data: null, levels: [], peaks: [], sim: [], frame: 0, last: 0,
    style: 'bars', picked: 0, rings: [], lastLow: 0, lastRing: 0 };

  function vizWanted() { return tdt.readStore(VIZ_KEY) !== '0'; }  // Activados mientras no se quiten
  function setViz(on) {
    tdt.writeStore(VIZ_KEY, on ? '1' : '0');
    tdt.toast(tdt.tr(on ? 'Radio con efectos' : 'Radio sin efectos'));
    var player = tdt.player;
    if (player.channel && player.mode === 'radio') tdt.play(player.channel, player.srcIndex, { noAdvance: true });
  }

  function startViz(stage, audio, channel, real) {
    var h = tdt.h, tr = tdt.tr;
    stopViz();
    var box = document.createElement('div');
    box.className = 'viz-box';
    box.setAttribute('aria-hidden', 'true');
    box.innerHTML = '<canvas></canvas><div class="viz-logo">' + tdt.logoTile(channel) + '</div>';
    stage.insertBefore(box, stage.firstChild);  // Debajo del logo y el nombre
    stage.classList.add('viz');
    // A pantalla completa, el logo y el nombre de TDT Online arriba a la izquierda (en el add-on, «para Kodi»)
    var brand = document.createElement('div');
    brand.className = 'viz-brand';
    brand.setAttribute('aria-hidden', 'true');
    brand.innerHTML = '<img src="static/logo.svg" alt=""><span><b>' + h(tdt.state.site || 'TDT Online') + '</b>' +
      (tdt.IN_KODI ? '<small>' + h(tr('para Kodi')) + '</small>' : '') + '</span>';
    stage.appendChild(brand);
    // Pantalla completa (con el botón o con dos toques): las barras, el logo, el nombre y la barra de audio
    if (stage.requestFullscreen || stage.webkitRequestFullscreen) {
      var full = document.createElement('button');
      full.type = 'button';
      full.className = 'viz-full';
      full.setAttribute('aria-label', tr('Pantalla completa'));
      full.title = tr('Pantalla completa');
      full.innerHTML = '<svg class="viz-in" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4h6v2H6v4H4zm10 0h6v6h-2V6h-4zM4 14h2v4h4v2H4zm14 0h2v6h-6v-2h4z"/></svg>' +
        '<svg class="viz-out" viewBox="0 0 24 24" aria-hidden="true"><path d="M8 4h2v6H4V8h4zm6 0h2v4h4v2h-6zM4 14h6v6H8v-4H4zm10 0h6v2h-4v4h-2z"/></svg>';
      full.addEventListener('click', function () { toggleFullscreen(stage); });
      stage.appendChild(full);
      if (!stage.vizDouble) {
        stage.vizDouble = true;
        stage.addEventListener('dblclick', function (e) {
          if (!stage.classList.contains('viz') || stage.closest('.mini') || e.target.closest('audio, button, a')) return;
          toggleFullscreen(stage);
        });
      }
    }
    viz.audio = audio;
    viz.box = box;
    viz.canvas = box.firstChild;
    viz.levels = [];
    viz.peaks = [];
    viz.sim = [];
    viz.rings = [];
    pickStyle(0);
    ['playing', 'play'].forEach(function (type) { audio.addEventListener(type, kickViz); });
    if (real) connectViz(audio);
    kickViz();
  }
  function fullscreenElement() { return document.fullscreenElement || document.webkitFullscreenElement || null; }
  function toggleFullscreen(el) {
    var attempt;
    if (fullscreenElement()) attempt = (document.exitFullscreen || document.webkitExitFullscreen).call(document);
    else attempt = (el.requestFullscreen || el.webkitRequestFullscreen).call(el);
    if (attempt && attempt.catch) attempt.catch(function () { /* No deja */ });
  }
  // A pantalla completa, la barra de audio y el botón de salir se esconden a los pocos segundos
  // sonando; un toque, mover el ratón o una tecla los vuelve a enseñar
  var idleTimer = 0;
  function wakeFullscreen() {
    clearTimeout(idleTimer);
    var stage = fullscreenElement();
    var idle = document.querySelector('.stage.idle');
    if (idle && idle !== stage) idle.classList.remove('idle');
    if (!stage || !stage.classList || !stage.classList.contains('viz')) return;
    stage.classList.remove('idle');
    idleTimer = setTimeout(function () {
      var audio = stage.querySelector('audio');
      if (fullscreenElement() === stage && audio && !audio.paused) stage.classList.add('idle');
    }, 3000);
  }
  function stopViz() {
    var full = fullscreenElement();
    if (full && full.classList && full.classList.contains('radio')) toggleFullscreen(full);  // Se para la emisora: fuera
    if (viz.frame) cancelAnimationFrame(viz.frame);
    viz.frame = 0;
    if (viz.audio && viz.audio.vizSource) {
      try { viz.audio.vizSource.disconnect(); } catch (e) { /* Ya desconectado */ }
    }
    viz.audio = viz.canvas = viz.box = viz.analyser = viz.data = null;
  }
  // El audio pasa por el analizador solo si el contexto de audio ya suena: si no (sin un toque previo),
  // se quedaría en silencio; hasta entonces, simulado
  function connectViz(audio) {
    var Context = window.AudioContext || window.webkitAudioContext;
    if (!Context) return;
    try { if (!viz.ctx) viz.ctx = new Context(); } catch (e) { return; }
    var ctx = viz.ctx;
    var ready = ctx.state === 'running' ? null : ctx.resume();
    function attach() {
      if (ctx.state !== 'running' || viz.audio !== audio || audio.vizSource) return;
      try {
        var source = ctx.createMediaElementSource(audio);
        var analyser = ctx.createAnalyser();
        analyser.fftSize = 256;
        analyser.smoothingTimeConstant = 0.6;
        analyser.minDecibels = -85;
        analyser.maxDecibels = -15;  // Con margen: si no, los graves se quedan siempre arriba
        source.connect(analyser);
        analyser.connect(ctx.destination);
        audio.vizSource = source;
        viz.analyser = analyser;
        viz.data = new Uint8Array(analyser.frequencyBinCount);
      } catch (e) { /* Sin análisis: simulado */ }
    }
    if (ready && ready.then) ready.then(attach, function () { /* Simulado */ });
    else attach();
  }
  // Con el audio parado en un contexto que se ha suspendido (segundo plano...), que vuelva a sonar
  function kickViz() {
    if (viz.ctx && viz.ctx.state === 'suspended' && viz.audio && viz.audio.vizSource) {
      try { viz.ctx.resume(); } catch (e) { /* Nada */ }
    }
    if (!viz.frame && viz.canvas) viz.frame = requestAnimationFrame(drawViz);
  }
  function vizPlaying() {
    var a = viz.audio;
    return !!a && !a.paused && !a.ended && a.readyState > 2;
  }
  function drawViz(time) {
    viz.frame = 0;
    var canvas = viz.canvas;
    if (!canvas || !document.body.contains(canvas)) return;
    var playing = vizPlaying();
    if (time - viz.last < 32) {  // 30 imágenes por segundo como mucho
      viz.frame = requestAnimationFrame(drawViz);
      return;
    }
    viz.last = time;
    var dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    var cw = canvas.clientWidth, ch = canvas.clientHeight;
    if (!cw || !ch) { if (playing) viz.frame = requestAnimationFrame(drawViz); return; }
    var w = Math.round(cw * dpr), hgt = Math.round(ch * dpr);
    if (canvas.width !== w || canvas.height !== hgt) { canvas.width = w; canvas.height = hgt; }
    var n = Math.max(12, Math.min(40, Math.round(cw / 16)));
    var levels = viz.levels, peaks = viz.peaks, sim = viz.sim;
    var i, v;
    var real = viz.analyser && viz.data;
    if (real && playing) viz.analyser.getByteFrequencyData(viz.data);
    var bins = real ? Math.min(viz.data.length, 64) : 0;  // Hasta unos 11 kHz: más arriba la radio apenas tiene sonido
    var beat = Math.exp(-(time % 470) / 110);  // Simulado: un pulso como el de un ritmo
    var energy = 0.6 + 0.4 * Math.sin(time / 900) * Math.sin(time / 2300);
    var any = false;
    for (i = 0; i < n; i++) {
      if (!playing) v = 0;
      else if (real) {  // Escala logarítmica: más barras para los graves y los medios
        var lo = Math.floor(Math.pow(bins, i / n)), hi = Math.max(lo + 1, Math.floor(Math.pow(bins, (i + 1) / n)));
        var sum = 0;
        for (var b = lo; b < hi; b++) sum += viz.data[b];
        v = sum / (hi - lo) / 255;
        v = Math.min(1, v * v * (0.8 + 1.4 * i / n));  // Más contraste, y los agudos (más flojos) un poco más altos
      } else {
        if (sim[i] == null || Math.random() < 0.18) sim[i] = Math.random();
        var shape = 1 - 0.55 * i / n;  // Más graves que agudos
        v = Math.min(1, shape * energy * (0.25 + 0.6 * sim[i] + 0.3 * beat * (i < n / 3 ? 1 : 0.4)));
      }
      var old = levels[i] || 0;
      levels[i] = v > old ? old + (v - old) * (real ? 0.8 : 0.45) : old * 0.86;  // Sube rápido y baja despacio
      peaks[i] = Math.max(levels[i], (peaks[i] || 0) - 0.012);
      if (levels[i] > 0.01 || peaks[i] > 0.01) any = true;
    }
    if (playing && styleWanted() === 'random' && time - viz.picked > RANDOM_MS) {
      if (viz.picked) pickStyle(time); else viz.picked = time;  // La primera vez, desde que empieza a sonar
    }
    if (paintViz(canvas.getContext('2d'), w, hgt, n, dpr, time, playing)) any = true;  // Anillos que aún se apagan
    if (playing || any) viz.frame = requestAnimationFrame(drawViz);
  }
  // Estilos: cada uno pinta los mismos niveles (viz.levels, de 0 a 1 por banda, de graves a agudos) a su
  // manera. Del azul de la app (tono 200) al morado (295)
  function hueOf(i, n) { return 200 + 95 * i / Math.max(1, n - 1); }
  // Dónde está el logo de la emisora sobre el lienzo (en sus píxeles): el círculo y el pulso salen de su
  // borde. En la página, el de la emisora; en la ventana pequeña y la flotante, el de los efectos
  function logoSpot(w, hgt) {
    var canvas = viz.canvas, stage = canvas && canvas.closest('.stage');
    var fallback = { x: w / 2, y: hgt / 2, r: Math.min(w, hgt) * 0.2 };
    if (!stage) return fallback;
    var tiles = stage.querySelectorAll('.radio-art .logo-tile, .viz-logo .logo-tile');
    var box = canvas.getBoundingClientRect();
    if (!box.width) return fallback;
    var scale = w / box.width;
    for (var i = 0; i < tiles.length; i++) {
      var r = tiles[i].getBoundingClientRect();
      if (!r.width || !r.height) continue;  // Oculto
      return { x: (r.left + r.width / 2 - box.left) * scale, y: (r.top + r.height / 2 - box.top) * scale, r: Math.max(r.width, r.height) * 0.62 * scale };
    }
    return fallback;
  }
  function bass(n) {
    var sum = 0, k = Math.max(1, Math.round(n / 4));
    for (var i = 0; i < k; i++) sum += viz.levels[i] || 0;
    return sum / k;
  }
  // Barras de luces, en espejo desde el centro
  function paintBars(c, w, hgt, n, dpr) {
    var gap = Math.max(2, Math.round(3 * dpr));
    var bar = (w - gap * (n + 1)) / n;
    var mid = Math.round(hgt * 0.5), half = hgt * 0.47;
    var seg = Math.max(3, Math.round(4 * dpr)), segGap = Math.max(1, Math.round(2 * dpr));
    for (var i = 0; i < n; i++) {
      var x = gap + i * (bar + gap);
      var len = Math.round(viz.levels[i] * half / (seg + segGap)) * (seg + segGap);
      var hue = hueOf(i, n);
      c.fillStyle = 'hsl(' + hue + ',90%,62%)';
      for (var y = 0; y < len; y += seg + segGap) {
        c.globalAlpha = 0.95 - 0.5 * y / half;
        c.fillRect(x, mid - y - seg, bar, seg);  // Arriba
        c.globalAlpha *= 0.45;
        c.fillRect(x, mid + y + segGap, bar, seg);  // El reflejo, abajo
      }
      var peak = Math.round(viz.peaks[i] * half);
      if (peak > seg) {
        c.globalAlpha = 0.9;
        c.fillStyle = 'hsl(' + hue + ',100%,85%)';
        c.fillRect(x, mid - peak - seg, bar, Math.max(2, Math.round(2 * dpr)));
      }
    }
  }
  // Ondas: tres curvas suaves superpuestas, en espejo desde el centro, que se mecen con el tiempo
  function paintWaves(c, w, hgt, n, dpr, time) {
    var mid = logoSpot(w, hgt).y;  // A la altura del logo
    var half = Math.min(mid, hgt - mid) * 0.92;
    var grad = c.createLinearGradient(0, 0, w, 0);
    grad.addColorStop(0, 'hsl(200,95%,60%)');
    grad.addColorStop(0.5, 'hsl(250,90%,65%)');
    grad.addColorStop(1, 'hsl(295,90%,62%)');
    c.globalCompositeOperation = 'lighter';
    c.fillStyle = grad;
    var layers = [[1, 0.35, 0], [0.72, 0.3, 2.1], [0.45, 0.35, 4.2]];
    for (var k = 0; k < layers.length; k++) {
      var scale = layers[k][0], phase = layers[k][2];
      var points = [];
      for (var i = 0; i <= n + 1; i++) {
        var lv = viz.levels[Math.min(n - 1, Math.max(0, i - 1))] || 0;
        var sway = 0.8 + 0.2 * Math.sin(time / 700 + i * 0.9 + phase);
        var edge = Math.sin(Math.PI * i / (n + 1));  // A cero en los bordes
        // Raíz del nivel: lo suave también se ve (si no, con música tranquila queda una raya)
        points.push({ x: w * i / (n + 1), y: Math.max(1.5 * dpr, Math.min(1, Math.sqrt(lv) * 1.05) * half * scale * sway * edge) });
      }
      c.globalAlpha = layers[k][1];
      c.beginPath();
      c.moveTo(0, mid);
      curve(c, points, mid, -1);
      c.lineTo(w, mid);
      curve(c, points.slice().reverse(), mid, 1);
      c.closePath();
      c.fill();
    }
    c.globalCompositeOperation = 'source-over';
  }
  // Una curva que pasa suavemente por los puntos (por los puntos medios, con curvas cuadráticas)
  function curve(c, points, mid, side) {
    for (var i = 0; i < points.length - 1; i++) {
      var a = points[i], b = points[i + 1];
      c.quadraticCurveTo(a.x, mid + side * a.y, (a.x + b.x) / 2, mid + side * (a.y + b.y) / 2);
    }
    var last = points[points.length - 1];
    c.lineTo(last.x, mid + side * last.y);
  }
  // Círculo: rayos alrededor del logo, iguales a izquierda y derecha, que giran despacio
  function paintCircle(c, w, hgt, n, dpr, time) {
    var spot = logoSpot(w, hgt);
    var cx = spot.x, cy = spot.y, size = Math.min(w, hgt);
    var r0 = spot.r + 3 * dpr;
    // Lo que cabe hasta el borde más cercano; si el logo casi lo llena, se salen un poco (de lado hay sitio)
    var room = Math.min(cx, w - cx, cy, hgt - cy) - r0;
    var len = Math.max(size * 0.16, Math.min(size * 0.3, room));
    var rays = n * 2;
    var turn = time / 9000;
    var low = bass(n);
    // Un halo que late con los graves
    var halo = c.createRadialGradient(cx, cy, r0 * 0.6, cx, cy, r0 + len * (0.4 + low));
    halo.addColorStop(0, 'hsla(250,90%,65%,' + (0.08 + 0.3 * low) + ')');
    halo.addColorStop(1, 'hsla(250,90%,65%,0)');
    c.fillStyle = halo;
    c.fillRect(0, 0, w, hgt);
    c.lineCap = 'round';
    c.lineWidth = Math.max(2 * dpr, 2 * Math.PI * r0 / rays * 0.55);
    for (var j = 0; j < rays; j++) {
      var i = j < n ? j : rays - 1 - j;  // En espejo: los graves arriba y los agudos abajo
      var lv = viz.levels[i] || 0;
      var angle = -Math.PI / 2 + 2 * Math.PI * (j + 0.5) / rays + turn;
      var cos = Math.cos(angle), sin = Math.sin(angle);
      var end = r0 + Math.max(2 * dpr, lv * len);
      c.strokeStyle = 'hsl(' + hueOf(i, n) + ',90%,' + (55 + 25 * lv) + '%)';
      c.globalAlpha = 0.55 + 0.45 * lv;
      c.beginPath();
      c.moveTo(cx + cos * r0, cy + sin * r0);
      c.lineTo(cx + cos * end, cy + sin * end);
      c.stroke();
      var peak = viz.peaks[i] || 0;
      if (peak > 0.05) {  // Un punto donde llegó hace poco
        c.globalAlpha = 0.8;
        c.fillStyle = 'hsl(' + hueOf(i, n) + ',100%,85%)';
        var pr = r0 + peak * len + c.lineWidth;
        c.beginPath();
        c.arc(cx + cos * pr, cy + sin * pr, c.lineWidth / 3, 0, 2 * Math.PI);
        c.fill();
      }
    }
  }
  // Pulso: anillos que salen del logo con cada golpe de graves y se apagan al alejarse
  function paintPulse(c, w, hgt, n, dpr, time, playing) {
    var spot = logoSpot(w, hgt);
    var cx = spot.x, cy = spot.y, size = Math.min(w, hgt);
    var r0 = spot.r;
    var low = bass(n), mids = 0;
    for (var i = Math.round(n / 4); i < n; i++) mids += viz.levels[i] || 0;
    mids /= Math.max(1, n - Math.round(n / 4));
    var rings = viz.rings;
    // Un anillo nuevo al subir los graves (y como mucho cada 180 ms)
    if (playing && low > 0.18 && low > viz.lastLow + 0.04 && time - viz.lastRing > 180) {
      rings.push({ r: r0, a: Math.min(1, 0.4 + low), hue: 200 + 95 * Math.min(1, mids * 1.6), wd: (2 + 5 * low) * dpr });
      viz.lastRing = time;
    }
    viz.lastLow = low;
    var speed = size * (0.006 + 0.012 * low);
    var max = Math.sqrt(w * w + hgt * hgt) / 2;
    for (var k = rings.length - 1; k >= 0; k--) {
      var ring = rings[k];
      ring.r += speed;
      ring.a *= 0.965;
      if (ring.r > max || ring.a < 0.02) { rings.splice(k, 1); continue; }
      c.globalAlpha = ring.a;
      c.strokeStyle = 'hsl(' + ring.hue + ',90%,65%)';
      c.lineWidth = ring.wd;
      c.beginPath();
      c.arc(cx, cy, ring.r, 0, 2 * Math.PI);
      c.stroke();
    }
    // El brillo del centro, con todo el sonido
    c.globalAlpha = 1;
    var glow = c.createRadialGradient(cx, cy, r0 * 0.5, cx, cy, r0 * (1.3 + 1.2 * (low + mids) / 2));
    glow.addColorStop(0, 'hsla(270,90%,65%,' + (0.15 + 0.45 * low) + ')');
    glow.addColorStop(1, 'hsla(270,90%,65%,0)');
    c.fillStyle = glow;
    c.fillRect(0, 0, w, hgt);
    return rings.length > 0;
  }
  var STYLES = [['bars', 'Barras', paintBars], ['waves', 'Ondas', paintWaves], ['circle', 'Círculo', paintCircle], ['pulse', 'Pulso', paintPulse]];
  var RANDOM_MS = 90000;  // En «Aleatorio», otro estilo con cada emisora y cada minuto y medio
  function styleWanted() {
    var saved = tdt.readStore(STYLE_KEY);
    return saved === 'random' || STYLES.some(function (s) { return s[0] === saved; }) ? saved : 'bars';
  }
  // El estilo que se pinta: el elegido o, en «Aleatorio», uno distinto del de antes
  function pickStyle(time) {
    var wanted = styleWanted();
    if (wanted !== 'random') { viz.style = wanted; return; }
    var others = STYLES.filter(function (s) { return s[0] !== viz.style; });
    viz.style = others[Math.floor(Math.random() * others.length)][0];
    viz.picked = time || 0;
  }
  function paintViz(c, w, hgt, n, dpr, time, playing) {
    c.clearRect(0, 0, w, hgt);
    var painter = STYLES.filter(function (s) { return s[0] === viz.style; })[0] || STYLES[0];
    var busy = painter[2](c, w, hgt, n, dpr, time, playing);
    c.globalAlpha = 1;
    c.globalCompositeOperation = 'source-over';
    return !!busy;
  }

  (window.tdtPlugins = window.tdtPlugins || []).push({
    id: 'viz',
    name: 'Efectos de la radio',
    note: 'Luces que se mueven con lo que suena (barras, ondas, círculo o pulso, o uno al azar) y pantalla completa para la emisora.',
    options: [{
      id: 'on',
      title: 'Efectos con el sonido',
      note: 'En vez de solo la barra de audio, unas barras de luces que se mueven con lo que suena, también en la ventana pequeña. Si la emisora no deja analizar su sonido, se simulan. Gasta algo más de batería. Se recuerda en este navegador.',
      get: function () { return vizWanted(); },
      set: setViz,
    }, {
      id: 'style',
      type: 'select',
      title: 'Estilo',
      note: 'En «Aleatorio», cambia con cada emisora y cada minuto y medio.',
      choices: function () {
        return STYLES.map(function (s) { return [s[0], s[1]]; }).concat([['random', 'Aleatorio']]);
      },
      get: function () { return styleWanted(); },
      set: function (value) {
        tdt.writeStore(STYLE_KEY, value);
        pickStyle(0);
        viz.rings = [];
        if (viz.canvas) kickViz();  // Se ve ya, también en pausa
        var name = STYLES.concat([['random', 'Aleatorio']]).filter(function (s) { return s[0] === value; })[0];
        tdt.toast(tdt.tr('Efectos: {name}', { name: tdt.tr(name ? name[1] : value) }));
      },
    }],
    init: function (api) {
      tdt = api;
      ['fullscreenchange', 'webkitfullscreenchange'].forEach(function (type) { document.addEventListener(type, wakeFullscreen); });
      ['pointerdown', 'pointermove', 'keydown', 'play'].forEach(function (type) {
        document.addEventListener(type, function () { if (fullscreenElement()) wakeFullscreen(); }, true);
      });
      return {
        // Con efectos, la radio en MP3/AAC va a través de Kodi o de la app (misma web): así se analiza el sonido
        wantsAudio: function () { return vizWanted(); },
        // Empieza una emisora (real: su sonido llega a la página y se puede analizar)
        audio: startViz,
        stop: function (stage) {
          if (stage) stage.classList.remove('viz');
          stopViz();
        },
        // Al desinstalarlo (app.js vuelve a poner la emisora, sin efectos)
        removed: function () {
          var box = viz.box;
          stopViz();
          if (box && box.parentNode) box.parentNode.removeChild(box);
        },
      };
    },
  });
})();
