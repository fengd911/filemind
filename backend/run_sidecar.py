"""Top-level PyInstaller entrypoint for the FileMind backend sidecar."""

import multiprocessing

from filemind.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
