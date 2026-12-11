import json
import os
import struct

import numpy as np

from . import proc

HEADER = 0x80
BLOCK_BYTES = 16
BLOCK_SAMPLES = 28
RATE = 22050
VERSION = 2
PREVIEW_SECONDS = 30.0
PREVIEW_CHANNELS = 2

FILTERS = np.array([[0, 0], [60, 0], [115, -52], [98, -55], [122, -60]],
                   dtype=np.int64)
MAX_SHIFT = 12
NIBBLE_MAX = 7
CHUNK_BLOCKS = 4096


def decode_pcm(settings, path, rate=RATE, seconds=None):
    cmd = [settings.tool("ffmpeg"), "-v", "error", "-i", path]
    if seconds:
        cmd += ["-t", "%f" % seconds]
    cmd += ["-f", "s16le", "-acodec", "pcm_s16le", "-ar", str(rate), "-"]
    probe = proc.run(
        [settings.tool("ffprobe"), "-v", "error", "-select_streams", "a:0",
         "-show_entries", "stream=channels", "-of", "csv=p=0", path],
        capture_output=True, text=True)
    nch = int(probe.stdout.strip())
    raw = proc.run(cmd, capture_output=True).stdout
    pcm = np.frombuffer(raw, dtype="<i2").astype(np.int64)
    return pcm.reshape(-1, nch).T.copy(), nch


