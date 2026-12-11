import os

import numpy as np

from . import bins, proc

RATE = 48000
BLOCK = 256
CHANNELS = 2


def read(path):
    pcm = np.frombuffer(open(path, "rb").read(), "<i2")
    span = BLOCK * CHANNELS
    laid = pcm[:(len(pcm) // span) * span].reshape(-1, CHANNELS, BLOCK)
    return laid.transpose(0, 2, 1).reshape(-1, CHANNELS)


def write(path, pcm):
    pcm = np.asarray(pcm, np.int16)
    whole = (len(pcm) // BLOCK) * BLOCK
    laid = pcm[:whole].reshape(-1, BLOCK, CHANNELS).transpose(0, 2, 1)
    with open(path, "wb") as fp:
        fp.write(laid.astype("<i2").tobytes())
    return whole * CHANNELS * 2


def mix(source, ogg):
    out = proc.run(
        [bins.ffmpeg, "-v", "error", "-i", ogg, "-f", "s16le",
         "-acodec", "pcm_s16le", "-ar", str(RATE), "-"],
        capture_output=True, check=True).stdout
    wide = sum(len(c) for _, c in source.channels)
    pcm = np.frombuffer(out, "<i2")
    pcm = pcm[:(len(pcm) // wide) * wide].reshape(-1, wide)

    built = np.zeros((len(pcm), CHANNELS), np.float64)
    for channel in range(wide):
        pan = source.pans[channel] if channel < len(source.pans) else 0.0
        gain = source.gain(channel)
        signal = pcm[:, channel].astype(np.float64) * gain
        built[:, 0] += signal * np.sqrt(max(0.0, (1 - pan) / 2.0))
        built[:, 1] += signal * np.sqrt(max(0.0, (1 + pan) / 2.0))

    built *= 10 ** ((TARGET_DB - gated_db(built)) / 20.0)
    built *= limit_gain(built, 0.97 * 32768)
    return np.clip(np.round(built), -32768, 32767).astype(np.int16)


TARGET_DB = -13.0


def gated_db(stereo):
    mono = stereo.mean(axis=1) / 32768.0
    n = int(0.4 * RATE)
    ms = (mono[:len(mono) // n * n].reshape(-1, n) ** 2).mean(axis=1)
    ms = ms[ms > 1e-7]
    if ms.size == 0:
        return TARGET_DB
    ms = ms[ms > ms.mean() * 0.1]
    return 10 * np.log10(ms.mean())


def limit_gain(stereo, ceiling, block=64, release=0.15):
    count = -(-len(stereo) // block)
    padded = np.zeros((count * block, CHANNELS))
    padded[:len(stereo)] = np.abs(stereo)
    peaks = padded.reshape(count, -1).max(axis=1)
    need = np.minimum(1.0, ceiling / np.maximum(peaks, 1e-9))
    need = np.minimum(need, np.concatenate([need[1:], [1.0]]))
    need = np.minimum(need, np.concatenate([[1.0], need[:-1]]))
    step = block / (release * RATE)
    gain = np.empty(count)
    held = 1.0
    for i in range(count):
        held = min(need[i], held + step * (1.0 - held) + 1e-6)
        gain[i] = held
    curve = np.interp(np.arange(count * block), np.arange(count) * block + block / 2.0, gain)
    return np.minimum(curve[:len(stereo)], need.repeat(block)[:len(stereo)])[:, None]


def excerpt(pcm, at_ms, for_ms, bytes_wanted=None):
    start = int(at_ms * RATE / 1000.0)
    stop = start + int(for_ms * RATE / 1000.0)
    got = pcm[max(0, start):max(0, stop)]
    if bytes_wanted is None:
        return got
    wanted = bytes_wanted // (CHANNELS * 2)
    if len(got) >= wanted:
        return got[:wanted]
    return np.vstack([got, np.zeros((wanted - len(got), CHANNELS), np.int16)])


def build_all(source, ogg, into, song, retail=None, log=None):
    say = log or (lambda line: None)
    pcm = mix(source, ogg)
    say("   mixed %.1f s of stereo at %d Hz" % (len(pcm) / float(RATE), RATE))

    report = {}
    disc = os.path.join(into, "%s.STR" % song[:8].upper())
    report["disc"] = write(disc, pcm)

    clip_bytes = None
    if retail:
        was = os.path.join(retail, "%s_metaclip.str" % song)
        if os.path.exists(was):
            clip_bytes = os.path.getsize(was)
    clip_ms = (clip_bytes or 0) / (CHANNELS * 2) * 1000.0 / RATE or 36000.0
    clip = os.path.join(into, "%s_metaclip.str" % song)
    report["metaclip"] = write(clip, excerpt(pcm, source.preview_at, clip_ms,
                                             clip_bytes))

    want = None
    if retail:
        was = os.path.join(os.path.dirname(os.path.dirname(retail)), "audio",
                           "%s.str" % song[:8].lower())
        if os.path.exists(was):
            want = os.path.getsize(was)
    preview = os.path.join(into, "%s_preview.str" % song[:8].lower())
    report["preview"] = write(preview, excerpt(pcm, source.preview_at,
                                               source.preview_for, want))
    for name, size in sorted(report.items()):
        say("   %-10s %9d bytes (%.1f s)"
            % (name, size, size / float(CHANNELS * 2 * RATE)))
    return report
