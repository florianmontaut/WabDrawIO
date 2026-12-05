"""Point d'entrée de l'exécutable WABdrawio (voir build_exe.bat)."""
import sys

from wabdrawio.app.main import main

if __name__ == "__main__":
    sys.exit(main())
