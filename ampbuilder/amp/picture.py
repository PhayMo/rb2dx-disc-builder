import gzip
import os
import shutil
import sys
import tempfile

from . import bins, proc
from .config import plain

SIDE = 256
HEADER = bytes.fromhex("00080300000100010001000000000000")
_FONT_NAME = os.path.join("rb2dx", "title", "avantgarde-bold.ttf")


def _font():
    found = []
    here = os.path.dirname(os.path.abspath(__file__))
    bundled = getattr(sys, "_MEIPASS", "")
    if bundled:
        found.append(os.path.join(bundled, _FONT_NAME))
    current = here
    for _ in range(6):
        found.append(os.path.join(current, "rb2dxbuilder", _FONT_NAME))
        found.append(os.path.join(current, _FONT_NAME))
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    found.extend((r"C:\Windows\Fonts\arialbd.ttf",
                  r"C:\Windows\Fonts\segoeuib.ttf",
                  r"C:\Windows\Fonts\arial.ttf"))
    for path in found:
        if path and os.path.isfile(path):
            return path
    raise RuntimeError("No font to draw the song name with.")


def _lines(words):
    words = " ".join((words or "").split()) or "SONG"
    rows = 1 if len(words) <= 16 else 2 if len(words) <= 32 else 3
    parts = words.split(" ")
    if len(parts) == 1 or rows == 1:
        return [words]
    limit = max(8, (len(words) + rows - 1) // rows)
    lines, current = [], ""
    for word in parts:
        nxt = (current + " " + word).strip()
        if current and len(nxt) > limit and len(lines) < rows - 1:
            lines.append(current)
            current = word
        else:
            current = nxt
    if current:
        lines.append(current)
    return lines


def _ink(raw, wide, tall):
    left, top, right, bottom = wide, tall, -1, -1
    for y in range(tall):
        row = raw[y * wide:(y + 1) * wide]
        first = -1
        for x, value in enumerate(row):
            if value > 24:
                first = x
                break
        if first < 0:
            continue
        last = first
        for x in range(wide - 1, first, -1):
            if row[x] > 24:
                last = x
                break
        left = min(left, first)
        right = max(right, last)
        top = min(top, y)
        bottom = max(bottom, y)
    if right < 0:
        return 0, 0
    return right - left + 1, bottom - top + 1


def _draw(title):
    words = plain(title) or "SONG"
    work = tempfile.mkdtemp()
    try:
        shutil.copyfile(_font(), os.path.join(work, "font.ttf"))
        with open(os.path.join(work, "words.txt"), "w", encoding="ascii") as fp:
            fp.write("\n".join(_lines(words)))
        probe = proc.run(
            [bins.ffmpeg, "-v", "error", "-f", "lavfi",
             "-i", "color=c=black:s=640x360:d=1", "-frames:v", "1",
             "-vf", "drawtext=fontfile=font.ttf:textfile=words.txt:"
             "fontcolor=white:fontsize=72:line_spacing=8:x=16:y=16",
             "-f", "rawvideo", "-pix_fmt", "gray", "-"],
            capture_output=True, cwd=work)
        if probe.returncode or len(probe.stdout) < 640 * 360:
            err = (probe.stderr or b"").decode("utf-8", "replace").strip()
            raise RuntimeError(err or "could not measure the song name")
        wide, tall = _ink(probe.stdout, 640, 360)
        if not wide or not tall:
            raise RuntimeError("the song name drew nothing")
        size = int(min(72 * 220 / float(wide), 72 * 190 / float(tall), 72))
        size = max(16, size)
        drawn = proc.run(
            [bins.ffmpeg, "-v", "error", "-f", "lavfi",
             "-i", "color=c=black:s=%dx%d:d=1" % (SIDE, SIDE),
             "-frames:v", "1",
             "-vf", "drawtext=fontfile=font.ttf:textfile=words.txt:"
             "fontcolor=white:fontsize=%d:line_spacing=6:"
             "x=(w-text_w)/2:y=(h-text_h)/2" % size,
             "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            capture_output=True, cwd=work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if drawn.returncode or len(drawn.stdout) != SIDE * SIDE * 3:
        err = (drawn.stderr or b"").decode("utf-8", "replace").strip()
        raise RuntimeError(err or "could not draw the song name")
    return drawn.stdout


def _span(pix, box):
    best, channel = -1, 0
    for axis in range(3):
        values = [pix[i][axis] for i in box]
        width = max(values) - min(values)
        if width > best:
            best, channel = width, axis
    return best, channel


def _quantize(rgb):
    count = SIDE * SIDE
    pix = [rgb[i:i + 3] for i in range(0, len(rgb), 3)]
    boxes = [list(range(count))]
    while len(boxes) < SIDE:
        widest, which = -1, None
        for box in boxes:
            if len(box) < 2:
                continue
            span, _ = _span(pix, box)
            if span > widest:
                widest, which = span, box
        if which is None:
            break
        _, channel = _span(pix, which)
        which.sort(key=lambda i, channel=channel: pix[i][channel])
        mid = len(which) // 2 or 1
        boxes.remove(which)
        boxes.append(which[:mid])
        boxes.append(which[mid:])
    palette = []
    which = [0] * count
    for number, box in enumerate(boxes):
        total = [0, 0, 0]
        for i in box:
            which[i] = number
            for axis in range(3):
                total[axis] += pix[i][axis]
        palette.append(tuple(channel // len(box) for channel in total))
    while len(palette) < SIDE:
        palette.append((0, 0, 0))
    return palette, which


def _encode(rgb):
    palette, indexes = _quantize(rgb)
    body = bytearray(HEADER)
    for red, green, blue in palette:
        body += bytes((red, green, blue, 0x80))
    body += bytes(indexes)
    return gzip.compress(bytes(body), 9)


def write(title, into, song, log=None):
    say = log or (lambda line: None)
    words = plain(title) or "SONG"
    packed = _encode(_draw(words))
    os.makedirs(into, exist_ok=True)
    for suffix in ("_band.bmp.gz", "_band_sm.bmp.gz"):
        with open(os.path.join(into, song + suffix), "wb") as fp:
            fp.write(packed)
    say("   picture: %s" % words)
    return words
