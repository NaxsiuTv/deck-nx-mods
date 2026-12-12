import os
import sys

if __package__ in (None, ""):  # frozen by PyInstaller / run as a script
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from decknxmods.app import main
else:
    from .app import main

sys.exit(main())
