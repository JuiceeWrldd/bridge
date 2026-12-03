"""Arranca Bridge.

    iniciar.bat               con consola y en el navegador por defecto (como siempre)
    pythonw iniciar.py --app  lo que usa el acceso directo: sin consola, en ventana tipo app
"""
import sys

if sys.version_info < (3, 9):
    sys.exit("Bridge necesita Python 3.9 o más nuevo.")

MODO_APP = "--app" in sys.argv[1:]

try:
    from puente.server import main
    main(modo_app=MODO_APP)
except Exception as e:  # noqa: sin consola, este es el único modo de avisar
    if not MODO_APP:
        raise
    import traceback
    if sys.stderr is not None:  # con pythonw puede no haber dónde escribir
        traceback.print_exc()
    from puente import escritorio
    escritorio.aviso("Bridge no pudo arrancar: %s\n\nMás detalles en data\\bridge.log." % e)
