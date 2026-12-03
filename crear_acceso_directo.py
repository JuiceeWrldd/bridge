"""Crea (o vuelve a crear) el acceso directo «Bridge» en el Escritorio y en el menú Inicio.

El acceso directo abre Bridge sin ventana negra (con pythonw) y en una ventana tipo app.
Si lo borras, vuelve a correr este script (doble clic en crear_acceso_directo.bat).

    python crear_acceso_directo.py                  Escritorio y menú Inicio
    python crear_acceso_directo.py --carpeta RUTA   solo en esa carpeta (para pruebas)
"""
import os
import subprocess
import sys

RAIZ = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, RAIZ)

from puente import icono  # noqa: E402

ICONO = os.path.join(RAIZ, "static", "bridge.ico")

# Las rutas van por variables de entorno: así no hay problemas con espacios ni comillas.
_PS_CARPETAS = "[Environment]::GetFolderPath('Desktop'); [Environment]::GetFolderPath('Programs')"
_PS_CREAR = (
    "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:BRIDGE_LNK);"
    "$s.TargetPath = $env:BRIDGE_DESTINO;"
    "$s.Arguments = $env:BRIDGE_ARGS;"
    "$s.WorkingDirectory = $env:BRIDGE_RAIZ;"
    "$s.IconLocation = $env:BRIDGE_ICONO + ',0';"
    "$s.Description = 'Bridge: pasa playlists entre Spotify y Tidal';"
    "$s.Save()"
)


def _powershell(comando, entorno=None):
    env = dict(os.environ, **(entorno or {}))
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-Command", comando], capture_output=True, text=True, env=env,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "PowerShell falló").strip()[:500])
    return r.stdout


def pythonw():
    """pythonw.exe (Python sin consola), junto al Python con el que se corre este script."""
    carpeta = os.path.dirname(sys.executable)
    for nombre in ("pythonw.exe", "pythonw"):
        ruta = os.path.join(carpeta, nombre)
        if os.path.exists(ruta):
            return ruta
    return None


def carpetas_destino():
    """Escritorio (aunque esté en OneDrive) y Programas del menú Inicio."""
    lineas = [x.strip() for x in _powershell(_PS_CARPETAS).splitlines() if x.strip()]
    return lineas[:2]


def crear(carpetas=None):
    if os.name != "nt":
        sys.exit("El acceso directo es para Windows. En otros sistemas usa: python3 iniciar.py")
    icono.guardar(ICONO)
    exe = pythonw()
    if not exe:
        exe = sys.executable
        print("Aviso: no encontré pythonw.exe; el acceso directo abrirá con consola.")
    carpetas = carpetas or carpetas_destino()
    hechos = []
    for carpeta in carpetas:
        os.makedirs(carpeta, exist_ok=True)
        lnk = os.path.join(carpeta, "Bridge.lnk")
        _powershell(_PS_CREAR, {
            "BRIDGE_LNK": lnk, "BRIDGE_DESTINO": exe, "BRIDGE_RAIZ": RAIZ, "BRIDGE_ICONO": ICONO,
            "BRIDGE_ARGS": '"%s" --app' % os.path.join(RAIZ, "iniciar.py"),
        })
        hechos.append(lnk)
        print("Listo: %s" % lnk)
    return hechos


if __name__ == "__main__":
    args = sys.argv[1:]
    try:
        if "--carpeta" in args:
            crear([os.path.abspath(args[args.index("--carpeta") + 1])])
        else:
            crear()
            print("\nYa puedes abrir Bridge desde el Escritorio o el menú Inicio.")
    except Exception as e:  # noqa
        sys.exit("No pude crear el acceso directo: %s" % e)
