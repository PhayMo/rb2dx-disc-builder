import os
import sys

_inside = os.path.abspath(os.path.join(SPECPATH, "ampbuilder"))
_beside = os.path.abspath(os.path.join(SPECPATH, "..", "ampbuilder"))
AMP = _inside if os.path.isdir(os.path.join(_inside, "amp")) else _beside
sys.path.insert(0, AMP)
from PyInstaller.utils.hooks import collect_submodules

NAME = "Underrated Harmonix Custom Song Builders"
EXE_NAME = "RB2DX Disc Builder"

a = Analysis(
    ["launch.py"],
    pathex=[AMP],
    binaries=[],
    datas=[("venues", "venues"),
           ("rb2dx/title", "rb2dx/title"), ("rb2dx/icon.ico", "rb2dx"),
           ("rbu/pocketencore", "rbu/pocketencore")],
    hiddenimports=["pycdlib", "numpy", "certifi", "build", "mido"]
    + collect_submodules("amp") + collect_submodules("rb3ds")
    + collect_submodules("rbu"),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["matplotlib", "scipy", "pandas", "pytest", "setuptools",
              "IPython"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=EXE_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon="rb2dx/icon.ico",
    disable_windowed_traceback=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=NAME,
)

import os
import shutil

out = os.path.join(DISTPATH, NAME)
beside = os.path.join(out, "venues")
shutil.rmtree(beside, ignore_errors=True)
shutil.copytree("venues", beside)
for stale in ("README.md", "docs"):
    path = os.path.join(out, stale)
    if os.path.isdir(path):
        shutil.rmtree(path)
    elif os.path.exists(path):
        os.remove(path)
