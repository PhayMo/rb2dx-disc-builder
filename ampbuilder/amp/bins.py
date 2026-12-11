import os

_FFMPEG = (r"D:\rock band 2\tools\ffmpeg\ffmpeg-9.0.1-essentials_build"
           r"\bin\ffmpeg.exe")
_ONYX = (r"D:\rock band 2\tools\onyx\onyx-command-line-20251011-windows-x64"
         r"\onyx.exe")

ffmpeg = os.environ.get("AMP_FFMPEG") or _FFMPEG
onyx = os.environ.get("AMP_ONYX") or _ONYX


def use(ffmpeg_path, onyx_path):
    global ffmpeg, onyx
    if ffmpeg_path:
        ffmpeg = ffmpeg_path
    if onyx_path:
        onyx = onyx_path
