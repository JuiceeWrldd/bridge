# Bridge

App local en Python que pasa playlists entre Spotify y Tidal, en las dos direcciones (Spotify → Tidal y Tidal → Spotify).

- **Solo librería estándar.** No hay dependencias ni nada que instalar; no agregues ninguna.
- Servidor en `http://127.0.0.1:8888` (solo escucha en 127.0.0.1). Se arranca con `iniciar.bat` / `iniciar.py`.
- La interfaz es un solo archivo: `static/index.html` (HTML, CSS y JS juntos).
- Todos los textos para el usuario, mensajes de commit y comentarios van en **español**.

## Estructura

```
puente/plataformas.py  une Spotify y Tidal como "origen" (de dónde se lee) y "destino" (a dónde se pasa).
                       Direcciones: "s2t" (Spotify → Tidal) y "t2s" (Tidal → Spotify)
puente/jobs.py         procesos en segundo plano: analizar, pasar (crear/sincronizar), quitar y
                       "Actualizar todas" (start_update_all: solo agrega verdes nuevas a playlists vinculadas)
puente/matcher.py      emparejamiento (ISRC primero, luego búsqueda por texto) y semáforo verde/amarillo/rojo.
                       Todo texto pasa por light()/norm()/clave(), igual para buscar y para comparar;
                       ninguna función debe lanzar errores con texto raro
tests/                 pruebas con unittest (librería estándar)
puente/spotify.py      cliente de Spotify
puente/tidal.py        cliente de Tidal (API oficial v2, JSON:API)
puente/server.py       servidor HTTP y endpoints /api/*. main(modo_app) arranca Bridge
puente/escritorio.py   modo app (acceso directo): registro en data/bridge.log, ventana --app de Edge/Chrome,
                       instancia única (bridge_responde, traer_ventana) y Vigia (apagado automático)
puente/icono.py        dibuja el ícono del puente y lo guarda como .ico (PNG dentro del .ico)
crear_acceso_directo.py  crea/recrea Bridge.lnk en Escritorio y menú Inicio (pythonw iniciar.py --app);
                       genera static/bridge.ico (no va en git)
puente/storage.py      config, sesiones, vínculos y caché (en data/)
puente/oauth.py        OAuth con PKCE
puente/http_util.py    peticiones HTTP y ApiError
```

Cada vínculo guarda `destino_id`, `nombre`, `repetidas` (true = "Permitir repetidas": el destino queda idéntico
al origen) y `actualizado` ("AAAA-MM-DD HH:MM", la última vez que se pasó o se actualizó).
Qué agregar lo decide siempre `jobs._planear()`, igual para "Pasar" y "Actualizar todas": sin repetidas, cada canción
una vez y las demás apariciones se listan con su posición; con repetidas, se cuentan las apariciones en origen y
destino y se agregan solo las que faltan (nunca se quitan las que sobran). Los vínculos y la caché van separados por dirección: `data/vinculos.json` y `data/cache_tidal.json` para s2t; `data/vinculos_t2s.json` y `data/cache_spotify.json` para t2s.

## APIs: lo que ya se aprendió a la fuerza

### Spotify (modo desarrollo, 2026)
- Leer y agregar canciones: `GET` / `POST /playlists/{id}/items` (no `/tracks`).
- Crear playlist: `POST /me/playlists`.
- Solo se pueden leer playlists **propias o colaborativas**; las de otros usuarios dan 403.
- La búsqueda devuelve **máximo 10 resultados**.
- Pasar el país con `market` explícito (el de la cuenta de Tidal, por ejemplo `US`). **No usar `market=from_token`**: da 403 "Insufficient client scope".
- Escribir exige los permisos `playlist-modify-private` y `playlist-modify-public`. Las sesiones viejas no los tienen y hay que reconectar.

### Tidal (API v2, `https://openapi.tidal.com/v2`)
- La búsqueda es `GET /searchResults?filter[query]=...&countryCode=..&include=tracks`. La forma vieja con el texto en la ruta da 400.
- `GET /tracks?filter[id]=...` puede devolver menos canciones de las pedidas y dejar el resto en `links.next`: hay que seguir las páginas.
- El país (`countryCode`) es el de la cuenta, leído de `/users/me` al conectar; si no viene, `tidal.PAIS_RESPALDO`.
  No hay país configurable.
- Algunas canciones dan 404 en `/tracks`, pero sí vienen dentro de la playlist con `include=items` en `/playlists/{id}/relationships/items`.

## Modo app (acceso directo)

- `iniciar.bat` = consola y navegador por defecto, sin apagado automático (como siempre). `pythonw iniciar.py --app`
  = sin consola; lo que se imprime va a `data/bridge.log` (rota a 512 KB, 1 copia).
- El servidor pide el puerto en exclusiva (`Servidor`, SO_EXCLUSIVEADDRUSE): un segundo arranque falla al abrir el
  puerto, comprueba con `/api/estado` que sea Bridge y solo trae o abre la ventana.
- La página manda `/api/latido` cada 15 s y `/api/adios` al cerrarse; `/login/` avisa que la ventana sale a iniciar
  sesión. `Vigia` apaga a los 8 s sin ventanas, **nunca con un trabajo en curso**. `/api/cerrar` es el botón
  "Cerrar Bridge" (409 si hay algo en curso y no viene `forzar`).
- La página solo muestra "Bridge se cerró" si el servidor no contesta (error de red), no ante un error HTTP.
- Al probar ventanas reales, nunca buscar ni cerrar ventanas solo por el título: el usuario puede tener Bridge
  abierto en su navegador. Comprobar el proceso y que la ventana sea nueva.

## Reglas

- **Nunca subir `config.json` ni `data/`**: tienen las claves y sesiones del usuario. Antes de cada push, comprobar que no estén en git:
  `git ls-files | grep -E '^(config\.json|data/)'` (no debe mostrar nada).
- **Nunca borrar playlists**, en ningún servicio.
- **Quitar canciones siempre con confirmación** del usuario, como acción aparte. "Pasar" nunca quita nada.
- **"Actualizar todas" solo agrega verdes nuevas**: nunca agrega amarillas ni rojas, nunca crea ni recrea playlists
  (si la vinculada ya no existe, la salta) y un error en una playlist no detiene las demás.
- **Los covers nunca se marcan solos**: un cover, karaoke o versión de otro artista nunca puede quedar verde ni marcada automáticamente.

## Antes de dar algo por terminado

1. Comprobar que compila: `python -m py_compile puente/*.py`.
2. Correr los tests (sin red, con búsquedas simuladas): `python -X utf8 -m unittest discover -s tests -v`.
   Si cambias la búsqueda o el emparejamiento, agrega el caso nuevo a `tests/test_busqueda.py`;
   si cambias "Actualizar todas", a `tests/test_actualizar.py` (usa una carpeta temporal, nunca `data/`).
3. Comprobar la sintaxis del JS de `static/index.html`: extraer los bloques `<script>` a un archivo temporal y pasarlo por `node --check`.
4. Probar el cambio con **datos simulados**: llamadas directas en Python a matcher/jobs y, para la interfaz, el navegador con `fetch` simulado.
5. Decirle al usuario **qué no se pudo probar contra las APIs reales** de Spotify y Tidal.

En Windows, para imprimir texto no latino desde Python usar `python -X utf8`.