def choose_filters(xb, prev1, prev2):
    hist1 = np.concatenate([prev1[:, :, None], xb[:, :, :-1]], axis=2)
    hist2 = np.concatenate([prev2[:, :, None], prev1[:, :, None],
                            xb[:, :, :-2]], axis=2)
    f0 = FILTERS[:, 0][:, None, None, None]
    f1 = FILTERS[:, 1][:, None, None, None]
    resid = xb[None] - ((f0 * hist1[None] + f1 * hist2[None]) >> 6)

    energy = (resid.astype(np.float64) ** 2).sum(axis=3)
    best = energy.argmin(axis=0)

    peak = np.abs(resid).max(axis=3)
    peak = np.take_along_axis(peak, best[None], axis=0)[0]
    need = -(-peak // NIBBLE_MAX)
    bits = np.zeros_like(need)
    rest = np.maximum(need - 1, 0)
    while rest.any():
        bits += rest > 0
        rest >>= 1
    shift = np.clip(MAX_SHIFT - bits, 0, MAX_SHIFT)
    return best, shift


def encode_blocks(xb, prev1, prev2):
    nch, nblocks = xb.shape[0], xb.shape[1]
    filt, shift = choose_filters(xb, prev1, prev2)
    f0 = FILTERS[filt, 0]
    f1 = FILTERS[filt, 1]
    down = MAX_SHIFT - shift
    half = np.left_shift(1, down) >> 1

    nib = np.zeros((nch, nblocks, BLOCK_SAMPLES), np.int64)
    h1, h2 = prev1.copy(), prev2.copy()
    for i in range(BLOCK_SAMPLES):
        pred = (f0 * h1 + f1 * h2) >> 6
        diff = xb[:, :, i] - pred
        code = np.clip((diff + half) >> down, -NIBBLE_MAX - 1, NIBBLE_MAX)
        recon = np.clip(pred + (code << down), -32768, 32767)
        nib[:, :, i] = code
        h2, h1 = h1, recon

    out = np.zeros((nch, nblocks, BLOCK_BYTES), np.uint8)
    out[:, :, 0] = ((filt << 4) | shift).astype(np.uint8)
    out[:, :, 1] = np.arange(nch, dtype=np.uint8)[:, None]
    low = nib[:, :, 0::2] & 0xF
    high = nib[:, :, 1::2] & 0xF
    out[:, :, 2:] = ((high << 4) | low).astype(np.uint8)
    return out.transpose(1, 0, 2).tobytes(), h1, h2


def encode_channels(x):
    nch, n = x.shape
    nblocks = int(-(-n // BLOCK_SAMPLES))
    pad = nblocks * BLOCK_SAMPLES - n
    if pad:
        x = np.concatenate([x, np.zeros((nch, pad), np.int64)], axis=1)

    xb = x.reshape(nch, nblocks, BLOCK_SAMPLES)
    prev1 = np.zeros((nch, nblocks), np.int64)
    prev2 = np.zeros((nch, nblocks), np.int64)
    prev1[:, 1:] = xb[:, :-1, -1]
    prev2[:, 1:] = xb[:, :-1, -2]

    pieces = []
    for start in range(0, nblocks, CHUNK_BLOCKS):
        sl = slice(start, min(start + CHUNK_BLOCKS, nblocks))
        payload, _, _ = encode_blocks(xb[:, sl], prev1[:, sl], prev2[:, sl])
        pieces.append(payload)
    return b"".join(pieces), nblocks


def write_vgs(settings, src, dst, rate=RATE, seconds=None, lead_ms=0):
    x, nch = decode_pcm(settings, src, rate, seconds)
    if lead_ms:
        pad = int(round(lead_ms / 1000.0 * rate))
        x = np.concatenate([np.zeros((nch, pad), x.dtype), x], axis=1)
    payload, nblocks = encode_channels(x)

    head = bytearray(HEADER)
    head[0:4] = b"VgS!"
    struct.pack_into("<I", head, 4, VERSION)
    for c in range(nch):
        struct.pack_into("<II", head, 8 + c * 8, rate, nblocks)
    with open(dst, "wb") as fp:
        fp.write(bytes(head))
        fp.write(payload)
    return nch, nblocks, nblocks * BLOCK_SAMPLES / float(rate)


def digest_of(settings, path):
    r = proc.run([settings.tool("ffmpeg"), "-v", "error", "-i", path,
                  "-map", "0:a", "-f", "md5", "-"], capture_output=True,
                 text=True)
    got = (r.stdout or "").strip()
    return got[4:] if got.startswith("MD5=") else ""


def read_json(path):
    try:
        with open(path, encoding="utf-8") as fp:
            return json.load(fp)
    except (OSError, ValueError):
        return None


def channels_of(path):
    with open(path, "rb") as fp:
        head = fp.read(HEADER)
    nch, nblocks = 0, 0
    for c in range(15):
        rate, blocks = struct.unpack_from("<II", head, 8 + c * 8)
        if not rate:
            break
        nch, nblocks = nch + 1, blocks
    return nch, nblocks * BLOCK_SAMPLES / float(RATE)


def outputs(settings, sid):
    d = os.path.join(settings.stage, sid)
    return (os.path.join(d, "%s.vgs" % sid),
            os.path.join(d, "prev_%s.vgs" % sid))


def is_done(settings, sid):
    return all(os.path.exists(p) for p in outputs(settings, sid))


def encode(settings, sid, log=None):
    d = os.path.join(settings.stage, sid)
    layout = os.path.join(d, "layout.json")
    if not os.path.exists(layout):
        return False, "no layout.json yet (mix this song's audio first)"
    with open(layout, encoding="utf-8") as fp:
        info = json.load(fp)
    want = info["channels"]
    lead_ms = info.get("extra_lead_ms")
    if lead_ms is None:
        return False, ("this song's chart has not been built yet, so how much "
                       "silence its audio needs is unknown")

    main_ogg = os.path.join(d, "%s.ogg" % sid)
    prev_ogg = os.path.join(d, "prev_%s.ogg" % sid)
    for path in (main_ogg, prev_ogg):
        if not os.path.exists(path):
            return False, ("no %s yet (mix this song's audio first)"
                           % os.path.basename(path))
    main_vgs, prev_vgs = outputs(settings, sid)

    made_from = {"ogg": digest_of(settings, main_ogg), "lead_ms": lead_ms,
                 "rate": RATE}
    stamp = main_vgs + ".json"
    if made_from["ogg"] and os.path.exists(main_vgs) \
            and read_json(stamp) == made_from:
        nch, secs = channels_of(main_vgs)
        if log:
            log("the %d channel mix is already encoded" % nch)
    else:
        if log:
            log("encoding the %d channel mix%s"
                % (want, "" if not lead_ms else
                   " with %.3f s more silence in front of it"
                   % (lead_ms / 1000.0)))
        nch, _, secs = write_vgs(settings, main_ogg, main_vgs, lead_ms=lead_ms)
        with open(stamp, "w", encoding="utf-8") as fp:
            json.dump(made_from, fp)
    if nch != want:
        return False, ("main mix encoded %d channels but layout.json says %d"
                       % (nch, want))
    if log:
        log("encoding the preview")
    pch, _, psecs = write_vgs(settings, prev_ogg, prev_vgs,
                              seconds=PREVIEW_SECONDS)
    if pch != PREVIEW_CHANNELS:
        return False, ("preview encoded %d channels, expected %d"
                       % (pch, PREVIEW_CHANNELS))
    return True, ("%d ch main %.1f s, %d ch preview %.1f s"
                  % (nch, secs, pch, psecs))
