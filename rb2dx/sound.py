import os
import subprocess
import wave

import numpy as np

from . import proc

RATE = 22050
PLAY_SECS = 12.0
AIM_DB = -20.0
MOST_DB = 18.0
EASE_MS = 12.0

try:
    import winsound
except ImportError:
    winsound = None


def can_play():
    return winsound is not None


def read(settings, args, seconds):
    cmd = [settings.tool("ffmpeg"), "-v", "error"] + list(args)
    cmd += ["-vn", "-t", "%.2f" % max(seconds, 0.1), "-ac", "1", "-ar", str(RATE),
            "-f", "s16le", "-acodec", "pcm_s16le", "-"]
    raw = proc.run(cmd, capture_output=True, stdin=subprocess.DEVNULL).stdout
    return np.frombuffer(raw, "<i2").astype(np.float32) / 32768.0


def _lifted(part):
    if part is None or not len(part):
        return np.zeros(0, np.float32)
    heard = part[np.abs(part) > 0.0005]
    if not len(heard):
        return part
    now = 20 * np.log10(np.sqrt((heard * heard).mean()) or 1e-6)
    by = min(AIM_DB - now, MOST_DB)
    return part * (10 ** (by / 20.0))


def _cut(source, at, length, wrap=0.0):
    out = np.zeros(length, np.float32)
    if source is None or not len(source):
        return out
    first = int(round(at * RATE))
    if wrap:
        wide = max(int(round(wrap * RATE)), 1)
        where = (first + np.arange(length)) % wide
        inside = where < len(source)
        out[inside] = source[where[inside]]
        return out
    if first < 0:
        keep = min(length + first, len(source))
        if keep > 0:
            out[-first:-first + keep] = source[:keep]
        return out
    keep = max(min(len(source) - first, length), 0)
    if keep:
        out[:keep] = source[first:first + keep]
    return out


def pair(song, clip, song_at, clip_at, seconds=PLAY_SECS, wrap=0.0, hush=0.0,
         want_song=True, want_clip=True):
    length = int(round(seconds * RATE))
    theirs = _lifted(_cut(song, song_at, length)) if want_song else \
        np.zeros(length, np.float32)
    mine = _lifted(_cut(clip, clip_at, length, wrap)) if want_clip else \
        np.zeros(length, np.float32)
    if hush > 0:
        quiet = min(int(round(hush * RATE)), length)
        mine = mine.copy()
        mine[:quiet] = 0.0
    return mine, theirs


def _eased(part):
    edge = int(EASE_MS / 1000.0 * RATE)
    if len(part) < 2 * edge or not edge:
        return part
    ramp = np.linspace(0.0, 1.0, edge, dtype=np.float32)
    part = part.copy()
    part[:edge] *= ramp
    part[-edge:] *= ramp[::-1]
    return part


def save(path, left, right):
    left, right = _eased(left), _eased(right)
    both = np.empty(2 * len(left), np.float32)
    both[0::2] = left
    both[1::2] = right[:len(left)] if len(right) >= len(left) else \
        np.pad(right, (0, len(left) - len(right)))
    peak = float(np.abs(both).max() or 1.0)
    if peak > 0.89:
        both *= 0.89 / peak
    with wave.open(path, "wb") as fp:
        fp.setnchannels(2)
        fp.setsampwidth(2)
        fp.setframerate(RATE)
        fp.writeframes((both * 32767).astype("<i2").tobytes())
    return path


class Player(object):

    def __init__(self, folder):
        self.folder = folder
        self.turn = 0
        self.playing = False

    def play(self, left, right, loop=True):
        if not can_play():
            return ""
        self.stop()
        self.turn = 1 - self.turn
        path = os.path.join(self.folder, "hear%d.wav" % self.turn)
        try:
            save(path, left, right)
        except OSError:
            return ""
        flags = winsound.SND_FILENAME | winsound.SND_ASYNC
        if loop:
            flags |= winsound.SND_LOOP
        try:
            winsound.PlaySound(path, flags)
        except RuntimeError:
            return ""
        self.playing = True
        return path

    def stop(self):
        self.playing = False
        if can_play():
            try:
                winsound.PlaySound(None, winsound.SND_PURGE)
            except RuntimeError:
                pass
