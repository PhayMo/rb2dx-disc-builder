import subprocess
import sys

_NO_WINDOW = 0x08000000


def run(cmd, **kw):
    if sys.platform == "win32":
        kw["creationflags"] = kw.get("creationflags", 0) | _NO_WINDOW
    return subprocess.run(cmd, **kw)
