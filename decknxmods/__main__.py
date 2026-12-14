import os
import sys

if __package__ in (None, ""):  # frozen by PyInstaller / run as a script
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from decknxmods import nxm
    if nxm.handoff_if_running(sys.argv[1:]):        # nxm:// link while the app is open: hand it over and exit
        sys.exit(0)
    from decknxmods.app import main
else:
    from . import nxm
    if nxm.handoff_if_running(sys.argv[1:]):
        sys.exit(0)
    from .app import main

sys.exit(main())
