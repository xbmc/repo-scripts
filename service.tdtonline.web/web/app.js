/* TDT Online: lista de canales, guía, favoritos y reproductor.
 *
 * Script clásico, sin módulos ni sintaxis reciente (?. ??), para que funcione en
 * navegadores de pantallas y teles con versiones antiguas de Chromium (Echo Show, Silk…).
 */
(function () {
  'use strict';

  // Textos en el idioma del navegador (i18n.js): tr('texto en español', {variables}). Sin i18n.js, en español
  var tr = window.tdtT || function (text, vars) {
    return String(text).replace(/\{(\w+)\}/g, function (m, k) { return vars && k in vars ? vars[k] : m; });
  };
  var srv = window.tdtServer || function (text) { return text; };  // Lo que llega del servidor (notas, errores…)
  var gname = window.tdtGroup || function (name) { return name; };  // Nombre de un grupo o un género
  // Dónde corre la web: «web» (sola en el navegador, con local.js), «kodi» (el add-on) o «app» (la app de
  // Android). El add-on y la app lo cambian al copiar la web (scripts/sync_web.py de cada uno)
  var HOST = 'kodi';
  var IN_KODI = HOST === 'kodi';
  var IN_WEB = HOST === 'web';
  // Las rutas api/… las responde el servidor (Kodi, la app) o, en la web, local.js en el propio navegador
  function request(path, options) {
    return window.tdtLocalApi ? window.tdtLocalApi(path, options || {}) : fetch(path, options);
  }

  var ENGINE_KEY = 'tdtonline:engine';
  var FILTER_KEY = 'tdtonline:filter';
  var COLLAPSED_KEY = 'tdtonline:collapsed';
  var VIEW_KEY = 'tdtonline:view';
  var NEW_KEY = 'tdtonline:new';  // Secciones (tv, radio) con una lista nueva que aún no se ha visto
  var ENGINES = [
    ['auto', 'Automático'],
    ['hlsjs', 'hls.js'],
    ['native', 'Nativo del navegador'],
    ['kodi', IN_KODI ? 'A través de Kodi' : 'A través de la app'],
  ];
  if (IN_WEB) ENGINES = ENGINES.filter(function (e) { return e[0] !== 'kodi'; });  // Sin servidor no hay reenvío
  var WATCHDOG_MS = 25000; // Sin imagen en este tiempo se prueba la siguiente opción
  // Cortes con el canal ya en marcha (un túnel, pasar de wifi a datos): se vuelve a conectar sola, esperando
  // 1 s, 2 s, 3 s… (como mucho RECONNECT_MAX_S) mientras siga abierto. Parado tanto tiempo sin avanzar = corte
  var RECONNECT_MAX_S = 10;
  var STALL_MS = 15000;
  var NOW_REFRESH_MS = 5 * 60 * 1000;

  // groups, channels y byId son los de la sección activa (TV o Radio): todo lo demás vale para las dos
  var state = {
    groups: [], channels: [], byId: {}, favs: [], now: {}, status: {}, site: 'TDT Online', source: '',
    filter: readStore(FILTER_KEY) || 'all', view: readStore(VIEW_KEY) === 'logos' ? 'logos' : 'list', query: '', ordering: false, etag: '',
    collapsed: readCollapsed(), groupPrefs: {}, credits: [], groupsDirty: false, sectionLists: {},
    mode: 'tv', data: { tv: null, radio: null }, homeScroll: { tv: 0, radio: 0 }, listHash: { tv: '#/', radio: '#/radio' },
  };
  var app = document.getElementById('app');
  // channel: el de la página que se ve (null en la lista); mode: TV o Radio de lo que suena; mini: la ventana
  // pequeña (la pone el complemento de ventanas flotantes, plugins/float.js)
  var player = { token: 0, hls: null, timer: 0, channel: null, srcIndex: 0, mode: 'tv', info: '', mini: null, left: false };

  // Utilidades
  function readCollapsed() {
    try {
      var list = JSON.parse(localStorage.getItem(COLLAPSED_KEY) || '[]');
      return Array.isArray(list) ? list.filter(function (k) { return typeof k === 'string'; }) : [];
    } catch (e) { return []; }
  }
  function readStore(key) {
    try { return localStorage.getItem(key); } catch (e) { return null; }
  }
  function writeStore(key, value) {
    try { localStorage.setItem(key, value); } catch (e) { /* Sin almacenamiento no se recuerda */ }
  }
  // Preferencias que se guardan en Kodi para todos los navegadores. La copia local solo sirve
  // para pintar la página al momento mientras llegan las de Kodi
  var prefTimers = {};
  var prefSent = {};  // Lo último que tiene Kodi: no se manda lo que no ha cambiado
  function savePref(key, value, delay) {
    var json = JSON.stringify(value);
    if (prefSent[key] === json) return;
    prefSent[key] = json;
    clearTimeout(prefTimers[key]);
    prefTimers[key] = setTimeout(function () {
      var body = {};
      body[key] = value;
      api('api/prefs', body).catch(function () { toast(tr(IN_KODI ? 'No se ha podido guardar la preferencia en Kodi' : 'No se ha podido guardar la preferencia')); });
    }, delay || 0);
  }
  // El grupo elegido se guarda por nombre («g:Andalucía»): su posición cambia al activar o quitar listas
  function setFilter(value) {
    state.filter = value;
    var group = value !== 'all' && value !== 'fav' ? state.groups[Number(value)] : null;
    var stored = group ? 'g:' + group.n : value;
    writeStore(filterKey(state.mode), stored);
    savePref(state.mode === 'radio' ? 'filter_radio' : 'filter_tv', stored);
  }
  function resolveFilter(value) {
    if (value === 'all' || value === 'fav') return value;
    var index = -1;
    if (String(value).indexOf('g:') === 0) {
      var name = String(value).slice(2);
      state.groups.some(function (g, i) { if (g.n === name) { index = i; return true; } return false; });
    } else if (state.groups[Number(value)]) {
      index = Number(value);
    }
    return index >= 0 && groupVisible(index) ? String(index) : 'all';
  }
  // Vista de la lista: «list» (tarjetas con la guía) o «logos» (mosaico de logos), igual en TV y Radio
  function setView(value) {
    state.view = value;
    writeStore(VIEW_KEY, value);
    savePref('view', value);
  }
  function setEngine(value) {
    writeStore(ENGINE_KEY, value);
    savePref('engine', value);
  }
  function applyPrefs(prefs) {
    prefs = prefs || {};
    Object.keys(prefs).forEach(function (key) { prefSent[key] = JSON.stringify(prefs[key]); });
    if (Array.isArray(prefs.collapsed)) {
      state.collapsed = prefs.collapsed.slice();
      writeStore(COLLAPSED_KEY, JSON.stringify(prefs.collapsed));
    }
    if (prefs.engine) writeStore(ENGINE_KEY, prefs.engine);
    emit('prefs', prefs);  // Las de los complementos (la ventana pequeña)
    if (prefs.filter_tv) writeStore(filterKey('tv'), prefs.filter_tv);
    if (prefs.filter_radio) writeStore(filterKey('radio'), prefs.filter_radio);
    if (prefs.view) { state.view = prefs.view; writeStore(VIEW_KEY, prefs.view); }
    state.filter = readStore(filterKey(state.mode)) || 'all';
  }
  function h(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function pad(n) { return n < 10 ? '0' + n : String(n); }
  function hhmm(seconds) {
    var d = new Date(seconds * 1000);
    return pad(d.getHours()) + ':' + pad(d.getMinutes());
  }
  function nowSeconds() { return Date.now() / 1000; }
  function dayLabel(seconds) {
    var d = new Date(seconds * 1000);
    var today = new Date();
    today.setHours(0, 0, 0, 0);
    var diff = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()) - today) / 86400000);
    if (diff === 0) return tr('Hoy');
    if (diff === 1) return tr('Mañana');
    if (diff === -1) return tr('Ayer');
    var days = ['Domingo', 'Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado'];
    return tr(days[d.getDay()]) + ' ' + d.getDate();
  }
  function ago(seconds) {
    if (!seconds) return tr('nunca');
    var minutes = Math.round((nowSeconds() - seconds) / 60);
    if (minutes < 1) return tr('ahora mismo');
    if (minutes < 60) return tr('hace {n} min', { n: minutes });
    var hours = Math.round(minutes / 60);
    return hours < 48 ? tr('hace {n} h', { n: hours }) : tr('hace {n} días', { n: Math.round(hours / 24) });
  }
  function norm(text) {
    return String(text || '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');
  }
  var toastTimer = 0;
  function toast(message, ms) {
    var el = document.getElementById('toast');
    el.textContent = message;
    el.className = 'toast show';
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.className = 'toast'; }, ms || 3500);
  }
  function api(path, body) {
    var options = { credentials: 'same-origin', headers: {} };
    if (body !== undefined) {
      options.method = 'POST';
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body);
    }
    return request(path, options).then(function (response) {
      if (!response.ok) {
        return response.text().then(function (text) { throw new Error(text || ('Error ' + response.status)); });
      }
      return response.json();
    });
  }
  var STAR = '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.5l2.9 6.1 6.6.8-4.9 4.6 1.3 6.6L12 17.3l-5.9 3.3 1.3-6.6-4.9-4.6 6.6-.8z"/></svg>';
  var TV = '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h18a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1zm1 2v9h16V8zm4 13h8v1.5H8zM8.7 2.3 12 5.1l3.3-2.8 1 1.1L13.6 5.8h-3.2L7.7 3.4z"/></svg>';
  var WEB = '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M14 3h7v7h-2V6.4l-8.3 8.3-1.4-1.4L17.6 5H14zM5 5h6v2H5v12h12v-6h2v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z"/></svg>';

  // Secciones
  function isRadio() { return state.mode === 'radio'; }
  // En el add-on, «TDT Online para Kodi» (como debajo del logo)
  function siteTitle() { return (state.site || 'TDT Online') + (IN_KODI ? ' ' + tr('para Kodi') : ''); }
  function homeHash() { return isRadio() ? '#/radio' : '#/'; }
  function channelHash(id, mode) { return ((mode || state.mode) === 'radio' ? '#/radio/' : '#/canal/') + encodeURIComponent(id); }
  function filterKey(mode) { return mode === 'radio' ? FILTER_KEY + ':radio' : FILTER_KEY; }
  // Los nombres de grupo se repiten entre TV y Radio («Andalucía», «Musicales»…): la radio lleva prefijo
  function prefKey(name) { return (isRadio() ? 'radio:' : '') + name; }
  function setMode(mode) {
    var changed = mode !== state.mode;
    if (changed) {
      state.mode = mode;
      state.filter = readStore(filterKey(mode)) || 'all';
      state.query = '';
      state.ordering = false;
      var search = document.getElementById('q');
      search.value = '';
      search.placeholder = tr(mode === 'radio' ? 'Buscar emisora o programa' : 'Buscar canal o programa');
      search.setAttribute('aria-label', search.placeholder);
    }
    var tabs = document.querySelectorAll('[data-mode]');
    for (var i = 0; i < tabs.length; i++) tabs[i].classList.toggle('on', tabs[i].getAttribute('data-mode') === mode);
    clearNew(mode);
    var ready = state.data[mode] ? Promise.resolve(state.data[mode]) : loadSection(mode);
    return ready.then(function (data) {
      state.groups = data.groups;
      state.channels = data.channels;
      state.byId = data.byId;
      if (changed || String(state.filter).indexOf('g:') === 0) state.filter = resolveFilter(state.filter);
      else if (state.filter !== 'all' && state.filter !== 'fav' && !groupVisible(Number(state.filter))) state.filter = 'all';
    });
  }
  // Lista nueva en la otra sección (TV o Radio): un punto en su botón hasta que se entra en ella.
  // Si en la que se está no hay nada, se pasa directamente a la nueva
  var switchTo = null;
  function newMarks() {
    var marks = null;
    try { marks = JSON.parse(readStore(NEW_KEY) || 'null'); } catch (e) { /* Valor antiguo */ }
    return marks && typeof marks === 'object' ? marks : {};
  }
  function markNew(section, canSwitch) {
    section = section === 'radio' ? 'radio' : 'tv';
    if (section === state.mode) return;
    if (canSwitch && !(state.channels || []).length) switchTo = section;
    var marks = newMarks();
    marks[section] = 1;
    writeStore(NEW_KEY, JSON.stringify(marks));
    paintNew();
  }
  function clearNew(section) {
    var marks = newMarks();
    if (marks[section]) {
      delete marks[section];
      writeStore(NEW_KEY, JSON.stringify(marks));
    }
    paintNew();
  }
  function paintNew() {
    var marks = newMarks();
    var tabs = document.querySelectorAll('[data-mode]');
    for (var i = 0; i < tabs.length; i++) {
      var on = !!marks[tabs[i].getAttribute('data-mode')];
      tabs[i].classList.toggle('new', on);
      if (on) tabs[i].title = tr('Hay una lista nueva');
      else tabs[i].removeAttribute('title');
    }
  }
  function loadSection(mode) {
    if (mode === 'radio') showLoading(tr('Cargando emisoras…'));
    return request(mode === 'radio' ? 'api/radio' : 'api/channels', { credentials: 'same-origin' }).then(function (response) {
      if (response.status === 503) return response.text().then(function (text) { throw new Error(srv(text)); });
      if (!response.ok) throw new Error('Error ' + response.status);
      return response.json();
    }).then(function (data) {
      var section = { raw: data, groups: data.groups || [], channels: data.channels || [], byId: {} };
      section.channels.forEach(function (c) { section.byId[c.id] = c; });
      state.data[mode] = section;
      return section;
    });
  }

  // Guía. Un canal que sale en varias listas trae el id de guía de cada una (epg y epgs): vale el primero que
  // tenga programación (la de una lista puede no traer ese canal aunque la otra sí)
  function epgKey(channel) {
    var keys = [channel.epg].concat(channel.epgs || []).filter(Boolean);
    for (var i = 0; i < keys.length; i++) if (state.now[keys[i]]) return keys[i];
    return keys[0] || '';
  }
  function current(channel) {
    var key = epgKey(channel);
    var events = key && state.now[key];
    if (!events) return null;
    var t = nowSeconds();
    for (var i = 0; i < events.length; i++) {
      if (events[i][0] <= t && t < events[i][1]) return { event: events[i], next: events[i + 1] };
    }
    return null;
  }
  function loadNow() {
    return api('api/now').then(function (data) {
      checkVersion(data.version);
      state.now = data.items || {};
      refreshNowLines();
    }).catch(function () { /* Sin guía la lista sigue funcionando */ });
  }
  function refreshNowLines() {
    var cards = app.querySelectorAll('[data-ch]');
    for (var i = 0; i < cards.length; i++) {
      var channel = state.byId[cards[i].getAttribute('data-ch')];
      if (!channel) continue;
      var info = current(channel);
      var line = cards[i].querySelector('.card-now');
      var bar = cards[i].querySelector('.bar i');
      if (line) line.textContent = info ? info.event[2] : '';
      var link = cards[i].querySelector('a');
      if (link) link.title = cardTitle(channel, info);
      if (bar) bar.style.width = info ? progress(info.event) + '%' : '0';
    }
    if (player.channel) renderNowBox(player.channel);
    emit('nowTick');  // La ventana pequeña
  }
  function progress(event) {
    return Math.max(0, Math.min(100, (nowSeconds() - event[0]) / (event[1] - event[0]) * 100)).toFixed(1);
  }

  // Lista de canales
  // Grupos que se ven: lo que eligió el usuario en Ajustes o, si no, lo que trae la lista por defecto
  function groupVisible(index) {
    var g = state.groups[index];
    if (!g) return false;
    var pref = state.groupPrefs[prefKey(g.n)];
    return typeof pref === 'boolean' ? pref : g.d !== 0;
  }
  // Favoritos (siempre, aunque su grupo esté oculto) y después los canales de los grupos visibles
  function ordered(everything) {
    var favs = state.favs.map(function (id) { return state.byId[id]; }).filter(Boolean);
    var rest = state.channels.filter(function (c) { return state.favs.indexOf(c.id) < 0 && (everything || groupVisible(c.g)); });
    return favs.concat(rest);
  }
  function visibleList() {
    if (state.query) {  // El buscador mira también en los grupos ocultos
      var q = norm(state.query);
      return ordered(true).filter(function (c) {
        var info = current(c);
        return norm(c.n).indexOf(q) >= 0 || (info && norm(info.event[2]).indexOf(q) >= 0);
      });
    }
    if (state.filter === 'fav') return ordered().filter(function (c) { return state.favs.indexOf(c.id) >= 0; });
    if (state.filter !== 'all') {
      var g = Number(state.filter);
      return ordered().filter(function (c) { return c.g === g; });
    }
    return ordered();
  }
  function initials(name) {
    return h(name.replace(/[^\wÀ-ÿ ]/g, '').split(' ').filter(Boolean).slice(0, 2).map(function (w) { return w[0]; }).join('').toUpperCase() || '?');
  }
  function logoTile(channel) {
    var url = channel.logo || '';
    if (!url) return '<span class="logo-tile"><span class="initials">' + initials(channel.n) + '</span></span>';
    // En Kodi y en la app, el logo pasa por el servidor (api/logo): lo guarda en disco y, al ser de la misma
    // dirección que la página, se pueden mirar sus colores. En la web se pide con CORS para lo mismo, salvo en
    // los servidores que no lo permiten
    var proxied = !IN_WEB && /^https?:\/\//i.test(url);
    var src = proxied ? 'api/logo?u=' + encodeURIComponent(url) : url;
    var cors = !proxied && !noCorsHost(url) ? ' crossorigin="anonymous"' : '';
    // Fondo ya decidido para este logo (logoTone): sale bien desde el principio, sin volver a mirarlo
    return '<span class="logo-tile' + (logoTone(url) === 1 ? ' dark' : '') + '"><img src="' + h(src) + '" alt="" loading="lazy"' + cors +
      ' referrerpolicy="no-referrer" data-logo="' + h(url) + '" data-initials="' + initials(channel.n) + '"></span>';
  }
  // Cada lista con su color: la misma etiqueta en las tarjetas y en Ajustes > Listas de canales
  // Las conocidas tienen su color en style.css; las propias, uno sacado de su nombre
  var KNOWN_TAGS = ['free-tv', 'pluto-tv', 'samsung-tv-', 'plex', 'iptv-org'];
  // Tonos bien separados, en un orden en que los seguidos se distinguen mucho: las listas propias toman
  // uno cada una, por su orden (así no se repiten ni se parecen); a partir de la 13.ª, el ángulo áureo
  var TAG_HUES = [205, 25, 135, 290, 50, 340, 170, 250, 95, 0, 315, 70];
  function tagHue(label) {
    var own = state.status.own || [];
    var index = -1;
    for (var n = 0; n < own.length && index < 0; n++) if (own[n].name === label || ownName(own[n].name) === label) index = n;
    if (index >= 0) return index < TAG_HUES.length ? TAG_HUES[index] : Math.round((TAG_HUES[index % TAG_HUES.length] + index * 137.508) % 360);
    var hue = 0;  // De una lista que no es propia (colecciones de Kodi): sacado de su nombre
    for (var i = 0; i < label.length; i++) hue = (hue * 31 + label.charCodeAt(i)) % 360;
    return hue;
  }
  function listTag(label) {
    var slug = label.toLowerCase().replace(/[^a-z0-9]+/g, '-');
    var style = '';
    var own = (state.status.own || []).some(function (x) { return x.name === label || ownName(x.name) === label; });
    if (own || KNOWN_TAGS.indexOf(slug) < 0) {
      var hue = tagHue(label);
      style = ' style="background:hsl(' + hue + ',50%,26%);color:hsl(' + hue + ',90%,86%)"';
      slug = own ? 'own' : slug;  // Una lista propia que se llama como una conocida no toma su color fijo
    }
    return '<span class="tag pl pl-' + slug + '"' + style + ' title="' + h(label) + '">' + h(label) + '</span>';
  }
  function kindTag(channel) {
    // Listas de las que sale el canal: una etiqueta por cada una
    if (channel.pl && channel.pl.length) return '<span class="pls">' + [].concat(channel.pl).map(function (x) { return listTag(x); }).join('') + '</span>';
    var kinds = channel.src.map(function (s) { return s.k; });
    if (kinds.indexOf('au') >= 0) return '';  // Radio con audio directo
    if (!kinds.length) return '<span class="tag">Web</span>';
    if (kinds.indexOf('hls') < 0 && kinds.indexOf('yt') >= 0) return '<span class="tag yt">YouTube</span>';
    if (kinds.indexOf('hls') < 0) return '<span class="tag">Web</span>';
    return '';
  }
  // En la vista de logos no cabe lo que se emite: sale al pasar el ratón
  function cardTitle(channel, info) {
    return channel.n + (info ? ' · ' + info.event[2] : '');
  }
  function card(channel, ordering) {
    var fav = state.favs.indexOf(channel.id) >= 0;
    var info = current(channel);
    return '<li class="card" data-ch="' + h(channel.id) + '">' +
      '<a href="' + channelHash(channel.id) + '" title="' + h(cardTitle(channel, info)) + '">' + logoTile(channel) +
      '<span class="card-body"><span class="card-name"><span class="nm">' + h(channel.n) + '</span>' + kindTag(channel) + '</span>' +
      '<span class="card-now">' + h(info ? info.event[2] : '') + '</span>' +
      '<div class="bar"><i style="width:' + (info ? progress(info.event) : 0) + '%"></i></div></span></a>' +
      '<button type="button" class="fav-btn" data-fav="' + h(channel.id) + '" aria-pressed="' + fav + '" aria-label="' + tr('Favorito') + '" title="' + tr(fav ? 'Quitar de favoritos' : 'Añadir a favoritos') + '">' + STAR + '</button>' +
      (ordering ? '<span class="move"><button type="button" data-move="-1" data-id="' + h(channel.id) + '" aria-label="' + tr('Subir') + '">◀</button><button type="button" data-move="1" data-id="' + h(channel.id) + '" aria-label="' + tr('Bajar') + '">▶</button></span>' : '') +
      '</li>';
  }
  var CHEVRON = '<svg class="ico chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M7.4 8.6 12 13.2l4.6-4.6L18 10l-6 6-6-6z"/></svg>';
  // foldKey: en «Todos», cada grupo se pliega tocando su título y se recuerda por nombre
  function section(title, list, extra, className, foldKey) {
    if (!list.length) return '';
    var folded = foldKey && state.collapsed.indexOf(foldKey) >= 0;
    // Plegado: las tarjetas se dibujan al desplegarlo, para que miles de canales no pesen en el Echo Show
    if (foldKey) state.sectionLists[foldKey] = list;
    var heading = foldKey ?
      '<h2><button type="button" class="fold" data-fold="' + h(foldKey) + '" aria-expanded="' + !folded + '">' + CHEVRON + h(title) + '</button></h2>' :
      '<h2>' + h(title) + '</h2>';
    return '<section class="section ' + (className || '') + (folded ? ' folded' : '') + '"><div class="section-head">' + heading + '<span class="count">' + list.length + '</span>' + (extra || '') + '</div>' +
      (folded ? '<ul class="' + gridClass() + '" data-lazy="' + h(foldKey) + '"></ul>' : '<ul class="' + gridClass() + '">' + list.map(function (c) { return card(c, className === 'ordering'); }).join('') + '</ul>') + '</section>';
  }
  function gridClass() { return state.view === 'logos' ? 'grid logos' : 'grid'; }
  var LIST_ICON = '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 5h4v4H3zm6 1h12v2H9zM3 10h4v4H3zm6 1h12v2H9zm-6 4h4v4H3zm6 1h12v2H9z"/></svg>';
  var LOGOS_ICON = '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 3h8v8H3zm10 0h8v8h-8zM3 13h8v8H3zm10 0h8v8h-8z"/></svg>';
  function viewSwitch() {
    function option(value, icon, label) {
      return '<button type="button" data-view="' + value + '" aria-pressed="' + (state.view === value) + '" title="' + label + '">' + icon + '<span>' + label + '</span></button>';
    }
    return '<div class="view-switch" role="group" aria-label="' + tr('Vista') + '">' + option('list', LIST_ICON, tr('Lista')) + option('logos', LOGOS_ICON, tr('Logos')) + '</div>';
  }
  function foldKeys() {
    var keys = [];
    var nodes = app.querySelectorAll('[data-fold]');
    for (var i = 0; i < nodes.length; i++) keys.push(nodes[i].getAttribute('data-fold'));
    return keys;
  }
  function setFolded(key, folded) {
    var index = state.collapsed.indexOf(key);
    if (folded && index < 0) state.collapsed.push(key);
    if (!folded && index >= 0) state.collapsed.splice(index, 1);
    var buttons = app.querySelectorAll('[data-fold]');
    for (var i = 0; i < buttons.length; i++) {
      if (buttons[i].getAttribute('data-fold') !== key) continue;
      buttons[i].setAttribute('aria-expanded', String(!folded));
      var box = buttons[i].closest('.section');
      box.classList.toggle('folded', folded);
      var lazy = box.querySelector('[data-lazy]');
      if (!folded && lazy) {
        lazy.innerHTML = (state.sectionLists[key] || []).map(function (c) { return card(c, false); }).join('');
        lazy.removeAttribute('data-lazy');
      }
    }
  }
  function saveFolded() {
    writeStore(COLLAPSED_KEY, JSON.stringify(state.collapsed));
    savePref('collapsed', state.collapsed, 600);
    var all = document.getElementById('fold-all');
    if (all) {
      var anyOpen = foldKeys().some(function (k) { return state.collapsed.indexOf(k) < 0; });
      all.textContent = tr(anyOpen ? 'Plegar todos' : 'Desplegar todos');
      all.setAttribute('data-fold-all', anyOpen ? 'fold' : 'unfold');
    }
  }
  function chips() {
    var out = '<nav class="chips" aria-label="' + tr('Grupos') + '">';
    out += '<button type="button" class="chip' + (state.filter === 'all' ? ' on' : '') + '" data-filter="all">' + tr('Todos') + '</button>';
    out += '<button type="button" class="chip' + (state.filter === 'fav' ? ' on' : '') + '" data-filter="fav">★ ' + tr('Favoritos') + '</button><span class="chip-sep"></span>';
    var section = 'es';
    state.groups.forEach(function (g, index) {
      if (!groupVisible(index)) return;
      if (g.sec !== section) { section = g.sec; out += '<span class="chip-sep"></span>'; }  // España | temáticos | internacional
      out += '<button type="button" class="chip' + (String(index) === state.filter ? ' on' : '') + '" data-filter="' + index + '">' + h(gname(g.n)) + '</button>';
    });
    return out + '</nav>';
  }
  function hasLists() {
    return (state.status.own || []).some(function (x) { return (x.url || x.file) && x.section && !x.off; }) || (state.status.sources || []).some(function (x) { return x.on; });
  }
  function renderHome() {
    state.sectionLists = {};
    leaveChannel();
    var returning = player.left;  // Se vuelve de un canal: al mismo punto de la lista
    player.left = false;
    state.listHash[state.mode] = location.hash || homeHash();
    document.title = (isRadio() ? 'Radio · ' : '') + siteTitle();
    var html = chips();
    var lists = sectionLists();
    var loading = lists.filter(listLoading);
    if (state.channels.length && loading.length && !state.query) {  // Ya hay canales y falta alguna lista
      html += '<p class="list-banner" role="status"><span class="spinner inline"></span>' +
        tr('Descargando {name}…', { name: h(loading.map(function (x) { return ownName(x.name); }).join(', ')) }) + '</p>';
    }
    if (!state.channels.length && !state.query && loading.length) {
      html += '<div class="loading" role="status"><div class="spinner"></div><p>' + tr('Descargando las listas…') + '</p>' + listStates(lists) + '</div>';
    } else if (!state.channels.length && !state.query && lists.length) {
      // Descargadas, pero no sale nada: lo que ha pasado con cada una
      html += '<div class="empty">' + tr(isRadio() ? 'No hay emisoras que se puedan oír aquí:' : 'No hay canales que se puedan ver aquí:') + listStates(lists) +
        '<button type="button" class="btn primary" data-open-cfg>' + tr('Listas de canales') + '</button></div>';
    } else if (!state.channels.length && !state.query) {
      html += '<p class="empty">' + (hasLists() ? tr(isRadio() ? 'Aún no hay emisoras: la lista se está descargando o no trae ninguna que se pueda oír aquí.' :
        'Aún no hay canales: la lista se está descargando o no trae ninguno que se pueda ver aquí.') :
        tr('No hay ninguna lista de canales.')) + '<br><button type="button" class="btn primary" data-open-cfg>' + tr('Listas de canales') + '</button></p>' +
        (hasLists() ? '' : suggestions());
    } else if (state.query) {
      html += '<div class="list-tools">' + viewSwitch() + '</div>';
      var found = visibleList();
      html += found.length ? section(tr('Resultados'), found) : '<p class="empty">' + tr(isRadio() ? 'Ninguna emisora ni programa coincide con «{q}».' : 'Ningún canal ni programa coincide con «{q}».', { q: h(state.query) }) + '</p>';
    } else if (state.filter === 'fav' || state.filter === 'all') {
      var favs = ordered().filter(function (c) { return state.favs.indexOf(c.id) >= 0; });
      var orderBtn = favs.length > 1 ? '<button type="button" class="link-btn' + (state.ordering ? ' on' : '') + '" data-order>' + tr(state.ordering ? 'Hecho' : 'Ordenar') + '</button>' : '';
      html += '<div class="list-tools">' + viewSwitch() + (state.filter === 'all' ? '<button type="button" class="link-btn" id="fold-all" data-fold-all="fold">' + tr('Plegar todos') + '</button>' : '') + '</div>';
      if (favs.length) {
        html += section(tr('Favoritos'), favs, orderBtn, state.ordering ? 'ordering' : '', state.filter === 'all' && !state.ordering ? prefKey('Favoritos') : '');
      } else if (state.filter === 'fav') {
        html += '<p class="empty">' + tr(isRadio() ? 'Aún no hay favoritos. Pulsa la estrella de una emisora para que salga aquí y al principio de la lista.' :
          'Aún no hay favoritos. Pulsa la estrella de un canal para que salga aquí y al principio de la lista.') + '</p>';
      }
      if (state.filter === 'all') {
        state.groups.forEach(function (g, index) {
          if (!groupVisible(index)) return;
          html += section(gname(g.n), state.channels.filter(function (c) { return c.g === index && state.favs.indexOf(c.id) < 0; }), '', '', prefKey(g.n));
        });
      }
    } else {
      html += '<div class="list-tools">' + viewSwitch() + '</div>';
      var group = state.groups[Number(state.filter)];
      html += group ? section(gname(group.n), visibleList()) : '<p class="empty">' + tr('Grupo no encontrado.') + '</p>';
    }
    app.innerHTML = html;
    saveFolded();
    var on = app.querySelector('.chip.on');
    if (on && on.scrollIntoView && state.filter !== 'all') on.scrollIntoView({ block: 'nearest', inline: 'center' });
    if (returning) window.scrollTo(0, state.homeScroll[state.mode] || 0);
  }

  // Favoritos
  function setFav(id, on) {
    return api('api/favorites', { id: id, on: on }).then(function (list) {
      state.favs = list;
      toast(tr(on ? 'Añadido a favoritos' : 'Quitado de favoritos'));
      route(true);
    }).catch(function (error) { toast(tr('No se ha podido guardar: {error}', { error: srv(error.message) })); });
  }
  function moveFav(id, step) {
    var mine = state.favs.filter(function (f) { return state.byId[f]; });
    var others = state.favs.filter(function (f) { return !state.byId[f]; });
    var index = mine.indexOf(id);
    var target = index + step;
    if (index < 0 || target < 0 || target >= mine.length) return;
    mine.splice(index, 1);
    mine.splice(target, 0, id);
    var list = mine.concat(others);
    state.favs = list;
    renderHome();
    api('api/favorites', { order: list }).then(function (saved) { state.favs = saved; }).catch(function () { toast(tr('No se ha podido guardar el orden')); });
  }

  // Reproductor
  // Al salir del canal, lo que se ve u oye puede seguir en la ventana pequeña (plugins/float.js); si no, se para
  function leaveChannel() {
    if (!player.channel) return;
    var stage = document.getElementById('stage');
    if (!(stage && stage.querySelector('video, audio, iframe') && emit('leave', player.channel, stage))) stopPlayer();
    player.channel = null;
    player.left = true;
  }

  function stopPlayer() {
    player.token++;
    clearTimeout(player.timer);
    clearTimeout(player.stall);
    player.reconnect = null;
    if (player.hls) {
      try { player.hls.destroy(); } catch (e) { /* Ya destruido */ }
      player.hls = null;
    }
    var stage = document.getElementById('stage');
    if (stage) {
      var video = stage.querySelector('video, audio');
      if (video) { video.pause(); video.removeAttribute('src'); try { video.load(); } catch (e) { /* Nada */ } }
      // Se quita el reproductor y los avisos; el logo de la emisora (radio) se queda
      var children = Array.prototype.slice.call(stage.children);
      children.forEach(function (child) { if (!child.classList.contains('radio-art')) stage.removeChild(child); });
      stage.classList.remove('no-signal');
    }
    emit('stop', stage);  // Los efectos de la radio
  }

  function readEngine() {
    var saved = readStore(ENGINE_KEY);
    return ENGINES.some(function (e) { return e[0] === saved; }) ? saved : 'auto';
  }
  function hlsJsOk() { return !!(window.Hls && window.Hls.isSupported()); }
  function nativeOk(video) { return !!video.canPlayType('application/vnd.apple.mpegurl'); }
  // Sin señal: el chisporroteo de las teles antiguas, animado, detrás del aviso (en la radio, más tenue)
  function stageNoise(stage, on) {
    var box = stage.querySelector('.noise-box');
    stage.classList.toggle('no-signal', on);
    if (!on) {
      if (box) box.parentNode.removeChild(box);
      return;
    }
    if (box) return;
    box = document.createElement('div');
    box.className = 'noise-box';
    box.setAttribute('aria-hidden', 'true');
    var canvas = document.createElement('canvas');
    canvas.width = 160;  // Pocos puntos, ampliados: es barato y el grano se parece al de una tele
    canvas.height = 90;
    box.appendChild(canvas);
    stage.insertBefore(box, stage.firstChild);
    var ctx = canvas.getContext && canvas.getContext('2d');
    if (!ctx) return;
    var image = ctx.createImageData(canvas.width, canvas.height);
    var pixels = new Uint32Array(image.data.buffer);
    var still = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    var last = 0;
    function frame(time) {
      if (!box.isConnected) return;
      if (!document.hidden && time - last > 45) {
        last = time;
        for (var i = 0; i < pixels.length; i++) {
          var v = Math.random() * 256 | 0;
          pixels[i] = 0xff000000 | (v << 16) | (v << 8) | v;
        }
        ctx.putImageData(image, 0, 0);
      }
      if (!still) requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
  }
  function stageMessage(html, error) {
    var stage = document.getElementById('stage');
    if (!stage) return;
    var old = stage.querySelector('.stage-msg');
    if (old) old.parentNode.removeChild(old);
    stageNoise(stage, !!(html && error));
    if (!html) return;
    var box = document.createElement('div');
    box.className = 'stage-msg' + (error ? ' error' : '');
    box.innerHTML = html;
    stage.appendChild(box);
  }
  function setEngineInfo(text) {
    player.info = text;
    var el = document.getElementById('engine-info');
    if (el) el.textContent = text;
  }
  // Se ha cortado un canal que ya se veía u oía: aviso (sin bloquear nada) y otro intento al rato, cada vez
  // un segundo más tarde. «Reintentar ahora», volver la conexión o cambiar de red (tdtNetChanged) no esperan
  function reconnect(channel, srcIndex, opts) {
    var attempt = (opts.reconnect || 0) + 1;
    var wait = Math.min(attempt, RECONNECT_MAX_S);
    stopPlayer();
    var token = player.token;
    stageMessage('<div class="spinner"></div><p><b>' + tr('Se ha cortado la conexión.') + '</b></p><p class="muted">' +
      tr('Reconectando en {n} s (intento {i})…', { n: wait, i: attempt }) + '</p>' +
      '<button type="button" class="btn primary" data-reconnect-now>' + tr('Reintentar ahora') + '</button>', true);
    player.reconnect = function () {
      if (token !== player.token) return;
      player.reconnect = null;
      // La misma emisión y por el mismo camino; la dirección resuelta (Pluto, Samsung) se pide otra vez
      play(channel, srcIndex, { noAdvance: true, reconnect: attempt, proxy: opts.proxy, direct: opts.direct, native: opts.native });
    };
    player.timer = setTimeout(player.reconnect, wait * 1000);
  }
  // Al volver la conexión o cambiar de red (la app de Android avisa al pasar de wifi a datos): ya
  window.tdtNetChanged = function () { if (player.reconnect) player.reconnect(); };
  function play(channel, srcIndex, opts) {
    opts = opts || {};
    stopPlayer();
    var token = player.token;
    var stage = document.getElementById('stage');
    var source = channel.src[srcIndex];
    player.srcIndex = srcIndex;
    var select = document.getElementById('src-select');
    if (select) select.value = String(srcIndex);
    if (!source) {
      stageMessage('<p>' + tr(channel.web ? 'Este canal no se puede ver aquí, pero sí en su web.' : 'Este canal no tiene una emisión que se pueda ver aquí.') + '</p>' + (channel.web ? '<a class="btn primary" href="' + h(channel.web) + '" target="_blank" rel="noopener noreferrer">' + WEB + tr('Ver en su web') + '</a>' : ''), true);
      setEngineInfo('');
      return;
    }
    updateKodiButton(source);
    updateCastButton(source);
    if (source.k === 'yt' || source.k === 'web') {
      var frame = document.createElement('iframe');
      var url = source.u.replace(/([?&]parent=)[^&]*/, '$1' + encodeURIComponent(location.hostname));
      frame.src = url;
      frame.setAttribute('allow', 'autoplay; fullscreen; encrypted-media; picture-in-picture');
      frame.setAttribute('allowfullscreen', '');
      frame.setAttribute('referrerpolicy', 'strict-origin-when-cross-origin');
      stage.appendChild(frame);
      setEngineInfo(tr(source.k === 'yt' ? 'Reproductor de YouTube. Si no carga, prueba «Ver en su web».' : 'Reproductor de la web del canal. Si no carga, prueba «Ver en su web».'));
      return;
    }
    var engine = readEngine();
    var mixed = location.protocol === 'https:' && source.u.indexOf('http:') === 0;
    // Un complemento quiere analizar el sonido de la radio (los efectos, plugins/viz.js): la radio en
    // MP3/AAC va a través de Kodi o de la app (misma web), porque si no el navegador no deja
    var vizOn = player.mode === 'radio' && !!emit('wantsAudio');
    var vizProxy = vizOn && source.k === 'au' && engine === 'auto' && !opts.direct && !IN_WEB;
    var viaKodi = !IN_WEB && (engine === 'kodi' || (engine === 'auto' && (source.p || mixed || opts.proxy || vizProxy)));
    if (source.r && !viaKodi && !opts.resolved && !IN_WEB) {
      // Pluto TV y Samsung TV Plus: Kodi resuelve la redirección y el vídeo va directo al navegador
      stageMessage('<div class="spinner"></div><p>' + tr('Conectando con {name}…', { name: h(channel.n) }) + '</p>');
      api('api/resolve/' + source.id).then(function (data) {
        if (token !== player.token) return;
        opts.resolved = data.url;
        play(channel, srcIndex, opts);
      }).catch(function () {
        if (token !== player.token) return;
        opts.proxy = true;
        play(channel, srcIndex, opts);
      });
      return;
    }
    var audioOnly = source.k === 'au';  // Radio en MP3/AAC: el navegador la abre tal cual
    var streamUrl = viaKodi ? 'p/' + source.id + (audioOnly ? '/stream' : '/index.m3u8') : (opts.resolved || source.u);
    var video = document.createElement(player.mode === 'radio' ? 'audio' : 'video');
    video.setAttribute('playsinline', '');
    video.setAttribute('webkit-playsinline', '');
    // Imagen transparente: sin ella, el WebView de Android pinta su icono mientras no llega imagen
    video.setAttribute('poster', 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7');
    video.controls = true;
    video.autoplay = true;
    video.setAttribute('x-webkit-airplay', 'allow');  // Safari: AirPlay (con el reproductor nativo)
    if (window.WebKitPlaybackTargetAvailabilityEvent) {
      video.addEventListener('webkitplaybacktargetavailabilitychanged', function (event) {
        airplayOk = event.availability === 'available';
        updateCastButton(source);
      });
    }
    stage.appendChild(video);
    var useHlsJs = !audioOnly && !(opts.native && nativeOk(video)) && (engine === 'native' ? false : (engine === 'hlsjs' ? true : hlsJsOk() || !nativeOk(video)));
    if (useHlsJs && !hlsJsOk()) {
      fail(tr('Este navegador no admite hls.js. Prueba con «Nativo del navegador».'), true);
      return;
    }
    if (!audioOnly && !useHlsJs && !nativeOk(video)) {
      fail(tr('Este navegador no reproduce HLS por sí mismo. Prueba con «hls.js».'), true);
      return;
    }
    if (vizOn) emit('audio', stage, video, channel, viaKodi || useHlsJs);  // hls.js: el audio llega a la página
    var via = viaKodi ? tr(IN_KODI ? ', a través de Kodi' : ', a través de la app') :
      tr(audioOnly || player.mode === 'radio' ? ', directo desde la emisora' : ', directo desde el canal');
    setEngineInfo(audioOnly ? tr('Audio') + via : (engine === 'auto' ? tr('Automático: ') : '') + (useHlsJs ? 'hls.js' : tr('nativo')) + via);
    stageMessage('<div class="spinner"></div><p>' + tr('Conectando con {name}…', { name: h(channel.n) }) + '</p>');

    var started = false;
    function fail(reason, final) {
      if (token !== player.token) return;
      clearTimeout(player.timer);
      // Ya se veía (o se estaba reconectando): es un corte de la conexión, no un canal roto
      if (!final && (started || opts.reconnect)) { reconnect(channel, srcIndex, opts); return; }
      var offline = navigator.onLine === false;  // Sin Internet no se prueban las demás emisiones: fallarían todas
      if (!final && !offline && engine === 'auto') {
        if (vizProxy && !source.p && !mixed && !opts.proxy) { play(channel, srcIndex, { direct: true, noAdvance: opts.noAdvance }); return; }
        if (!viaKodi && !IN_WEB && !opts.direct) { play(channel, srcIndex, { proxy: true }); return; }
        if (srcIndex + 1 < channel.src.length && !opts.noAdvance) { play(channel, srcIndex + 1); return; }
      }
      stopPlayer();
      var stageNow = document.getElementById('stage');
      if (!stageNow) return;
      if (offline) {
        stageMessage('<p><b>' + tr('No hay conexión a Internet.') + '</b></p><p class="muted">' +
          tr(player.mode === 'radio' ? 'La emisora sonará en cuanto vuelva la conexión.' : 'El canal se verá en cuanto vuelva la conexión.') +
          '</p><button type="button" class="btn primary" data-retry data-offline-retry>' + tr('Reintentar') + '</button>', true);
        return;
      }
      var more = channel.src.length > 1 ? ' ' + tr('Prueba con otra emisión.') : '';
      stageMessage('<p><b>' + tr(player.mode === 'radio' ? 'No se puede escuchar la emisora.' : 'No se puede ver el canal.') + '</b></p><p>' + h(reason) + '</p><p class="muted">' +
        tr(IN_WEB ? 'Puede que no esté emitiendo, que solo funcione desde algunos países o que no deje verse desde otra web.' :
          'Puede que no esté emitiendo, que solo funcione desde España o que este navegador no lo admita.') + h(more) + '</p>' +
        '<button type="button" class="btn primary" data-retry>' + tr('Reintentar') + '</button>' +
        (channel.web ? '<a class="btn" href="' + h(channel.web) + '" target="_blank" rel="noopener noreferrer">' + WEB + tr('Ver en su web') + '</a>' : ''), true);
    }
    player.timer = setTimeout(function () { if (!started) fail(tr(player.mode === 'radio' ? 'No llega sonido.' : 'No llega imagen.')); }, WATCHDOG_MS);
    video.addEventListener('playing', function () {
      if (token !== player.token) return;
      started = true;
      clearTimeout(player.timer);
      clearTimeout(player.stall);
      stageMessage('');
    });
    // Corte sin error (la red desaparece y no llega nada): parado sin avanzar STALL_MS, se reconecta
    function stalled() {
      if (!started || token !== player.token) return;
      clearTimeout(player.stall);
      player.stall = setTimeout(function () {
        if (token === player.token && !video.paused) fail(tr('Se ha parado la emisión.'));
      }, STALL_MS);
    }
    video.addEventListener('waiting', stalled);
    video.addEventListener('stalled', stalled);
    video.addEventListener('timeupdate', function () { clearTimeout(player.stall); });
    video.addEventListener('pause', function () { clearTimeout(player.stall); });
    // En directo no se acaba nunca: si «se acaba», es que se ha cortado (los vídeos de la demo sí acaban)
    video.addEventListener('ended', function () {
      if (started && token === player.token && !isFinite(video.duration)) fail(tr('Se ha cortado la emisión.'));
    });
    function start() {
      var attempt = video.play();
      if (attempt && attempt.catch) {
        attempt.catch(function (error) {
          if (token !== player.token || !error || error.name !== 'NotAllowedError') return;
          // Sin un toque previo el navegador solo deja empezar en silencio
          video.muted = true;
          video.play().catch(function () { /* Se queda con el botón de play */ });
          var unmute = document.createElement('button');
          unmute.type = 'button';
          unmute.className = 'unmute';
          unmute.textContent = '🔊 ' + tr('Activar sonido');
          unmute.addEventListener('click', function () { video.muted = false; unmute.parentNode && unmute.parentNode.removeChild(unmute); });
          stage.appendChild(unmute);
        });
      }
    }
    if (useHlsJs) {
      var hls = new window.Hls({ enableWorker: true, lowLatencyMode: false, backBufferLength: 30, maxBufferLength: 30, manifestLoadingMaxRetry: 1, levelLoadingMaxRetry: 2, fragLoadingMaxRetry: 3 });
      player.hls = hls;
      var recovered = false;
      hls.on(window.Hls.Events.ERROR, function (event, data) {
        if (!data || !data.fatal || token !== player.token) return;
        if (data.type === window.Hls.ErrorTypes.MEDIA_ERROR && !recovered) {
          recovered = true;
          hls.recoverMediaError();
          return;
        }
        var status = data.response && data.response.code ? ' (' + data.response.code + ')' : '';
        fail('Error ' + data.details + status + '.');
      });
      hls.on(window.Hls.Events.MANIFEST_PARSED, start);
      hls.loadSource(streamUrl);
      hls.attachMedia(video);
    } else {
      video.addEventListener('error', function () { fail(tr(started ? 'Se ha cortado la emisión.' : 'El navegador no puede abrir la emisión.')); });
      video.src = streamUrl;
      start();
    }
  }
  function updateKodiButton(source) {
    var button = document.getElementById('kodi-btn');
    if (!button) return;
    var ok = state.status.kodiPlay && source && (source.k === 'hls' || source.k === 'au' || (source.k === 'yt' && state.status.kodiYoutube));
    button.hidden = !ok;
  }
  // «Enviar a la tele». En la app de Android, una lista con los Chromecast y los Kodi de la wifi
  // (window.tdtCastHost, de android.js, que avisa con tdtCastEvent); en la web, el Chromecast con el
  // SDK de Google (Chrome y Edge) y AirPlay (Safari). Solo HLS y audio directo: el aparato pide la
  // emisión por su cuenta
  var CAST_ICON = '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M21 3H3a2 2 0 0 0-2 2v3h2V5h18v14h-7v2h7a2 2 0 0 0 2-2V5a2 2 0 0 0-2-2zM1 18v3h3a3 3 0 0 0-3-3zm0-4v2a5 5 0 0 1 5 5h2a7 7 0 0 0-7-7zm0-4v2a9 9 0 0 1 9 9h2A11 11 0 0 0 1 10z"/></svg>';
  var castWeb = null;  // CastContext del SDK de Google (web en Chrome o Edge)
  var castDevices = [];  // Los que ha encontrado la app: [{id, name, kind}]
  var airplayOk = false;  // Safari ha visto un aparato AirPlay
  function castHost() { return window.tdtCastHost || null; }
  function castable(source) { return !!source && (source.k === 'hls' || source.k === 'au'); }
  function webCastReady() {
    return !!castWeb && castWeb.getCastState() !== window.cast.framework.CastState.NO_DEVICES_AVAILABLE;
  }
  function updateCastButton(source) {
    var button = document.getElementById('cast-btn');
    if (!button) return;
    button.hidden = !(castable(source) && (castHost() || webCastReady() || airplayOk));
  }
  // Se está viendo en la tele: aquí se para y se ofrece volver
  function castPlaying(name) {
    player.casting = name;
    closeCastPicker();
    stopPlayer();
    toast(tr('Enviado a {name}', { name: name }));
    stageMessage('<p>' + tr('Se está viendo en {name}.', { name: '<b>' + h(name) + '</b>' }) + '</p>' +
      '<button type="button" class="btn primary" data-cast-stop>' + tr('Dejar de enviar y ver aquí') + '</button>', true);
  }
  function stopCast() {
    if (castHost()) castHost().stop();
    else if (castWeb && castWeb.getCurrentSession()) castWeb.endCurrentSession(true);
    player.casting = null;
  }
  // Lo que cuenta la app (Caster.kt): aparatos encontrados, se está viendo en…, se ha dejado, error
  window.tdtCastEvent = function (event) {
    if (!event) return;
    if (event.type === 'devices') {
      castDevices = event.devices || [];
      renderCastPicker();
    } else if (event.type === 'playing') {
      castPlaying(event.name);
    } else if (event.type === 'ended') {
      if (!player.casting) return;
      player.casting = null;
      if (player.channel) stageMessage('<p>' + tr('Se ha dejado de enviar a la tele.') + '</p><button type="button" class="btn primary" data-retry>' + tr('Ver aquí') + '</button>', true);
    } else if (event.type === 'error') {
      toast(tr(event.message, { name: event.name || '' }), 8000);
      renderCastPicker();
    }
  };
  // La lista de la app: los aparatos según van apareciendo
  var castSearchStarted = 0;
  function openCastPicker() {
    var modal = document.getElementById('cast');
    if (!modal) {
      modal = document.createElement('div');
      modal.id = 'cast';
      modal.className = 'modal';
      document.body.appendChild(modal);
      modal.addEventListener('click', function (event) {
        var t = event.target, el;
        if (t === modal || t.closest('[data-cast-close]')) {
          closeCastPicker();
        } else if ((el = t.closest('[data-cast-to]')) && player.channel) {
          var source = player.channel.src[player.srcIndex];
          el.disabled = true;
          el.querySelector('small').textContent = tr('Enviando…');
          castHost().send(el.getAttribute('data-cast-to'), source.id, player.channel.n, player.channel.logo || '');
        } else if (t.closest('[data-cast-stop]')) {
          stopCast();
          closeCastPicker();
        } else if (t.closest('[data-cast-rescan]')) {
          rescanCast();
        }
      });
    }
    castSearchStarted = Date.now();
    castHost().discover(true);
    modal.hidden = false;
    renderCastPicker();
    setTimeout(renderCastPicker, 8000);  // Para la ayuda si no aparece nada
  }
  // «Buscar otra vez»: se para la búsqueda y se empieza de nuevo (la app necesita un momento entre las dos)
  function rescanCast() {
    castHost().discover(false);
    castDevices = [];
    castSearchStarted = Date.now();
    renderCastPicker();
    setTimeout(function () {
      var modal = document.getElementById('cast');
      if (!modal || modal.hidden) return;
      castHost().discover(true);
      setTimeout(renderCastPicker, 8000);
    }, 600);
  }
  function renderCastPicker() {
    var modal = document.getElementById('cast');
    if (!modal || modal.hidden) return;
    var list = castDevices.map(function (d) {
      return '<button type="button" class="cast-device" data-cast-to="' + h(d.id) + '">' + (d.kind === 'kodi' ? TV : CAST_ICON) +
        '<span><b>' + h(d.name) + '</b><small>' + (d.kind === 'kodi' ? 'Kodi' : 'Chromecast') + '</small></span></button>';
    }).join('');
    var slow = Date.now() - castSearchStarted > 7000;
    modal.innerHTML = '<div class="modal-box" role="dialog" aria-modal="true" aria-labelledby="cast-title">' +
      '<div class="modal-head"><h2 id="cast-title">' + tr('Enviar a la tele') + '</h2><button type="button" data-cast-close aria-label="' + tr('Cerrar') + '">×</button></div>' +
      '<div class="modal-sec">' + (list || '<p class="muted"><span class="spinner inline"></span>' + tr('Buscando Chromecast y Kodi en la wifi…') + '</p>') +
      (!list && slow ? '<p class="muted">' + tr('¿No aparece? El móvil y la tele tienen que estar en la misma wifi. En Kodi: Ajustes > Servicios > Control, «Permitir control remoto por HTTP», y en Zeroconf, «Anunciar servicios».') + '</p>' : '') +
      '<p class="muted">' + tr('Los canales que piden cabeceras especiales o que redirigen a otra dirección y los de YouTube solo se pueden enviar a Kodi. Para todo lo demás, también vale «Enviar pantalla» del móvil.') + '</p>' +
      '</div><div class="install-actions"><button type="button" class="btn" data-cast-rescan>' + tr('Buscar otra vez') + '</button>' +
      (player.casting ? '<button type="button" class="btn" data-cast-stop>' + tr('Dejar de enviar') + '</button>' : '') + '</div></div>';
  }
  function closeCastPicker() {
    var modal = document.getElementById('cast');
    if (!modal || modal.hidden) return;
    modal.hidden = true;
    if (castHost()) castHost().discover(false);
  }
  // Web: Chromecast con el SDK de Google (abre su propia lista de aparatos)
  function castWebSend(channel, source) {
    var ctx = castWeb;
    var session = ctx.getCurrentSession();
    (session ? Promise.resolve() : ctx.requestSession()).then(function () {
      var s = ctx.getCurrentSession();
      if (!s) return;  // Ha cerrado la lista sin elegir
      var audio = source.k === 'au';
      var info = new window.chrome.cast.media.MediaInfo(source.u, audio ? (source.res === 'AAC' ? 'audio/aac' : 'audio/mpeg') : 'application/x-mpegurl');
      info.streamType = window.chrome.cast.media.StreamType.LIVE;
      var meta = new window.chrome.cast.media.GenericMediaMetadata();
      meta.title = channel.n;
      if (/^https?:/.test(channel.logo || '')) meta.images = [new window.chrome.cast.Image(channel.logo)];
      info.metadata = meta;
      var request = new window.chrome.cast.media.LoadRequest(info);
      request.autoplay = true;
      var name = s.getCastDevice().friendlyName;
      return s.loadMedia(request).then(function () { castPlaying(name); }, function () {
        toast(tr('{name} no puede abrir esta emisión.', { name: name }), 8000);
      });
    }).catch(function () { /* Cancelado */ });
  }
  // Web en Safari: AirPlay solo va con el reproductor nativo (con hls.js no), así que se pasa a él
  function airplaySend(channel) {
    var video = document.querySelector('#stage video, #stage audio');
    if (player.hls || !video) {
      play(channel, player.srcIndex, { noAdvance: true, native: true });
      video = document.querySelector('#stage video, #stage audio');
    }
    if (video && video.webkitShowPlaybackTargetPicker) video.webkitShowPlaybackTargetPicker();
  }
  function startCast() {
    var channel = player.channel;
    var source = channel && channel.src[player.srcIndex];
    if (!castable(source)) return;
    if (castHost()) openCastPicker();
    else if (webCastReady()) castWebSend(channel, source);
    else if (airplayOk) airplaySend(channel);
  }
  // SDK de Google Cast: solo en la web sola con Chrome o Edge (en el WebView de la app no funciona)
  if (IN_WEB && window.isSecureContext && window.chrome && !/iPhone|iPad|iPod/.test(navigator.userAgent)) {
    window.__onGCastApiAvailable = function (available) {
      if (!available || !window.cast || !window.cast.framework) return;
      castWeb = window.cast.framework.CastContext.getInstance();
      castWeb.setOptions({
        receiverApplicationId: window.chrome.cast.media.DEFAULT_MEDIA_RECEIVER_APP_ID,
        autoJoinPolicy: window.chrome.cast.AutoJoinPolicy.ORIGIN_SCOPED,
      });
      castWeb.addEventListener(window.cast.framework.CastContextEventType.CAST_STATE_CHANGED, function () {
        if (player.channel) updateCastButton(player.channel.src[player.srcIndex]);
      });
      castWeb.addEventListener(window.cast.framework.CastContextEventType.SESSION_STATE_CHANGED, function (event) {
        if (event.sessionState === window.cast.framework.SessionState.SESSION_ENDED) window.tdtCastEvent({ type: 'ended' });
      });
    };
    var castScript = document.createElement('script');
    castScript.src = 'https://www.gstatic.com/cv/js/sender/v1/cast_sender.js?loadCastFramework=1';
    castScript.async = true;
    document.head.appendChild(castScript);
  }


  // Página del canal
  function renderNowBox(channel) {
    var box = document.getElementById('now-box');
    if (!box) return;
    var info = current(channel);
    if (!info) { box.hidden = true; return; }
    box.hidden = false;
    var e = info.event;
    box.innerHTML = '<span class="now-time">' + tr('AHORA') + ' · ' + hhmm(e[0]) + ' – ' + hhmm(e[1]) + (e[3] ? ' · ' + h(gname(e[3])) : '') + '</span><h2>' + h(e[2]) + '</h2>' +
      '<div class="bar"><i style="width:' + progress(e) + '%"></i></div>' +
      (info.next ? '<p class="muted">' + tr('Después, a las {time}:', { time: hhmm(info.next[0]) }) + ' <b>' + h(info.next[2]) + '</b></p>' : '');
  }
  function renderSchedule(channel) {
    var list = document.getElementById('sched');
    if (!list) return;
    var key = epgKey(channel);
    if (!key) { list.innerHTML = '<p class="empty">' + tr('Este canal no tiene guía.') + '</p>'; return; }
    api('api/epg/' + encodeURIComponent(key)).then(function (events) {
      if (player.channel !== channel) return;
      if (!events.length) { list.innerHTML = '<p class="empty">' + tr('Sin programación disponible.') + '</p>'; return; }
      var t = nowSeconds();
      var html = '';
      var lastDay = '';
      events.forEach(function (e) {
        var day = dayLabel(e.s);
        if (day !== lastDay) { html += '<div class="sched-day">' + h(day) + '</div>'; lastDay = day; }
        var cls = e.e <= t ? ' past' : (e.s <= t ? ' live' : '');
        html += '<button type="button" class="prog' + cls + '"><span class="t"><time>' + hhmm(e.s) + '</time><b>' + h(e.t) + '</b></span>' +
          (e.d || e.g ? '<p>' + (e.g ? '<small>' + h(gname(e.g)) + ' · ' + hhmm(e.s) + '–' + hhmm(e.e) + '</small><br>' : '') + h(e.d) + '</p>' : '') + '</button>';
      });
      list.innerHTML = html;
      var live = list.querySelector('.prog.live');
      if (live) list.scrollTop = Math.max(0, live.offsetTop - 40);
    }).catch(function () { list.innerHTML = '<p class="empty">' + tr('No se ha podido cargar la guía.') + '</p>'; });
  }
  function neighbours(channel) {
    var list = state.filter === 'all' || state.query ? ordered() : visibleList();
    var index = list.indexOf(channel);
    if (index < 0) { list = ordered(); index = list.indexOf(channel); }
    return { prev: list[(index - 1 + list.length) % list.length], next: list[(index + 1) % list.length] };
  }
  function renderChannel(channel) {
    if (!player.channel) state.homeScroll[state.mode] = window.pageYOffset || 0;  // Se llega desde la lista
    var resumed = emit('resume', channel);  // El mismo canal, desde la ventana pequeña
    if (!resumed) {
      emit('close');
      stopPlayer();
      player.mode = state.mode;
    }
    player.channel = channel;
    document.title = channel.n + ' · ' + siteTitle();
    var fav = state.favs.indexOf(channel.id) >= 0;
    var group = state.groups[channel.g];
    var engine = readEngine();
    var near = neighbours(channel);
    var sources = channel.src.map(function (s, i) {
      var label = tr('Emisión {n}', { n: i + 1 }) + ' · ' + (s.k === 'yt' ? 'YouTube' : s.k === 'web' ? tr('web') : s.k === 'au' ? tr('audio') : 'HLS');
      var extra = [s.res, s.lang, s.geo2, s.from].filter(Boolean).join(' · ');
      return '<option value="' + i + '">' + h(label + (extra ? ' · ' + extra : '')) + '</option>';
    }).join('');
    var stage = isRadio() ?
      '<div class="stage radio" id="stage"><div class="radio-art">' + logoTile(channel) + '<b>' + h(channel.n) + '</b></div></div>' :
      '<div class="stage-fit"><div class="stage" id="stage"></div></div>';
    app.innerHTML = '<div class="watch"><div class="watch-main">' +
      '<div class="back-row"><a class="btn back" href="' + h(state.listHash[state.mode] || homeHash()) + '">◀ ' + tr('Volver') + '</a></div>' +
      stage +
      '<div class="watch-head">' + logoTile(channel) + '<div><h1>' + h(channel.n) + '</h1><span class="group">' + h(group ? gname(group.n) : '') + '</span></div>' +
      '<button type="button" class="fav-btn" data-fav="' + h(channel.id) + '" aria-pressed="' + fav + '" aria-label="' + tr('Favorito') + '" title="' + tr(fav ? 'Quitar de favoritos' : 'Añadir a favoritos') + '">' + STAR + '</button></div>' +
      '<div class="toolbar">' +
      (channel.src.length > 1 ? '<label class="field">' + tr('Emisión') + '<select id="src-select">' + sources + '</select></label>' : '') +
      (channel.src.some(function (s) { return s.k === 'hls'; }) ? '<label class="field">' + tr('Reproductor') + '<select id="engine-select">' + ENGINES.map(function (e) { return '<option value="' + e[0] + '"' + (e[0] === engine ? ' selected' : '') + '>' + h(tr(e[1])) + '</option>'; }).join('') + '</select></label>' : '') +
      '<button type="button" class="btn" id="kodi-btn" hidden>' + TV + tr('Ver en la tele') + '</button>' +
      '<button type="button" class="btn" id="cast-btn" hidden>' + CAST_ICON + tr('Enviar a la tele') + '</button>' +
      (channel.web ? '<a class="btn" href="' + h(channel.web) + '" target="_blank" rel="noopener noreferrer">' + WEB + tr('Su web') + '</a>' : '') +
      '</div><p class="engine-info" id="engine-info"></p>' +
      '<div class="now-box" id="now-box" hidden></div>' +
      '</div><aside class="watch-side">' +
      '<div class="side-box"><h2>' + tr('Programación') + '</h2><div class="sched" id="sched"><p class="empty">' + tr('Cargando…') + '</p></div></div>' +
      '<div class="zap"><a class="btn" href="' + channelHash(near.prev.id) + '" title="' + h(near.prev.n) + '">◀ ' + tr('Anterior') + '</a><a class="btn" href="' + channelHash(near.next.id) + '" title="' + h(near.next.n) + '">' + tr('Siguiente') + ' ▶</a></div>' +
      '</aside></div>';
    window.scrollTo(0, 0);
    renderNowBox(channel);
    renderSchedule(channel);
    if (!resumed) { play(channel, 0); return; }
    var docked = resumed.el.querySelector('#stage');
    var fresh = app.querySelector('#stage');
    fresh.parentNode.replaceChild(docked, fresh);  // Se mueve en un solo paso, sin pausarse
    if (resumed.el.parentNode) resumed.el.parentNode.removeChild(resumed.el);
    var dockedVideo = docked.querySelector('video, audio');
    if (dockedVideo) dockedVideo.controls = true;  // En la ventana pequeña iban ocultos
    var select = document.getElementById('src-select');
    if (select) select.value = String(player.srcIndex);
    setEngineInfo(player.info);
    updateKodiButton(channel.src[player.srcIndex]);
  }

  // Ajustes, en pestañas: lo de las listas, lo de la interfaz, los complementos y «Acerca de». android.js
  // y los complementos añaden lo suyo a cada una (tdtApi.addSettings, tdtApi.addOption)
  var CFG_TABS = [['lists', 'Listas'], ['ui', 'Interfaz'], ['plugins', 'Complementos'], ['about', 'Acerca de']];
  var cfgTab = 'lists';  // La que se ve: sigue igual al repintar los ajustes
  var cfgExtra = { lists: [], ui: [], plugins: [], about: [] };
  function extraSettings(tab) {
    return cfgExtra[tab].map(function (fn) {
      try { return fn(state.status || {}) || ''; } catch (e) { return ''; }
    }).join('');
  }
  function openSettings() {
    var modal = document.getElementById('cfg');
    var panels = {
      lists: sourcesSection() + statusSection() + extraSettings('lists') + groupsSection() +
        '<div class="modal-sec"><h3>' + tr('Favoritos') + '</h3><p>' + tr('{n} canales.', { n: state.favs.length }) +
        (IN_KODI ? ' ' + tr('Se guardan en Kodi y los comparten todos los navegadores.') : '') + '</p></div>' +
        backupSection(),
      ui: languageSection() + engineSection() + installSection() + extraSettings('ui') +
        (IN_KODI ? '<div class="modal-sec"><p class="muted">' + tr('Las demás opciones están en los ajustes del add-on en Kodi.') + '</p></div>' : ''),
      plugins: siblingSection() + pluginsSection() + extraSettings('plugins'),
      about: aboutSection() + helpSection() + linksSection() + extraSettings('about'),
    };
    modal.innerHTML = '<div class="modal-box" role="dialog" aria-modal="true" aria-labelledby="cfg-title">' +
      '<div class="cfg-top"><div class="modal-head"><h2 id="cfg-title">' + tr('Ajustes') + '</h2><button type="button" data-close aria-label="' + tr('Cerrar') + '">×</button></div>' +
      '<div class="cfg-tabs" role="tablist">' + CFG_TABS.map(function (t) {
        var on = t[0] === cfgTab;
        return '<button type="button" role="tab" id="cfg-tab-' + t[0] + '" aria-controls="cfg-panel-' + t[0] + '" aria-selected="' + on + '"' +
          (on ? '' : ' tabindex="-1"') + ' data-cfg-tab="' + t[0] + '">' + tr(t[1]) + '</button>';
      }).join('') + '</div></div>' +
      CFG_TABS.map(function (t) {
        return '<div class="cfg-panel" role="tabpanel" id="cfg-panel-' + t[0] + '" aria-labelledby="cfg-tab-' + t[0] + '"' + (t[0] === cfgTab ? '' : ' hidden') + '>' + panels[t[0]] + '</div>';
      }).join('') + '</div>';
    modal.hidden = false;
    refreshGroupChecks();
    var select = document.getElementById('cfg-engine');
    select.addEventListener('change', function () {
      setEngine(select.value);
      toast(tr('Reproductor: {name}', { name: select.options[select.selectedIndex].text }));
      var engineSelect = document.getElementById('engine-select');
      if (engineSelect) engineSelect.value = select.value;
      if (player.channel) play(player.channel, player.srcIndex);
    });
  }
  // Otra pestaña, sin repintar (lo que se estaba escribiendo en una lista sigue ahí)
  function showSettingsTab(tab) {
    cfgTab = tab;
    var modal = document.getElementById('cfg');
    CFG_TABS.forEach(function (t) {
      var button = document.getElementById('cfg-tab-' + t[0]);
      var panel = document.getElementById('cfg-panel-' + t[0]);
      if (!button || !panel) return;
      var on = t[0] === tab;
      button.setAttribute('aria-selected', String(on));
      if (on) button.removeAttribute('tabindex'); else button.setAttribute('tabindex', '-1');
      panel.hidden = !on;
    });
    var box = modal.querySelector('.modal-box');
    if (box) box.scrollTop = 0;
  }
  function statusSection() {
    var s = state.status;
    return '<div class="modal-sec"><h3>' + tr('Canales y guía') + '</h3>' +
      '<p>' + tr('{n} canales · guía de {epg} canales', { n: s.channels || 0, epg: s.epgChannels || 0 }) + '</p>' +
      '<p class="muted">' + tr('Lista: {lists} · Guía: {epg} · Se actualizan cada {hours} h', { lists: ago(s.listsUpdated), epg: ago(s.epgUpdated), hours: s.refreshHours || 12 }) + '</p>' +
      (IN_WEB || !(s.checking || s.checkTotal) ? '' : '<p class="muted">' + tr('Enlaces:') + ' ' + (s.checking ? tr('comprobando enlaces…') : s.checkTotal ?
        tr('funcionan {alive} de {total} enlaces ({ago}). Los caídos no se muestran.', { alive: s.checkAlive, total: s.checkTotal, ago: ago(s.healthUpdated) }) :
        tr('enlaces aún sin comprobar.')) + '</p>') +
      (s.error ? '<p style="color:#ff8a80">' + h(srv(s.error)) + '</p>' : '') +
      '<p><button type="button" class="btn primary" data-refresh' + (s.busy ? ' disabled' : '') + '>' + tr(s.busy ? 'Actualizando…' : 'Actualizar ahora') + '</button></p></div>';
  }
  function engineSection() {
    var engine = readEngine();
    return '<div class="modal-sec"><h3>' + tr('Reproductor por defecto') + '</h3><label class="field"><select id="cfg-engine">' +
      ENGINES.map(function (e) { return '<option value="' + e[0] + '"' + (e[0] === engine ? ' selected' : '') + '>' + h(tr(e[1])) + '</option>'; }).join('') +
      '</select></label><p class="muted" style="margin-top:8px">' + tr(IN_KODI ?
        'Automático usa hls.js (o el reproductor del navegador si no lo admite) directo desde el canal y, si falla, lo pide a través de Kodi. Se recuerda en este navegador.' : IN_WEB ?
        'Automático usa hls.js, o el reproductor del navegador si no lo admite. Se recuerda en este navegador.' :
        'Automático usa hls.js (o el reproductor del navegador si no lo admite) directo desde el canal y, si falla, lo pide a través de la app, que puede mandar las cabeceras que piden algunos canales.') + '</p></div>';
  }
  // Complementos: cada uno con sus opciones (las suyas y las que le añade android.js): interruptores y,
  // con type 'select', un desplegable (choices: [[valor, texto]…]). Activado si algún interruptor lo está; sin
  // interruptores (Android Auto, en la app), instalado es activado
  function pluginOn(p) {
    var switches = (p.options || []).filter(function (o) { return o.type !== 'select'; });
    if (!switches.length) return true;
    return switches.some(function (o) { return o.get(); });
  }
  function pluginOptionHtml(p, o) {
    var key = h(p.id + ':' + o.id);
    var note = h(tr(o.note || '')) + (IN_KODI && o.noteKodi ? ' ' + h(tr(o.noteKodi)) : '');
    if (o.type === 'select') {
      var value = o.get();
      var choices = typeof o.choices === 'function' ? o.choices() : o.choices || [];
      return '<label class="field plugin-select">' + h(tr(o.title)) + '<select data-plugin-option="' + key + '">' + choices.map(function (c) {
        return '<option value="' + h(c[0]) + '"' + (c[0] === value ? ' selected' : '') + '>' + h(tr(c[1])) + '</option>';
      }).join('') + '</select></label>' + (note ? '<p class="muted plugin-note">' + note + '</p>' : '');
    }
    return '<label class="switch"><input type="checkbox" data-plugin-option="' + key + '"' + (o.get() ? ' checked' : '') + '><span><b>' + h(tr(o.title)) + '</b><small>' +
      note + '</small></span></label>';
  }
  // Cabecera de la tarjeta: el icono del complemento (si trae uno), su nombre y su estado
  function pluginHead(p, state, on) {
    return '<div class="plugin-head">' + (p.icon ? '<img class="plugin-icon" src="' + h(p.icon) + '" alt="" width="28" height="28">' : '') +
      '<b>' + h(tr(p.name)) + '</b><span class="plugin-state' + (on ? ' on' : '') + '">' + tr(state) + '</span></div>';
  }
  function pluginClass(p, extra) {
    return 'plugin-card' + (p.cardClass ? ' ' + p.cardClass : '') + (extra ? ' ' + extra : '');
  }
  // Sin instalar: qué trae y el botón para instalarlo (en la app, con un anuncio; lo pide el usuario, nunca sale solo)
  function lockedCard(p) {
    var titles = (p.options || []).filter(function (o) { return o.type !== 'select'; }).map(function (o) { return h(tr(o.title)); });
    return '<div class="' + pluginClass(p, 'locked') + '" data-plugin-card="' + h(p.id) + '">' + pluginHead(p, 'Sin instalar', false) +
      (p.note ? '<p class="muted">' + h(tr(p.note)) + '</p>' : '') +
      (titles.length ? '<p class="plugin-includes">' + tr('Incluye: {list}.', { list: titles.join(' · ') }) + '</p>' : '') +
      '<p class="plugin-unlock"><button type="button" class="btn primary" data-plugin-unlock="' + h(p.id) + '">' + tr(gate ? 'Ver un anuncio para instalarlo' : 'Instalar') + '</button></p>' +
      (gate ? '<p class="muted plugin-note-locked">' + tr('Tras ver un anuncio corto, queda instalado en este móvil hasta que lo desinstales.') + '</p>' : '') +
      (p.footer ? p.footer() : '') + '</div>';
  }
  function pluginsSection() {
    if (!plugins.length) return '<div class="modal-sec"><p class="muted">' + tr('No hay complementos.') + '</p></div>';
    var intro = gate ? 'Funciones aparte. Cada una se instala viendo un anuncio; luego la enciendes o apagas cuando quieras, y la puedes desinstalar.' :
      'Funciones aparte que puedes instalar, encender o apagar y desinstalar. La app funciona igual sin ellas.';
    return '<div class="modal-sec">' + (state.status.sibling ? '<h3>' + tr('Complementos de TDT Online') + '</h3>' : '') +
      '<p class="muted">' + tr(intro) + '</p>' +
      plugins.map(function (p) {
        if (pluginLocked(p)) return lockedCard(p);
        var on = pluginOn(p);
        var panel = '';
        if (p.render) { try { panel = p.render() || ''; } catch (e) { if (window.console) console.error(e); } }
        return '<div class="' + pluginClass(p) + '" data-plugin-card="' + h(p.id) + '">' + pluginHead(p, on ? 'Activado' : 'Apagado', on) +
          (p.note ? '<p class="muted">' + h(tr(p.note)) + '</p>' : '') +
          (p.options || []).map(function (o) { return pluginOptionHtml(p, o); }).join('') + panel +
          (p.footer ? p.footer() : '') +
          '<p class="plugin-remove"><button type="button" class="link-btn" data-plugin-remove="' + h(p.id) + '">' + tr('Desinstalar') + '</button></p></div>';
      }).join('') + '</div>';
  }
  function pluginOption(key) {
    var parts = String(key).split(':');
    var plugin = plugins.filter(function (p) { return p.id === parts[0]; })[0];
    return plugin ? (plugin.options || []).filter(function (o) { return o.id === parts[1]; })[0] : null;
  }
  // Acerca de: qué es, la versión, ayuda y enlaces
  var SITE_URL = 'https://jairamrb.com/tdtonline/';
  function aboutSection() {
    var s = state.status;
    return '<div class="modal-sec about"><div class="about-head"><img src="static/logo.svg" alt="" width="52" height="52"><span><b>' + h(state.site || 'TDT Online') + '</b>' +
      '<small>' + tr('Versión {v}', { v: h(s.version || '') }) + (IN_KODI ? ' · ' + tr('para Kodi') : HOST === 'app' ? ' · Android' : '') + '</small></span></div>' +
      '<p>' + tr('Reproductor de tus listas de canales de TV y radio, con guía de programación. TDT Online no trae ni aloja canales: reproduce las listas que añades tú.') + '</p>' +
      (state.credits.length ? '<p class="muted">' + tr('Canales de {list}', { list: creditLinks() }) + '.</p>' : '') + '</div>';
  }
  function helpSection() {
    var items = [
      ['¿Cómo añado canales?', IN_WEB ?
        'En Listas > Listas de canales, «Añadir lista» > «Lista propia». Pon la dirección de tu lista (M3U u otro formato) o sube el archivo, elige si es de TV o de radio y pulsa Guardar.' :
        'En Listas > Listas de canales, «Añadir lista» > «Lista propia». Pon la dirección de tu lista (M3U u otro formato), elige si es de TV o de radio y pulsa Guardar.'],
      ['Un canal no se ve', IN_WEB ?
        'Si tiene varias emisiones, prueba otra. En la web solo se ven los canales en HLS por https que dejan verse desde otra web. También puedes cambiar el reproductor en Interfaz > Reproductor por defecto.' :
        'Si tiene varias emisiones, prueba otra, o cambia el reproductor en Interfaz > Reproductor por defecto. Algunos canales solo se ven en su web.'],
      ['¿De dónde sale la programación?', 'De la guía XMLTV que anuncia la lista o de la que pongas al añadirla. Se actualiza sola cada pocas horas; también con «Actualizar ahora».'],
      ['Favoritos y grupos', 'Toca la estrella de un canal para tenerlo en Favoritos. En Listas > Grupos eliges qué grupos se ven en «Todos».'],
      ['Pasar mis ajustes a otro sitio', 'En Listas > Copia de los ajustes, «Exportar» guarda un archivo que luego se carga con «Importar» en la web, en la app de Android o en el add-on de Kodi.'],
    ];
    return '<div class="modal-sec"><h3>' + tr('Ayuda') + '</h3>' + items.map(function (item) {
      return '<details class="help-item"><summary>' + h(tr(item[0])) + '</summary><p>' + h(tr(item[1])) + '</p></details>';
    }).join('') + '</div>';
  }
  function linksSection() {
    var external = ' target="_blank" rel="noopener noreferrer"';
    return '<div class="modal-sec"><h3>' + tr('Enlaces') + '</h3><ul class="about-links">' +
      '<li><a href="' + SITE_URL + '"' + external + '>' + tr('Web de TDT Online') + '</a></li>' +
      '<li><a href="static/legal.html">' + tr('Aviso legal, privacidad y licencias') + '</a></li>' +
      '<li><a href="https://jairamrb.com"' + external + '>' + tr('Hecho por jairamrb.com') + '</a></li>' +
      '</ul></div>';
  }
  // Copia de los ajustes: un archivo JSON que vale en la web, en la app de Android y en el add-on de Kodi.
  // Se hace con las mismas rutas api/… en los tres, así que lleva solo lo que tienen todos: las listas
  // propias, las conocidas (si las hay), los favoritos (los ids salen del nombre del canal, iguales en
  // todos), los grupos ocultos o mostrados (por nombre), las preferencias de la web y el idioma
  var BACKUP_FORMAT = 1;
  function backupSection() {
    return '<div class="modal-sec"><h3>' + tr('Copia de los ajustes') + '</h3><p class="muted">' +
      tr('Tus listas, favoritos, grupos y preferencias en un archivo, para guardarlos o pasarlos a otro sitio: vale en la web, en la app de Android y en el add-on de Kodi.') + '</p>' +
      '<p class="backup-actions"><button type="button" class="btn" data-backup-export>' + tr('Exportar') + '</button>' +
      '<label class="btn">' + tr('Importar') + '<input type="file" accept=".json,application/json" data-backup-import hidden></label></p></div>';
  }
  function backupData() {
    return Promise.all([
      api('api/status'),
      api('api/favorites'),
      api('api/groups').catch(function () { return {}; }),
      api('api/prefs').catch(function () { return {}; }),
      IN_WEB ? api('api/lists').catch(function () { return { own: [] }; }) : Promise.resolve(null),
    ]).then(function (r) {
      var texts = {};  // En la web, el contenido de las listas que vienen de un archivo
      ((r[4] && r[4].own) || []).forEach(function (l) { if (l.text) texts[l.key] = l.text; });
      var lists = (r[0].own || []).filter(function (l) { return l.url || texts[l.key]; }).map(function (l) {
        var item = { name: l.name, url: l.url || '', epg: l.epg || '', section: l.section || '' };
        if (l.off) item.off = true;
        if (!l.url) { item.file = l.file || 'lista.m3u'; item.text = texts[l.key]; }
        return item;
      });
      var data = { app: 'tdtonline', format: BACKUP_FORMAT, exported: new Date().toISOString(), from: HOST,
        lists: lists, favorites: r[1] || [], groups: r[2] || {}, prefs: r[3] || {}, lang: window.tdtLangChoice || 'auto' };
      if ((r[0].sources || []).length) {
        data.sources = {};
        r[0].sources.forEach(function (x) { data.sources[x.key] = !!x.on; });
      }
      return data;
    });
  }
  // Descargar un archivo. En la app de Android lo pone android.js, porque el WebView no descarga
  function saveFile(name, text) {
    if (window.tdtSaveFile) return window.tdtSaveFile(name, text);
    var blob = new Blob([text], { type: 'application/json' });
    var link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = name;
    document.body.appendChild(link);
    link.click();
    setTimeout(function () { URL.revokeObjectURL(link.href); link.parentNode.removeChild(link); }, 1000);
    return true;
  }
  function exportBackup(button) {
    button.disabled = true;
    backupData().then(function (data) {
      var d = new Date();
      var name = 'tdtonline-' + d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + '.json';
      if (saveFile(name, JSON.stringify(data, null, 2) + '\n') !== false) toast(tr('Ajustes exportados: {file}', { file: name }));
    }).catch(function (error) {
      toast(tr('No se ha podido exportar: {error}', { error: srv(error.message) }));
    }).then(function () { button.disabled = false; });
  }
  function cut(value, max) { return typeof value === 'string' ? value.trim().slice(0, max || 2000) : ''; }
  // Lo que se puede cargar del archivo aquí. Lo que no vale en este sitio se deja fuera y se cuenta
  function backupPlan(data) {
    var plan = { own: [], skipped: 0, favorites: [], groups: {}, prefs: {}, sources: null, lang: null };
    (Array.isArray(data.lists) ? data.lists : []).forEach(function (l) {
      if (!l || typeof l !== 'object') return;
      var item = { name: cut(l.name, 60), url: cut(l.url), epg: cut(l.epg), section: l.section === 'radio' || l.section === 'tv' ? l.section : '', off: l.off === true };
      var ok = (!item.url || /^https?:\/\//i.test(item.url)) && (!item.epg || /^https?:\/\//i.test(item.epg));
      if (!item.url && IN_WEB && typeof l.text === 'string' && l.text.indexOf('#EXTINF') >= 0) {
        item.file = cut(l.file, 120) || 'lista.m3u';
        item.text = l.text;
      } else if (!item.url) {
        ok = false;  // Una lista de un archivo solo se puede cargar en la web
      }
      if (!item.section && !IN_WEB) ok = false;  // El servidor no acepta listas nuevas sin elegir TV o radio
      if (ok && plan.own.length < 20) plan.own.push(item); else plan.skipped++;
    });
    plan.favorites = (Array.isArray(data.favorites) ? data.favorites : []).filter(function (id) {
      return typeof id === 'string' && id && id.length <= 120;
    }).slice(0, 500);
    if (data.groups && typeof data.groups === 'object') {
      Object.keys(data.groups).slice(0, 500).forEach(function (k) {
        if (k.length <= 120 && typeof data.groups[k] === 'boolean') plan.groups[k] = data.groups[k];
      });
    }
    // Las mismas comprobaciones que valid_pref del servidor (y el reproductor, uno de los que hay aquí).
    // Lo que no viene en el archivo, o no vale aquí, vuelve a su valor por defecto
    plan.prefs = { engine: 'auto', view: 'list', mini: false, collapsed: [], filter_tv: 'all', filter_radio: 'all' };
    plan.lang = 'auto';
    var prefs = data.prefs && typeof data.prefs === 'object' ? data.prefs : {};
    if (ENGINES.some(function (e) { return e[0] === prefs.engine; })) plan.prefs.engine = prefs.engine;
    if (prefs.view === 'list' || prefs.view === 'logos') plan.prefs.view = prefs.view;
    if (typeof prefs.mini === 'boolean') plan.prefs.mini = prefs.mini;
    if (Array.isArray(prefs.collapsed) && prefs.collapsed.length <= 600 && prefs.collapsed.every(function (v) { return typeof v === 'string' && v.length <= 150; })) {
      plan.prefs.collapsed = prefs.collapsed;
    }
    ['filter_tv', 'filter_radio'].forEach(function (k) {
      var v = prefs[k];
      if (typeof v === 'string' && (v === 'all' || v === 'fav' || (v.indexOf('g:') === 0 && v.length <= 150))) plan.prefs[k] = v;
    });
    // Las listas conocidas (TDTChannels…). Donde no las hay (Kodi y la app sin listas incluidas), el
    // servidor añade las activas como listas propias; la web sola no puede
    var known = (state.status.sources || []).map(function (x) { return x.key; });
    plan.fromSources = 0;  // Listas propias que saldrán de ahí
    if (data.sources && typeof data.sources === 'object' && (known.length || !IN_WEB)) {
      plan.sources = {};
      Object.keys(data.sources).slice(0, 50).forEach(function (k) {
        if (typeof data.sources[k] === 'boolean' && (!known.length || known.indexOf(k) >= 0)) plan.sources[k] = data.sources[k];
      });
      if (!known.length) plan.fromSources = Object.keys(plan.sources).filter(function (k) { return plan.sources[k]; }).length;
      if (!Object.keys(plan.sources).length) plan.sources = null;
    }
    if (data.lang === 'auto' || data.lang === 'es' || data.lang === 'en') plan.lang = data.lang;
    return plan;
  }
  function applyBackup(plan) {
    var steps = Promise.resolve();
    function then(fn) { steps = steps.then(fn); }
    then(function () { return api('api/lists', { own: plan.own }); });
    if (plan.sources) then(function () { return api('api/sources', plan.sources).catch(function () { /* Aquí no se pueden cambiar */ }); });
    then(function () { return api('api/groups', { reset: true }); });
    if (Object.keys(plan.groups).length) then(function () { return api('api/groups', { groups: plan.groups }); });
    // Favoritos: fuera los que no están en el archivo, dentro los que faltan y, al final, su orden
    then(function () {
      return api('api/favorites').then(function (current) {
        current = current || [];
        var chain = Promise.resolve();
        current.forEach(function (id) {
          if (plan.favorites.indexOf(id) < 0) chain = chain.then(function () { return api('api/favorites', { id: id, on: false }); });
        });
        plan.favorites.forEach(function (id) {
          if (current.indexOf(id) < 0) chain = chain.then(function () { return api('api/favorites', { id: id, on: true }); });
        });
        return chain.then(function () { return plan.favorites.length ? api('api/favorites', { order: plan.favorites }) : null; });
      });
    });
    then(function () { return api('api/prefs', plan.prefs).then(applyPrefs); });
    return steps;
  }
  function importBackup(input) {
    var file = input.files && input.files[0];
    if (!file) return;
    var reader = new FileReader();
    reader.onerror = function () { toast(tr('No se ha podido leer el archivo')); };
    reader.onload = function () {
      input.value = '';
      var data = null;
      try { data = JSON.parse(String(reader.result || '')); } catch (e) { /* No es JSON */ }
      if (!data || data.app !== 'tdtonline' || typeof data.format !== 'number') { toast(tr('El archivo no es una copia de los ajustes de TDT Online')); return; }
      if (data.format > BACKUP_FORMAT) { toast(tr('La copia es de una versión más nueva de TDT Online: actualiza para cargarla')); return; }
      var plan = backupPlan(data);
      // Con la pregunta de la app (ask), no la del navegador: en la app de Android esa sale con «La página
      // http://127.0.0.1 dice»
      ask({
        title: tr('¿Cargar la copia de los ajustes?'),
        text: tr('Tus listas, favoritos, grupos y preferencias se cambiarán por los del archivo (listas: {lists}; favoritos: {favs}).',
          { lists: plan.own.length + plan.fromSources, favs: plan.favorites.length }),
        ok: tr('Cargar'),
      }, function (yes) {
        if (!yes) return;
        toast(tr('Cargando la copia…'));
        applyBackup(plan).then(function () {
          toast(plan.skipped ? tr('Copia cargada. Se han dejado fuera las listas que no valen aquí ({n}): las de un archivo solo se pueden cargar en la web.', { n: plan.skipped }) : tr('Copia cargada'));
          setTimeout(function () {
            if (plan.lang !== (window.tdtLangChoice || 'auto') && window.tdtSetLang) window.tdtSetLang(plan.lang);  // Recarga
            else window.location.reload();
          }, 1500);
        }).catch(function (error) {
          toast(tr('No se ha podido cargar la copia: {error}', { error: srv(error.message) }));
        });
      });
    };
    reader.readAsText(file);
  }
  document.addEventListener('click', function (event) {
    var el = event.target.closest && event.target.closest('[data-backup-export]');
    if (el) exportBackup(el);
  });
  document.addEventListener('change', function (event) {
    if (event.target.hasAttribute && event.target.hasAttribute('data-backup-import')) importBackup(event.target);
  });
  // Idioma de la web: el del navegador (o el del móvil, en la app) o uno elegido. Cada idioma, con su nombre en él
  function languageSection() {
    if (!window.tdtSetLang) return '';
    var choice = window.tdtLangChoice || 'auto';
    var options = [['auto', tr(HOST === 'app' ? 'Automático (el del móvil)' : 'Automático (el del navegador)')], ['es', 'Español'], ['en', 'English']];
    return '<div class="modal-sec"><h3>' + tr('Idioma') + '</h3><label class="field"><select id="cfg-lang" aria-label="' + tr('Idioma') + '">' +
      options.map(function (o) { return '<option value="' + o[0] + '"' + (o[0] === choice ? ' selected' : '') + '>' + h(o[1]) + '</option>'; }).join('') +
      '</select></label><p class="muted" style="margin-top:8px">' + tr(HOST === 'app' ? 'Se recuerda en este móvil.' : 'Se recuerda en este navegador.') + '</p></div>';
  }
  // Logo de LocalCinema (su web/logo.svg), para que el botón se reconozca como esa app
  var LOCALCINEMA_LOGO = '<svg class="sibling-logo" viewBox="0 0 64 64" aria-hidden="true"><defs><linearGradient id="lc-logo-bg" x1="6" y1="2" x2="58" y2="62" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#2AA6FF"/><stop offset=".55" stop-color="#127BD5"/><stop offset="1" stop-color="#2B3FC7"/></linearGradient></defs>' +
    '<rect width="64" height="64" rx="15" fill="url(#lc-logo-bg)"/><path d="M20.5 14V49H45" fill="none" stroke="#fff" stroke-width="9" stroke-linecap="round" stroke-linejoin="round"/><path d="M33 18.5V35.5L47.5 27z" fill="#FFC53D" stroke="#FFC53D" stroke-width="3.5" stroke-linejoin="round"/></svg>';
  // Complementos de Kodi (al principio de Complementos): LocalCinema, solo si está instalado en este Kodi (aún no
  // está en el repositorio oficial, así que no se ofrece instalarlo). El servidor da su puerto, que se usa en el
  // enlace (misma dirección con la que se ha entrado) sin enseñarlo
  // En la cabecera, junto a TV y Radio: LocalCinema con su logo, si está instalado y su web en marcha
  function renderSiblingLink() {
    var sibling = IN_KODI && state.status && state.status.sibling;
    var link = document.getElementById('sibling-mode');
    if (!sibling || !sibling.running) {
      if (link) link.parentNode.removeChild(link);
      return;
    }
    var url = location.protocol + '//' + location.hostname + ':' + sibling.port + '/';
    if (!link) {
      link = document.createElement('a');
      link.id = 'sibling-mode';
      link.className = 'mode sibling-mode';
      document.querySelector('.modes').appendChild(link);
    }
    if (link.getAttribute('href') === url) return;
    link.href = url;
    link.title = tr('Abrir {name}', { name: sibling.name });
    link.innerHTML = LOCALCINEMA_LOGO + '<span>' + h(sibling.name) + '</span>';
  }
  function siblingSection() {
    var sibling = state.status.sibling;
    if (!sibling) return '';
    var url = location.protocol + '//' + location.hostname + ':' + sibling.port + '/';
    return '<div class="modal-sec"><h3>' + tr('Complementos de Kodi') + '</h3>' + (sibling.running ?
      '<a class="btn sibling-btn" href="' + h(url) + '">' + LOCALCINEMA_LOGO + tr('Abrir {name}', { name: h(sibling.name) }) + '</a><p class="muted" style="margin-top:8px">' + tr('Tus películas y series de Kodi.') + '</p>' :
      '<p class="muted">' + tr('{name} está instalado, pero su web está parada. Se inicia desde sus ajustes en Kodi.', { name: h(sibling.name) }) + '</p>') + '</div>';
  }

  // Perfiles de Kodi (solo en el add-on, con más de uno), como en Chrome: la foto del perfil activo en la cabecera
  // y, al tocarla, los demás para cambiar. Cada perfil tiene sus listas, favoritos y ajustes. Al cambiar, Kodi
  // para este servidor y arranca el del otro perfil: la web espera a que vuelva y recarga
  var LOCK = '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 10V7a5 5 0 0 1 10 0v3h1a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1zm2 0h6V7a3 3 0 0 0-6 0z"/></svg>';
  function kodiProfiles() { return IN_KODI && state.status && state.status.profiles; }
  // La foto que tiene en Kodi o, si no tiene, su inicial sobre un color sacado del nombre
  function avatar(profile, cls) {
    if (profile.photo) {
      return '<img class="avatar ' + cls + '" src="api/kodi/avatar?n=' + encodeURIComponent(profile.name) + '&v=' + encodeURIComponent(profile.photo) + '" alt="">';
    }
    var hue = 0;
    for (var i = 0; i < profile.name.length; i++) hue = (hue * 31 + profile.name.charCodeAt(i)) % 360;
    var initial = (profile.name.trim().charAt(0) || '?').toUpperCase();
    return '<span class="avatar ' + cls + '" style="background:hsl(' + hue + ',50%,42%)" aria-hidden="true">' + h(initial) + '</span>';
  }
  function currentProfile(p) {
    return p.list.filter(function (x) { return x.name === p.current; })[0] || { name: p.current, lock: 0, photo: '' };
  }
  function renderProfileButton() {
    var p = kodiProfiles();
    var button = document.getElementById('profile-btn');
    if (!p) {
      if (button) button.parentNode.removeChild(button);
      closeProfileMenu();
      return;
    }
    if (!button) {
      button = document.createElement('button');
      button.type = 'button';
      button.id = 'profile-btn';
      button.className = 'icon-btn profile-btn';
      button.setAttribute('aria-haspopup', 'true');
      button.setAttribute('aria-expanded', 'false');
      var cfg = document.getElementById('cfg-btn');
      cfg.parentNode.insertBefore(button, cfg);
    }
    var key = p.current + '|' + JSON.stringify(p.list);
    if (button.getAttribute('data-key') === key) return;  // Igual que antes: sin repintar la foto
    var label = tr('Perfil de Kodi: {name}', { name: p.current });
    button.setAttribute('data-key', key);
    button.title = label;
    button.setAttribute('aria-label', label);
    button.innerHTML = avatar(currentProfile(p), 'avatar-sm');
  }
  function openProfileMenu() {
    var p = kodiProfiles();
    var button = document.getElementById('profile-btn');
    if (!p || !button) return;
    closeProfileMenu();
    var me = currentProfile(p);
    var others = p.list.filter(function (x) { return x.name !== p.current; });
    var menu = document.createElement('div');
    menu.id = 'profile-menu';
    menu.className = 'profile-menu';
    menu.setAttribute('role', 'dialog');
    menu.setAttribute('aria-label', tr('Perfil de Kodi'));
    menu.innerHTML = '<div class="profile-me">' + avatar(me, 'avatar-lg') + '<b>' + h(me.name) + '</b><small>' + tr('Perfil de Kodi') + '</small></div>' +
      '<div class="profile-others"><small>' + tr('Otros perfiles') + '</small>' + others.map(function (x) {
        return '<button type="button" class="profile-item" data-profile="' + h(x.name) + '" data-lock="' + x.lock + '"' +
          (x.lock === 2 ? ' disabled title="' + h(tr('Este perfil se abre con el mando, desde la tele')) + '"' : '') + '>' +
          avatar(x, 'avatar-sm') + '<span class="profile-name">' + h(x.name) + '</span>' + (x.lock ? LOCK : '') + '</button>';
      }).join('') + '<div id="profile-code"></div></div>' +
      '<p class="profile-note">' + tr('Cada perfil tiene sus listas, favoritos y ajustes. Al cambiar, Kodi cambia de usuario también en la tele.') + '</p>';
    document.body.appendChild(menu);
    var box = button.getBoundingClientRect();
    menu.style.top = Math.round(box.bottom + 6) + 'px';
    menu.style.right = Math.max(8, Math.round(window.innerWidth - box.right)) + 'px';
    button.setAttribute('aria-expanded', 'true');
    var first = menu.querySelector('.profile-item:not([disabled])');
    if (first) first.focus();
  }
  function closeProfileMenu() {
    var menu = document.getElementById('profile-menu');
    if (!menu) return false;
    menu.parentNode.removeChild(menu);
    var button = document.getElementById('profile-btn');
    if (button) button.setAttribute('aria-expanded', 'false');
    return true;
  }
  window.addEventListener('resize', closeProfileMenu);
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && !askOpen && closeProfileMenu()) {
      var button = document.getElementById('profile-btn');
      if (button) button.focus();
    }
  });
  function chooseProfile(button) {
    var name = button.getAttribute('data-profile');
    var slot = document.getElementById('profile-code');
    if (button.getAttribute('data-lock') === '0') {
      closeProfileMenu();
      ask({ title: tr('¿Cambiar al perfil {name}?', { name: name }), ok: tr('Cambiar'),
        text: tr('Kodi cambiará de usuario también en la tele y se cortará lo que se esté viendo. La web vuelve sola en unos segundos.') },
      function (yes) { if (yes) switchProfile(name, null, null); });
      return;
    }
    if (!slot) return;
    var numeric = button.getAttribute('data-lock') === '1';
    slot.innerHTML = '<form class="profile-code" data-profile-form="' + h(name) + '"><label class="field">' + h(tr('Código de {name}', { name: name })) +
      '<input type="password" autocomplete="off" required maxlength="64"' + (numeric ? ' inputmode="numeric"' : '') + '></label>' +
      '<button type="submit" class="btn primary">' + tr('Cambiar') + '</button></form>';
    slot.querySelector('input').focus();
  }
  function switchProfile(name, code, button) {
    if (button) button.disabled = true;
    api('api/kodi/profile', code ? { name: name, code: code } : { name: name }).then(function (data) {
      if (data.same) { location.reload(); return; }
      waitProfile(name);
    }).catch(function (error) {
      if (button) button.disabled = false;
      toast(srv(error.message));
    });
  }
  // Mientras Kodi cambia de perfil, la web no responde (en una Raspberry Pi 3, unos 30 s)
  function waitProfile(name) {
    closeProfileMenu();
    closeSettings();
    stopPlayer();
    var box = document.createElement('div');
    box.className = 'ask show';
    box.innerHTML = '<div class="ask-box" role="alertdialog" aria-modal="true" aria-labelledby="profile-wait"><div class="spinner"></div>' +
      '<h3 id="profile-wait">' + h(tr('Cambiando al perfil {name}…', { name: name })) + '</h3>' +
      '<p>' + tr('Kodi está cambiando de usuario. La web vuelve sola en unos segundos.') + '</p></div>';
    document.body.appendChild(box);
    var started = Date.now();
    var warned = false;
    function next() {
      if (!warned && Date.now() - started > 90000) {
        warned = true;
        box.querySelector('p').textContent = tr('Kodi no ha vuelto todavía. Si TDT Online no está activado en el perfil {name}, la web no volverá hasta que cambies de perfil desde la tele.', { name: name });
      }
      setTimeout(poll, 3000);
    }
    function poll() {
      request('api/status', { credentials: 'same-origin', cache: 'no-store' }).then(function (response) {
        if (response.status === 401) return 'reload';  // El otro perfil tiene contraseña: la pide el navegador
        return response.ok ? response.json() : null;
      }).then(function (data) {
        // Hasta que Kodi para este servidor, responde aún el perfil de antes
        if (data === 'reload' || data && data.profiles && data.profiles.current === name) location.reload();
        else next();
      }, next);
    }
    setTimeout(poll, 3000);
  }
  // Listas de canales: las añadidas, cada una plegada con lo suyo dentro, y un desplegable para añadir más.
  // Las propias (una M3U por su dirección) van primero; las conocidas (TDTChannels, Free-TV…) después
  var openLists = {};  // Las que el usuario ha desplegado, para que sigan así al repintar los ajustes
  function sourcesSection() {
    var known = state.status.sources || [];
    var own = state.status.own || [];
    var items = own.map(ownListBox).concat(known.filter(function (x) { return x.on; }).map(knownListBox));
    var options = '<option value="">' + tr('Elige una…') + '</option><option value="own">' + tr('Lista propia (por su dirección)') + '</option>' +
      known.filter(function (x) { return !x.on; }).map(function (x) { return '<option value="' + h(x.key) + '">' + h(srv(x.name)) + '</option>'; }).join('');
    return '<div class="modal-sec"><h3>' + tr('Listas de canales') + '</h3>' +
      (items.length ? items.join('') : '<p class="muted">' + tr('No hay ninguna lista. Añade una para ver canales.') + '</p>') +
      '<label class="field list-add">' + tr('Añadir lista') + '<select data-list-add>' + options + '</select></label>' + suggestions() +
      '<p class="muted">' + (IN_WEB ? tr('Las listas se guardan solo en este navegador.') : tr('Si un canal está en varias listas, sale una sola vez con varias emisiones.')) +
      (IN_KODI ? ' ' + tr('Se guarda en los ajustes del add-on en Kodi.') : '') + '</p></div>';
  }
  // Listas que se pueden añadir con un toque (SUGGEST: local.js en la web, guide.py en Kodi, Channels.kt en la app): las que aún no están
  function suggestions() {
    var added = (state.status.own || []).map(function (x) { return x.url; });
    var list = (state.status.suggest || []).filter(function (x) { return added.indexOf(x.url) < 0; });
    if (!list.length) return '';
    return '<div class="suggest"><p class="muted">' + tr(list.length > 1 ? 'Para probar TDT Online, puedes añadir sus listas de demostración:' : 'Para probar TDT Online, puedes añadir su lista de demostración:') + '</p>' + list.map(function (x) {
      return '<button type="button" class="btn" data-suggest="' + h(x.url) + '">+ ' + h(srv(x.name)) + '</button>' + (x.note ? '<small>' + h(srv(x.note)) + '</small>' : '');
    }).join('') + '<small>' + tr('TDT Online no aloja los vídeos ni los audios: llegan de servidores públicos de prueba y de Internet Archive.') + ' <a href="static/legal.html">' + tr('Aviso legal') + '</a></small></div>';
  }
  function addSuggested(url, control) {
    var item = (state.status.suggest || []).filter(function (x) { return x.url === url; })[0];
    if (!item) return;
    setOwn((state.status.own || []).concat([{ name: srv(item.name), url: item.url, epg: item.epg || '', section: item.section }]),
      tr('{name}: añadida. Puede tardar un poco en aparecer.', { name: srv(item.name) }), control);
  }
  function listBox(key, title, summary, body, open, extra, off) {
    return '<details class="list-item' + (off ? ' off' : '') + '" data-list="' + h(key) + '"' + (open || openLists[key] ? ' open' : '') + '>' +
      '<summary><span><b>' + title + '</b><small>' + summary + '</small></span>' + (extra || '') + '</summary><div class="list-body">' + body +
      '<p class="list-actions"><button type="button" class="link-btn" data-list-remove="' + h(key) + '">' + tr('Quitar lista') + '</button></p></div></details>';
  }
  function knownListBox(item) {
    return listBox(item.key, h(srv(item.name)) + (item.tag ? listTag(item.tag) : ''), tr(item.key === 'radio' ? 'En la sección Radio' : 'Lista de canales conocida'),
      '<p>' + h(srv(item.note)) + '</p>' + (item.page ? '<p><a href="' + h(item.page) + '" target="_blank" rel="noopener noreferrer">' + tr('Su web') + '</a></p>' : ''));
  }
  function ownListBox(item) {
    var host = (/^https?:\/\/([^\/?#]+)/i.exec(item.url) || [])[1];
    var where = item.file ? tr('Archivo') + ' ' + h(item.file) : h(host || '');
    var summary = item.off ? tr('Desactivada: no se descarga ni se ven sus canales') :
      !host && !item.file ? tr('Sin dirección: despliégala para ponerla') : !item.section ? tr('Falta elegir si es de TV o de radio: no se carga') :
      pendingLists[item.key] ? '<span class="spinner inline"></span>' + tr('Descargando…') :
      item.error ? '<span class="list-error">' + h(srv(item.error)) + '</span>' :
      (item.section === 'radio' ? 'Radio' : 'TV') + ' · ' + where + (typeof item.n === 'number' ? ' · ' + countText(item) : '');
    var fromFile = IN_WEB ? '<label class="field">' + tr('O un archivo de lista de tu equipo') + '<input type="file" accept=".m3u,.m3u8,.json,.w3u,.tv,.radio,.pls,.xspf,.txt,audio/x-mpegurl,application/vnd.apple.mpegurl,application/json,text/plain" data-own-file></label>' +
      (item.file ? '<p class="muted">' + tr('Ahora: {file}. Se lee una vez y se guarda en este navegador.', { file: h(item.file) }) + '</p>' : '') : '';
    var name = ownName(item.name);
    return listBox(item.key, h(name) + listTag(name), summary,
      '<label class="field">' + tr('Nombre') + '<input type="text" maxlength="60" data-own-field="name" value="' + h(name) + '"></label>' +
      '<label class="field">' + tr('Dirección de la lista') + '<input type="url" inputmode="url" autocomplete="off" placeholder="https://…/' + tr('lista') + '.m3u" data-own-field="url" value="' + h(item.url) + '"></label>' +
      fromFile +
      '<label class="field">' + tr('Guía XMLTV (opcional)') + '<input type="url" inputmode="url" autocomplete="off" placeholder="' + tr('Si la lista no la anuncia') + '" data-own-field="epg" value="' + h(item.epg) + '"></label>' +
      '<p class="muted">' + tr('Formatos: M3U, JSON (W3U o una lista de canales), Enigma2, PLS, XSPF o una dirección por línea.') + '</p>' +
      '<div class="field">' + tr('¿Qué tiene la lista?') + '<div class="own-section">' + [['tv', 'Canales de TV'], ['radio', 'Emisoras de radio']].map(function (o) {
        var on = item.section ? item.section === o[0] : o[0] === 'tv';  // Sin elegir: TV, lo normal
        return '<label class="check"><input type="radio" name="own-section-' + h(item.key) + '" value="' + o[0] + '" data-own-section' + (on ? ' checked' : '') + '><span>' + tr(o[1]) + '</span></label>';
      }).join('') + '</div></div>' +
      '<p class="muted">' + tr(IN_WEB ? 'Solo se ven los canales en HLS (.m3u8) por https que dejan verse desde otra web; las listas de radio, también con audio directo (MP3, AAC…). La dirección de la lista también tiene que dejarse leer desde otra web: si no, sube el archivo.' :
        'Las de TV salen en TV y solo se ven los canales en HLS (.m3u8) o que se abren en el navegador. Las de radio salen en Radio, también con audio directo (MP3, AAC, Icecast…).') + '</p>' +
      '<p><button type="button" class="btn primary" data-own-save="' + h(item.key) + '">' + tr('Guardar') + '</button></p>', (!item.url && !item.file) || !item.section,
      '<button type="button" class="own-toggle' + (item.off ? '' : ' on') + '" data-own-toggle="' + h(item.key) + '" role="switch" aria-checked="' + !item.off + '" title="' + tr(item.off ? 'Activar la lista' : 'Desactivar la lista') + '" aria-label="' + tr(item.off ? 'Activar la lista' : 'Desactivar la lista') + '"><span></span></button>', item.off);
  }
  function countText(item) {
    return tr(item.section === 'radio' ? (item.n === 1 ? '1 emisora' : '{n} emisoras') : (item.n === 1 ? '1 canal' : '{n} canales'), { n: item.n });
  }
  // Listas propias recién añadidas (o con otra dirección) que se están descargando: clave -> true.
  // Se pregunta al servidor hasta que cada una tiene canales (n) o un error, y se avisa
  var pendingLists = {};
  var watchTimer = null, watchTries = 0;
  var loadingKeys = {};  // Las que se estaban descargando la última vez que se miró
  // Lista propia que aún no se ha descargado nunca (ni canales ni error): se está descargando
  function listLoading(item) {
    return !!((item.url || item.file) && item.section && !item.off && item.n == null && !item.error);
  }
  // Las listas propias de la sección que se ve (TV o radio), con lo que se sabe de cada una
  function sectionLists() {
    var mode = isRadio() ? 'radio' : 'tv';
    return (state.status.own || []).filter(function (x) { return (x.url || x.file) && x.section === mode && !x.off; });
  }
  // Estado de cada lista de la sección: descargando, canales que trae o por qué no se ha podido
  function listStates(lists) {
    return '<ul class="list-states">' + lists.map(function (x) {
      var what = listLoading(x) ? '<span class="spinner inline"></span>' + tr('Descargando…') :
        x.error ? '<span class="list-error">' + h(srv(x.error)) + '</span>' :
        x.n === 0 ? '<span class="list-error">' + tr(x.section === 'radio' ? 'No trae ninguna emisora que se pueda oír aquí' : 'No trae ningún canal que se pueda ver aquí') + '</span>' :
        typeof x.n === 'number' ? countText(x) : '';
      return '<li><b>' + h(ownName(x.name)) + '</b>' + listTag(ownName(x.name)) + '<span>' + what + '</span></li>';
    }).join('') + '</ul>';
  }
  function watchLists() {
    clearTimeout(watchTimer);
    var own = state.status.own || [];
    var done = false;
    // Las que estaban descargándose y ya han acabado (con canales o con error): hay que recargar
    var nowLoading = {}, fresh = false;
    own.forEach(function (x) { if (listLoading(x)) { nowLoading[x.key] = true; if (!loadingKeys[x.key]) fresh = true; } });
    Object.keys(loadingKeys).forEach(function (key) { if (!nowLoading[key]) done = true; });
    loadingKeys = nowLoading;
    if (fresh) watchTries = 0;
    Object.keys(pendingLists).forEach(function (key) {
      var item = own.filter(function (x) { return x.key === key; })[0];
      if (!item) { delete pendingLists[key]; return; }  // Quitada mientras tanto
      var name = ownName(item.name);
      if (item.error) {
        toast(tr('No se ha podido añadir {name}: {error}', { name: name, error: srv(item.error) }), 8000);
      } else if (item.n === 0) {
        toast(tr(item.section === 'radio' ? 'No se ha podido añadir {name}: no trae ninguna emisora que se pueda oír aquí' :
          'No se ha podido añadir {name}: no trae ningún canal que se pueda ver aquí', { name: name }), 8000);
      } else if (typeof item.n === 'number') {
        toast(tr('{name}: añadida, con {count}', { name: name, count: countText(item) }));
        markNew(item.section, true);
      } else {
        return;  // Aún descargando
      }
      delete pendingLists[key];
      done = true;
    });
    var left = Object.keys(pendingLists).length + Object.keys(loadingKeys).length;
    if (left && ++watchTries > 60) {  // Unos tres minutos: el servidor sigue, pero se deja de esperar aquí
      toast(tr('La lista está tardando mucho: seguirá descargándose y aparecerá cuando acabe'), 8000);
      pendingLists = {};
      left = 0;
    }
    // Sincronizando: el servidor descarga listas o guías, o aún lee la guía guardada al arrancar.
    // Mientras, la barra lo dice y se pregunta cada poco; al acabar, canales y programación al día
    var syncing = syncNow();
    if (syncWas && !syncing) done = true;
    syncWas = syncing;
    syncBar();
    if (done) {
      state.groupsDirty = true;
      load().then(function () {
        // En una sección vacía: a la de la lista nueva (la de Radio ya se ve si había que mostrarla)
        var target = switchTo;
        switchTo = null;
        if (target && target !== state.mode && !(state.channels || []).length) location.hash = target === 'radio' ? '#/radio' : '#/';
        if (!document.getElementById('cfg').hidden) openSettings();
        return loadNow();
      });
    }
    if (left || syncing) watchTimer = setTimeout(function () { loadStatus().then(watchLists); }, syncing && !left ? 2500 : 3000);
  }
  var syncWas = false;
  var syncExpected = 0;  // Se acaba de pedir una actualización: el servidor tarda un poco en decir que ha empezado
  function syncNow() {
    var s = state.status || {};
    if (s.busy) syncExpected = 0;
    return !!(s.busy || s.epgLoading || Object.keys(loadingKeys).length || (syncExpected && Date.now() - syncExpected < 10000));
  }
  // Tras pedir una actualización: la barra hasta que acabe y, al acabar, canales y programación al día
  function expectSync() {
    syncExpected = Date.now();
    watchLists();
  }
  // Barra pequeña abajo mientras se sincroniza (no tapa nada ni hay que cerrarla); sin conexión, la otra
  function syncBar() {
    var bar = document.getElementById('sync-bar');
    var show = syncNow() && !document.getElementById('net-bar');
    if (!show) {
      if (bar) bar.parentNode.removeChild(bar);
      return;
    }
    if (!bar) {
      bar = document.createElement('div');
      bar.id = 'sync-bar';
      bar.className = 'sync-bar';
      bar.setAttribute('role', 'status');
      document.body.appendChild(bar);
    }
    var s = state.status || {};
    bar.innerHTML = '<span class="spinner inline"></span>' + tr(s.epgLoading && !s.busy ? 'Cargando la programación guardada…' : 'Actualizando listas y programación…');
  }
  // La lista propia que trae la app recién instalada se llama «Mi lista»: en inglés, «My list»
  function ownName(name) {
    return name === 'Mi lista' ? tr('Mi lista') : name;
  }
  function afterListsChange(status, message, downloading) {
    state.status = status;
    toast(message);
    state.groupsDirty = true;
    return load().then(function () {
      // Recién añadida: la lista llega cuando acaba la descarga
      if (downloading) setTimeout(function () { load(); }, 20000);
      if (!document.getElementById('cfg').hidden) openSettings();
    });
  }
  function setSource(key, value, control) {
    var body = {};
    body[key] = value;
    control.disabled = true;
    api('api/sources', body).then(function (status) {
      var item = (status.sources || []).filter(function (x) { return x.key === key; })[0];
      return afterListsChange(status, tr(value ? '{name}: añadida. Puede tardar un poco en aparecer.' : '{name}: quitada', { name: item ? srv(item.name) : key }), value);
    }).catch(function (error) {
      control.disabled = false;
      toast(srv(error.message));
    });
  }
  function setOwn(list, message, control) {
    if (control) control.disabled = true;
    var before = (state.status.own || []).map(function (x) { return x.key; });
    api('api/lists', { own: list }).then(function (status) {
      // La nueva, o la que ha cambiado de dirección (otra clave), queda desplegada y se espera a su descarga
      var fresh = [];
      (status.own || []).forEach(function (x) {
        if (before.indexOf(x.key) >= 0) return;
        openLists[x.key] = true;
        if ((x.url || x.file) && x.section) {
          pendingLists[x.key] = true;
          fresh.push(ownName(x.name));
        }
      });
      if (fresh.length) watchTries = 0;
      return afterListsChange(status, fresh.length ? tr('Descargando {name}…', { name: fresh.join(', ') }) : message, false).then(watchLists);
    }).catch(function (error) {
      if (control) control.disabled = false;
      toast(srv(error.message));
    });
  }
  // Activar o desactivar una lista: sigue configurada, pero desactivada no se descarga ni se ven sus canales
  function toggleOwn(key, control) {
    var own = state.status.own || [];
    var item = own.filter(function (x) { return x.key === key; })[0];
    if (!item) return;
    var off = !item.off;
    if (!off && item.n) markNew(item.section);
    setOwn(own.map(function (x) {
      return x.key === key ? { key: x.key, name: x.name, url: x.url, file: x.file, epg: x.epg, section: x.section, off: off } : x;
    }), tr(off ? '{name}: desactivada' : '{name}: activada', { name: ownName(item.name) }), control);
  }
  function saveOwn(key, button) {
    var box = button.closest('[data-list]');
    var edited = {};
    var fields = box.querySelectorAll('[data-own-field]');
    for (var i = 0; i < fields.length; i++) edited[fields[i].getAttribute('data-own-field')] = fields[i].value.trim();
    var section = box.querySelector('[data-own-section]:checked');
    edited.section = section ? section.value : '';
    if (edited.url && !/^https?:\/\//i.test(edited.url)) { toast(tr('La dirección tiene que empezar por http:// o https://')); return; }
    if (!edited.section) { toast(tr('Elige si la lista tiene canales de TV o emisoras de radio')); return; }
    var picker = box.querySelector('[data-own-file]');
    var file = picker && picker.files && picker.files[0];
    function done(text) {
      var list = (state.status.own || []).map(function (x) {
        if (x.key !== key) return x;
        var item = { key: key, name: edited.name, url: file ? '' : edited.url, epg: edited.epg, section: edited.section, off: !!x.off };
        if (file) { item.file = file.name; item.text = text; } else if (x.file && !edited.url) { item.file = x.file; }
        return item;
      });
      setOwn(list, tr(edited.url || file ? 'Lista guardada. Puede tardar un poco en aparecer.' : 'Lista guardada'), button);
    }
    if (!file) { done(null); return; }
    // Archivo de la lista: se lee aquí y local.js lo guarda en el navegador
    var reader = new FileReader();
    reader.onload = function () { done(String(reader.result || '')); };
    reader.onerror = function () { toast(tr('No se ha podido leer el archivo')); };
    reader.readAsText(file);
  }
  function groupsSection() {
    var blocks = [['Listas propias', function (g) { return g.sec === 'own'; }],
      ['España', function (g) { return g.sec === 'es'; }], ['Temáticos', function (g) { return g.sec === 'tem'; }],
      ['Internacional', function (g) { return g.sec === 'int' && (g.s === 'tdt' || g.s === 'radio'); }],
      ['Otros países', function (g) { return g.sec === 'int' && g.s !== 'tdt' && g.s !== 'radio'; }]];
    var counts = {};
    state.channels.forEach(function (c) { counts[c.g] = (counts[c.g] || 0) + 1; });
    var shown = state.groups.filter(function (g, i) { return groupVisible(i); }).length;
    var html = '<div class="modal-sec"><h3>' + tr(isRadio() ? 'Grupos que se ven en Radio' : 'Grupos que se ven en TV') + '</h3><p class="muted">' +
      tr('{shown} de {total} grupos. Los ocultos no salen en «Todos» ni al cambiar de canal, pero sí en el buscador y en Favoritos.', { shown: shown, total: state.groups.length }) +
      (IN_KODI ? ' ' + tr('Se guarda en Kodi para todos los navegadores.') : '') + '</p>';
    // Cada bloque plegado, con cuántos de sus grupos se ven; se despliega para elegirlos
    blocks.forEach(function (block) {
      var items = '';
      state.groups.forEach(function (g, i) {
        if (!block[1](g)) return;
        items += '<label class="check"><input type="checkbox" data-group="' + i + '"' + (groupVisible(i) ? ' checked' : '') + '><span>' + h(gname(g.n)) + ' <small>' + (counts[i] || 0) + '</small></span></label>';
      });
      if (items) {
        var key = 'groups:' + block[0];
        html += '<details class="list-item" data-list="' + h(key) + '"' + (openLists[key] ? ' open' : '') + '><summary><span><b>' + h(tr(block[0])) + '</b><small data-group-count></small></span></summary>' +
          '<div class="list-body"><p class="groups-head"><button type="button" class="link-btn" data-groups-all>' + tr('Todos') + '</button><button type="button" class="link-btn" data-groups-none>' + tr('Ninguno') + '</button></p>' +
          '<div class="checks">' + items + '</div></div></details>';
      }
    });
    return html + '<p><button type="button" class="btn" data-groups-reset>' + tr('Volver a lo de por defecto') + '</button></p></div>';
  }
  function setGroups(changes) {
    // Un grupo que vuelve a su valor por defecto deja de guardarse (null)
    var body = {};
    Object.keys(changes).forEach(function (index) {
      var g = state.groups[Number(index)];
      var visible = changes[index];
      var key = prefKey(g.n);
      body[key] = visible === (g.d !== 0) ? null : visible;
      if (body[key] === null) delete state.groupPrefs[key];
      else state.groupPrefs[key] = visible;
    });
    state.groupsDirty = true;
    return api('api/groups', { groups: body }).then(function (prefs) { state.groupPrefs = prefs; }).catch(function (error) { toast(tr('No se ha podido guardar: {error}', { error: srv(error.message) })); });
  }
  function refreshGroupChecks() {
    var boxes = document.querySelectorAll('#cfg [data-group]');
    for (var i = 0; i < boxes.length; i++) boxes[i].checked = groupVisible(Number(boxes[i].getAttribute('data-group')));
    // En cada bloque plegado: cuántos de sus grupos se ven
    var counts = document.querySelectorAll('#cfg [data-group-count]');
    for (var j = 0; j < counts.length; j++) {
      var checks = counts[j].closest('details').querySelectorAll('[data-group]');
      var on = 0;
      for (var k = 0; k < checks.length; k++) if (checks[k].checked) on++;
      counts[j].textContent = on === checks.length ? tr('Se ven los {n}', { n: on }) : tr('Se ven {n} de {total}', { n: on, total: checks.length });
    }
  }
  function closeSettings() {
    var modal = document.getElementById('cfg');
    if (modal.hidden) return;
    modal.hidden = true;
    if (state.groupsDirty) {
      state.groupsDirty = false;
      if (state.filter !== 'all' && state.filter !== 'fav' && !groupVisible(Number(state.filter))) state.filter = 'all';
      if (!player.channel) renderHome();
    }
  }
  function loadStatus() {
    return api('api/status').then(function (data) { state.status = data; checkVersion(data.version); netBar(); renderProfileButton(); renderSiblingLink(); }).catch(function () { /* Se reintenta luego */ });
  }

  // Sin conexión: el aparato no tiene red (navigator.onLine) o el servidor no ha podido descargar nada por la red.
  // Se ve la última copia guardada; al volver la conexión se descarga lo que faltaba y se reintenta el canal
  var netClosed = false;  // Cerrada a mano: no vuelve a salir hasta la próxima vez que se vaya la conexión
  function netBar() {
    var off = navigator.onLine === false || !!(state.status && state.status.offline);
    var bar = document.getElementById('net-bar');
    if (!off || netClosed) {
      if (bar) bar.parentNode.removeChild(bar);
      return;
    }
    if (!bar) {
      bar = document.createElement('div');
      bar.id = 'net-bar';
      bar.className = 'reload-bar net-bar';
      bar.setAttribute('role', 'status');
      document.body.appendChild(bar);
    }
    bar.innerHTML = '<span class="net-dot" aria-hidden="true"></span><span><b>' + tr('Sin conexión a Internet') + '</b><small>' +
      tr(state.channels.length || (state.data.tv && state.data.tv.channels.length) ? 'Se ve la última lista guardada. Los canales no se podrán ver hasta que vuelva.' : 'Las listas se descargarán en cuanto vuelva.') +
      '</small></span><button type="button" class="reload-close" aria-label="' + tr('Cerrar') + '">×</button>';
    bar.querySelector('.reload-close').addEventListener('click', function () {
      netClosed = true;
      netBar();
    });
  }
  window.addEventListener('offline', function () {
    netClosed = false;
    netBar();
  });
  window.addEventListener('online', function () {
    if (player.reconnect) player.reconnect();  // Un canal cortado: ya, sin esperar a su turno
    var wasOffline = !!document.getElementById('net-bar') || netClosed || (state.status && state.status.offline);
    var bar = document.getElementById('net-bar');
    if (bar) bar.parentNode.removeChild(bar);
    netClosed = false;
    if (!wasOffline) return;
    toast(tr('Conexión recuperada'));
    var retry = document.querySelector('#stage [data-offline-retry], .mini [data-offline-retry]');
    if (retry) retry.click();
    loadStatus().then(function () {
      if (!state.status.offline && !state.status.error) return;
      return api('api/refresh', {}).then(function (data) {
        state.status = data;
        expectSync();
      });
    }).catch(function () { /* Se reintenta luego */ });
  });

  // Navegación
  var lastRoute = '';
  // Pintar miles de tarjetas bloquea la página un momento: antes se enseña un spinner y se espera a que
  // el navegador lo pinte. La animación del spinner la mueve el navegador aparte y sigue girando
  function showLoading(text) {
    app.innerHTML = '<div class="loading" role="status"><div class="spinner"></div><p>' + h(text) + '</p></div>';
  }
  function afterPaint() {
    return new Promise(function (resolve) {
      requestAnimationFrame(function () { setTimeout(resolve, 0); });
    });
  }
  function route(force) {
    var hash = location.hash || '#/';
    if (!force && hash === lastRoute) return;
    lastRoute = hash;
    var radio = /^#\/radio(\/|$)/.test(hash);
    var match = hash.match(/^#\/(?:canal|radio)\/(.+)$/);
    var mode = radio ? 'radio' : 'tv';
    var switching = mode !== state.mode;  // Paso de TV a Radio o al revés
    if (switching) {
      leaveChannel();  // Antes de quitar el reproductor de la página
      showLoading(tr(radio ? 'Cargando emisoras…' : 'Cargando canales…'));
    }
    setMode(mode).then(function () {
      return switching ? afterPaint() : null;
    }).then(function () {
      if (hash !== lastRoute) return;  // Mientras se cargaba la radio se ha ido a otra parte
      var channel = match && state.byId[decodeURIComponent(match[1])];
      if (channel) {
        if (force && player.channel === channel) { updateFavButtons(); return; }
        renderChannel(channel);
        return;
      }
      renderHome();
    }).catch(function (error) {
      app.innerHTML = '<p class="empty">' + h(error.message ? srv(error.message) : tr('No se puede cargar la lista')) + '.</p>';
    });
  }
  function updateFavButtons() {
    var buttons = app.querySelectorAll('[data-fav]');
    for (var i = 0; i < buttons.length; i++) {
      var on = state.favs.indexOf(buttons[i].getAttribute('data-fav')) >= 0;
      buttons[i].setAttribute('aria-pressed', String(on));
      buttons[i].title = tr(on ? 'Quitar de favoritos' : 'Añadir a favoritos');
    }
  }

  document.addEventListener('click', function (event) {
    var t = event.target;
    var el;
    if (!t.closest('#profile-menu, #profile-btn')) closeProfileMenu();  // Tocar fuera lo cierra
    if ((el = t.closest('[data-groups-all], [data-groups-none]'))) {
      var all = el.hasAttribute('data-groups-all');
      var box = el.closest('.list-body');
      var inputs = box ? box.querySelectorAll('[data-group]') : [];
      var changes = {};
      for (var i = 0; i < inputs.length; i++) changes[inputs[i].getAttribute('data-group')] = all;
      setGroups(changes);
      refreshGroupChecks();
      return;
    }
    if (t.closest('[data-groups-reset]')) {
      state.groupsDirty = true;
      api('api/groups', { reset: true }).then(function (prefs) { state.groupPrefs = prefs; refreshGroupChecks(); toast(tr('Grupos por defecto')); });
      return;
    }
    if ((el = t.closest('[data-fav]'))) {
      event.preventDefault();
      var id = el.getAttribute('data-fav');
      setFav(id, state.favs.indexOf(id) < 0);
    } else if ((el = t.closest('[data-filter]'))) {
      setFilter(el.getAttribute('data-filter'));
      state.ordering = false;
      if ((location.hash || '#/') !== homeHash()) location.hash = homeHash();
      else renderHome();
    } else if ((el = t.closest('[data-fold]'))) {
      var key = el.getAttribute('data-fold');
      setFolded(key, state.collapsed.indexOf(key) < 0);
      saveFolded();
    } else if ((el = t.closest('[data-fold-all]'))) {
      var fold = el.getAttribute('data-fold-all') === 'fold';
      foldKeys().forEach(function (k) { setFolded(k, fold); });
      saveFolded();
      window.scrollTo(0, 0);
    } else if ((el = t.closest('[data-view]'))) {
      var view = el.getAttribute('data-view');
      if (view !== state.view) {
        var y = window.scrollY;
        setView(view);
        renderHome();
        window.scrollTo(0, y);
      }
    } else if ((el = t.closest('[data-order]'))) {
      state.ordering = !state.ordering;
      renderHome();
    } else if ((el = t.closest('[data-move]'))) {
      event.preventDefault();
      moveFav(el.getAttribute('data-id'), Number(el.getAttribute('data-move')));
    } else if (t.closest('[data-reconnect-now]') && player.reconnect) {
      player.reconnect();
    } else if (t.closest('[data-retry]') && (player.channel || player.mini)) {
      play(player.channel || player.mini.channel, player.srcIndex, { noAdvance: true });
    } else if ((el = t.closest('.prog'))) {
      el.classList.toggle('open');
    } else if (t.closest('#cast-btn') && player.channel) {
      startCast();
    } else if (t.closest('[data-cast-stop]') && !t.closest('#cast')) {
      stopCast();
      if (player.channel) play(player.channel, player.srcIndex, { noAdvance: true });
    } else if (t.closest('#kodi-btn') && player.channel) {
      var source = player.channel.src[player.srcIndex];
      api('api/kodi/play', { source: source.id }).then(function () {
        toast(tr('Enviado a la tele'));
        stopPlayer();
        stageMessage('<p>' + tr('Se está viendo en la tele.') + '</p><button type="button" class="btn primary" data-retry>' + tr('Ver aquí') + '</button>');
      }).catch(function (error) { toast(srv(error.message)); });
    } else if ((el = t.closest('[data-own-toggle]'))) {
      event.preventDefault();  // Está en la cabecera: que no despliegue ni pliegue la lista
      toggleOwn(el.getAttribute('data-own-toggle'), el);
    } else if ((el = t.closest('[data-list-remove]'))) {
      var removed = el.getAttribute('data-list-remove');
      var own = state.status.own || [];
      var mine = own.filter(function (x) { return x.key === removed; })[0];
      if (mine) setOwn(own.filter(function (x) { return x !== mine; }), tr('{name}: quitada', { name: ownName(mine.name) }), el);
      else setSource(removed, false, el);
    } else if ((el = t.closest('[data-suggest]'))) {
      addSuggested(el.getAttribute('data-suggest'), el);
    } else if ((el = t.closest('[data-own-save]'))) {
      saveOwn(el.getAttribute('data-own-save'), el);
    } else if (t.closest('#profile-btn')) {
      if (!closeProfileMenu()) openProfileMenu();
    } else if ((el = t.closest('[data-profile]'))) {
      chooseProfile(el);
    } else if ((el = t.closest('[data-cfg-tab]'))) {
      showSettingsTab(el.getAttribute('data-cfg-tab'));
    } else if (t.closest('#cfg-btn, [data-open-cfg]')) {
      cfgTab = 'lists';  // Se abre por la primera
      loadStatus().then(openSettings);
    } else if (t.closest('[data-close]') || t.id === 'cfg') {
      closeSettings();
    } else if (t.closest('[data-refresh]')) {
      api('api/refresh', {}).then(function (data) {
        state.status = data;
        toast(tr('Actualizando canales y guía…'));
        closeSettings();
        expectSync();
      }).catch(function (error) { toast(srv(error.message)); });
    }
  });
  document.addEventListener('submit', function (event) {
    var form = event.target.closest && event.target.closest('[data-profile-form]');
    if (!form) return;
    event.preventDefault();
    var code = form.querySelector('input').value;
    if (code) switchProfile(form.getAttribute('data-profile-form'), code, form.querySelector('button'));
  });
  document.addEventListener('change', function (event) {
    var t = event.target;
    if (t.hasAttribute && t.hasAttribute('data-list-add')) {
      if (t.value === 'own') setOwn((state.status.own || []).concat([{ name: tr('Mi lista'), url: '', epg: '', section: 'tv' }]), tr('Lista añadida: pon su dirección'), t);
      else if (t.value) setSource(t.value, true, t);
    } else if (t.hasAttribute && t.hasAttribute('data-group')) {
      var change = {};
      change[t.getAttribute('data-group')] = t.checked;
      setGroups(change);
      refreshGroupChecks();
    } else if (t.id === 'cfg-lang' && window.tdtSetLang) {
      window.tdtSetLang(t.value);  // Recarga la página en el idioma elegido
    } else if (t.hasAttribute && t.hasAttribute('data-plugin-option')) {
      var option = pluginOption(t.getAttribute('data-plugin-option'));
      if (option) option.set(option.type === 'select' ? t.value : t.checked);
      var card = t.closest('.plugin-card');
      var badge = card && card.querySelector('.plugin-state');
      if (badge) {  // Activado si queda alguno encendido
        var on = !!card.querySelector('input[data-plugin-option]:checked');
        badge.classList.toggle('on', on);
        badge.textContent = tr(on ? 'Activado' : 'Apagado');
      }
    } else if (t.id === 'src-select' && player.channel) {
      play(player.channel, Number(t.value), { noAdvance: true });
    } else if (t.id === 'engine-select' && player.channel) {
      setEngine(t.value);
      play(player.channel, player.srcIndex, { noAdvance: true });
    }
  });
  // «toggle» no sube por el documento: se escucha en la captura
  document.addEventListener('toggle', function (event) {
    var t = event.target;
    if (t.hasAttribute && t.hasAttribute('data-list')) openLists[t.getAttribute('data-list')] = t.open;
  }, true);
  // Servidores de logos que no admiten CORS (Samsung TV+…): se recuerdan 7 días para pedirles los logos
  // directamente, sin el intento con CORS
  var NO_CORS_KEY = 'tdtonline:nocors';
  var NO_CORS_DAYS = 7;
  var noCors = null;
  function logoHost(url) {
    var m = /^https?:\/\/([^\/?#]+)/i.exec(url);
    return m ? m[1].toLowerCase() : '';
  }
  function loadNoCors() {
    if (noCors) return noCors;
    noCors = {};
    try {
      var saved = JSON.parse(readStore(NO_CORS_KEY) || '{}');
      var limit = Date.now() - NO_CORS_DAYS * 86400000;
      Object.keys(saved).forEach(function (host) { if (saved[host] > limit) noCors[host] = saved[host]; });
    } catch (e) { /* Copia dañada: se empieza de cero */ }
    return noCors;
  }
  function noCorsHost(url) {
    var host = logoHost(url);
    return !!host && !!loadNoCors()[host];
  }
  function markNoCors(url) {
    var host = logoHost(url);
    if (!host) return;
    loadNoCors()[host] = Date.now();
    writeStore(NO_CORS_KEY, JSON.stringify(noCors));
  }
  // Fondo de cada logo: blanco (por defecto) u oscuro (el del panel). Un logo con fondo transparente va sobre el
  // que le dé más contraste, según el color de sus puntos: blanco, amarillo o dorado van sobre oscuro; negro,
  // azul o rojo, sobre blanco. Se mira una miniatura de 48×48, solo si se pueden leer sus puntos (api/logo o CORS)
  var TONE_SIZE = 48;
  var PANEL_LUM = 0.0137;  // Luminancia de --panel (#18202a)
  var toneCanvas = null;
  var linearLut = null;
  function canReadLogo(img) {
    return img.hasAttribute('crossorigin') || /^api\/logo\?/.test(img.getAttribute('src') || '');
  }
  function logoNeedsDark(img) {
    if (!canReadLogo(img)) return null;
    try {
      if (!linearLut) {
        linearLut = [];
        for (var c = 0; c < 256; c++) linearLut[c] = c <= 10 ? c / 255 / 12.92 : Math.pow((c / 255 + 0.055) / 1.055, 2.4);
      }
      if (!toneCanvas) { toneCanvas = document.createElement('canvas'); toneCanvas.width = TONE_SIZE; toneCanvas.height = TONE_SIZE; }
      var ctx = toneCanvas.getContext('2d', { willReadFrequently: true });
      ctx.clearRect(0, 0, TONE_SIZE, TONE_SIZE);
      ctx.drawImage(img, 0, 0, TONE_SIZE, TONE_SIZE);
      var px = ctx.getImageData(0, 0, TONE_SIZE, TONE_SIZE).data;
      var clear = 0, weight = 0, onWhite = 0, onDark = 0;
      for (var i = 0; i < px.length; i += 4) {
        var a = px[i + 3];
        if (a < 24) { clear++; continue; }
        var lum = 0.2126 * linearLut[px[i]] + 0.7152 * linearLut[px[i + 1]] + 0.0722 * linearLut[px[i + 2]];
        var w = a / 255;
        weight += w;
        onWhite += w * Math.log(1.05 / (lum + 0.05));  // Contraste con el blanco (en escala logarítmica)
        onDark += w * Math.log((lum + 0.05) / (PANEL_LUM + 0.05));  // Contraste con el panel
      }
      // Con fondo propio (casi sin transparencia) se queda en blanco; si no, el de más contraste (con margen)
      if (clear / (TONE_SIZE * TONE_SIZE) < 0.15 || !weight) return false;
      return onDark / weight > onWhite / weight + 0.15;
    } catch (e) {
      return null;  // Lienzo bloqueado por CORS u otro fallo: se queda como está
    }
  }
  // Lo decidido para cada logo (por su dirección) se guarda en el navegador: 1 oscuro, 0 blanco. Los usados
  // hace más tiempo se olvidan primero, a partir de TONE_MAX
  var TONE_KEY = 'tdtonline:logotone';
  var TONE_MAX = 4000;
  var tones = null;
  var toneTimer = 0;
  function loadTones() {
    if (tones) return tones;
    try { tones = JSON.parse(readStore(TONE_KEY) || '{}') || {}; } catch (e) { tones = {}; }
    return tones;
  }
  function logoTone(url) {
    var tone = loadTones()[url];
    return tone === 0 || tone === 1 ? tone : -1;
  }
  function saveTone(url, dark) {
    var all = loadTones();
    delete all[url];
    all[url] = dark ? 1 : 0;
    clearTimeout(toneTimer);
    toneTimer = setTimeout(function () {
      var keys = Object.keys(all);
      for (var i = 0; i < keys.length - TONE_MAX; i++) delete all[keys[i]];
      writeStore(TONE_KEY, JSON.stringify(all));
    }, 2000);
  }
  // Al cargar cada logo: los cuadrados (o casi) ocupan todo el mosaico en la vista de logos y los
  // claros van sobre el color del panel. El load no sube: se captura
  document.addEventListener('load', function (event) {
    var img = event.target;
    if (!img || img.tagName !== 'IMG' || !img.hasAttribute('data-initials') || !img.naturalHeight) return;
    var ratio = img.naturalWidth / img.naturalHeight;
    if (ratio >= 0.9 && ratio <= 1.1) img.classList.add('sq');
    var url = img.getAttribute('data-logo') || '';
    if (!url || logoTone(url) >= 0) return;  // Ya decidido: lo ha puesto logoTile
    var dark = logoNeedsDark(img);
    if (dark === null) return;
    saveTone(url, dark);
    img.parentNode.classList.toggle('dark', dark);
  }, true);
  // Los logos que no cargan se cambian por las iniciales (el error no sube: se captura).
  // Si fallan con CORS, antes de eso:
  // 1. Se piden otra vez saltándose la caché. Algunos servidores (Plex) solo mandan la cabecera CORS si se
  //    pide, y la copia que guardó el navegador al pedirlo sin CORS no vale para pedirlo con CORS.
  // 2. Si tampoco, el servidor no admite CORS: se recuerda y el logo se pide sin él (queda sobre blanco).
  document.addEventListener('error', function (event) {
    var img = event.target;
    // El servidor no ha podido traer el logo: se pide directamente (sin mirar sus colores) y, si tampoco, iniciales
    if (img && img.tagName === 'IMG' && img.hasAttribute('data-initials') && /^api\/logo\?/.test(img.getAttribute('src') || '')) {
      img.src = img.getAttribute('data-logo');
      return;
    }
    if (img && img.tagName === 'IMG' && img.hasAttribute('crossorigin') && img.hasAttribute('data-initials')) {
      var url = img.getAttribute('src');
      var withoutCors = function () { img.removeAttribute('crossorigin'); img.src = url; };
      if (img.hasAttribute('data-cors-retry') || !window.fetch) { withoutCors(); return; }
      img.setAttribute('data-cors-retry', '');
      fetch(url, { mode: 'cors', cache: 'reload', credentials: 'omit', referrerPolicy: 'no-referrer' }).then(function (response) {
        // Ha respondido, así que admite CORS: si es un error (404…) el logo no existe y acabará en iniciales
        if (response.ok) img.src = url;  // La caché ya tiene la copia con CORS
        else withoutCors();
      }, function () {
        markNoCors(url);  // Rechazado: el servidor no admite CORS (o no responde)
        withoutCors();
      });
      return;
    }
    if (img && img.tagName === 'IMG' && img.hasAttribute('data-initials')) {
      var span = document.createElement('span');
      span.className = 'initials';
      span.textContent = img.getAttribute('data-initials');
      img.parentNode.replaceChild(span, img);
    }
  }, true);
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') { closeCastPicker(); closeSettings(); return; }
    var tag = (event.target.tagName || '').toLowerCase();
    if (!player.channel || tag === 'input' || tag === 'select') return;
    var near = neighbours(player.channel);
    if (event.key === 'PageUp' || event.key === 'ChannelUp') { location.hash = channelHash(near.prev.id); event.preventDefault(); }
    if (event.key === 'PageDown' || event.key === 'ChannelDown') { location.hash = channelHash(near.next.id); event.preventDefault(); }
  });
  var searchTimer = 0;
  document.getElementById('q').addEventListener('input', function (event) {
    clearTimeout(searchTimer);
    var value = event.target.value.trim();
    searchTimer = setTimeout(function () {
      state.query = value;
      if ((location.hash || '#/') !== homeHash()) location.hash = homeHash();
      else renderHome();
    }, 200);
  });
  window.addEventListener('hashchange', function () { route(false); });
  document.addEventListener('visibilitychange', function () {
    if (document.hidden) return;
    loadNow();
    loadStatus().then(watchLists);  // Si mientras tanto ha empezado a sincronizar, la barra y, al acabar, todo al día
  });

  // Pantalla encendida mientras se reproduce.
  // Por http el navegador no ofrece Wake Lock: entonces se reproduce en bucle un vídeo mudo de
  // 16 píxeles, como hace NoSleep.js. De YouTube no se sabe si está en pausa: cuenta mientras se vea.
  var wakeLock = null;
  var keepAwakeVideo = null;
  var awake = false;
  var wakeLockFailed = false;
  function playingNow() {
    if (document.hidden || (!player.channel && !player.mini)) return false;
    var stage = document.getElementById('stage');
    if (!stage) return false;
    if (stage.querySelector('iframe')) return true;
    var video = stage.querySelector('video');
    return !!video && !video.paused && !video.ended;
  }
  function setAwake(on) {
    if (on === awake) return;
    awake = on;
    if ('wakeLock' in navigator && window.isSecureContext && !wakeLockFailed) {
      if (on) {
        navigator.wakeLock.request('screen').then(function (lock) {
          wakeLock = lock;
          // El navegador lo suelta al ocultar la pestaña: se vuelve a pedir al volver
          lock.addEventListener('release', function () { if (wakeLock === lock) { wakeLock = null; awake = false; } });
        }).catch(function () {
          // Rechazado (sin permiso, ahorro de batería…): se pasa al vídeo mudo
          wakeLockFailed = true;
          awake = false;
          setAwake(playingNow());
        });
      } else if (wakeLock) {
        var lock = wakeLock;
        wakeLock = null;
        lock.release().catch(function () { /* Ya suelto */ });
      }
      return;
    }
    if (!keepAwakeVideo) {
      keepAwakeVideo = document.createElement('video');
      keepAwakeVideo.className = 'keep-awake';
      keepAwakeVideo.muted = true;
      keepAwakeVideo.loop = true;
      keepAwakeVideo.setAttribute('playsinline', '');
      keepAwakeVideo.setAttribute('aria-hidden', 'true');
      keepAwakeVideo.src = 'static/keep-awake.mp4';
      document.body.appendChild(keepAwakeVideo);
    }
    if (on) {
      var attempt = keepAwakeVideo.play();
      if (attempt && attempt.catch) attempt.catch(function () { awake = false; });
    } else {
      keepAwakeVideo.pause();
    }
  }
  setInterval(function () { setAwake(playingNow()); }, 2000);
  document.addEventListener('visibilitychange', function () { setAwake(playingNow()); });

  // Versión nueva en el servidor: se ofrece recargar sin cortar lo que se esté viendo.
  // Se comprueba con la guía de «ahora» (cada 5 minutos y al volver a la pestaña) y con el estado.
  var pageVersion = '';
  function checkVersion(version) {
    if (!version) return;
    if (!pageVersion) pageVersion = version;
    else if (version !== pageVersion) offerReload();
  }
  function offerReload() {
    if (document.querySelector('.reload-bar')) return;
    var bar = document.createElement('div');
    bar.className = 'reload-bar';
    bar.setAttribute('role', 'status');
    bar.innerHTML = '<span>' + tr('Hay una versión nueva de la web') + '</span><button type="button" class="btn primary reload-now">' + tr('Recargar') + '</button><button type="button" class="reload-close" aria-label="' + tr('Cerrar') + '">×</button>';
    bar.querySelector('.reload-now').addEventListener('click', function () { window.location.reload(); });
    bar.querySelector('.reload-close').addEventListener('click', function () { bar.parentNode.removeChild(bar); });
    document.body.appendChild(bar);
  }

  // Arranque
  function load() {
    state.data.radio = null;  // Se vuelve a pedir al entrar en Radio
    return Promise.all([
      loadSection('tv').then(function (section) { return section.raw; }),
      api('api/favorites'),
      api('api/groups').catch(function () { return {}; }),
      loadStatus(),
      api('api/prefs').catch(function () { return {}; }),
    ]).then(function (results) {
      var data = results[0];
      if (data.version) pageVersion = data.version;  // La de la lista con la que se ha cargado la página
      state.site = data.site || 'TDT Online';
      state.source = data.source || '';
      state.favs = results[1] || [];  // De TV y de Radio: cada sección muestra los suyos
      state.groupPrefs = results[2] || {};
      applyPrefs(results[4]);
      state.credits = data.credits || [];
      document.getElementById('site-name').textContent = state.site;
      renderFooter(data);
      var radioTab = document.querySelector('[data-mode="radio"]');
      var radioOn = (state.status.sources || []).some(function (x) { return x.key === 'radio' && x.on; }) ||
        (state.status.own || []).some(function (x) { return (x.url || x.file) && x.section === 'radio' && !x.off; });
      if (radioTab) radioTab.hidden = !radioOn;
      netBar();  // Ya se sabe si hay lista guardada
      route(true);
      watchLists();  // Si alguna lista se está descargando, se sigue hasta que acabe
    });
  }
  function renderFooter(data) {
    var version = (state.status && state.status.version) || data.version || '';
    var tv = state.data.tv ? state.data.tv.channels.length : 0;
    var radio = state.status.radio || 0;
    document.getElementById('footer-info').textContent = state.site + ' · ' + tr('{n} canales', { n: tv }) + (radio ? ' · ' + tr('{n} emisoras', { n: radio }) : '') + (version ? ' · v' + version : '');
    document.getElementById('footer-sources').innerHTML = state.credits.length ? tr('Canales de {list}', { list: creditLinks() }) : '';
  }
  function creditLinks() {
    var links = state.credits.map(function (c) { return '<a href="' + h(c.page) + '" target="_blank" rel="noopener noreferrer">' + h(c.name) + '</a>'; });
    return links.length > 1 ? links.slice(0, -1).join(', ') + ' ' + tr('y') + ' ' + links[links.length - 1] : links.join('');
  }
  // Instalar como app (PWA), solo en la web sola: botón en la cabecera, sección en Ajustes y una ventana
  // la primera vez. Donde el navegador lo permite (Chrome, Edge, Samsung Internet) se abre su instalación;
  // en los demás se explica cómo hacerlo. La app instalada es esta misma página, con su publicidad
  var INSTALL_KEY = 'tdtonline:install';  // never: no volver a preguntar · later: cuándo se dijo «Ahora no»
  var INSTALL_SNOOZE = 14 * 24 * 3600 * 1000;
  var installPrompt = null;  // El evento beforeinstallprompt, para abrir la instalación del navegador
  function installed() {
    return (window.matchMedia && (matchMedia('(display-mode: standalone)').matches || matchMedia('(display-mode: window-controls-overlay)').matches ||
      matchMedia('(display-mode: minimal-ui)').matches || matchMedia('(display-mode: fullscreen)').matches)) || navigator.standalone === true;
  }
  function installStore() {
    try { return JSON.parse(readStore(INSTALL_KEY) || '{}') || {}; } catch (e) { return {}; }
  }
  // Cómo se instala en este navegador y sistema (cuando no hay botón que lo haga)
  function installHow() {
    var ua = navigator.userAgent || '';
    var ios = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
    var android = /Android/.test(ua);
    var firefox = /Firefox|FxiOS/.test(ua);
    var samsung = /SamsungBrowser/.test(ua);
    var edge = /Edg(e|A|iOS)?\//.test(ua);
    var chrome = /Chrome|CriOS/.test(ua) && !edge && !samsung && !/OPR\//.test(ua);
    var safari = /Safari/.test(ua) && !chrome && !edge && !firefox && !/CriOS|OPR\//.test(ua);
    if (ios) return tr('En el iPhone o el iPad: toca el botón Compartir (el cuadrado con la flecha hacia arriba), luego «Añadir a pantalla de inicio» y «Añadir». En Chrome o Firefox para iOS, el botón Compartir está en la barra de direcciones o en el menú.');
    if (android && firefox) return tr('En Firefox: abre el menú (⋮) y toca «Instalar» o «Añadir a pantalla de inicio».');
    if (android && samsung) return tr('En Samsung Internet: abre el menú (☰), toca «Añadir página a» y elige «Pantalla de inicio».');
    if (android) return tr('Abre el menú del navegador (⋮) y toca «Instalar aplicación» o «Añadir a pantalla de inicio».');
    if (safari) return tr('En Safari para Mac: menú Archivo > «Añadir al Dock» (o el botón Compartir > «Añadir al Dock»).');
    if (firefox) return tr('Firefox para ordenador no instala webs como apps. Ábrela en Chrome, Edge o, en Mac, Safari, e instálala desde allí.');
    if (edge) return tr('En Edge: abre el menú (…) > Aplicaciones > «Instalar este sitio como aplicación», o pulsa el icono de instalar de la barra de direcciones.');
    if (chrome) return tr('En Chrome: pulsa el icono de instalar de la barra de direcciones, o abre el menú (⋮) > «Transmitir, guardar y compartir» > «Instalar página como aplicación».');
    return tr('Busca en el menú del navegador «Instalar» o «Añadir a pantalla de inicio». Si no aparece, ábrela en Chrome, Edge o Safari.');
  }
  function installBody() {
    return '<p>' + tr('Instala TDT Online como una app: se abre desde el escritorio o la pantalla de inicio, en su propia ventana y sin la barra del navegador.') + '</p>' +
      (installPrompt ? '' : '<p class="install-how">' + h(installHow()) + '</p>');
  }
  // Abre la instalación del navegador; si no la hay, la ventana con las instrucciones
  function startInstall() {
    if (!installPrompt) { openInstall(false); return; }
    var event = installPrompt;
    installPrompt = null;  // Solo se puede usar una vez
    closeInstall();
    event.prompt();
    (event.userChoice || Promise.resolve({})).then(function (choice) {
      if (choice.outcome === 'accepted') writeStore(INSTALL_KEY, JSON.stringify({ never: true }));
      updateInstallUi();
    });
  }
  function openInstall(asking) {
    var modal = document.getElementById('install');
    if (!modal) {
      modal = document.createElement('div');
      modal.id = 'install';
      modal.className = 'modal';
      document.body.appendChild(modal);
      modal.addEventListener('click', function (event) {
        var t = event.target;
        if (t === modal || t.closest('[data-install-close]')) {
          if (modal.getAttribute('data-asking')) writeStore(INSTALL_KEY, JSON.stringify({ later: Date.now() }));
          closeInstall();
        } else if (t.closest('[data-install-never]')) {
          writeStore(INSTALL_KEY, JSON.stringify({ never: true }));
          closeInstall();
          updateInstallUi();
          toast(tr('No se volverá a preguntar. Puedes instalarla cuando quieras desde Ajustes.'), 6000);
        } else if (t.closest('[data-install-go]')) {
          startInstall();
        }
      });
    }
    if (asking) modal.setAttribute('data-asking', '1'); else modal.removeAttribute('data-asking');
    modal.innerHTML = '<div class="modal-box install-box" role="dialog" aria-modal="true" aria-labelledby="install-title">' +
      '<div class="modal-head"><img src="static/logo.svg" alt="" width="28" height="28"><h2 id="install-title">' + tr('Instalar TDT Online') + '</h2>' +
      '<button type="button" data-install-close aria-label="' + tr('Cerrar') + '">×</button></div>' +
      '<div class="modal-sec">' + installBody() + '</div>' +
      '<div class="install-actions">' + (installPrompt ? '<button type="button" class="btn primary" data-install-go>' + tr('Instalar') + '</button>' : '') +
      '<button type="button" class="btn" data-install-close>' + tr(installPrompt ? 'Ahora no' : 'Entendido') + '</button>' +
      (asking ? '<button type="button" class="link-btn" data-install-never>' + tr('No volver a preguntar') + '</button>' : '') + '</div></div>';
    modal.hidden = false;
  }
  function closeInstall() {
    var modal = document.getElementById('install');
    if (modal) modal.hidden = true;
  }
  // Botón de la cabecera: mientras no esté instalada y no se haya dicho «No volver a preguntar»
  function updateInstallUi() {
    var button = document.getElementById('install-btn');
    var show = IN_WEB && !installed() && !installStore().never;
    if (show && !button) {
      button = document.createElement('button');
      button.type = 'button';
      button.id = 'install-btn';
      button.className = 'install-btn';
      button.title = tr('Instalar la app');
      button.innerHTML = '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M11 3h2v9.2l3.3-3.3 1.4 1.4L12 16l-5.7-5.7 1.4-1.4 3.3 3.3V3zM5 18h14v2H5z"/></svg><span>' + tr('Instalar') + '</span>';
      button.addEventListener('click', startInstall);
      var cfg = document.getElementById('cfg-btn');
      cfg.parentNode.insertBefore(button, cfg);
    } else if (!show && button) {
      button.parentNode.removeChild(button);
    }
  }
  // En Ajustes: siempre que no esté instalada (también si se dijo «No volver a preguntar»)
  function installSection() {
    if (!IN_WEB || installed()) return '';
    return '<div class="modal-sec"><h3>' + tr('Instalar la app') + '</h3>' + installBody() +
      '<p><button type="button" class="btn primary" data-install-open>' + tr(installPrompt ? 'Instalar' : 'Cómo instalarla') + '</button></p></div>';
  }
  // La primera vez (y, tras «Ahora no», a las dos semanas): unos segundos después de abrir, sin un canal abierto
  function askInstall() {
    var stored = installStore();
    if (!IN_WEB || installed() || stored.never || (stored.later && Date.now() - stored.later < INSTALL_SNOOZE)) return;
    if (player.channel || !document.getElementById('cfg').hidden) { setTimeout(askInstall, 30000); return; }
    openInstall(true);
  }
  if (IN_WEB) {
    window.addEventListener('beforeinstallprompt', function (event) {
      event.preventDefault();  // Se instala desde el botón propio
      installPrompt = event;
      updateInstallUi();
    });
    window.addEventListener('appinstalled', function () {
      installPrompt = null;
      writeStore(INSTALL_KEY, JSON.stringify({ never: true }));
      closeInstall();
      updateInstallUi();
      toast(tr('TDT Online instalada'));
    });
    document.addEventListener('click', function (event) {
      if (event.target.closest && event.target.closest('[data-install-open]')) { closeSettings(); startInstall(); }
    });
    document.addEventListener('keydown', function (event) {
      var modal = document.getElementById('install');
      if (event.key === 'Escape' && modal && !modal.hidden) modal.querySelector('[data-install-close]').click();
    });
    // Para poder instalarse y abrirse sin conexión: guarda la página y sus archivos (sw.js)
    if ('serviceWorker' in navigator && window.isSecureContext) {
      navigator.serviceWorker.register('sw.js').catch(function () { /* Sin service worker: funciona igual, sin modo sin conexión */ });
    }
    updateInstallUi();
    setTimeout(askInstall, 5000);
  }

  // En el add-on: «para Kodi» en pequeño debajo del nombre, para no confundirla con la web de jairamrb.com
  if (IN_KODI) {
    var siteName = document.getElementById('site-name');
    if (siteName) {
      var brandText = document.createElement('div');
      brandText.className = 'brand-text';
      siteName.parentNode.insertBefore(brandText, siteName);
      brandText.appendChild(siteName);
      var hostTag = document.createElement('small');
      hostTag.className = 'host-tag';
      hostTag.innerHTML = '<span class="host-long">' + h(tr('para Kodi')) + '</span><span class="host-short">Kodi</span>';
      brandText.appendChild(hostTag);
    }
    document.title = siteTitle();
  }

  // Complementos (static/plugins/): funciones aparte, que se pueden quitar sin tocar lo demás. Cada uno se
  // apunta en window.tdtPlugins antes de app.js; aquí se le pasa lo que necesita (tdt) y devuelve sus
  // ganchos, a los que se avisa con emit(nombre, …). El primero que devuelve algo responde. Ganchos:
  // leave(channel, stage) al salir del canal (true: se queda con el reproductor), resume(channel) al
  // volver a él, close(), nowTick(), prefs(prefs), stop(stage) al parar, wantsAudio() y
  // audio(stage, media, channel, real) al empezar una emisora de radio
  var plugins = [];
  function emit(name) {
    var args = Array.prototype.slice.call(arguments, 1);
    for (var i = 0; i < plugins.length; i++) {
      if (pluginLocked(plugins[i])) continue;  // Sin instalar: como si no estuviera
      var fn = plugins[i].hooks && plugins[i].hooks[name];
      if (!fn) continue;
      var result = null;
      try { result = fn.apply(null, args); } catch (e) { if (window.console) console.error(e); }
      if (result) return result;
    }
    return null;
  }
  // Parar todo lo que suena (también la ventana pequeña) y volver a la lista
  function stopAll() {
    emit('close');
    stopPlayer();
    if (/^#\/(canal|radio)\/./.test(location.hash)) location.hash = state.mode === 'radio' ? '#/radio' : '#/';
  }
  var tdt = {
    HOST: HOST, IN_KODI: IN_KODI, IN_WEB: IN_WEB, state: state, player: player,
    tr: tr, h: h, toast: toast, readStore: readStore, writeStore: writeStore, savePref: savePref,
    logoTile: logoTile, channelHash: channelHash, current: current, play: play, stopPlayer: stopPlayer, stopAll: stopAll,
    // Si un complemento está instalado (los que tienen su propio reloj lo miran antes de hacer nada)
    installed: function (id) { return plugins.some(function (p) { return p.id === id && !pluginLocked(p); }); },
    // Repintar su tarjeta en los ajustes, si están abiertos
    refreshSettings: function () { if (!document.getElementById('cfg').hidden) openSettings(); },
  };
  (window.tdtPlugins || []).forEach(function (p) {
    if (!p || !p.id || plugins.some(function (q) { return q.id === p.id; })) return;
    try { p.hooks = p.init ? p.init(tdt) || {} : {}; } catch (e) { if (window.console) console.error(e); return; }
    plugins.push(p);
  });
  // Para android.js: añadir algo a una pestaña de los ajustes (fn(status) devuelve su HTML) o un
  // interruptor a un complemento ({ id, title, note, get(), set(on) })
  // Complementos instalados o no. En la app de Android con anuncios, el candado (gate): se instalan viendo un
  // anuncio con recompensa. gate: { locked(id): true si no está instalado, unlock(id, done(resultado)),
  // lock(id): desinstalarlo }. Resultados: ok, cancelled, consent, busy, noad. Sin candado (la web, Kodi, la
  // app sin anuncios) se instalan y desinstalan aquí, en este navegador. Siempre empiezan sin instalar
  var gate = null;
  var INSTALLED_KEY = 'tdtonline:plugins-installed';
  function installedPlugins() {
    try { return JSON.parse(readStore(INSTALLED_KEY) || '[]') || []; } catch (e) { return []; }
  }
  function pluginLocked(p) {
    if (!gate) return installedPlugins().indexOf(p.id) < 0;
    try { return !!gate.locked(p.id); } catch (e) { return false; }
  }
  // Una pregunta con el aspecto de la app, encima de todo (también de los ajustes): done(true) si acepta.
  // opts: { title, text, ok, icon, danger }. Atrás (android.js, tdtCloseAsk), Escape o tocar fuera: cancelar
  var askOpen = null;
  function ask(opts, done) {
    closeAsk();
    var box = document.createElement('div');
    box.className = 'ask';
    box.innerHTML = '<div class="ask-box" role="alertdialog" aria-modal="true" aria-labelledby="ask-title">' +
      (opts.icon ? '<img class="ask-icon" src="' + h(opts.icon) + '" alt="" width="48" height="48">' : '') +
      '<h3 id="ask-title">' + h(opts.title) + '</h3>' + (opts.text ? '<p>' + h(opts.text) + '</p>' : '') +
      '<div class="ask-btns"><button type="button" class="btn" data-ask="no">' + tr('Cancelar') + '</button>' +
      '<button type="button" class="btn ' + (opts.danger ? 'danger' : 'primary') + '" data-ask="yes">' + h(opts.ok || tr('Aceptar')) + '</button></div></div>';
    document.body.appendChild(box);
    askOpen = { el: box, done: done };
    box.addEventListener('click', function (event) {
      var b = event.target.closest('[data-ask]');
      if (b) finishAsk(b.getAttribute('data-ask') === 'yes');
      else if (event.target === box) finishAsk(false);
    });
    var yes = box.querySelector('[data-ask="yes"]');
    setTimeout(function () { box.classList.add('show'); yes.focus(); }, 10);
  }
  function finishAsk(answer) {
    var open = askOpen;
    closeAsk();
    if (open && open.done) open.done(answer);
  }
  function closeAsk() {
    if (!askOpen) return false;
    var el = askOpen.el;
    askOpen = null;
    if (el.parentNode) el.parentNode.removeChild(el);
    return true;
  }
  window.tdtCloseAsk = function () { if (!askOpen) return false; finishAsk(false); return true; };
  document.addEventListener('keydown', function (event) {
    if (askOpen && event.key === 'Escape') { event.stopPropagation(); finishAsk(false); }
  }, true);

  // Instalar «de verdad»: instalación y configuración con su barra, unos segundos, en la propia tarjeta
  function installAnimation(plugin, done) {
    var card = document.querySelector('[data-plugin-card="' + plugin.id + '"]');
    if (!card) { done(); return; }
    var slot = card.querySelector('.plugin-unlock');
    var note = card.querySelector('.plugin-note-locked');
    if (note) note.parentNode.removeChild(note);
    var box = document.createElement('div');
    box.className = 'plugin-progress';
    box.innerHTML = '<div class="plugin-bar"><i></i></div><small></small>';
    if (slot) slot.parentNode.replaceChild(box, slot); else card.appendChild(box);
    var bar = box.querySelector('i'), text = box.querySelector('small');
    var state = card.querySelector('.plugin-state');
    if (state) state.textContent = tr('Instalando…');
    var got = 0;
    var timer = setInterval(function () {
      got = Math.min(100, got + 1.5 + Math.random() * 4.5);  // A tirones, como una instalación
      bar.style.width = Math.round(got) + '%';
      text.textContent = tr('Instalando… {pct} %', { pct: Math.floor(got) });
      if (got < 100) return;
      clearInterval(timer);
      box.classList.add('busy');  // Configurando: la barra se mueve sin porcentaje
      bar.style.width = '';
      text.textContent = tr('Configurando…');
      if (state) state.textContent = tr('Configurando…');
      setTimeout(function () {
        box.classList.remove('busy');
        bar.style.width = '100%';
        text.textContent = tr('Instalado');
        setTimeout(done, 600);
      }, 1500);
    }, 110);
  }

  // Desinstalar: se para lo que use (la ventana pequeña, los efectos, lo programado) y la app sigue sin él
  function removePlugin(id) {
    var plugin = plugins.filter(function (p) { return p.id === id; })[0];
    if (!plugin || pluginLocked(plugin)) return;
    ask({
      title: tr('¿Desinstalar «{name}»?', { name: tr(plugin.name) }),
      text: tr(gate ? 'Deja de funcionar ahora. Para volver a instalarlo tendrás que ver otro anuncio.' : 'Deja de funcionar ahora. Puedes volver a instalarlo cuando quieras.'),
      ok: tr('Desinstalar'), icon: plugin.icon, danger: true,
    }, function (yes) { if (yes) doRemovePlugin(plugin); });
  }
  function doRemovePlugin(plugin) {
    var id = plugin.id;
    var name = tr(plugin.name);
    var hooks = plugin.hooks || {};
    var replay = hooks.audio && player.channel && document.getElementById('stage') ? { channel: player.channel, src: player.srcIndex } : null;
    try { if (hooks.close) hooks.close(); } catch (e) { if (window.console) console.error(e); }
    try { if (hooks.removed) hooks.removed(); } catch (e) { if (window.console) console.error(e); }
    if (gate) {
      try { gate.lock(id); } catch (e) { /* Sin candado */ }
    } else {
      writeStore(INSTALLED_KEY, JSON.stringify(installedPlugins().filter(function (x) { return x !== id; })));
    }
    // Lo que se estaba viendo vuelve a empezar sin el complemento (los efectos llevan el sonido de la radio)
    if (replay && player.channel === replay.channel) play(replay.channel, replay.src, { noAdvance: true });
    toast(tr('{name}: desinstalado', { name: name }));
    if (!document.getElementById('cfg').hidden) openSettings();
  }
  var UNLOCK_MESSAGES = {
    cancelled: 'Hay que ver el anuncio hasta el final para instalarlo.',
    consent: 'Para ver el anuncio hace falta permitir los anuncios: Acerca de > Privacidad y anuncios.',
    noad: 'Ahora no hay ningún anuncio disponible. Prueba más tarde, con conexión a Internet.',
  };
  function unlockPlugin(id, button) {
    var plugin = plugins.filter(function (p) { return p.id === id; })[0];
    if (!plugin) return;
    var installed = function () {
      toast(tr('{name}: instalado', { name: tr(plugin.name) }));
      if (plugin.hooks && plugin.hooks.unlocked) plugin.hooks.unlocked();
      if (!document.getElementById('cfg').hidden) openSettings();
    };
    button.disabled = true;
    if (!gate) {  // Sin anuncio: la descarga y ya
      installAnimation(plugin, function () {
        var list = installedPlugins();
        if (list.indexOf(id) < 0) list.push(id);
        writeStore(INSTALLED_KEY, JSON.stringify(list));
        installed();
      });
      return;
    }
    button.textContent = tr('Cargando el anuncio…');
    gate.unlock(id, function (result) {
      // Ya instalado (la app lo apunta al acabar el anuncio); en la tarjeta, la descarga
      if (result === 'ok') { installAnimation(plugin, installed); return; }
      if (UNLOCK_MESSAGES[result]) {
        toast(tr(UNLOCK_MESSAGES[result]), 6000);
      }
      if (!document.getElementById('cfg').hidden) openSettings();
    });
  }
  document.addEventListener('click', function (event) {
    var el = event.target.closest && event.target.closest('[data-plugin-unlock]');
    if (el && !el.disabled) unlockPlugin(el.getAttribute('data-plugin-unlock'), el);
    var remove = event.target.closest && event.target.closest('[data-plugin-remove]');
    if (remove) removePlugin(remove.getAttribute('data-plugin-remove'));
  });
  // Bloqueador de anuncios: si lo hay, un aviso abajo que se puede cerrar (la web sigue funcionando).
  // En la web se comprueba aquí (checkWebAds); la app de Android pone el suyo (bloqueo por DNS, AdBlock.kt).
  // El checker devuelve una promesa con «blocked», «ok», «unknown» (no se sabe: no se avisa) u «off» (sin publicidad)
  var adblockChecker = checkWebAds;
  var adblockKind = 'web';
  // La web publicada lleva la etiqueta de AdSense (scripts/build.mjs); el portal de jairamrb.com la apaga en
  // algunos navegadores (js/ads.js, data-jrb-ads="off"). Sin etiqueta (Kodi, la web en el PC), nada que comprobar
  function checkWebAds() {
    var script = document.querySelector('script[src*="adsbygoogle.js"]');
    if (!script || document.documentElement.getAttribute('data-jrb-ads') === 'off') return Promise.resolve('off');
    if (navigator.onLine === false || !window.fetch) return Promise.resolve('unknown');
    // Un cebo con las clases que esconden los bloqueadores, y la librería de AdSense (que cortan por red o DNS)
    var bait = document.createElement('div');
    bait.className = 'adsbox ad-banner pub_300x250 text-ad textads banner-ads';
    bait.setAttribute('aria-hidden', 'true');
    bait.style.cssText = 'position:absolute;left:-9999px;top:-9999px;width:300px;height:250px';
    document.body.appendChild(bait);
    var probe = fetch(script.src, { mode: 'no-cors', cache: 'no-store' }).then(function () { return 'ok'; }, function () { return 'blocked'; });
    var late = new Promise(function (resolve) { setTimeout(function () { resolve('unknown'); }, 6000); });
    return Promise.race([probe, late]).then(function (net) {
      var hidden = !bait.offsetHeight || window.getComputedStyle(bait).display === 'none';
      if (bait.parentNode) bait.parentNode.removeChild(bait);
      if (hidden || (net === 'blocked' && navigator.onLine !== false)) return 'blocked';
      return net;
    });
  }
  function adblockBar(show) {
    var bar = document.getElementById('adblock-bar');
    if (!show) {
      if (bar) bar.parentNode.removeChild(bar);
      return;
    }
    if (bar) return;
    bar = document.createElement('div');
    bar.id = 'adblock-bar';
    bar.className = 'reload-bar net-bar adblock-bar';
    bar.setAttribute('role', 'status');
    bar.innerHTML = '<span class="net-dot" aria-hidden="true"></span><span><b>' + tr('Bloqueador de anuncios activo') + '</b><small>' +
      tr(adblockKind === 'app' ?
        'TDT Online es gratis gracias a los anuncios, y tu móvil los está bloqueando (lo normal es un DNS privado, como AdGuard o NextDNS, en Ajustes de Android > Red > DNS privado, o una app de bloqueo). Permítelos para TDT Online, por favor.' :
        'TDT Online es gratis gracias a los anuncios. Si puedes, desactiva tu bloqueador en esta web (añade jairamrb.com a sus excepciones) y vuelve a comprobarlo.') +
      '</small><button type="button" class="link-btn adblock-recheck" data-adblock-recheck>' + tr('Volver a comprobar') + '</button></span>' +
      '<button type="button" class="reload-close" data-adblock-close aria-label="' + tr('Cerrar') + '">×</button>';
    document.body.appendChild(bar);
  }
  function checkAdblock(manual) {
    var check;
    try { check = adblockChecker(); } catch (e) { check = Promise.resolve('unknown'); }
    return Promise.resolve(check).then(function (result) {
      if (result === 'blocked') {
        adblockBar(true);
        if (manual) toast(tr('Sigue detectándose el bloqueador de anuncios.'));
      } else {
        adblockBar(false);
        if (manual) toast(tr(result === 'ok' ? 'Gracias: ya no se detecta ningún bloqueador.' : result === 'off' ? 'La publicidad está apagada: no hace falta comprobarlo.' :
          'No se ha podido comprobar. Prueba más tarde, con conexión a Internet.'));
      }
    }).catch(function () { /* Sin comprobar: no se avisa */ });
  }
  document.addEventListener('click', function (event) {
    var t = event.target;
    if (!t.closest) return;
    var el = t.closest('[data-adblock-recheck]');
    if (el) {
      el.disabled = true;
      el.textContent = tr('Comprobando…');
      checkAdblock(true).then(function () { el.disabled = false; el.textContent = tr('Volver a comprobar'); });
    } else if (t.closest('[data-adblock-close]')) {
      adblockBar(false);  // Hasta la próxima vez que se abra
    }
  });
  window.tdtApi = {
    // Para la app: su propia comprobación (bloqueo por DNS) y su texto
    setAdblockChecker: function (fn, kind) { adblockChecker = fn; adblockKind = kind || 'web'; },
    // Repintar los ajustes si están abiertos (el modo desarrollador de la app)
    refreshSettings: function () { if (!document.getElementById('cfg').hidden) openSettings(); },
    // Abrir los ajustes en una pestaña (lists, ui, plugins, about): el aviso de Android Auto lleva a Complementos
    // La pregunta con el aspecto de la app (no window.confirm): opts { title, text, ok, icon, danger }, done(true si acepta)
    ask: function (opts, done) { ask(opts, done); },
    openSettings: function (tab) { if (tab && cfgExtra[tab]) cfgTab = tab; openSettings(); },
    setGate: function (value) { gate = value; },
    locked: function (id) { return plugins.some(function (p) { return p.id === id && pluginLocked(p); }); },
    addSettings: function (tab, fn) { if (cfgExtra[tab]) cfgExtra[tab].push(fn); },
    addOption: function (pluginId, option) {
      var plugin = plugins.filter(function (p) { return p.id === pluginId; })[0];
      if (!plugin) return false;
      (plugin.options = plugin.options || []).push(option);
      return true;
    },
  };

  function boot() {
    load().then(loadNow).catch(function (error) {
      app.innerHTML = '<p class="empty">' + h(error.message ? srv(error.message) : tr('No se puede cargar la lista de canales')) + '.<br>' + tr('Se reintenta en unos segundos…') + '</p>';
      setTimeout(boot, 8000);
    });
  }
  boot();
  setTimeout(function () { checkAdblock(false); }, 4000);  // Cuando ya ha cargado lo de la página
  // Lo que se emite ahora y, de paso, si el servidor ha empezado a actualizar por su cuenta (cada pocas horas)
  setInterval(function () { if (!document.hidden) { loadNow(); loadStatus().then(watchLists); } }, NOW_REFRESH_MS);
  setInterval(function () { if (!document.hidden) refreshNowLines(); }, 30000);
})();
