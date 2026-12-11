import os
import subprocess

import numpy as np

from . import proc
from .audio import stems_in
from .video import has_sound

HOP_HZ = 200
RATE = 8000
DRAW_HZ = 50
DRAW_FLOOR_DB = 30.0
LISTEN = 150.0
MOST = 600.0
PIECE = 15.0
STRIDE = 5.0
AGREE_SECS = 0.15
PIECE_FIT = 0.14
SURE_ENOUGH = 0.15
ALONE_FIT = 0.30
AGREE_LEAST = 3
LIVELY = 0.04
TELLING = 20.0
MOSTLY = 0.5


def _pcm(settings, args, seconds=LISTEN):
    cmd = [settings.tool("ffmpeg"), "-v", "error"] + list(args)
    cmd += ["-vn", "-t", "%.1f" % seconds, "-ac", "1", "-ar", str(RATE),
            "-f", "s16le", "-acodec", "pcm_s16le", "-"]
    raw = proc.run(cmd, capture_output=True, stdin=subprocess.DEVNULL).stdout
    return np.frombuffer(raw, "<i2").astype(np.float32) / 32768.0


def _curve(settings, args, seconds=LISTEN):
    x = _pcm(settings, args, seconds)
    step = RATE // HOP_HZ
    if len(x) < step * HOP_HZ:
        return None
    n = len(x) // step * step
    env = np.abs(x[:n]).reshape(-1, step).mean(axis=1)
    env = np.log1p(env * 100)
    env = np.maximum(np.diff(env, prepend=env[:1]), 0.0)
    env -= env.mean()
    return env / (env.std() or 1.0)


def stems_args(source_dir):
    stems = [p for name, p in sorted(stems_in(source_dir).items())
             if name != "crowd"]
    if not stems:
        return None
    args = []
    for path in stems:
        args += ["-i", path]
    if len(stems) > 1:
        args += ["-filter_complex", "%samix=inputs=%d:normalize=0"
                 % ("".join("[%d:a]" % i for i in range(len(stems))), len(stems))]
    else:
        args += ["-map", "0:a:0"]
    return args


def _stems_curve(settings, source_dir, seconds=LISTEN):
    args = stems_args(source_dir)
    return _curve(settings, args, seconds) if args else None


def shape(settings, args, seconds, hz=DRAW_HZ):
    x = _pcm(settings, args, seconds)
    step = max(int(RATE / hz), 1)
    if len(x) < step:
        return None
    n = len(x) // step * step
    blocks = x[:n].reshape(-1, step)
    env = np.sqrt((blocks * blocks).mean(axis=1))
    db = 20 * np.log10(np.maximum(env, 1e-6))
    db -= db.max()
    return np.clip((db + DRAW_FLOOR_DB) / DRAW_FLOOR_DB, 0.0, 1.0)


def song_shape(settings, source_dir, seconds, hz=DRAW_HZ):
    args = stems_args(source_dir)
    return shape(settings, args, seconds, hz) if args else None


def laid_out(song, width):
    padded = np.concatenate([np.zeros(width, np.float32), song]).astype(np.float64)
    size = 1 << int(np.ceil(np.log2(len(padded) + width)))
    run = np.concatenate([[0.0], np.cumsum(padded)])
    power = np.concatenate([[0.0], np.cumsum(padded * padded)])
    return padded, np.fft.rfft(padded, size), size, run, power


def _wherever(laid, piece):
    padded, spread, size, run, power = laid
    width = len(piece)
    room = len(padded) - width + 1
    if room <= 0:
        return 0.0, 0.0
    own = piece.astype(np.float64) - piece.mean()
    corr = np.fft.irfft(spread * np.conj(np.fft.rfft(own, size)), size)[:room]
    sums = run[width:width + room] - run[:room]
    squares = power[width:width + room] - power[:room]
    spreads = np.maximum(squares - sums * sums / width, 1e-9)
    fits = corr / np.sqrt(spreads * (own @ own or 1e-9))
    fits[spreads < LIVELY * width] = -1.0
    best = int(np.argmax(fits))
    return (best - width) / float(HOP_HZ), float(fits[best])


def _tells_apart(piece):
    own = piece.astype(np.float64) - piece.mean()
    squared = own * own
    total = squared.sum()
    if total <= 0 or total / len(piece) < LIVELY:
        return False
    return (total * total) / float((squared * squared).sum()) >= TELLING


def _grouped(found):
    groups = []
    for piece in found:
        near = [p for p in found if abs(p[1] - piece[1]) <= AGREE_SECS]
        weight = sum(p[2] for p in near)
        middle = sum(p[1] * p[2] for p in near) / (weight or 1.0)
        if any(abs(middle - was) <= AGREE_SECS for was, _, _ in groups):
            continue
        groups.append((middle, weight / len(near), near))
    groups.sort(key=lambda g: (len(g[2]), g[1]), reverse=True)
    return groups


def match(settings, source_dir, video_path):
    if not has_sound(settings, video_path):
        return 0.0, 0.0, "this video has no audio track to listen to", ""
    song = _stems_curve(settings, source_dir, MOST)
    if song is None:
        return 0.0, 0.0, "this song's audio could not be read", ""
    clip = _curve(settings, ["-i", video_path], MOST)
    if clip is None:
        return 0.0, 0.0, "the video's audio could not be read", ""

    width = int(PIECE * HOP_HZ)
    if len(clip) < width or len(song) <= width:
        return 0.0, 0.0, "there is too little audio here to line a video up by", ""
    laid = laid_out(song, width)
    found = []
    for at in range(0, len(clip) - width + 1, int(STRIDE * HOP_HZ)):
        piece = clip[at:at + width]
        if not _tells_apart(piece):
            continue
        where, fit = _wherever(laid, piece)
        found.append((at / float(HOP_HZ), at / float(HOP_HZ) - where, fit))
    if not found:
        return 0.0, 0.0, ("the video's audio is too quiet or too bare to line "
                          "anything up by"), ""

    nowhere = ("the video's audio is not this recording, so there is nothing to "
               "line up to")
    sure = [piece for piece in found if piece[2] >= PIECE_FIT]
    if not sure:
        best = max(found, key=lambda p: p[2])
        return best[1], best[2], nowhere, ""
    groups = _grouped(sure)
    secs, fit, agreeing = groups[0]
    if len(found) < AGREE_LEAST:
        if fit < ALONE_FIT:
            return secs, fit, nowhere, ""
        return secs, fit, "", ("there are only a few seconds of audio to go on, so "
                               "check it before building")
    if len(agreeing) < AGREE_LEAST or fit < SURE_ENOUGH:
        return secs, fit, nowhere, ""
    if len(agreeing) >= MOSTLY * len(sure):
        return secs, fit, "", ""

    parts = [g for g in groups if len(g[2]) >= AGREE_LEAST]
    opening = min(sure, key=lambda p: p[0])
    mine = next((g for g in parts if opening in g[2]), None) or parts[0]
    if len(parts) < 2 or mine[1] < SURE_ENOUGH:
        return secs, fit, nowhere, ""
    return mine[0], mine[1], "", (
        "this video's audio is a shortened edit, cut from %d parts of the song, so "
        "only the part it opens with can line up" % len(parts))


def describe(seconds, fit):
    if not round(seconds, 2):
        return "the video is already where it should be (match %.2f)" % fit
    side = "before" if seconds > 0 else "after"
    return ("the video's music starts %.2f s %s the song's (match %.2f)"
            % (abs(seconds), side, fit))
