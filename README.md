# Bridge · Spotify ⇄ Tidal ⇄ YouTube

> **English summary.** Bridge is a local desktop app that moves playlists between Spotify and Tidal in both
> directions, and from YouTube / YouTube Music to either of them. It runs entirely on your own computer and talks
> to the official APIs with your own credentials: no third-party servers, no accounts, nothing to install beyond
> Python. Songs are matched by ISRC first and then by a robust text search with a traffic-light review
> (green / yellow / red); YouTube videos are parsed into artist and title and matched with stricter rules, while
> the YouTube API quota is tracked per Pacific-time day. Linked playlists can be kept in sync with one click.
> Written in pure Python (standard library only), with 123 offline unit tests.

Pasa tus playlists entre Spotify y Tidal, en las dos direcciones, y de YouTube (o YouTube Music) a cualquiera de los dos, sin entregarle tus cuentas a nadie: Bridge corre en tu propio PC (`http://127.0.0.1:8888`) y habla directo con las API oficiales con tus credenciales. Existe porque los servicios que hacen esto piden acceso a tus dos cuentas desde sus servidores; Bridge hace lo mismo sin intermediarios.

Hecho por [JuiceeWrldd](https://github.com/JuiceeWrldd) · Licencia [MIT](LICENSE)

## Capturas

| | |
|---|---|
| ![Conectar las cuentas](docs/capturas/01-conectar.png) | ![Elegir playlists y Actualizar todas](docs/capturas/02-playlists.png) |
| Conectar Spotify y Tidal | Elegir playlists, vínculos y «Actualizar todas» |
| ![Revisión con semáforo](docs/capturas/03-revision.png) | ![Buscar a mano](docs/capturas/04-buscar-a-mano.png) |
| Revisión con semáforo verde / amarillo / rojo | «Buscar a mano» en una fila |
| ![Resumen de Actualizar todas](docs/capturas/05-resumen.png) | ![Tema oscuro](docs/capturas/06-oscuro.png) |
| Resumen por playlist | Tema oscuro |

## Características principales

- **Tres plataformas:** Spotify → Tidal, Tidal → Spotify, YouTube → Spotify y YouTube → Tidal, con la misma lógica para todas. Se elige con dos listas: «De [plataforma] a [plataforma]». Pasar hacia YouTube llegará en una próxima versión.
- **YouTube sin ISRC:** de cada video saca artista y canción («Artista - Canción (Official Video)», «[Lyrics]», «ft.», canales «Artista - Topic» de YouTube Music…). Solo marca en verde lo que coincide del todo, duración incluida; si el título del video no es claro, la deja amarilla. Los videos privados o eliminados se marcan como no disponibles.
- **Cupo de YouTube a la vista:** lleva la cuenta de las unidades gastadas cada día (Google lo renueva a medianoche, hora del Pacífico), la muestra en la tarjeta de YouTube y avisa antes de quedarse sin cupo.
- **Emparejamiento por ISRC y búsqueda, con semáforo.** Primero busca el código ISRC de cada grabación (coincidencia exacta). Si no hay, busca por artista y título y compara duración y tipo de versión. Cada canción queda en verde (segura), amarilla (probable, para revisar) o roja (no encontrada), con el motivo.
- **Sincronización:** cada playlist pasada queda vinculada a la del destino. Al volver a pasarla solo se agrega lo nuevo, sin repetir. Opcionalmente se permiten repetidas para que el destino quede idéntico al original.
- **«Actualizar todas»:** sincroniza en un clic todas las playlists vinculadas. Solo agrega lo seguro (verde), deja lo dudoso para revisar, nunca quita ni crea playlists, y un error en una playlist no detiene las demás.
- **Búsqueda a mano** en cada fila, para elegir tú la canción correcta.
- **Detección de covers:** un cover, karaoke, tributo o versión de otro artista nunca queda en verde ni se marca solo.
- **Búsqueda robusta:** apóstrofos y comillas de todo tipo, tildes, otros alfabetos (japonés, coreano, cirílico, árabe, hindi…), caracteres de ancho completo, símbolos en los nombres (P!nk, Ke$ha, AC/DC, M.I.A.), emojis, «feat.», «with», «x» y versiones en el título. Una canción con datos raros queda en rojo con su motivo y el análisis sigue.
- **App de escritorio en Windows:** acceso directo con ícono propio, sin consola, ventana tipo app (Edge o Chrome con `--app`), una sola instancia y apagado automático al cerrar la ventana, que nunca interrumpe un trabajo en curso.
- **Seguridad por defecto:** nunca borra playlists; quitar canciones es una acción aparte que siempre pide confirmación.

## Decisiones técnicas

- **Solo la librería estándar de Python.** Cero dependencias: HTTP con `urllib`, servidor con `http.server`, OAuth, JSON, el ícono `.ico` (dibujado píxel a píxel y guardado como PNG con `zlib`), el registro rotativo y la integración con Windows (`ctypes`, `winreg`). Instalar Python basta.
- **OAuth 2.0 con PKCE (S256)** para las tres plataformas. Los tokens se guardan solo en `data/` y se renuevan solos con el refresh token. Si el servicio ya no acepta renovarla (Google responde `invalid_grant`, por ejemplo a los 7 días en modo prueba), Bridge lo dice tal cual y muestra **Reconectar**, sin errores raros. El servidor escucha únicamente en `127.0.0.1` y rechaza peticiones con otro `Host`.
- **YouTube Data API v3 y su cupo:** 10.000 unidades al día por proyecto. Leer cuesta 1 unidad por página de 50 videos (`playlistItems.list`) y 1 por cada 50 duraciones (`videos.list`): una playlist de 500 videos gasta unas 20. Escribir costará 50 por video (`playlistItems.insert`), por eso pasar hacia YouTube va aparte. El día del cupo se calcula en hora del Pacífico sin depender de la base de husos horarios (Windows no la trae con Python).
- **JSON:API de Tidal (API oficial v2):** las canciones vienen en `relationships` e `included`, las páginas se siguen con `links.next`, y los ISRC y las canciones se piden en lotes de 20.
- **Límites y errores:** ante un 429 se respeta `Retry-After`; ante errores 5xx o de red se reintenta con espera exponencial; cada servidor tiene un ritmo mínimo entre llamadas. Los errores de la cuenta (401, 403) detienen el trabajo con un mensaje claro; los de una sola canción no.
- **Paginación en todo:** playlists, canciones y resultados de Spotify (`next`) y Tidal (`links.next`).
- **Cambios de las API en 2026, resueltos sobre la marcha:**
  - Tidal cambió la búsqueda: la forma vieja, con el texto en la ruta, empezó a dar 400. Ahora se usa `GET /searchResults?filter[query]=…`.
  - `GET /tracks?filter[id]=…` de Tidal puede devolver menos canciones de las pedidas y dejar el resto en otra página. Algunas dan 404 ahí, pero sí vienen dentro de la playlist con `include=items`; Bridge las recupera por ese camino.
  - Spotify en modo desarrollo: solo deja leer playlists propias o colaborativas, devuelve como máximo 10 resultados por búsqueda, se lee y escribe con `/playlists/{id}/items` (no `/tracks`) y `market=from_token` da 403 por falta de permiso, así que el país se pasa explícito. Bridge marca como bloqueadas las playlists que no se pueden leer y explica por qué.
  - Spotify no busca varios ISRC a la vez: hacia Spotify se busca uno por uno, con caché para no repetir.
- **Caché de emparejamientos y vínculos** por pareja de plataformas (`data/vinculos_y2s.json`, `data/cache_y2t.json`…). Spotify ⇄ Tidal conservan sus archivos de siempre, así que los vínculos y la caché que ya tenías siguen funcionando.
- **Escrituras atómicas** de la configuración, los vínculos y la caché (archivo temporal + `os.replace`).

## Arquitectura

`puente/plataformas.py` envuelve Spotify, Tidal y YouTube en dos papeles: **origen** (de dónde se leen las playlists: `playlists()`, `tracks()`) y **destino** (a dónde se pasan: `by_isrc()`, `search()`, `items()`, `create()`, `add()`…). Cada dirección (`s2t`, `t2s`, `y2s`, `y2t`: letra del origen, «2», letra del destino) es un par origen/destino, así que el análisis, la sincronización y «Actualizar todas» (`puente/jobs.py`) no saben qué servicio hay a cada lado. El emparejamiento y el semáforo viven en `puente/matcher.py`, y la interfaz es un solo archivo, `static/index.html`, que habla con el servidor local por `/api/*`. Pasar hacia YouTube (etapa 2) será escribir `DestinoYouTube` y sumarlo en `parejas()`.

```
iniciar.bat / iniciar.py   arranque (iniciar.py --app: modo app, sin consola)
crear_acceso_directo.bat   crea el acceso directo «Bridge» en el Escritorio y el menú Inicio
puente/server.py           servidor local (solo escucha en 127.0.0.1) y endpoints /api/*
puente/plataformas.py      Spotify, Tidal y YouTube como "origen" y "destino", para cualquier pareja
puente/jobs.py             procesos en segundo plano: analizar, pasar, quitar y «Actualizar todas»
puente/matcher.py          normalización de texto, emparejamiento y semáforo
puente/spotify.py          cliente de Spotify
puente/tidal.py            cliente de Tidal (API oficial v2, JSON:API)
puente/youtube.py          cliente de YouTube (Data API v3): leer playlists, título del video -> canción, cupo
puente/oauth.py            OAuth 2.0 con PKCE
puente/http_util.py        HTTP con reintentos, 429 y ritmo por servidor
puente/storage.py          configuración, sesiones, vínculos y caché (en data/)
puente/escritorio.py       modo app: ventana, instancia única, registro y apagado automático
puente/icono.py            dibuja el ícono del puente (.ico)
static/index.html          la interfaz (HTML, CSS y JS en un archivo)
tests/                     123 pruebas con unittest, sin red
```

## Tests

```
python -m unittest discover -s tests
```

123 pruebas con `unittest`, sin red y sin tocar ninguna cuenta: las API se simulan y los datos van a una carpeta temporal. Cubren la normalización y la búsqueda (con decenas de casos de texto raro y otros alfabetos), el emparejamiento y los covers, el análisis completo con errores a mitad, «Actualizar todas» en todas las direcciones, YouTube con su API simulada (títulos de video de todo tipo, canales Topic, videos privados y eliminados, cupo agotado, sesión vencida a los 7 días, hora del Pacífico con sus cambios de horario), las canciones repetidas, y la parte de escritorio (instancia única, apagado automático que respeta los trabajos en curso, registro, ícono y acceso directo). En Windows, para que la consola muestre bien los caracteres de otros alfabetos, usa `python -X utf8 -m unittest discover -s tests -v`.

## Nota

Desarrollado con ayuda de [Claude Code](https://claude.com/claude-code).

---

## Guía de uso

Cómo instalarlo y usarlo, paso a paso.

### 1. Requisitos

- **Python 3.9 o más nuevo.** Descárgalo de python.org y, al instalar, marca **"Add Python to PATH"**.
- No hay que instalar nada más: Bridge solo usa lo que trae Python.
- Spotify Premium (desde 2026 Spotify lo exige para las apps de desarrollador).
- Solo necesitas configurar las plataformas que vayas a usar. Por ejemplo, para pasar de YouTube a Spotify bastan Spotify y YouTube.

### 2. Crear la app en Spotify (5 minutos)

1. Entra a <https://developer.spotify.com/dashboard> con tu cuenta y pulsa **Create app**.
2. Nombre: `Bridge`. Descripción: la que quieras.
3. En **Redirect URIs** agrega exactamente:
   `http://127.0.0.1:8888/callback/spotify`
4. En "Which API/SDKs are you planning to use?" marca **Web API**. Acepta los términos y guarda.
5. En **Settings** copia el **Client ID**. Bridge no necesita el Client Secret de Spotify.
6. En **User Management** agrega tu propio correo de Spotify (y el de hasta 4 personas más que vayan a usarla).

### 3. Crear la app en Tidal (5 minutos)

1. Entra a <https://developer.tidal.com>, inicia sesión con tu cuenta de Tidal y ve a **Dashboard → Create new app**.
2. Copia el **Client ID** y el **Client Secret**.
3. En la configuración de la app agrega esta **Redirect URI**:
   `http://127.0.0.1:8888/callback/tidal`
4. Si te pide elegir permisos (scopes), marca: `user.read`, `collection.read`, `playlists.read`, `playlists.write` y `search.read`.

### 3b. Crear las credenciales de YouTube en Google Cloud (10 minutos, gratis)

Solo si vas a pasar playlists desde YouTube o YouTube Music. ¿Nunca lo has hecho? No pasa nada: son puros clics y no hay que pagar ni poner una tarjeta.

1. **Entra** a <https://console.cloud.google.com> con tu cuenta de Google (la misma de tu canal de YouTube). Si es la primera vez, acepta los términos.
2. **Crea un proyecto.** Arriba a la izquierda, junto al logo, hay un selector de proyecto: púlsalo → **Proyecto nuevo** → nombre `Bridge` → **Crear**. Cuando termine, asegúrate de que arriba diga `Bridge` (si no, elígelo en ese mismo selector).
3. **Activa la API de YouTube.** En el buscador de arriba escribe `YouTube Data API v3`, ábrela y pulsa **Habilitar**.
4. **Configura la pantalla de permisos.** En el buscador escribe `Google Auth Platform` (o en el menú ☰: **APIs y servicios → Pantalla de consentimiento de OAuth**) y pulsa **Comenzar**:
   - Nombre de la app: `Bridge`. Correo de asistencia: el tuyo.
   - Público: **Externo**.
   - Información de contacto: tu correo. Acepta la política y pulsa **Crear**.
5. **Agrégate como usuario de prueba.** En **Público** (Audience), en «Usuarios de prueba», pulsa **Add users**, escribe el correo de tu cuenta de Google (la de YouTube) y guarda. Deja la app en estado **Prueba** (Testing): no hace falta publicarla.
6. **Crea el cliente.** Ve a **Clientes** (o **APIs y servicios → Credenciales → Crear credenciales → ID de cliente de OAuth**) → **Crear cliente**:
   - Tipo de aplicación: **App de escritorio**.
   - Nombre: `Bridge`. Pulsa **Crear**.
7. **Copia el ID de cliente y el Secreto del cliente** que aparecen en ese momento (o descarga el JSON). Google puede no volver a mostrar el secreto: si lo pierdes, en ese cliente agrega un secreto nuevo.

No hay que registrar ninguna dirección de regreso (redirect URI): los clientes de tipo «App de escritorio» aceptan `http://127.0.0.1` sin registrarla.

Dos cosas normales de las apps en modo prueba:

- Al conectar YouTube, Google muestra **«Google no verificó esta app»**. Es tu propia app: pulsa **Continuar** y luego permite **Ver tu cuenta de YouTube**. Bridge solo pide ese permiso de lectura.
- **La sesión dura 7 días.** Pasado ese tiempo, la tarjeta de YouTube dice «La sesión venció» y muestra **Reconectar**: es un clic. Se evitaría publicando la app, pero para eso Google exige una verificación que no vale la pena para uso personal.

### 4. Configurar Bridge

1. Descarga o clona el repositorio donde quieras (por ejemplo, en el Escritorio).
2. Haz doble clic en **`iniciar.bat`** una vez. Se crea el archivo `config.json`. Cierra la ventana.
3. Abre `config.json` con el Bloc de notas y pega tus datos:

```json
{
  "puerto": 8888,
  "spotify": {
    "client_id": "PEGA_AQUI_EL_CLIENT_ID_DE_SPOTIFY",
    "redirect_uri": "http://127.0.0.1:8888/callback/spotify"
  },
  "tidal": {
    "client_id": "PEGA_AQUI_EL_CLIENT_ID_DE_TIDAL",
    "client_secret": "PEGA_AQUI_EL_CLIENT_SECRET_DE_TIDAL",
    "redirect_uri": "http://127.0.0.1:8888/callback/tidal"
  },
  "youtube": {
    "client_id": "PEGA_AQUI_EL_ID_DE_CLIENTE_DE_GOOGLE.apps.googleusercontent.com",
    "client_secret": "PEGA_AQUI_EL_SECRETO_DEL_CLIENTE_DE_GOOGLE",
    "redirect_uri": "http://127.0.0.1:8888/",
    "cupo_diario": 10000
  }
}
```

   Si no vas a usar YouTube, deja vacía su sección. `cupo_diario` solo cambia si Google te aprobó más cupo.

4. Guarda el archivo y vuelve a abrir **`iniciar.bat`**. Se abre el navegador con Bridge.

### 4b. Abrir Bridge como app (sin ventana negra)

Haz doble clic en **`crear_acceso_directo.bat`** una vez. Pone un acceso directo **Bridge**, con su ícono del puente, en el Escritorio y en el menú Inicio. Si algún día lo borras, vuelve a hacer doble clic en ese archivo y se crea de nuevo.

Al abrir Bridge desde ese acceso directo:

- **No hay ventana negra.** Lo que antes salía en la consola queda en `data/bridge.log`. El archivo no crece sin límite: al llegar a 512 KB empieza uno nuevo y se guarda solo una copia anterior.
- **Se abre en su propia ventana** de Edge o Chrome, sin pestañas ni barra de direcciones y con su ícono en la barra de tareas. Si no hay ninguno de los dos, se abre en tu navegador por defecto.
- **Una sola instancia.** Si Bridge ya está abierto y vuelves a darle al acceso directo, solo trae su ventana al frente; no arranca otro servidor.
- **Se cierra solo.** Al cerrar la ventana, Bridge se apaga a los pocos segundos. Nunca lo hace mientras haya un análisis o una transferencia en curso: espera a que termine. Mientras inicias sesión en Spotify, Tidal o YouTube tampoco se apaga.
- **Botón "Cerrar Bridge"**, arriba a la derecha. Si hay algo en curso, pide confirmación antes de cerrar; lo que ya se agregó queda agregado.

`iniciar.bat` sigue funcionando igual que antes, con consola, para cuando quieras ver los mensajes. Abierto así, Bridge no se apaga solo: se cierra cerrando la ventana negra o con el botón "Cerrar Bridge".

> `config.json` y la carpeta `data/` tienen tus claves y sesiones. No los subas a GitHub: el `.gitignore` ya los excluye.

### 5. Usarla

1. **Conecta** las plataformas que vayas a usar (al menos dos). Cada botón te lleva a la página oficial de inicio de sesión. Arriba del paso 2 eliges la dirección: **De** [Spotify / Tidal / YouTube] **a** [Spotify / Tidal]. Bridge recuerda la última que usaste y no deja elegir la misma plataforma en las dos listas; el botón ⇄ la invierte.
2. **Elige** las playlists. También aparece "Canciones que me gustan".
3. **Analizar en Tidal**: Bridge busca cada canción.
   - Primero por **código ISRC**, el identificador único de cada grabación. Así la coincidencia es exacta.
   - Si eso falla, busca por artista y título y compara la duración y el tipo de versión (en vivo, remix, acústica, cover…).
4. **Revisa** el semáforo:
   - 🟢 **Verde**: coincidencia segura.
   - 🟡 **Amarillo**: probable. Ya va marcada; desmárcala si no es la que quieres.
   - 🔴 **Rojo**: no se encontró algo confiable. Si aparece un candidato, puedes marcarlo a mano.

   Puedes cambiar el nombre que tendrá en Tidal, hacerla pública y descargar en CSV la lista de canciones que no se pasaron.
5. **Crear en Tidal**. Al final te da el enlace de cada playlist creada.

Las canciones que ya emparejó quedan guardadas en `data/cache_tidal.json`, así que la segunda vez es mucho más rápido.

### Tidal → Spotify

1. Arriba del paso 2 elige **Tidal → Spotify**. Bridge recuerda la última dirección que usaste.
2. La primera vez, Bridge te pedirá **desconectar y volver a conectar Spotify**: así Spotify le da el permiso de crear playlists (las sesiones de versiones anteriores solo podían leer). No hay que cambiar nada en el Dashboard de Spotify.
3. Aparecen tus playlists de Tidal. Si alguna no aparece (por ejemplo, una playlist de otra persona o editorial de Tidal), pega su enlace abajo y pulsa **Agregar a la lista**.
4. Analiza, revisa el semáforo y pulsa **Pasar a Spotify**. La sincronización funciona igual que en la otra dirección.

Notas:
- En Spotify, Bridge busca por código ISRC canción por canción (Spotify no acepta varios códigos a la vez), así que analizar playlists grandes toma un poco más.
- Quitar canciones que ya no están en Tidal todavía no está disponible hacia Spotify.

### YouTube → Spotify o Tidal

1. Conecta **YouTube** en el paso 1 (necesitas las credenciales de la sección 3b) y el destino (Spotify o Tidal).
2. En el paso 2 elige **De YouTube a Spotify** (o **a Tidal**). Aparecen tus playlists de YouTube, que son las mismas de YouTube Music, y **Videos que me gustan** si YouTube la entrega. Las playlists guardadas de otras personas no salen en la lista: pega su enlace abajo (Compartir → Copiar enlace) y pulsa **Agregar a la lista**.
3. **Analizar**: Bridge lee los videos y saca de cada título el artista y la canción:
   - Canales **«Artista - Topic»** (los automáticos de YouTube Music): el artista y el álbum vienen directos de YouTube.
   - Videos normales: entiende «Artista - Canción (Official Video)», «[Lyrics]», «(Audio)», «ft.», «【MV】», «Artista「Canción」» y similares, y quita lo que no es la canción.
   - La duración de cada video sirve para comparar.
4. **El semáforo es más estricto que entre Spotify y Tidal**, porque YouTube no tiene códigos ISRC:
   - 🟢 Solo si título, artista y duración (±3 s) coinciden y el título del video era claro: un canal Topic, o «Artista - Canción» subido por el mismo artista.
   - 🟡 Si el video es de otro canal (de letras, de un sello), no dice «Artista - Canción», o dura distinto (un videoclip con intro). Revísala: el título original del video aparece debajo, con su enlace.
   - 🔴 Covers, karaokes y videos privados o eliminados nunca se pasan solos.
5. **Pasar a Spotify / Tidal**. La sincronización y «Actualizar todas» funcionan igual que en las demás direcciones.

**El cupo diario de YouTube.** Google da a tu proyecto 10.000 unidades al día y las renueva a medianoche, hora del Pacífico. La tarjeta de YouTube muestra lo gastado: «Cupo usado hoy: 320 / 10.000 · se renueva a las 03:00» (la hora es la de tu PC). Leer es barato: 2 unidades por cada 50 videos (una playlist de 500 videos gasta unas 20), así que en la práctica alcanza para miles de playlists al día. Desde el 80 % la tarjeta avisa, y si lo que vas a analizar no alcanza, Bridge te lo dice **antes** de empezar. La cuenta se guarda en `data/cuota_youtube.json`; es la de Bridge: si usas el mismo proyecto de Google en otra app, Google puede llevar más.

### Sincronizar (agregar solo lo nuevo)

Cada vez que pasas una playlist, Bridge recuerda a cuál corresponde en el destino: un archivo por pareja de plataformas en `data/` (`vinculos.json` para Spotify → Tidal, `vinculos_t2s.json` para Tidal → Spotify, `vinculos_y2s.json` para YouTube → Spotify y `vinculos_y2t.json` para YouTube → Tidal). En la lista aparece como **↔ vinculada**.

1. Agrega canciones en Spotify cuando quieras.
2. En Bridge pulsa **Seleccionar vinculadas** (o marca la que quieras) y **Analizar en Tidal**.
3. Las que ya están en Tidal salen en gris; deja marcado **Agregar solo las nuevas** y pulsa **Pasar a Tidal**. Se agregan al final, sin repetir.

¿Ya tenías una playlist en Tidal (por ejemplo, una que pasaste antes de esta versión)? En la revisión elige **Agregar a una playlist que ya tengo en Tidal** y pega su enlace (en Tidal: Compartir → Copiar enlace). Desde ahí queda vinculada.

#### Canciones repetidas

Si una canción aparece varias veces en la playlist original, por defecto Bridge la pasa **una sola vez** (en su primera posición). En el paso 5, "N repetidas omitidas" es un enlace: al pulsarlo ves cuáles fueron y en qué posiciones de la playlist original estaban (por ejemplo "Bohemian Rhapsody — Queen · posiciones 12 y 845"). También salen en el CSV de la revisión.

Si quieres que la playlist del destino quede **idéntica** a la original, repetidas incluidas, marca **Permitir repetidas** en esa playlist durante la revisión (paso 4). Al sincronizar, Bridge cuenta cuántas veces está cada canción en el origen y en el destino y agrega solo las que falten; nunca quita las que sobren. La elección queda guardada en el vínculo, así que la próxima sincronización y "Actualizar todas" la respetan.

#### Actualizar todas en un clic

Si tienes playlists vinculadas, en el paso 2 aparece **Actualizar todas (N)** junto a "Seleccionar vinculadas". Sincroniza de una vez todas las vinculadas de la dirección elegida:

- Analiza cada una igual que "Analizar" (ISRC, búsqueda, caché y "ya está en el destino").
- Agrega solas **solo las canciones nuevas en verde**, sin repetir (salvo que esa playlist tenga **Permitir repetidas**). Las amarillas y rojas nuevas no se agregan: quedan **pendientes**.
- **Nunca quita canciones ni crea playlists.** Si la playlist vinculada ya no existe en el destino, la salta y te avisa (no la vuelve a crear); ahí mismo puedes desvincularla.
- Si una playlist da error, lo anota y sigue con las demás. Si la sesión venció, se detiene y te lo dice.
- Puedes **Cancelar** en cualquier momento; lo que ya se agregó queda agregado.

Al final ves un resumen por playlist, por ejemplo: «Merengue»: 3 agregadas · 1 pendiente de revisar. El botón **Revisar pendientes** abre la revisión normal (paso 4) solo con las playlists que tienen amarillas o rojas nuevas, para decidirlas a mano o con **Buscar a mano**.

En la lista cada vínculo muestra cuándo se actualizó por última vez: "↔ vinculada con «Merengue» en Tidal · actualizada hoy 12:10".

**Quitar las que borraste en Spotify:** al analizar una playlist vinculada, si en Tidal hay canciones que ya no están en Spotify aparece el botón **Ver las que ya no están en Spotify (N)**. Ahí marcas cuáles quitar y pulsas **Quitar seleccionadas de Tidal**; Bridge pide confirmación antes de quitar nada. Esto es aparte de **Pasar a Tidal**: pasar nunca borra.

### Límites conocidos

- **Playlists de otros usuarios** (por ejemplo, las de Spotify como "Top 50"): desde 2026 Spotify solo deja leer playlists propias o colaborativas. Solución: en Spotify, cópiala a una playlist tuya y pasa esa.
- **Archivos locales y podcasts** no existen en el catálogo de Tidal, así que se marcan en rojo.
- **Canciones que no están en el catálogo de tu país** salen en rojo. Bridge usa el país de tu cuenta de Tidal (también para buscar en Spotify); si no conectaste Tidal, el de tu canal de YouTube. Conviene que esas cuentas tengan el país correcto.
- **YouTube:** «Videos que me gustan» incluye todo lo que marcaste con 👍, no solo música; lo que no sea una canción quedará en rojo o amarillo. Las **Mix** que arma YouTube no se pueden leer con la API: guárdalas primero como playlist tuya. Pasar **hacia** YouTube todavía no está disponible.
- Las playlists se crean como **no listadas** (solo tú y quien tenga el enlace), a menos que marques "Pública".

### Si algo falla

| Mensaje | Qué hacer |
|---|---|
| `INVALID_CLIENT: Invalid redirect URI` (Spotify) | La redirect URI del Dashboard debe ser exactamente `http://127.0.0.1:8888/callback/spotify`, sin `/` al final. |
| 403 al leer playlists en Spotify | Agrega tu correo en **User Management** del Dashboard y revisa que tu cuenta sea Premium. |
| Error al conectar Tidal | Revisa la Client ID, el Secret y la redirect URI de Tidal. Si Tidal no acepta `127.0.0.1`, registra `http://localhost:8888/callback/tidal` y cambia lo mismo en `config.json`. |
| `invalid_scope` (Tidal) | Activa en tu app de Tidal los permisos de la sección 3. |
| "La sesión venció" | Pulsa **Reconectar** (o Desconectar y vuelve a conectar). En YouTube pasa cada 7 días mientras tu app de Google esté en modo «Prueba»: es normal. |
| «Acceso bloqueado: Bridge no completó el proceso de verificación» (Google) | Falta agregarte como usuario de prueba: Google Cloud → Google Auth Platform → Público → Usuarios de prueba → agrega tu correo (sección 3b, paso 5). |
| «La API de YouTube no está activada» | Habilita **YouTube Data API v3** en tu proyecto (sección 3b, paso 3). |
| «Se acabó el cupo diario de YouTube» | Espera a la hora que dice el mensaje (medianoche en el Pacífico). Lo que ya se pasó queda pasado. |
| YouTube no muestra el botón Conectar | Faltan el `client_id` o el `client_secret` en la sección `"youtube"` de `config.json`. Reinicia Bridge después de pegarlos. |
| El acceso directo no abre nada | Mira `data/bridge.log`. Si el puerto está ocupado por otro programa, Bridge avisa con un cuadro de mensaje. Prueba también con `iniciar.bat` para ver la consola. |
| El puerto 8888 está ocupado | Cambia `"puerto"` en `config.json` y las dos redirect URIs (aquí y en los dashboards) al nuevo número. |

### Apariencia

El botón de arriba a la derecha cambia entre tema **automático** (sigue el modo de Windows), **claro** y **oscuro**, y se recuerda para la próxima vez. **Acerca de** muestra la versión y los créditos.