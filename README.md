# Bridge · Spotify ⇄ Tidal

Pasa tus playlists entre Spotify y Tidal, en las dos direcciones, desde tu PC. Hecho por [JuiceeWrldd](https://github.com/JuiceeWrldd). No usa servidores de nadie: la app corre en tu computador (`http://127.0.0.1:8888`) y habla directo con Spotify y Tidal con tus propias credenciales.

- **Spotify → Tidal:** en Spotify solo lee. En Tidal crea playlists nuevas y agrega canciones a las que vinculaste; solo quita canciones cuando tú lo pides, con confirmación.
- **Tidal → Spotify:** en Tidal solo lee. En Spotify crea playlists nuevas (privadas, salvo que marques Pública) y agrega canciones a las que vinculaste. Nunca quita nada en Spotify.
- Bridge nunca borra playlists.
- Tus sesiones quedan guardadas solo en la carpeta `data/` de la app.

---

## 1. Requisitos

- **Python 3.9 o más nuevo.** Descárgalo de python.org y, al instalar, marca **"Add Python to PATH"**.
- No hay que instalar nada más: Bridge solo usa lo que trae Python.
- Spotify Premium (desde 2026 Spotify lo exige para las apps de desarrollador).

## 2. Crear la app en Spotify (5 minutos)

1. Entra a <https://developer.spotify.com/dashboard> con tu cuenta y pulsa **Create app**.
2. Nombre: `Bridge`. Descripción: la que quieras.
3. En **Redirect URIs** agrega exactamente:
   `http://127.0.0.1:8888/callback/spotify`
4. En "Which API/SDKs are you planning to use?" marca **Web API**. Acepta los términos y guarda.
5. En **Settings** copia el **Client ID**. Bridge no necesita el Client Secret de Spotify.
6. En **User Management** agrega tu propio correo de Spotify (y el de hasta 4 personas más que vayan a usarla).

## 3. Crear la app en Tidal (5 minutos)

1. Entra a <https://developer.tidal.com>, inicia sesión con tu cuenta de Tidal y ve a **Dashboard → Create new app**.
2. Copia el **Client ID** y el **Client Secret**.
3. En la configuración de la app agrega esta **Redirect URI**:
   `http://127.0.0.1:8888/callback/tidal`
4. Si te pide elegir permisos (scopes), marca: `user.read`, `collection.read`, `playlists.read`, `playlists.write` y `search.read`.

## 4. Configurar Bridge

1. Descomprime la carpeta donde quieras (por ejemplo, en el Escritorio).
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
    "redirect_uri": "http://127.0.0.1:8888/callback/tidal",
    "pais_por_defecto": "CO"
  }
}
```

4. Guarda el archivo y vuelve a abrir **`iniciar.bat`**. Se abre el navegador con Bridge.

## 4b. Abrir Bridge como app (sin ventana negra)

Haz doble clic en **`crear_acceso_directo.bat`** una vez. Pone un acceso directo **Bridge**, con su ícono del puente, en el Escritorio y en el menú Inicio. Si algún día lo borras, vuelve a hacer doble clic en ese archivo y se crea de nuevo.

Al abrir Bridge desde ese acceso directo:

- **No hay ventana negra.** Lo que antes salía en la consola queda en `data/bridge.log`. El archivo no crece sin límite: al llegar a 512 KB empieza uno nuevo y se guarda solo una copia anterior.
- **Se abre en su propia ventana** de Edge o Chrome, sin pestañas ni barra de direcciones y con su ícono en la barra de tareas. Si no hay ninguno de los dos, se abre en tu navegador por defecto.
- **Una sola instancia.** Si Bridge ya está abierto y vuelves a darle al acceso directo, solo trae su ventana al frente; no arranca otro servidor.
- **Se cierra solo.** Al cerrar la ventana, Bridge se apaga a los pocos segundos. Nunca lo hace mientras haya un análisis o una transferencia en curso: espera a que termine. Mientras inicias sesión en Spotify o Tidal tampoco se apaga.
- **Botón "Cerrar Bridge"**, arriba a la derecha. Si hay algo en curso, pide confirmación antes de cerrar; lo que ya se agregó queda agregado.

`iniciar.bat` sigue funcionando igual que antes, con consola, para cuando quieras ver los mensajes. Abierto así, Bridge no se apaga solo: se cierra cerrando la ventana negra o con el botón "Cerrar Bridge".

> `config.json` y la carpeta `data/` tienen tus claves y sesiones. No los subas a GitHub: el `.gitignore` ya los excluye.

## 5. Usarla

1. **Conecta** Spotify y Tidal. Cada botón te lleva a la página oficial de inicio de sesión.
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

## Tidal → Spotify

1. Arriba del paso 2 elige **Tidal → Spotify**. Bridge recuerda la última dirección que usaste.
2. La primera vez, Bridge te pedirá **desconectar y volver a conectar Spotify**: así Spotify le da el permiso de crear playlists (las sesiones de versiones anteriores solo podían leer). No hay que cambiar nada en el Dashboard de Spotify.
3. Aparecen tus playlists de Tidal. Si alguna no aparece (por ejemplo, una playlist de otra persona o editorial de Tidal), pega su enlace abajo y pulsa **Agregar a la lista**.
4. Analiza, revisa el semáforo y pulsa **Pasar a Spotify**. La sincronización funciona igual que en la otra dirección.

Notas:
- En Spotify, Bridge busca por código ISRC canción por canción (Spotify no acepta varios códigos a la vez), así que analizar playlists grandes toma un poco más.
- Quitar canciones que ya no están en Tidal todavía no está disponible hacia Spotify.

## Sincronizar (agregar solo lo nuevo)

Cada vez que pasas una playlist, Bridge recuerda a cuál corresponde en el destino (en `data/vinculos.json` para Spotify → Tidal y `data/vinculos_t2s.json` para Tidal → Spotify). En la lista aparece como **↔ vinculada**.

1. Agrega canciones en Spotify cuando quieras.
2. En Bridge pulsa **Seleccionar vinculadas** (o marca la que quieras) y **Analizar en Tidal**.
3. Las que ya están en Tidal salen en gris; deja marcado **Agregar solo las nuevas** y pulsa **Pasar a Tidal**. Se agregan al final, sin repetir.

¿Ya tenías una playlist en Tidal (por ejemplo, una que pasaste antes de esta versión)? En la revisión elige **Agregar a una playlist que ya tengo en Tidal** y pega su enlace (en Tidal: Compartir → Copiar enlace). Desde ahí queda vinculada.

### Canciones repetidas

Si una canción aparece varias veces en la playlist original, por defecto Bridge la pasa **una sola vez** (en su primera posición). En el paso 5, "N repetidas omitidas" es un enlace: al pulsarlo ves cuáles fueron y en qué posiciones de la playlist original estaban (por ejemplo "Bohemian Rhapsody — Queen · posiciones 12 y 845"). También salen en el CSV de la revisión.

Si quieres que la playlist del destino quede **idéntica** a la original, repetidas incluidas, marca **Permitir repetidas** en esa playlist durante la revisión (paso 4). Al sincronizar, Bridge cuenta cuántas veces está cada canción en el origen y en el destino y agrega solo las que falten; nunca quita las que sobren. La elección queda guardada en el vínculo, así que la próxima sincronización y "Actualizar todas" la respetan.

### Actualizar todas en un clic

Si tienes playlists vinculadas, en el paso 2 aparece **Actualizar todas (N)** junto a "Seleccionar vinculadas". Sincroniza de una vez todas las vinculadas de la dirección elegida:

- Analiza cada una igual que "Analizar" (ISRC, búsqueda, caché y "ya está en el destino").
- Agrega solas **solo las canciones nuevas en verde**, sin repetir (salvo que esa playlist tenga **Permitir repetidas**). Las amarillas y rojas nuevas no se agregan: quedan **pendientes**.
- **Nunca quita canciones ni crea playlists.** Si la playlist vinculada ya no existe en el destino, la salta y te avisa (no la vuelve a crear); ahí mismo puedes desvincularla.
- Si una playlist da error, lo anota y sigue con las demás. Si la sesión venció, se detiene y te lo dice.
- Puedes **Cancelar** en cualquier momento; lo que ya se agregó queda agregado.

Al final ves un resumen por playlist, por ejemplo: «Merengue»: 3 agregadas · 1 pendiente de revisar. El botón **Revisar pendientes** abre la revisión normal (paso 4) solo con las playlists que tienen amarillas o rojas nuevas, para decidirlas a mano o con **Buscar a mano**.

En la lista cada vínculo muestra cuándo se actualizó por última vez: "↔ vinculada con «Merengue» en Tidal · actualizada hoy 12:10".

**Quitar las que borraste en Spotify:** al analizar una playlist vinculada, si en Tidal hay canciones que ya no están en Spotify aparece el botón **Ver las que ya no están en Spotify (N)**. Ahí marcas cuáles quitar y pulsas **Quitar seleccionadas de Tidal**; Bridge pide confirmación antes de quitar nada. Esto es aparte de **Pasar a Tidal**: pasar nunca borra.

## Límites conocidos

- **Playlists de otros usuarios** (por ejemplo, las de Spotify como "Top 50"): desde 2026 Spotify solo deja leer playlists propias o colaborativas. Solución: en Spotify, cópiala a una playlist tuya y pasa esa.
- **Archivos locales y podcasts** no existen en el catálogo de Tidal, así que se marcan en rojo.
- **Canciones que no están en Tidal en Colombia** salen en rojo. Por eso conviene que tu cuenta de Tidal tenga el país correcto.
- Las playlists se crean como **no listadas** (solo tú y quien tenga el enlace), a menos que marques "Pública".

## Si algo falla

| Mensaje | Qué hacer |
|---|---|
| `INVALID_CLIENT: Invalid redirect URI` (Spotify) | La redirect URI del Dashboard debe ser exactamente `http://127.0.0.1:8888/callback/spotify`, sin `/` al final. |
| 403 al leer playlists en Spotify | Agrega tu correo en **User Management** del Dashboard y revisa que tu cuenta sea Premium. |
| Error al conectar Tidal | Revisa la Client ID, el Secret y la redirect URI de Tidal. Si Tidal no acepta `127.0.0.1`, registra `http://localhost:8888/callback/tidal` y cambia lo mismo en `config.json`. |
| `invalid_scope` (Tidal) | Activa en tu app de Tidal los permisos de la sección 3. |
| "La sesión venció" | Pulsa Desconectar y vuelve a conectar. |
| El acceso directo no abre nada | Mira `data/bridge.log`. Si el puerto está ocupado por otro programa, Bridge avisa con un cuadro de mensaje. Prueba también con `iniciar.bat` para ver la consola. |
| El puerto 8888 está ocupado | Cambia `"puerto"` en `config.json` y las dos redirect URIs (aquí y en los dashboards) al nuevo número. |

## Apariencia

El botón de arriba a la derecha cambia entre tema **automático** (sigue el modo de Windows), **claro** y **oscuro**, y se recuerda para la próxima vez. **Acerca de** muestra la versión y los créditos.

## Estructura

```
iniciar.bat / iniciar.py   arranque (iniciar.py --app: modo app, sin consola)
crear_acceso_directo.bat   crea el acceso directo «Bridge» en el Escritorio y el menú Inicio
puente/server.py           servidor local (solo escucha en 127.0.0.1)
puente/escritorio.py       modo app: ventana de Edge/Chrome, una sola instancia, registro y apagado automático
puente/icono.py            dibuja el ícono del puente (.ico)
puente/spotify.py          Spotify: leer, buscar, crear y llenar playlists
puente/tidal.py            Tidal: leer, buscar, crear, llenar y quitar (API oficial v2)
puente/plataformas.py      une Spotify y Tidal como "origen" y "destino" para las dos direcciones
puente/matcher.py          emparejamiento y semáforo
puente/jobs.py             procesos en segundo plano
static/index.html          la interfaz
```

Para agregar otra plataforma (por ejemplo YouTube Music) basta un módulo nuevo y su origen/destino en `plataformas.py`.
