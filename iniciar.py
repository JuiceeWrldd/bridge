import sys

if sys.version_info < (3, 9):
    sys.exit("Bridge necesita Python 3.9 o más nuevo.")

from puente.server import main

main()
