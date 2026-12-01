/* Idioma de la web: español si el navegador (o el móvil, en la app de Android) está en español;
 * si no, inglés.
 *
 * Los textos se escriben en español en app.js y android.js, dentro de tr('…', {variables}), y aquí
 * está su traducción. Lo que llega del servidor (nombre y nota de cada lista, errores, opciones de la
 * app) pasa por tdtServer, y los nombres de grupo y los géneros de la guía, por tdtGroup: el servidor
 * los guarda y los manda siempre en español, así que los grupos ocultos o plegados no cambian con el
 * idioma. Los nombres de país en inglés están en countries.js (scripts/country_names.py).
 *
 * Mismo estilo que app.js: sin módulos ni sintaxis reciente.
 */
(function () {
  'use strict';

  // El elegido en Ajustes > Idioma (en este navegador), o el del navegador o el móvil
  var LANG_KEY = 'tdtonline:lang';
  var first = (navigator.languages && navigator.languages[0]) || navigator.language || '';
  var detected = /^es\b/i.test(first) ? 'es' : 'en';
  var chosen = null;
  try { chosen = localStorage.getItem(LANG_KEY); } catch (e) { /* Sin almacenamiento: el del navegador */ }
  if (chosen !== 'es' && chosen !== 'en') chosen = 'auto';
  var lang = chosen === 'auto' ? detected : chosen;
  document.documentElement.lang = lang;

  // Textos de la web (app.js y android.js)
  var EN = {
    // Ajustes en pestañas, complementos y «Acerca de»
    // Instalar y desinstalar complementos, ventana flotante y Ketepares (plugins/ketepares.js)
    'Sin instalar': 'Not installed',
    'Ver un anuncio para instalarlo': 'Watch an ad to install it',
    'Tras ver un anuncio corto, queda instalado en este móvil hasta que lo desinstales.': 'After a short ad, it stays installed on this phone until you uninstall it.',
    'Funciones aparte. Cada una se instala viendo un anuncio; luego la enciendes o apagas cuando quieras, y la puedes desinstalar.': 'Extra features. Each one is installed by watching an ad; then you can switch it on or off whenever you like, and uninstall it.',
    'Funciones aparte que puedes instalar, encender o apagar y desinstalar. La app funciona igual sin ellas.': 'Extra features you can install, switch on or off and uninstall. The app works the same without them.',
    'Desinstalar': 'Uninstall',
    'Deja de funcionar ahora. Para volver a instalarlo tendrás que ver otro anuncio.': 'It stops working now. To install it again you will have to watch another ad.',
    'Deja de funcionar ahora. Puedes volver a instalarlo cuando quieras.': 'It stops working now. You can install it again whenever you like.',
    'Instalando… {pct} %': 'Installing… {pct}%',
    'Configurando…': 'Setting up…',
    'Instalando…': 'Installing…',
    'Instalado': 'Installed',
    'Aceptar': 'OK',
    '¿Desinstalar «{name}»?': 'Uninstall “{name}”?',
    '{name}: desinstalado': '{name}: uninstalled',
    '{name}: instalado': '{name}: installed',
    'Hay que ver el anuncio hasta el final para instalarlo.': 'You need to watch the ad to the end to install it.',
    'En pausa': 'Paused',
    'hoy': 'today',
    'mañana': 'tomorrow',
    'el {day}': 'on {day}',
    '{m} min': '{m} min',
    '{h} h {m} min': '{h} h {m} min',
    '{day} a las {time} (dentro de {left})': '{day} at {time} (in {left})',
    'Sin programar.': 'Not scheduled.',
    'La app se cerrará {when}.': 'The app will close {when}.',
    'Se parará lo que suena {when}.': 'Playback will stop {when}.',
    'Qué hacer': 'What to do',
    'Cerrar la app': 'Close the app',
    'Parar lo que suena': 'Stop playback',
    'Hora': 'Time',
    'Dentro de': 'In',
    'Cuándo': 'When',
    'Solo una vez': 'Only once',
    'Repetir': 'Repeat',
    'Días de la semana': 'Days of the week',
    'Aviso antes': 'Warning before',
    'Sin aviso': 'No warning',
    '1 min': '1 min',
    'Ketepares, también para Windows, Linux, macOS y Kodi': 'Ketepares, also for Windows, Linux, macOS and Kodi',
    'Ketepares: sin programar': 'Ketepares: not scheduled',
    'Posponer {m} min': 'Snooze {m} min',
    'Cancelar': 'Cancel',
    'Ketepares: cancelado': 'Ketepares: cancelled',
    'Ketepares: pospuesto {m} min': 'Ketepares: snoozed {m} min',
    'Ketepares: parado': 'Ketepares: stopped',
    'Tiene que quedar al menos un día marcado.': 'At least one day has to stay selected.',
    'Programar': 'Schedule',
    'A su hora cierra la app o para lo que suena. Si a esa hora la app no está abierta, no hace nada.': 'At that time it closes the app or stops playback. If the app is not open then, it does nothing.',
    'El programador de apagado Ketepares: a la hora que elijas, una vez o los días de la semana que marques, con un aviso para cancelarlo o posponerlo.': 'The Ketepares shutdown scheduler: at the time you choose, once or on the days of the week you pick, with a warning to cancel or snooze it.',
    'Bloqueador de anuncios activo': 'Ad blocker on',
    'TDT Online es gratis gracias a los anuncios, y tu móvil los está bloqueando (lo normal es un DNS privado, como AdGuard o NextDNS, en Ajustes de Android > Red > DNS privado, o una app de bloqueo). Permítelos para TDT Online, por favor.': 'TDT Online is free thanks to ads, and your phone is blocking them (usually a private DNS such as AdGuard or NextDNS in Android Settings > Network > Private DNS, or a blocking app). Please allow them for TDT Online.',
    'TDT Online es gratis gracias a los anuncios. Si puedes, desactiva tu bloqueador en esta web (añade jairamrb.com a sus excepciones) y vuelve a comprobarlo.': 'TDT Online is free thanks to ads. If you can, turn off your blocker on this site (add jairamrb.com to its exceptions) and check again.',
    'La publicidad está apagada: no hace falta comprobarlo.': 'Advertising is off: there is no need to check.',
    'Volver a comprobar': 'Check again',
    'Comprobando…': 'Checking…',
    'Sigue detectándose el bloqueador de anuncios.': 'The ad blocker is still detected.',
    'Gracias: ya no se detecta ningún bloqueador.': 'Thank you: no ad blocker is detected any more.',
    'No se ha podido comprobar. Prueba más tarde, con conexión a Internet.': 'It could not be checked. Try again later, with an Internet connection.',
    'Opciones de desarrollador': 'Developer options',
    'Apagada: sin banner, los complementos no piden anuncio y no se avisa del bloqueador de anuncios. Solo en este móvil.': 'Off: no banner, plugins do not ask for an ad and there is no ad blocker warning. Only on this phone.',
    'Desactivar el modo desarrollador': 'Turn off developer mode',
    'Te falta 1 toque para activar el modo desarrollador': '1 more tap to turn on developer mode',
    'Te faltan {n} toques para activar el modo desarrollador': '{n} more taps to turn on developer mode',
    'Modo desarrollador activado': 'Developer mode on',
    'Modo desarrollador desactivado': 'Developer mode off',
    '¿Desactivar el modo desarrollador? La publicidad vuelve a estar encendida.': 'Turn off developer mode? Advertising will be back on.',
    'Publicidad encendida': 'Advertising on',
    'Publicidad apagada en este móvil': 'Advertising off on this phone',
    'Cargando el anuncio…': 'Loading the ad…',
    'Para ver el anuncio hace falta permitir los anuncios: Acerca de > Privacidad y anuncios.': 'To watch the ad you need to allow ads: About > Privacy and ads.',
    'Ahora no hay ningún anuncio disponible. Prueba más tarde, con conexión a Internet.': 'There is no ad available right now. Try again later, with an Internet connection.',
    'Incluye: {list}.': 'Includes: {list}.',
    'Estilo': 'Style',
    'Barras': 'Bars',
    'Ondas': 'Waves',
    'Círculo': 'Circle',
    'Pulso': 'Pulse',
    'Aleatorio': 'Random',
    'En «Aleatorio», cambia con cada emisora y cada minuto y medio.': 'With “Random”, it changes with each station and every minute and a half.',
    'Efectos: {name}': 'Effects: {name}',
    'Listas': 'Lists',
    'Interfaz': 'Interface',
    'Complementos': 'Plugins',
    'Acerca de': 'About',
    'No hay complementos.': 'There are no plugins.',
    'Activado': 'On',
    'Apagado': 'Off',
    'Ayuda': 'Help',
    'Enlaces': 'Links',
    'Web de TDT Online': 'TDT Online website',
    'Hecho por jairamrb.com': 'Made by jairamrb.com',
    'Reproductor de tus listas de canales de TV y radio, con guía de programación. TDT Online no trae ni aloja canales: reproduce las listas que añades tú.': 'Player for your TV and radio channel lists, with a programme guide. TDT Online does not include or host any channels: it plays the lists you add.',
    '¿Cómo añado canales?': 'How do I add channels?',
    'En Listas > Listas de canales, «Añadir lista» > «Lista propia». Pon la dirección de tu lista (M3U u otro formato) o sube el archivo, elige si es de TV o de radio y pulsa Guardar.': 'In Lists > Channel lists, “Add list” > “Own list”. Enter the address of your list (M3U or another format) or upload the file, choose whether it is TV or radio and tap Save.',
    'En Listas > Listas de canales, «Añadir lista» > «Lista propia». Pon la dirección de tu lista (M3U u otro formato), elige si es de TV o de radio y pulsa Guardar.': 'In Lists > Channel lists, “Add list” > “Own list”. Enter the address of your list (M3U or another format), choose whether it is TV or radio and tap Save.',
    'Un canal no se ve': 'A channel does not play',
    'Si tiene varias emisiones, prueba otra. En la web solo se ven los canales en HLS por https que dejan verse desde otra web. También puedes cambiar el reproductor en Interfaz > Reproductor por defecto.': 'If it has several streams, try another one. On the web, only HLS channels over https that allow playback from other sites can be watched. You can also change the player in Interface > Default player.',
    'Si tiene varias emisiones, prueba otra, o cambia el reproductor en Interfaz > Reproductor por defecto. Algunos canales solo se ven en su web.': 'If it has several streams, try another one, or change the player in Interface > Default player. Some channels can only be watched on their website.',
    '¿De dónde sale la programación?': 'Where does the programme guide come from?',
    'De la guía XMLTV que anuncia la lista o de la que pongas al añadirla. Se actualiza sola cada pocas horas; también con «Actualizar ahora».': 'From the XMLTV guide announced by the list, or the one you enter when adding it. It updates by itself every few hours, or with “Update now”.',
    'Favoritos y grupos': 'Favourites and groups',
    'Toca la estrella de un canal para tenerlo en Favoritos. En Listas > Grupos eliges qué grupos se ven en «Todos».': 'Tap a channel’s star to add it to Favourites. In Lists > Groups you choose which groups are shown in “All”.',
    'Pasar mis ajustes a otro sitio': 'Moving my settings elsewhere',
    'En Listas > Copia de los ajustes, «Exportar» guarda un archivo que luego se carga con «Importar» en la web, en la app de Android o en el add-on de Kodi.': 'In Lists > Settings backup, “Export” saves a file that you can then load with “Import” on the web, in the Android app or in the Kodi add-on.',
    'Ventanas flotantes': 'Floating windows',
    'Lo que ves u oyes sigue en una ventana aparte mientras haces otra cosa.': 'What you are watching or listening to keeps going in a separate window while you do something else.',
    'Al salir de un canal, sigue en una ventana pequeña en una esquina mientras buscas otro, también al pasar de TV a Radio. Se mueve arrastrándola y cambia de tamaño pellizcando. Tócala para volver al canal.': 'When you leave a channel, it keeps playing in a small window in a corner while you look for another one, also when switching between TV and Radio. Drag it to move it and pinch to resize it. Tap it to go back to the channel.',
    'Efectos de la radio': 'Radio effects',
    'Luces que se mueven con lo que suena (barras, ondas, círculo o pulso, o uno al azar) y pantalla completa para la emisora.': 'Lights that move with the sound (bars, waves, circle or pulse, or one at random), and full screen for the station.',
    'Opciones de las listas': 'List options',
    'Privacidad': 'Privacy',
    'Política de privacidad de la app': 'App privacy policy',
    'Al salir de la app': 'When leaving the app',
    'Ventana flotante al salir de la app': 'Floating window when leaving the app',
    'Si sales de la app mientras ves un canal o suena la radio con efectos, sigue en una ventana pequeña encima de las demás apps. Tócala para volver.': 'If you leave the app while watching a channel or listening to the radio with effects, it keeps playing in a small window over other apps. Tap it to come back.',
    'Ventana flotante al salir: activada': 'Floating window when leaving: on',
    'Ventana flotante al salir: desactivada': 'Floating window when leaving: off',
    'No se ha podido guardar la preferencia en Kodi': 'Could not save the preference in Kodi',
    'No se ha podido guardar la preferencia': 'Could not save the preference',
    'Hoy': 'Today', 'Mañana': 'Tomorrow', 'Ayer': 'Yesterday',
    'Domingo': 'Sunday', 'Lunes': 'Monday', 'Martes': 'Tuesday', 'Miércoles': 'Wednesday', 'Jueves': 'Thursday',
    'Viernes': 'Friday', 'Sábado': 'Saturday',
    'nunca': 'never', 'ahora mismo': 'just now', 'hace {n} min': '{n} min ago', 'hace {n} h': '{n} h ago', 'hace {n} días': '{n} days ago',
    'Buscar emisora o programa': 'Search station or programme', 'Buscar canal o programa': 'Search channel or programme',
    'Cargando emisoras…': 'Loading stations…', 'Cargando canales…': 'Loading channels…', 'Cargando…': 'Loading…',
    'Secciones': 'Sections',
    'Favorito': 'Favourite', 'Quitar de favoritos': 'Remove from favourites', 'Añadir a favoritos': 'Add to favourites',
    'Subir': 'Move up', 'Bajar': 'Move down', 'Vista': 'View', 'Lista': 'List', 'Logos': 'Logos',
    'Plegar todos': 'Collapse all', 'Desplegar todos': 'Expand all', 'Grupos': 'Groups', 'Todos': 'All', 'Ninguno': 'None',
    'Favoritos': 'Favourites',
    'Aún no hay emisoras: la lista se está descargando o no trae ninguna que se pueda oír aquí.':
      'No stations yet: the list is downloading or has none that can be played here.',
    'Aún no hay canales: la lista se está descargando o no trae ninguno que se pueda ver aquí.':
      'No channels yet: the list is downloading or has none that can be watched here.',
    'No hay ninguna lista de canales.': 'There are no channel lists.',
    'Listas de canales': 'Channel lists', 'Resultados': 'Results',
    'Ninguna emisora ni programa coincide con «{q}».': 'No station or programme matches “{q}”.',
    'Ningún canal ni programa coincide con «{q}».': 'No channel or programme matches “{q}”.',
    'Hecho': 'Done', 'Ordenar': 'Reorder',
    'Aún no hay favoritos. Pulsa la estrella de una emisora para que salga aquí y al principio de la lista.':
      'No favourites yet. Tap a station’s star to show it here and at the top of the list.',
    'Aún no hay favoritos. Pulsa la estrella de un canal para que salga aquí y al principio de la lista.':
      'No favourites yet. Tap a channel’s star to show it here and at the top of the list.',
    'Grupo no encontrado.': 'Group not found.',
    'Añadido a favoritos': 'Added to favourites', 'Quitado de favoritos': 'Removed from favourites',
    'No se ha podido guardar: {error}': 'Could not save: {error}', 'No se ha podido guardar el orden': 'Could not save the order',
    'Volver al canal': 'Back to the channel', 'Ampliar': 'Enlarge', 'Cerrar': 'Close', 'Cambiar el tamaño': 'Resize',
    'Este canal no tiene una emisión que se pueda ver aquí.': 'This channel has no stream that can be watched here.',
    'Ver en su web': 'Watch on its website',
    'Reproductor de YouTube. Si no carga, prueba «Ver en su web».': 'YouTube player. If it does not load, try “Watch on its website”.',
    'Reproductor de la web del canal. Si no carga, prueba «Ver en su web».': 'The channel’s own player. If it does not load, try “Watch on its website”.',
    'Conectando con {name}…': 'Connecting to {name}…',
    'Este navegador no admite hls.js. Prueba con «Nativo del navegador».': 'This browser does not support hls.js. Try “Browser’s own player”.',
    'Este navegador no reproduce HLS por sí mismo. Prueba con «hls.js».': 'This browser cannot play HLS on its own. Try “hls.js”.',
    ', a través de Kodi': ', through Kodi', ', a través de la app': ', through the app',
    ', directo desde la emisora': ', straight from the station', ', directo desde el canal': ', straight from the channel',
    'Audio': 'Audio', 'Automático: ': 'Automatic: ', 'nativo': 'native',
    'No hay conexión a Internet.': 'No Internet connection.',
    'La emisora sonará en cuanto vuelva la conexión.': 'The station will play as soon as the connection is back.',
    'El canal se verá en cuanto vuelva la conexión.': 'The channel will play as soon as the connection is back.',
    'Reintentar': 'Retry', 'Prueba con otra emisión.': 'Try another stream.',
    'No se puede escuchar la emisora.': 'The station cannot be played.', 'No se puede ver el canal.': 'The channel cannot be played.',
    'Puede que no esté emitiendo, que solo funcione desde España o que este navegador no lo admita.':
      'It may be off the air, only work from Spain, or not be supported by this browser.',
    'No llega sonido.': 'No sound is coming through.', 'No llega imagen.': 'No picture is coming through.',
    'Activar sonido': 'Turn sound on', 'El navegador no puede abrir la emisión.': 'The browser cannot open the stream.',
    'AHORA': 'NOW', 'Después, a las {time}:': 'Next, at {time}:',
    'Este canal no tiene guía.': 'This channel has no programme guide.', 'Sin programación disponible.': 'No schedule available.',
    'No se ha podido cargar la guía.': 'Could not load the programme guide.',
    'Emisión {n}': 'Stream {n}', 'Emisión': 'Stream', 'web': 'web', 'audio': 'audio',
    'Volver': 'Back', 'Reproductor': 'Player', 'Ver en la tele': 'Watch on TV', 'Su web': 'Website',
    'Programación': 'Schedule', 'Anterior': 'Previous', 'Siguiente': 'Next',
    'Ajustes': 'Settings', 'Canales y guía': 'Channels and guide',
    '{n} canales · guía de {epg} canales': '{n} channels · guide for {epg} channels',
    'Lista: {lists} · Guía: {epg} · Se actualizan cada {hours} h': 'List: {lists} · Guide: {epg} · Updated every {hours} h',
    'e': 'and', 'comprobando enlaces…': 'checking links…', 'Enlaces:': 'Links:',
    'funcionan {alive} de {total} enlaces ({ago}). Los caídos no se muestran.': '{alive} of {total} links work ({ago}). Broken ones are hidden.',
    'enlaces aún sin comprobar.': 'links not checked yet.',
    'Actualizando…': 'Updating…', 'Actualizar ahora': 'Update now', 'Reproductor por defecto': 'Default player',
    'Automático usa hls.js (o el reproductor del navegador si no lo admite) directo desde el canal y, si falla, lo pide a través de Kodi. Se recuerda en este navegador.':
      'Automatic uses hls.js (or the browser’s own player if hls.js is not supported) straight from the channel and, if that fails, asks Kodi for it. Remembered in this browser.',
    'Automático usa hls.js (o el reproductor del navegador si no lo admite) directo desde el canal y, si falla, lo pide a través de la app, que puede mandar las cabeceras que piden algunos canales.':
      'Automatic uses hls.js (or the browser’s own player if hls.js is not supported) straight from the channel and, if that fails, asks the app for it, which can send the headers some channels require.',
    'Automático': 'Automatic', 'hls.js': 'hls.js', 'Nativo del navegador': 'Browser’s own player',
    'A través de Kodi': 'Through Kodi', 'A través de la app': 'Through the app',
    'Efectos con el sonido': 'Sound effects',
    'En vez de solo la barra de audio, unas barras de luces que se mueven con lo que suena, también en la ventana pequeña. Si la emisora no deja analizar su sonido, se simulan. Gasta algo más de batería. Se recuerda en este navegador.':
      'Instead of just the audio bar, light bars that move with the sound, also in the small window. If the station does not allow its sound to be analysed, they are simulated. Uses a bit more battery. Remembered in this browser.',
    'Pantalla completa': 'Full screen', 'Hay una lista nueva': 'There is a new list', 'Radio con efectos': 'Radio with effects', 'Radio sin efectos': 'Radio without effects',
    'Al salir de un canal': 'When leaving a channel', 'Seguir viendo en pequeño': 'Keep watching in a small window',
    'Lo que ves u oyes sigue en una ventana pequeña en una esquina mientras buscas otro canal, también al pasar de TV a Radio. Tócala para volver al canal.':
      'What you are watching or listening to keeps playing in a small window in a corner while you look for another channel, also when switching between TV and Radio. Tap it to go back to the channel.',
    'Se guarda en Kodi para todos los navegadores.': 'Saved in Kodi for every browser.',
    '{n} canales.': '{n} channels.', 'Se guardan en Kodi y los comparten todos los navegadores.': 'Saved in Kodi and shared by every browser.',
    'Versión {v}': 'Version {v}', 'Canales de {list}': 'Channels from {list}',
    'Las demás opciones están en los ajustes del add-on en Kodi.': 'The other options are in the add-on settings in Kodi.',
    // Perfiles de Kodi
    'Perfil de Kodi': 'Kodi profile', 'Perfil de Kodi: {name}': 'Kodi profile: {name}', 'Otros perfiles': 'Other profiles',
    'Cada perfil tiene sus listas, favoritos y ajustes. Al cambiar, Kodi cambia de usuario también en la tele.': 'Each profile has its own lists, favourites and settings. Switching also changes the user on the TV.',
    '¿Cambiar al perfil {name}?': 'Switch to the {name} profile?', 'Cambiar': 'Switch', 'Código de {name}': '{name} code',
    'Kodi cambiará de usuario también en la tele y se cortará lo que se esté viendo. La web vuelve sola en unos segundos.': 'Kodi will also change user on the TV and whatever is playing will stop. The page comes back by itself in a few seconds.',
    'Cambiando al perfil {name}…': 'Switching to the {name} profile…', 'Kodi está cambiando de usuario. La web vuelve sola en unos segundos.': 'Kodi is changing user. The page comes back by itself in a few seconds.',
    'Kodi no ha vuelto todavía. Si TDT Online no está activado en el perfil {name}, la web no volverá hasta que cambies de perfil desde la tele.': 'Kodi is not back yet. If TDT Online is not enabled in the {name} profile, the page will not come back until you switch profile on the TV.',
    'Este perfil se abre con el mando, desde la tele': 'This profile is opened with the remote, on the TV',
    'Reproductor: {name}': 'Player: {name}', 'Complementos de Kodi': 'Kodi add-ons', 'Complementos de TDT Online': 'TDT Online plugins', 'Abrir {name}': 'Open {name}',
    'Tus películas y series de Kodi.': 'Your Kodi movies and TV shows.',
    '{name} está instalado, pero su web está parada. Se inicia desde sus ajustes en Kodi.':
      '{name} is installed, but its website is stopped. Start it from its settings in Kodi.',
    'Elige una…': 'Choose one…', 'Lista propia (por su dirección)': 'Own list (by its address)',
    'No hay ninguna lista. Añade una para ver canales.': 'There are no lists. Add one to see channels.',
    'Añadir lista': 'Add a list',
    'Si un canal está en varias listas, sale una sola vez con varias emisiones.': 'A channel that is in several lists appears once, with several streams.',
    'Se guarda en los ajustes del add-on en Kodi.': 'Saved in the add-on settings in Kodi.',
    'Quitar lista': 'Remove list', 'En la sección Radio': 'In the Radio section', 'Lista de canales conocida': 'Built-in channel list',
    'Sin dirección: despliégala para ponerla': 'No address: expand it to add one',
    'Falta elegir si es de TV o de radio: no se carga': 'Choose whether it is TV or radio: not loaded until then',
    'Nombre': 'Name', 'Dirección de la lista': 'List address', 'lista': 'list',
    'Guía XMLTV (opcional)': 'XMLTV guide (optional)', 'Si la lista no la anuncia': 'If the list does not announce one',
    '¿Qué tiene la lista?': 'What does the list contain?', 'Canales de TV': 'TV channels', 'Emisoras de radio': 'Radio stations',
    'Las de TV salen en TV y solo se ven los canales en HLS (.m3u8) o que se abren en el navegador. Las de radio salen en Radio, también con audio directo (MP3, AAC, Icecast…).':
      'TV lists appear in TV, and only HLS channels (.m3u8) or those that open in the browser can be watched. Radio lists appear in Radio, also with direct audio (MP3, AAC, Icecast…).',
    'Guardar': 'Save', 'Mi lista': 'My list',
    '{name}: añadida. Puede tardar un poco en aparecer.': '{name}: added. It may take a moment to appear.',
    '{name}: quitada': '{name}: removed',
    'La dirección tiene que empezar por http:// o https://': 'The address must start with http:// or https://',
    'Elige si la lista tiene canales de TV o emisoras de radio': 'Choose whether the list has TV channels or radio stations',
    'Lista guardada. Puede tardar un poco en aparecer.': 'List saved. It may take a moment to appear.', 'Lista guardada': 'List saved',
    'Lista añadida: pon su dirección': 'List added: enter its address',
    'Este canal no se puede ver aquí, pero sí en su web.': 'This channel cannot be watched here, but it can on its website.',
    'Formatos: M3U, JSON (W3U o una lista de canales), Enigma2, PLS, XSPF o una dirección por línea.': 'Formats: M3U, JSON (W3U or a channel list), Enigma2, PLS, XSPF or one address per line.',
    'Instalar': 'Install',
    'Instalar la app': 'Install the app',
    'Instalar TDT Online': 'Install TDT Online',
    'Ahora no': 'Not now',
    'Entendido': 'Got it',
    'No volver a preguntar': "Don't ask again",
    'Cómo instalarla': 'How to install it',
    'TDT Online instalada': 'TDT Online installed',
    'No se volverá a preguntar. Puedes instalarla cuando quieras desde Ajustes.': "You won't be asked again. You can install it any time from Settings.",
    'Instala TDT Online como una app: se abre desde el escritorio o la pantalla de inicio, en su propia ventana y sin la barra del navegador.': 'Install TDT Online as an app: it opens from the desktop or the home screen, in its own window and without the browser bar.',
    'En el iPhone o el iPad: toca el botón Compartir (el cuadrado con la flecha hacia arriba), luego «Añadir a pantalla de inicio» y «Añadir». En Chrome o Firefox para iOS, el botón Compartir está en la barra de direcciones o en el menú.': 'On iPhone or iPad: tap the Share button (the square with the arrow pointing up), then “Add to Home Screen” and “Add”. In Chrome or Firefox for iOS, the Share button is in the address bar or in the menu.',
    'En Firefox: abre el menú (⋮) y toca «Instalar» o «Añadir a pantalla de inicio».': 'In Firefox: open the menu (⋮) and tap “Install” or “Add to Home screen”.',
    'En Samsung Internet: abre el menú (☰), toca «Añadir página a» y elige «Pantalla de inicio».': 'In Samsung Internet: open the menu (☰), tap “Add page to” and choose “Home screen”.',
    'Abre el menú del navegador (⋮) y toca «Instalar aplicación» o «Añadir a pantalla de inicio».': 'Open the browser menu (⋮) and tap “Install app” or “Add to Home screen”.',
    'En Safari para Mac: menú Archivo > «Añadir al Dock» (o el botón Compartir > «Añadir al Dock»).': 'In Safari for Mac: File menu > “Add to Dock” (or the Share button > “Add to Dock”).',
    'Firefox para ordenador no instala webs como apps. Ábrela en Chrome, Edge o, en Mac, Safari, e instálala desde allí.': 'Firefox for desktop does not install websites as apps. Open it in Chrome, Edge or, on a Mac, Safari, and install it from there.',
    'En Edge: abre el menú (…) > Aplicaciones > «Instalar este sitio como aplicación», o pulsa el icono de instalar de la barra de direcciones.': 'In Edge: open the menu (…) > Apps > “Install this site as an app”, or click the install icon in the address bar.',
    'En Chrome: pulsa el icono de instalar de la barra de direcciones, o abre el menú (⋮) > «Transmitir, guardar y compartir» > «Instalar página como aplicación».': 'In Chrome: click the install icon in the address bar, or open the menu (⋮) > “Cast, save and share” > “Install page as app”.',
    'Busca en el menú del navegador «Instalar» o «Añadir a pantalla de inicio». Si no aparece, ábrela en Chrome, Edge o Safari.': 'Look for “Install” or “Add to Home screen” in the browser menu. If it is not there, open it in Chrome, Edge or Safari.',
    'Enviar a la tele': 'Send to TV',
    'Enviado a {name}': 'Sent to {name}',
    'Se está viendo en {name}.': 'Playing on {name}.',
    'Dejar de enviar y ver aquí': 'Stop sending and watch here',
    'Dejar de enviar': 'Stop sending', 'Buscar otra vez': 'Search again',
    'Volumen y brillo con el dedo': 'Volume and brightness with your finger', 'Gestos de volumen y brillo': 'Volume and brightness gestures',
    'Sobre el vídeo o la radio, también a pantalla completa: desliza el dedo hacia arriba o hacia abajo en la mitad derecha para el volumen y en la mitad izquierda para el brillo.':
      'On the video or the radio, also in full screen: swipe up or down on the right half for the volume and on the left half for the brightness.',
    'Cambian el volumen multimedia y el brillo de la pantalla mientras usas la app (el brillo del sistema no se toca).':
      'They change the media volume and the screen brightness while you use the app (the system brightness is not changed).',
    'Cambian el volumen del reproductor y oscurecen la imagen: el navegador no deja cambiar el brillo de la pantalla.':
      'They change the player volume and darken the picture: the browser cannot change the screen brightness.',
    // Reconexión al cortarse un canal que ya se veía (túnel, cambio de wifi a datos)
    'Se ha cortado la conexión.': 'The connection dropped.', 'Reconectando en {n} s (intento {i})…': 'Reconnecting in {n} s (attempt {i})…',
    'Reintentar ahora': 'Retry now', 'Se ha parado la emisión.': 'The stream stopped.', 'Se ha cortado la emisión.': 'The stream was cut off.',
    'Reconectando…': 'Reconnecting…',
    '¿Cargar la copia de los ajustes?': 'Load the settings backup?', 'Cargar': 'Load',
    'Tus listas, favoritos, grupos y preferencias se cambiarán por los del archivo (listas: {lists}; favoritos: {favs}).':
      'Your lists, favourites, groups and preferences will be replaced with the ones in the file (lists: {lists}; favourites: {favs}).',
    '¿Desactivar el modo desarrollador?': 'Turn off developer mode?', 'La publicidad vuelve a estar encendida.': 'Ads will be turned back on.',
    'Desactivar': 'Turn off',
    // Android Auto (web-android/auto.js, solo en la app de Android)
    'TDT Online en la pantalla del coche: la radio y el sonido de tus canales, con tus favoritos, los grupos y la búsqueda por voz. Sin anuncios en el coche. La imagen de la tele no se ve mientras conduces.':
      'TDT Online on your car screen: radio and the sound of your channels, with your favourites, groups and voice search. No ads in the car. TV pictures are not shown while you drive.',
    'Conecta el móvil al coche y abre TDT Online en Android Auto. Si no aparece, en el móvil: ajustes de Android Auto > Personalizar el lanzador, y actívala.':
      'Connect your phone to the car and open TDT Online in Android Auto. If it is not there, on your phone go to Android Auto settings > Customise launcher and turn it on.',
    'En el reproductor del coche, el botón «Salir» para lo que suena y cierra TDT Online en el coche.':
      'In the car player, the “Exit” button stops playback and closes TDT Online in the car.',
    'Volumen y brillo con el dedo, activado': 'Volume and brightness with your finger: on', 'Volumen y brillo con el dedo, apagado': 'Volume and brightness with your finger: off',
    'Volumen: {pct} %': 'Volume: {pct} %', 'Brillo: {pct} %': 'Brightness: {pct} %',
    'Se ha dejado de enviar a la tele.': 'Stopped sending to the TV.',
    'Enviando…': 'Sending…',
    'Buscando Chromecast y Kodi en la wifi…': 'Looking for Chromecast and Kodi on the Wi-Fi…',
    '¿No aparece? El móvil y la tele tienen que estar en la misma wifi. En Kodi: Ajustes > Servicios > Control, «Permitir control remoto por HTTP», y en Zeroconf, «Anunciar servicios».': 'Not showing up? The phone and the TV must be on the same Wi-Fi. In Kodi: Settings > Services > Control, “Allow remote control via HTTP”, and under Zeroconf, “Announce services”.',
    'Los canales que piden cabeceras especiales o que redirigen a otra dirección y los de YouTube solo se pueden enviar a Kodi. Para todo lo demás, también vale «Enviar pantalla» del móvil.': 'Channels that need special headers or redirect to another address and YouTube channels can only be sent to Kodi. For everything else, the phone’s “Cast screen” also works.',
    '{name} no puede abrir esta emisión.': '{name} cannot open this stream.',
    'No se ha podido conectar con {name}.': 'Could not connect to {name}.',
    'Esta emisión ya no está en la lista.': 'This stream is no longer in the list.',
    'No se encuentra el aparato.': 'The device cannot be found.',
    'Este canal no se puede enviar a un Chromecast. Prueba con Kodi o con «Enviar pantalla» del móvil.': 'This channel cannot be sent to a Chromecast. Try Kodi or the phone’s “Cast screen”.',
    'Los canales de YouTube no se pueden enviar desde la app.': 'YouTube channels cannot be sent from the app.',
    '{name} no responde. En Kodi: Ajustes > Servicios > Control > «Permitir control remoto por HTTP».': '{name} does not respond. In Kodi: Settings > Services > Control > “Allow remote control via HTTP”.',
    '{name} pide usuario y contraseña. En Kodi: Ajustes > Servicios > Control, quita la contraseña del servidor web.': '{name} asks for a username and password. In Kodi: Settings > Services > Control, remove the web server password.',
    'Desactivada: no se descarga ni se ven sus canales': 'Turned off: it is not downloaded and its channels are hidden',
    'Activar la lista': 'Turn the list on',
    'Desactivar la lista': 'Turn the list off',
    '{name}: desactivada': '{name}: turned off',
    '{name}: activada': '{name}: turned on',
    'Cargando la programación guardada…': 'Loading the saved guide…', 'Actualizando listas y programación…': 'Updating lists and guide…',
    'para Kodi': 'for Kodi',
    'Ventana flotante al salir': 'Floating window when leaving',
    'Si sales de la app mientras ves un canal, sigue en una ventana pequeña encima de las demás apps. Tócala para volver.': 'If you leave the app while watching a channel, it keeps playing in a small window over other apps. Tap it to go back.',
    'Seguir oyendo la tele al salir': 'Keep hearing TV when leaving',
    'Al salir de la app (sin ventana flotante), la tele sigue sonando como la radio. Si no, se pausa y sigue al volver.': 'When you leave the app (without the floating window), TV keeps playing like the radio. Otherwise it pauses and resumes when you come back.',
    'Descargando la lista…': 'Downloading the list…', 'Descargando las listas…': 'Downloading the lists…',
    'No hay canales que se puedan ver aquí:': 'There are no channels that can be watched here:', 'No hay emisoras que se puedan oír aquí:': 'There are no stations that can be played here:',
    'No trae ningún canal que se pueda ver aquí': 'It has no channels that can be watched here', 'No trae ninguna emisora que se pueda oír aquí': 'It has no stations that can be played here',
 'Descargando…': 'Downloading…', 'Descargando {name}…': 'Downloading {name}…',
    '1 canal': '1 channel', '{n} canales': '{n} channels', '1 emisora': '1 station', '{n} emisoras': '{n} stations',
    '{name}: añadida, con {count}': '{name}: added, with {count}',
    'No se ha podido añadir {name}: {error}': 'Could not add {name}: {error}',
    'No se ha podido añadir {name}: no trae ningún canal que se pueda ver aquí': 'Could not add {name}: it has no channels that can be watched here',
    'No se ha podido añadir {name}: no trae ninguna emisora que se pueda oír aquí': 'Could not add {name}: it has no stations that can be played here',
    'La lista está tardando mucho: seguirá descargándose y aparecerá cuando acabe': 'The list is taking a long time: it will keep downloading and appear when it is done',
    'Grupos que se ven en Radio': 'Groups shown in Radio', 'Grupos que se ven en TV': 'Groups shown in TV',
    '{shown} de {total} grupos. Los ocultos no salen en «Todos» ni al cambiar de canal, pero sí en el buscador y en Favoritos.':
      '{shown} of {total} groups. Hidden ones are left out of “All” and channel switching, but still appear in search and Favourites.',
    'Volver a lo de por defecto': 'Restore defaults', 'Se ven los {n}': 'All {n} shown', 'Se ven {n} de {total}': '{n} of {total} shown',
    'Grupos por defecto': 'Default groups',
    'Listas propias': 'Your own lists', 'España': 'Spain', 'Temáticos': 'Themed',
    'Otros países': 'Other countries',
    'Sin conexión a Internet': 'No Internet connection',
    'Se ve la última lista guardada. Los canales no se podrán ver hasta que vuelva.': 'Showing the last saved list. Channels cannot be played until it comes back.',
    'Las listas se descargarán en cuanto vuelva.': 'The lists will download as soon as it comes back.',
    'Conexión recuperada': 'Back online',
    'No se puede cargar la lista': 'The list cannot be loaded', 'No se puede cargar la lista de canales': 'The channel list cannot be loaded',
    'Se reintenta en unos segundos…': 'Retrying in a few seconds…',
    'Enviado a la tele': 'Sent to the TV', 'Se está viendo en la tele.': 'Playing on the TV.', 'Ver aquí': 'Watch here',
    'Actualizando canales y guía…': 'Updating channels and guide…',
    'Al salir del canal seguirá en pequeño': 'It will keep playing in a small window when you leave the channel',
    'Al salir del canal se para': 'It will stop when you leave the channel',
    'Hay una versión nueva de la web': 'A new version of the website is available', 'Recargar': 'Reload',
    '{n} canales': '{n} channels', '{n} emisoras': '{n} stations', 'y': 'and',
    'Idioma': 'Language', 'Automático (el del navegador)': 'Automatic (the browser’s)', 'Automático (el del móvil)': 'Automatic (the phone’s)',
    'Se recuerda en este navegador.': 'Remembered in this browser.', 'Se recuerda en este móvil.': 'Remembered on this phone.',
    'Aviso legal, privacidad y licencias': 'Legal notice, privacy and licences', 'Aviso legal': 'Legal notice',
    'Publicidad': 'Advertisement', 'Privacidad y anuncios': 'Privacy and ads',
    'Política de privacidad': 'Privacy policy',
    'Copia de los ajustes': 'Settings backup', 'Exportar': 'Export', 'Importar': 'Import',
    'Tus listas, favoritos, grupos y preferencias en un archivo, para guardarlos o pasarlos a otro sitio: vale en la web, en la app de Android y en el add-on de Kodi.':
      'Your lists, favourites, groups and preferences in a file, to keep them or move them elsewhere: it works on the website, the Android app and the Kodi add-on.',
    'Ajustes exportados: {file}': 'Settings exported: {file}', 'No se ha podido exportar: {error}': 'Could not export: {error}',
    'El archivo no es una copia de los ajustes de TDT Online': 'The file is not a TDT Online settings backup',
    'La copia es de una versión más nueva de TDT Online: actualiza para cargarla': 'The backup is from a newer version of TDT Online: update to load it',
    'Tus listas, favoritos, grupos y preferencias se cambiarán por los del archivo (listas: {lists}; favoritos: {favs}). ¿Seguir?':
      'Your lists, favourites, groups and preferences will be replaced with the ones in the file (lists: {lists}; favourites: {favs}). Continue?',
    'Cargando la copia…': 'Loading the backup…', 'Copia cargada': 'Backup loaded',
    'Copia cargada. Se han dejado fuera las listas que no valen aquí ({n}): las de un archivo solo se pueden cargar en la web.': 'Backup loaded. Lists that do not work here were left out ({n}): lists from a file can only be loaded on the website.',
    'No se ha podido cargar la copia: {error}': 'Could not load the backup: {error}',
    'La app muestra un anuncio de Google abajo. Aquí puedes cambiar lo que permites para los anuncios.':
      'The app shows a Google ad at the bottom. Here you can change what you allow for ads.',
    'TDT Online no aloja los vídeos ni los audios: llegan de servidores públicos de prueba y de Internet Archive.': 'TDT Online does not host the videos or the audio: they come from public test servers and the Internet Archive.',
    'Para probar TDT Online, puedes añadir sus listas de demostración:': 'To try TDT Online, you can add its demo lists:',
    'Radio de demostración de TDT Online': 'TDT Online radio demo',
    'Música clásica de Chopin (Musopen, CC0) y audiolibros en español de LibriVox, de dominio público. Sale en la sección Radio.': 'Classical music by Chopin (Musopen, CC0) and Spanish audiobooks from LibriVox, in the public domain. It appears in the Radio section.',
    // Solo en la web (local.js)
    'Archivo': 'File', 'O un archivo de lista de tu equipo': 'Or a list file from your device',
    'Ahora: {file}. Se lee una vez y se guarda en este navegador.': 'Now: {file}. It is read once and saved in this browser.',
    'Solo se ven los canales en HLS (.m3u8) por https que dejan verse desde otra web; las listas de radio, también con audio directo (MP3, AAC…). La dirección de la lista también tiene que dejarse leer desde otra web: si no, sube el archivo.':
      'Only HLS channels (.m3u8) over https that allow playback from other websites can be watched; radio lists also allow direct audio (MP3, AAC…). The list address must also allow reading from other websites: if it does not, upload the file.',
    'No se ha podido leer el archivo': 'Could not read the file', 'Las listas se guardan solo en este navegador.': 'Lists are saved only in this browser.',
    'Para probar TDT Online, puedes añadir su lista de demostración:': 'To try TDT Online, you can add its demo list:',
    'Automático usa hls.js, o el reproductor del navegador si no lo admite. Se recuerda en este navegador.':
      'Automatic uses hls.js, or the browser’s own player if hls.js is not supported. Remembered in this browser.',
    'Puede que no esté emitiendo, que solo funcione desde algunos países o que no deje verse desde otra web.':
      'It may be off the air, only work from some countries, or not allow playback from other websites.',
    // android.js
    'Opciones de la app': 'App options', 'Actualizar canales y guía': 'Update channels and guide', 'Cada {n} horas': 'Every {n} hours',
    'Las listas y la guía se descargan mientras la app está abierta y se guardan en el móvil: sin Internet se ve la última copia.':
      'Lists and the guide download while the app is open and are saved on the phone: without Internet, the last copy is shown.',
    'Guardado': 'Saved', 'Guardado. La lista cambia al cerrar los ajustes.': 'Saved. The list changes when you close the settings.',
  };

  // Lo que manda el servidor (guide.py y server.py, o Channels.kt, Api.kt y Stores.kt en la app)
  var SERVER_EN = {
    'Radio de TDTChannels': 'TDTChannels radio',
    'Demostración de TDT Online': 'TDT Online demo', 'iptv-org: España': 'iptv-org: Spain', 'iptv-org: Música': 'iptv-org: Music', 'iptv-org: Deportes': 'iptv-org: Sports',
    'iptv-org: En español': 'iptv-org: In Spanish',
    'Canales oficiales de España e internacionales, con guía de programación.': 'Official channels from Spain and abroad, with programme guide.',
    'Casi mil emisoras de España e internacionales, en la sección Radio.': 'Almost a thousand radio stations from Spain and abroad, in the Radio section.',
    'Canales de otros países y emisiones alternativas.': 'Channels from other countries and alternative streams.',
    'Canales temáticos gratuitos con anuncios: cine, series, MTV, infantil… Con guía.': 'Free themed channels with ads: movies, series, MTV, kids… With guide.',
    'Canales temáticos gratuitos con anuncios. Con guía.': 'Free themed channels with ads. With guide.',
    'Canales gratuitos con anuncios de Plex. Con guía.': 'Free channels with ads from Plex. With guide.',
    'Canales de España recopilados por la comunidad.': 'Channels from Spain collected by the community.',
    'Canales de música de todo el mundo.': 'Music channels from around the world.',
    'Canales de deportes de todo el mundo.': 'Sports channels from around the world.',
    'Más de 2000 canales en español de todo el mundo. Tarda más en comprobarse.': 'Over 2000 Spanish-language channels from around the world. Takes longer to check.',
    'Canales internacionales': 'International channels', 'Los grupos de otros países de TDTChannels y de Free-TV.': 'The groups from other countries in TDTChannels and Free-TV.',
    'Canales de YouTube y de otras webs': 'YouTube and other website channels', 'Se ven incrustados con el reproductor de su web.': 'Played embedded with their website’s player.',
    'Canales que solo se ven en su web': 'Channels only available on their website',
    'Por ejemplo Antena 3, Cuatro o Telecinco, que TDTChannels no puede ofrecer en abierto. Solo muestran un enlace a su web.':
      'For example Antena 3, Cuatro or Telecinco, which TDTChannels cannot offer for free. They only show a link to their website.',
    'Descartar enlaces a direcciones IP': 'Skip links to IP addresses', 'Suelen no ser oficiales y fallar a menudo.': 'They are usually unofficial and often fail.',
    'Dirección no válida: tiene que empezar por http:// o https://': 'Invalid address: it must start with http:// or https://',
    'Elige si la lista es de TV o de radio': 'Choose whether the list is TV or radio',
    'No responde: revisa la dirección y la conexión': 'No answer: check the address and the connection',
    'No se ha podido descargar: la dirección no es válida o el servidor no la da': 'Could not download it: the address is not valid or the server does not provide it',
    'No es una lista compatible (M3U, JSON, Enigma2, PLS o XSPF) o no trae canales': 'It is not a supported list (M3U, JSON, Enigma2, PLS or XSPF) or it has no channels',
    'No se ha podido leer: la dirección no responde o no deja leerse desde otra web': 'Could not read it: the address does not answer or does not allow reading from another website',
    'Valor no válido': 'Invalid value', 'JSON no válido': 'Invalid JSON', 'Se espera JSON': 'JSON expected', 'Petición demasiado grande': 'Request too large',
    'No encontrado': 'Not found', 'Canal no encontrado': 'Channel not found', 'Método no permitido': 'Method not allowed',
    'Perfil no encontrado': 'Profile not found', 'Este perfil se abre con el mando, desde la tele': 'This profile is opened with the remote, on the TV',
    'Hace falta el código del perfil': 'The profile code is needed', 'Código incorrecto': 'Wrong code', 'Kodi no ha podido cambiar de perfil': 'Kodi could not switch profile',
    'Desactivado en los ajustes': 'Disabled in the settings', 'Kodi no puede abrir este canal': 'Kodi cannot open this channel',
    'Falta el add-on de YouTube en Kodi': 'The YouTube add-on is missing in Kodi', 'Kodi no ha podido abrir el canal': 'Kodi could not open the channel',
    'No disponible en la app': 'Not available in the app', 'No disponible en este add-on': 'Not available in this add-on', 'Descargando la lista de canales': 'Downloading the channel list',
    'Sin conexión a Internet: se ve la última copia guardada': 'No Internet connection: showing the last saved copy',
    'Sin conexión a Internet: aún no hay ninguna lista guardada': 'No Internet connection: no list saved yet',
    'la radio': 'the radio', 'guía vacía': 'empty guide', 'lista vacía': 'empty list',
    'Películas de licencia libre (Blender Foundation, CC BY) y una emisión de prueba, para ver cómo funciona.': 'Free-licensed films (Blender Foundation, CC BY) and a test stream, to see how it works.',
    'Canales de España en abierto recopilados por la comunidad (iptv-org).': 'Free-to-air channels from Spain collected by the community (iptv-org).',
    'El archivo no es una lista compatible (M3U, JSON, Enigma2, PLS o XSPF) o no trae canales': 'The file is not a supported list (M3U, JSON, Enigma2, PLS or XSPF) or it has no channels', 'No disponible en la web': 'Not available on the website',
  };
  // Partes variables: «No se han podido descargar las listas: sin respuesta de Free-TV, la radio»
  var SERVER_PATTERNS = [
    [/^No se han podido leer: (.*)$/, function (m) { return 'Could not read: ' + m[1]; }],
    [/^No se han podido descargar las (listas|guía): (.*)$/, function (m) {
      return (m[1] === 'listas' ? 'Could not download the lists: ' : 'Could not download the guide: ') + detail(m[2]);
    }],
  ];
  function detail(text) {
    var m = /^sin respuesta de (.*)$/.exec(text);
    if (!m) return SERVER_EN[text] || text;
    return 'no response from ' + m[1].split(', ').map(function (name) { return SERVER_EN[name] || name; }).join(', ');
  }

  // Grupos (de TDTChannels, Free-TV y temáticos) y géneros de la guía. Los países, en countries.js
  var GROUPS_EN = {
    'Generalistas': 'General', 'Informativos': 'News', 'Deportivos': 'Sports', 'Deportivas': 'Sports', 'Deportivos Int.': 'International sports',
    'Infantiles': 'Kids', 'Musicales': 'Music', 'Religiosos': 'Religious', 'Eventuales': 'Occasional', 'Populares': 'Popular',
    'Internacional': 'International', 'Int. América': 'Int. America', 'Int. Asia': 'Int. Asia', 'Int. Europa': 'Int. Europe',
    'Int. Otros': 'Int. Other', 'Int. África': 'Int. Africa', 'Streaming': 'Streaming', 'Radios': 'Radio stations',
    'Más canales de España': 'More channels from Spain', 'España': 'Spain',
    'Andalucía': 'Andalusia', 'Aragón': 'Aragon', 'Canarias': 'Canary Islands', 'Castilla y León': 'Castile and León',
    'Castilla-La Mancha': 'Castile-La Mancha', 'Cataluña': 'Catalonia', 'C. de Madrid': 'Madrid', 'C. Foral de Navarra': 'Navarre',
    'C. Valenciana': 'Valencia', 'Illes Balears': 'Balearic Islands', 'P. de Asturias': 'Asturias', 'País Vasco': 'Basque Country',
    'R. de Murcia': 'Murcia',
    'Cine': 'Movies', 'Series': 'Series', 'Entretenimiento': 'Entertainment', 'Música': 'Music', 'Deportes': 'Sports', 'Noticias': 'News',
    'Infantil': 'Kids', 'Anime': 'Anime', 'Documentales y cultura': 'Documentaries & culture', 'Crimen y misterio': 'Crime & mystery',
    'Estilo de vida': 'Lifestyle', 'Variados': 'Miscellaneous',
    'Noticias en español': 'News in Spanish', 'Noticias internacionales': 'International news', 'Economía': 'Business', 'El tiempo': 'Weather',
    'Música (inglés)': 'Music (English)', 'Documentales (inglés)': 'Documentaries (English)', 'Noticias en árabe': 'News in Arabic',
    'Documentales (árabe)': 'Documentaries (Arabic)',
    'Informativo': 'News', 'Serie': 'Series', 'Documental': 'Documentary', 'Magacín': 'Magazine', 'Cultura': 'Culture',
    'Educativo': 'Educational', 'Religioso': 'Religious', 'Espectáculo': 'Show', 'Tertulia': 'Talk show', 'Concurso': 'Game show',
    'Telerrealidad': 'Reality',
  };
  var COUNTRIES_EN = window.TDT_COUNTRIES_EN || {};

  function fill(text, vars) {
    return vars ? String(text).replace(/\{(\w+)\}/g, function (m, k) { return k in vars ? vars[k] : m; }) : String(text);
  }
  window.tdtLang = lang;
  window.tdtLangChoice = chosen;  // auto, es o en
  window.tdtLangDetected = detected;
  // Cambia el idioma y recarga la página, para que todo salga ya en el nuevo
  window.tdtSetLang = function (value) {
    try {
      if (value === 'es' || value === 'en') localStorage.setItem(LANG_KEY, value);
      else localStorage.removeItem(LANG_KEY);
    } catch (e) { /* Sin almacenamiento no se recuerda */ }
    window.location.reload();
  };
  window.tdtT = function (text, vars) {
    return fill(lang === 'es' ? text : (EN.hasOwnProperty(text) ? EN[text] : text), vars);
  };
  window.tdtServer = function (text) {
    if (lang === 'es' || !text) return text;
    if (SERVER_EN.hasOwnProperty(text)) return SERVER_EN[text];
    for (var i = 0; i < SERVER_PATTERNS.length; i++) {
      var m = SERVER_PATTERNS[i][0].exec(text);
      if (m) return SERVER_PATTERNS[i][1](m);
    }
    return text;
  };
  window.tdtGroup = function (name) {
    if (lang === 'es' || !name) return name;
    return GROUPS_EN.hasOwnProperty(name) ? GROUPS_EN[name] : (COUNTRIES_EN.hasOwnProperty(name) ? COUNTRIES_EN[name] : name);
  };

  // Textos fijos de index.html: data-i18n (el texto), data-i18n-ph (el placeholder), data-i18n-aria (aria-label y title)
  if (lang !== 'es') {
    var nodes = document.querySelectorAll('[data-i18n], [data-i18n-ph], [data-i18n-aria]');
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      if (el.hasAttribute('data-i18n')) el.textContent = window.tdtT(el.getAttribute('data-i18n'));
      if (el.hasAttribute('data-i18n-ph')) {
        el.placeholder = window.tdtT(el.getAttribute('data-i18n-ph'));
        el.setAttribute('aria-label', el.placeholder);
      }
      if (el.hasAttribute('data-i18n-aria')) {
        var label = window.tdtT(el.getAttribute('data-i18n-aria'));
        el.setAttribute('aria-label', label);
        if (el.hasAttribute('title')) el.title = label;
      }
    }
  }
})();
