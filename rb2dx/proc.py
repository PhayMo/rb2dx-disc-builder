import subprocess
import sys

_NO_WINDOW = 0x08000000


def hidden(kw):
    if sys.platform == "win32":
        kw["creationflags"] = kw.get("creationflags", 0) | _NO_WINDOW
    return kw


def run(cmd, **kw):
    return subprocess.run(cmd, **hidden(kw))


def popen(cmd, **kw):
    return subprocess.Popen(cmd, **hidden(kw))
