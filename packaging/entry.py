"""PyInstaller entry point."""
import sys

from decknxmods import nxm

if nxm.handoff_if_running(sys.argv[1:]):      # nxm:// link while DeckNxMods is open: queue it and exit at once
    sys.exit(0)

from decknxmods.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
