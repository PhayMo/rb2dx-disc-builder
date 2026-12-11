import math
import struct

import numpy as np

try:
    from numba import njit
except ImportError:
    def njit(*a, **k):
        if a and callable(a[0]):
            return a[0]
        return lambda f: f

FRAME = 18
SPF = 32
HIGHPASS = 500


def coefs(sr, cutoff=HIGHPASS):
    a = math.sqrt(2.0) - math.cos(2.0 * math.pi * cutoff / sr)
    b = math.sqrt(2.0) - 1.0
    c = (a - math.sqrt((a + b) * (a - b))) / b
    return int(c * 8192), int(c * c * -4096)


@njit(cache=True)
def _decode_ch(data, start, stride, nframes, c1, c2, out):
    h1 = 0
    h2 = 0
    n = 0
    total = out.shape[0]
    for f in range(nframes):
        p = start + f * stride
        scale = (np.int64(data[p]) << 8) | np.int64(data[p + 1])
        scale = (scale & 0x1FFF) + 1
        for k in range(32):
            byte = np.int64(data[p + 2 + (k >> 1)])
            nib = (byte >> 4) & 15 if (k & 1) == 0 else byte & 15
            if n >= total:
                return
            if True:
                v = nib - 16 if nib >= 8 else nib
                s = v * scale + ((c1 * h1 + c2 * h2) >> 12)
                if s > 32767:
                    s = 32767
                elif s < -32768:
                    s = -32768
                out[n] = s
                h2 = h1
                h1 = s
                n += 1


@njit(cache=True)
def _encode_ch(pcm, c1, c2, out, start, stride):
    nframes = pcm.shape[0] // 32
    h1 = 0
    h2 = 0
    for f in range(nframes):
        base = f * 32
        t1 = h1
        t2 = h2
        maxr = 0
        for i in range(32):
            pred = (c1 * t1 + c2 * t2) >> 12
            r = pcm[base + i] - pred
            if r < 0:
                r = -r
            if r > maxr:
                maxr = r
            t2 = t1
            t1 = pcm[base + i]
        best_scale = 1
        best_err = -1.0
        best_codes = np.zeros(32, np.int32)
        best_h1 = 0
        best_h2 = 0
        s0 = (maxr + 6) // 7
        if s0 < 1:
            s0 = 1
        for trial in range(4):
            if trial == 0:
                scale = s0
            elif trial == 1:
                scale = (maxr + 7) // 8
            elif trial == 2:
                scale = s0 + (s0 >> 3) + 1
            else:
                scale = s0 * 5 // 4 + 1
            if scale < 1:
                scale = 1
            if scale > 0x2000:
                scale = 0x2000
            a1 = h1
            a2 = h2
            err = 0.0
            codes = np.zeros(32, np.int32)
            for i in range(32):
                pred = (c1 * a1 + c2 * a2) >> 12
                r = pcm[base + i] - pred
                q = int(round(r / scale))
                if q > 7:
                    q = 7
                elif q < -8:
                    q = -8
                s = q * scale + pred
                if s > 32767:
                    s = 32767
                elif s < -32768:
                    s = -32768
                d = pcm[base + i] - s
                err += d * d
                codes[i] = q
                a2 = a1
                a1 = s
            if best_err < 0 or err < best_err:
                best_err = err
                best_scale = scale
                best_h1 = a1
                best_h2 = a2
                for i in range(32):
                    best_codes[i] = codes[i]
        h1 = best_h1
        h2 = best_h2
        p = start + f * stride
        sv = best_scale - 1
        out[p] = (sv >> 8) & 0xFF
        out[p + 1] = sv & 0xFF
        for k in range(16):
            hi = best_codes[2 * k] & 15
            lo = best_codes[2 * k + 1] & 15
            out[p + 2 + k] = (hi << 4) | lo


def decode(data):
    data = np.frombuffer(bytes(data), dtype=np.uint8)
    assert data[0] == 0x80 and data[1] == 0
    co = struct.unpack_from('>H', data, 2)[0]
    enc, bs, bits, ch = (int(x) for x in data[4:8])
    sr, ns = struct.unpack_from('>II', data, 8)
    hp = struct.unpack_from('>H', data, 0x10)[0]
    assert enc == 3 and bs == FRAME and bits == 4
    c1, c2 = coefs(sr, hp)
    start = co + 4
    nframes = (ns + SPF - 1) // SPF
    out = np.zeros((ch, ns), np.int32)
    for c in range(ch):
        _decode_ch(data, start + c * FRAME, FRAME * ch, nframes, c1, c2, out[c])
    return out.T.astype(np.int16), int(sr)


def encode(pcm, sr):
    pcm = np.asarray(pcm)
    if pcm.dtype.kind == 'f':
        pcm = np.clip(np.round(pcm * 32767.0), -32768, 32767)
    pcm = pcm.astype(np.int32)
    if pcm.ndim == 1:
        pcm = pcm[:, None]
    n, ch = pcm.shape
    nframes = (n + SPF - 1) // SPF
    padded = np.zeros((nframes * SPF, ch), np.int32)
    padded[:n] = pcm
    c1, c2 = coefs(sr)
    hdr_len = 0x28
    header = bytearray(hdr_len)
    struct.pack_into('>HHBBBBIIHBB', header, 0, 0x8000, hdr_len - 4, 3, FRAME, 4, ch, sr, n, HIGHPASS, 4, 0)
    header[hdr_len - 6:hdr_len] = b'(c)CRI'
    body = np.zeros(nframes * FRAME * ch, np.uint8)
    for c in range(ch):
        _encode_ch(np.ascontiguousarray(padded[:, c]), c1, c2, body, c * FRAME, FRAME * ch)
    footer = bytearray(FRAME)
    footer[0:2] = b'\x80\x01'
    footer[2:4] = struct.pack('>H', FRAME - 4)
    return bytes(header) + body.tobytes() + bytes(footer)
