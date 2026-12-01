/* Complemento de TDT Online: Ketepares.
 *
 * El programador de apagado Ketepares (https://jairamrb.com/ketepares/), dentro de TDT Online: a la
 * hora que elijas cierra la app (en Android) o para lo que suena (la web, Kodi). Solo una vez o los días
 * de la semana marcados, con una cuenta atrás que se puede cancelar o posponer, como el original. Con sus
 * colores y su icono (ketepares.png).
 *
 * Lleva su propio reloj: mira la hora cada pocos segundos, mientras la página esté en marcha (en la app,
 * también con la radio sonando de fondo). Si la hora pasó con el móvil dormido o la app cerrada, no actúa
 * tarde: con «Solo una vez» se apaga y con «Repetir», espera al siguiente día marcado.
 * Mismo estilo que app.js: sin módulos ni sintaxis reciente.
 */
(function () {
  'use strict';

  var KEY = 'tdtonline:ketepares';
  var SITE = 'https://jairamrb.com/ketepares/';
  var ICON = 'static/plugins/ketepares.png';
  var LATE_MS = 2 * 60 * 1000;  // Pasado esto desde la hora, ya no se actúa
  var SNOOZE_MIN = 10;
  var ORDER = [1, 2, 3, 4, 5, 6, 0];  // Lunes primero (getDay: 0 es domingo)
  var tdt = null;
  var alert = null;  // La cuenta atrás en pantalla: { el, timer, left }

  function bridge() { return tdt.HOST === 'app' && window.TDTAndroid && window.TDTAndroid.closeApp ? window.TDTAndroid : null; }
  function canClose() { return !!bridge(); }
  function pad(n) { return (n < 10 ? '0' : '') + n; }
  function hhmm(date) { return pad(date.getHours()) + ':' + pad(date.getMinutes()); }

  function load() {
    var cfg = null;
    try { cfg = JSON.parse(tdt.readStore(KEY) || 'null'); } catch (e) { /* Valor antiguo */ }
    if (!cfg || typeof cfg !== 'object') cfg = {};
    if (!/^\d\d:\d\d$/.test(cfg.time || '')) cfg.time = hhmm(new Date(Date.now() + 3600000));  // Como el original: dentro de una hora
    if (!(cfg.days instanceof Array) || cfg.days.length !== 7) cfg.days = [true, true, true, true, true, true, true];
    if (!cfg.days.some(Boolean)) cfg.days[new Date().getDay()] = true;
    if (cfg.action !== 'close' && cfg.action !== 'stop') cfg.action = canClose() ? 'close' : 'stop';
    if (cfg.action === 'close' && !canClose()) cfg.action = 'stop';
    if ([0, 10, 15, 30, 60].indexOf(cfg.countdown) < 0) cfg.countdown = 15;
    cfg.on = !!cfg.on;
    cfg.repeat = !!cfg.repeat;
    cfg.due = Number(cfg.due) || 0;
    return cfg;
  }
  function save(cfg) { tdt.writeStore(KEY, JSON.stringify(cfg)); }

  // La próxima vez que toca, después de «from»: a su hora, hoy o en los días siguientes (con «Repetir», solo los marcados)
  function nextDue(cfg, from) {
    var parts = cfg.time.split(':');
    for (var i = 0; i <= 7; i++) {
      var d = new Date(from);
      d.setDate(d.getDate() + i);
      d.setHours(Number(parts[0]), Number(parts[1]), 0, 0);
      if (d.getTime() > from && (!cfg.repeat || cfg.days[d.getDay()])) return d.getTime();
    }
    return 0;
  }
  function arm(cfg) {
    cfg.due = cfg.on ? nextDue(cfg, Date.now()) : 0;
    save(cfg);
    return cfg;
  }

  function actionText(cfg) { return cfg.action === 'close' ? 'Cerrar la app' : 'Parar lo que suena'; }
  function dayName(date, form) {
    try { return date.toLocaleDateString(document.documentElement.lang || 'es', { weekday: form || 'long' }); } catch (e) { return ''; }
  }
  // «hoy a las 23:00 (dentro de 1 h 20 min)»
  function whenText(due) {
    var tr = tdt.tr;
    var date = new Date(due);
    var today = new Date();
    var tomorrow = new Date();
    tomorrow.setDate(tomorrow.getDate() + 1);
    var day = date.toDateString() === today.toDateString() ? tr('hoy') : date.toDateString() === tomorrow.toDateString() ? tr('mañana') :
      tr('el {day}', { day: dayName(date) });
    var mins = Math.max(1, Math.round((due - Date.now()) / 60000));
    var left = mins < 60 ? tr('{m} min', { m: mins }) : tr('{h} h {m} min', { h: Math.floor(mins / 60), m: mins % 60 });
    return tr('{day} a las {time} (dentro de {left})', { day: day, time: hhmm(date), left: left });
  }
  function statusText(cfg) {
    var tr = tdt.tr;
    if (!cfg.on || !cfg.due) return tr('Sin programar.');
    return tr(cfg.action === 'close' ? 'La app se cerrará {when}.' : 'Se parará lo que suena {when}.', { when: whenText(cfg.due) });
  }

  // El panel de la tarjeta (en Ajustes > Complementos)
  function render() {
    var tr = tdt.tr, h = tdt.h;
    var cfg = load();
    var days = ORDER.map(function (d) {
      var date = new Date(2024, 0, d === 0 ? 7 : d);  // El 1 de enero de 2024 fue lunes
      return '<button type="button" class="ktp-day" data-ktp-day="' + d + '" aria-pressed="' + !!cfg.days[d] + '" title="' + h(dayName(date)) + '"' +
        (cfg.repeat ? '' : ' disabled') + '>' + h(dayName(date, 'narrow')) + '</button>';
    }).join('');
    return '<div class="ktp" data-ktp-panel>' +
      (canClose() ? '<label class="ktp-field">' + tr('Qué hacer') + '<select data-ktp="action">' +
        [['close', 'Cerrar la app'], ['stop', 'Parar lo que suena']].map(function (a) {
          return '<option value="' + a[0] + '"' + (a[0] === cfg.action ? ' selected' : '') + '>' + h(tr(a[1])) + '</option>';
        }).join('') + '</select></label>' : '') +
      '<div class="ktp-time"><label class="ktp-field">' + tr('Hora') + '<input type="time" data-ktp="time" value="' + h(cfg.time) + '" required></label>' +
      '<span class="ktp-quick" role="group" aria-label="' + h(tr('Dentro de')) + '">' + [[15, '+15 min'], [30, '+30 min'], [60, '+1 h'], [120, '+2 h']].map(function (q) {
        return '<button type="button" data-ktp-in="' + q[0] + '">' + q[1] + '</button>';
      }).join('') + '</span></div>' +
      '<div class="ktp-when" role="group" aria-label="' + h(tr('Cuándo')) + '">' +
      '<button type="button" data-ktp-when="once" aria-pressed="' + !cfg.repeat + '">' + tr('Solo una vez') + '</button>' +
      '<button type="button" data-ktp-when="repeat" aria-pressed="' + cfg.repeat + '">' + tr('Repetir') + '</button></div>' +
      '<div class="ktp-days' + (cfg.repeat ? '' : ' off') + '" role="group" aria-label="' + h(tr('Días de la semana')) + '">' + days + '</div>' +
      '<label class="ktp-field">' + tr('Aviso antes') + '<select data-ktp="countdown">' +
        [[0, 'Sin aviso'], [10, '10 s'], [15, '15 s'], [30, '30 s'], [60, '1 min']].map(function (c) {
          return '<option value="' + c[0] + '"' + (c[0] === cfg.countdown ? ' selected' : '') + '>' + h(tr(c[1])) + '</option>';
        }).join('') + '</select></label>' +
      '<p class="ktp-next' + (cfg.on ? ' on' : '') + '" data-ktp-next>' + h(statusText(cfg)) + '</p></div>';
  }
  function footer() {
    var tr = tdt.tr;
    return '<p class="ktp-brand"><a href="' + SITE + '" target="_blank" rel="noopener"><img src="' + ICON + '" alt="" width="20" height="20">' +
      tr('Ketepares, también para Windows, Linux, macOS y Kodi') + '</a></p>';
  }
  function refresh() {
    var panel = document.querySelector('[data-ktp-panel]');
    if (!panel) return;
    var holder = document.createElement('div');
    holder.innerHTML = render();
    panel.parentNode.replaceChild(holder.firstChild, panel);
  }
  function refreshNext() {
    var line = document.querySelector('[data-ktp-next]');
    if (!line) return;
    var cfg = load();
    line.textContent = statusText(cfg);
    line.classList.toggle('on', cfg.on);
  }
  function confirmToast(cfg) {
    if (cfg.on && cfg.due) tdt.toast('Ketepares: ' + statusText(cfg));
  }

  function setOn(on) {
    var cfg = load();
    cfg.on = !!on;
    arm(cfg);
    refreshNext();
    tdt.toast(on ? 'Ketepares: ' + statusText(cfg) : tdt.tr('Ketepares: sin programar'));
  }
  function change(cfg) {
    if (cfg.on) arm(cfg); else save(cfg);
    refresh();
    confirmToast(cfg);
  }

  // A su hora: la cuenta atrás (si la hay) y luego la acción
  function check() {
    if (alert || !tdt.installed('ketepares')) return;
    var cfg = load();
    if (!cfg.on || !cfg.due || Date.now() < cfg.due) return;
    if (Date.now() - cfg.due > LATE_MS) {  // Pasó sin que la app estuviera despierta: no se actúa tarde
      cfg.on = cfg.repeat;
      arm(cfg);
      refreshNext();
      return;
    }
    if (cfg.countdown) countdown(cfg); else act();
  }
  function countdown(cfg) {
    var tr = tdt.tr, h = tdt.h;
    var el = document.createElement('div');
    el.className = 'ktp-alert';
    el.setAttribute('role', 'alertdialog');
    el.setAttribute('aria-live', 'assertive');
    el.innerHTML = '<div class="ktp-alert-head"><img src="' + ICON + '" alt="" width="40" height="40"><span><b>Ketepares</b>' +
      '<small>' + h(tr(actionText(cfg))) + '</small></span><span class="ktp-count" data-ktp-count>' + cfg.countdown + '</span></div>' +
      '<div class="ktp-alert-btns"><button type="button" class="ktp-btn" data-ktp-snooze>' + tr('Posponer {m} min', { m: SNOOZE_MIN }) + '</button>' +
      '<button type="button" class="ktp-btn primary" data-ktp-cancel>' + tr('Cancelar') + '</button></div>';
    document.body.appendChild(el);
    alert = { el: el, left: cfg.countdown };
    alert.timer = setInterval(function () {
      alert.left--;
      var count = el.querySelector('[data-ktp-count]');
      if (count) count.textContent = String(Math.max(0, alert.left));
      if (alert.left <= 0) { closeAlert(); act(); }
    }, 1000);
  }
  function closeAlert() {
    if (!alert) return;
    clearInterval(alert.timer);
    if (alert.el.parentNode) alert.el.parentNode.removeChild(alert.el);
    alert = null;
  }
  function cancel() {
    closeAlert();
    var cfg = load();
    cfg.on = cfg.repeat;  // «Solo una vez»: se apaga; «Repetir»: al siguiente día marcado
    arm(cfg);
    refreshNext();
    tdt.toast(cfg.on ? 'Ketepares: ' + statusText(cfg) : tdt.tr('Ketepares: cancelado'));
  }
  function snooze() {
    closeAlert();
    var cfg = load();
    cfg.due = Date.now() + SNOOZE_MIN * 60000;
    save(cfg);
    refreshNext();
    tdt.toast(tdt.tr('Ketepares: pospuesto {m} min', { m: SNOOZE_MIN }));
  }
  function act() {
    var cfg = load();
    cfg.on = cfg.repeat;
    cfg.due = cfg.on ? nextDue(cfg, Date.now() + 60000) : 0;
    save(cfg);
    var app = cfg.action === 'close' && bridge();
    if (app) {
      try { app.closeApp(); return; } catch (e) { /* Sin puente: se para y ya */ }
    }
    tdt.stopAll();
    tdt.toast(tdt.tr('Ketepares: parado'));
    refreshNext();
  }

  (window.tdtPlugins = window.tdtPlugins || []).push({
    id: 'ketepares',
    name: 'Ketepares',
    icon: ICON,
    cardClass: 'ktp-card',
    note: 'El programador de apagado Ketepares: a la hora que elijas, una vez o los días de la semana que marques, con un aviso para cancelarlo o posponerlo.',
    options: [{
      id: 'on',
      title: 'Programar',
      note: 'A su hora cierra la app o para lo que suena. Si a esa hora la app no está abierta, no hace nada.',
      get: function () { return load().on; },
      set: setOn,
    }],
    render: render,
    footer: footer,
    init: function (api) {
      tdt = api;
      document.addEventListener('change', function (event) {
        var t = event.target;
        var field = t.getAttribute && t.getAttribute('data-ktp');
        if (!field) return;
        var cfg = load();
        if (field === 'time') {
          if (!/^\d\d:\d\d/.test(t.value)) return;
          cfg.time = t.value.slice(0, 5);
        } else if (field === 'action') {
          cfg.action = t.value === 'close' && canClose() ? 'close' : 'stop';
        } else if (field === 'countdown') {
          cfg.countdown = Number(t.value) || 0;
        }
        change(cfg);
      });
      document.addEventListener('click', function (event) {
        var t = event.target.closest ? event.target : null;
        if (!t) return;
        var el;
        if ((el = t.closest('[data-ktp-in]'))) {
          // «Dentro de…»: una vez, a esa hora exacta, y ya programado
          var cfg = load();
          var due = Date.now() + Number(el.getAttribute('data-ktp-in')) * 60000;
          cfg.time = hhmm(new Date(due));
          cfg.repeat = false;
          cfg.on = true;
          cfg.due = due;
          save(cfg);
          tdt.refreshSettings();  // También el interruptor y el estado de la tarjeta
          confirmToast(cfg);
        } else if ((el = t.closest('[data-ktp-when]'))) {
          var c = load();
          c.repeat = el.getAttribute('data-ktp-when') === 'repeat';
          change(c);
        } else if ((el = t.closest('[data-ktp-day]'))) {
          var d = load();
          var day = Number(el.getAttribute('data-ktp-day'));
          if (d.days[day] && d.days.filter(Boolean).length === 1) {  // Como el original: nunca se queda sin días
            tdt.toast(tdt.tr('Tiene que quedar al menos un día marcado.'));
            return;
          }
          d.days[day] = !d.days[day];
          change(d);
        } else if (t.closest('[data-ktp-cancel]')) {
          cancel();
        } else if (t.closest('[data-ktp-snooze]')) {
          snooze();
        }
      });
      // Al abrir: lo que pasó con la app cerrada no cuenta (check), y luego cada pocos segundos
      setTimeout(check, 1500);
      setInterval(function () { check(); refreshNext(); }, 5000);
      document.addEventListener('visibilitychange', function () { if (!document.hidden) check(); });
      return {
        // Al desinstalarlo: nada programado y sin cuenta atrás
        removed: function () {
          closeAlert();
          var cfg = load();
          cfg.on = false;
          cfg.due = 0;
          save(cfg);
        },
      };
    },
  });
})();
