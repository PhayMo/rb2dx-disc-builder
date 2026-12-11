import os
import shutil
import subprocess

import numpy as np

from . import adx

MIX_RATE = 32728
PREVIEW_RATE = 32728
PREVIEW_SECONDS = 30.0

QUALITY = {
    'original': {'drums': 24546, 'bass': 12273, 'guitar': 16364, 'vocals': 24546},
    'high':     {'drums': 24546, 'bass': 16364, 'guitar': 24546, 'vocals': 24546},
    'compact':  {'drums': 16364, 'bass': 12273, 'guitar': 12273, 'vocals': 16364},
}

AUDIO_EXT = ('.ogg', '.opus', '.mp3', '.wav', '.flac', '.m4a', '.aac', '.mogg')

STEM_SOURCES = {
    'drums': ['drums', 'drums_1', 'drums_2', 'drums_3', 'drums_4'],
    'bass': ['bass'],
    'guitar': ['guitar'],
    'vocals': ['vocals', 'vocals_1', 'vocals_2', 'harmonies'],
    'keys': ['keys', 'keys_1', 'keys_2'],
    'rhythm': ['rhythm'],
    'backing': ['song', 'crowd', 'backing'],
}
ROUTABLE = ('keys', 'rhythm')


FFMPEG = None

SILENT = 1e-4


def is_silent(x):
    return not len(x) or float(np.max(np.abs(x))) < SILENT


def ffmpeg_path():
    if FFMPEG and os.path.exists(FFMPEG):
        return FFMPEG
    p = shutil.which('ffmpeg')
    if p:
        return p
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for cand in (os.path.join(here, 'ffmpeg.exe'), os.path.join(here, 'bin', 'ffmpeg.exe')):
        if os.path.exists(cand):
            return cand
    return None


def load(path, rate=MIX_RATE, channels=1):
    ff = ffmpeg_path()
    if ff:
        cmd = [ff, '-v', 'error', '-nostdin', '-i', path, '-vn', '-ac', str(channels), '-ar', str(rate),
               '-f', 'f32le', '-']
        r = subprocess.run(cmd, capture_output=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if r.returncode != 0:
            raise RuntimeError(f'ffmpeg failed on {os.path.basename(path)}: {r.stderr.decode(errors="replace")[:300]}')
        return np.frombuffer(r.stdout, np.float32).reshape(-1, channels).copy()
    import soundfile as sf
    data, sr = sf.read(path, dtype='float32', always_2d=True)
    if channels == 1:
        data = data.mean(axis=1, keepdims=True)
    elif data.shape[1] == 1:
        data = np.repeat(data, channels, axis=1)
    else:
        data = data[:, :channels]
    if sr != rate:
        data = resample(data, sr, rate)
    return data


def resample(x, sr, rate):
    if sr == rate:
        return x
    try:
        from scipy.signal import resample_poly
        from math import gcd
        g = gcd(int(sr), int(rate))
        return resample_poly(x, rate // g, sr // g, axis=0).astype(np.float32)
    except ImportError:
        n = int(round(len(x) * rate / sr))
        t = np.linspace(0, len(x) - 1, n)
        return np.stack([np.interp(t, np.arange(len(x)), x[:, c]) for c in range(x.shape[1])], 1).astype(np.float32)


def find_stems(folder):
    files = {}
    for f in os.listdir(folder):
        base, ext = os.path.splitext(f)
        if ext.lower() in AUDIO_EXT and not base.lower().startswith('preview'):
            files[base.lower()] = os.path.join(folder, f)
    out = {k: [] for k in STEM_SOURCES}
    used = set()
    for stem, names in STEM_SOURCES.items():
        for n in names:
            if n in files:
                out[stem].append(files[n])
                used.add(n)
    for n, p in files.items():
        if n not in used:
            out['backing'].append(p)
    return out


def _mix(paths, rate, length=None):
    acc = None
    for p in paths:
        x = load(p, rate, 1)[:, 0]
        if acc is None:
            acc = x
        else:
            n = max(len(acc), len(x))
            acc = np.pad(acc, (0, n - len(acc))) + np.pad(x, (0, n - len(x)))
    if acc is None:
        acc = np.zeros(1, np.float32)
    if length is not None:
        acc = np.pad(acc, (0, max(0, length - len(acc))))[:length]
    return acc


def build_stems(stem_files, offset_ms=0, log=print, routes=None, raw=None):
    routes = routes or {}
    raw = {k: np.asarray(v, np.float32) for k, v in (raw or {}).items() if len(v)}
    for stem in ('drums', 'bass', 'guitar', 'vocals') + ROUTABLE + ('backing',):
        if stem_files.get(stem):
            log(f'  decoding {stem}: ' + ', '.join(os.path.basename(p) for p in stem_files[stem]))
            raw[stem] = _mix(stem_files[stem], MIX_RATE)
    if not raw:
        raise FileNotFoundError('No audio files found in the song folder')
    n = max(len(v) for v in raw.values())

    def pad(x):
        return np.pad(x, (0, n - len(x)))
    stems = {}
    for k in ('drums', 'bass', 'guitar', 'vocals'):
        stems[k] = pad(raw.get(k, np.zeros(0, np.float32)))
    for k in ('guitar', 'bass'):
        if routes.get(k) == 'vocals' and k in raw:
            log(f'  {k} audio -> backing (part replaced by keys)')
            stems['vocals'] = stems['vocals'] + stems[k]
            stems[k] = np.zeros(n, np.float32)
    for k in ROUTABLE:
        if k in raw:
            dest = routes.get(k) or 'vocals'
            if dest != 'vocals':
                log(f'  {k} audio -> {dest} stem')
            stems[dest] = stems[dest] + pad(raw[k])
    if 'backing' in raw:
        stems['vocals'] = stems['vocals'] + pad(raw['backing'])
    if all(is_silent(stems[k]) for k in ('drums', 'bass', 'guitar')) and not is_silent(stems['vocals']):
        log('  no separate instrument audio: song audio shared across all four stems')
        share = stems['vocals'] / 4
        stems = {k: share.copy() for k in stems}
    sh = int(round(offset_ms * MIX_RATE / 1000))
    for k in stems:
        if sh > 0:
            stems[k] = np.concatenate([np.zeros(sh, np.float32), stems[k]])
        elif sh < 0:
            stems[k] = stems[k][-sh:]
    for k in stems:
        stems[k] = highpass(stems[k], BASS_CUT)
    gain = loudness_gain(stems)
    for _ in range(2):
        env, _, _ = limit_envelope({k: v * gain for k, v in stems.items()})
        after = speaker_db(sum(stems.values()) * gain * env)
        if after is None or TARGET_DB - after <= 0.1:
            break
        gain *= 10 ** ((TARGET_DB - after) / 20)
    for k in stems:
        stems[k] = stems[k] * gain
    env, limited, deepest = limit_envelope(stems)
    if limited:
        log(f'  limiter on {100 * limited:.1f}% of the song, at most {deepest:.1f} dB')
    for k in stems:
        stems[k] = np.clip(stems[k] * env, -1, 1).astype(np.float32)
    length_ms = int(len(stems['drums']) * 1000 / MIX_RATE)
    return stems, length_ms


LIMIT_CEILING = 0.97
LIMIT_LOOKAHEAD = 0.005
LIMIT_RELEASE = 0.08

BASS_CUT = 300.0
SPEAKER_CUT = 1000.0
TARGET_DB = -19.7
LIGHT_SHARE = 0.05
LIGHT_DB = 2.0


def highpass(x, fc, order=2, rate=MIX_RATE):
    if not len(x):
        return x
    spec = np.fft.rfft(x.astype(np.float64))
    f = np.fft.rfftfreq(len(x), 1.0 / rate)
    h = 1.0 / np.sqrt(1.0 + (fc / np.maximum(f, 1e-6)) ** (2 * order))
    h[0] = 0.0
    return np.fft.irfft(spec * h, len(x)).astype(np.float32)


def speaker_db(mix):
    x = highpass(np.asarray(mix, np.float32), SPEAKER_CUT, order=8).astype(np.float64)
    block = int(0.4 * MIX_RATE)
    n = len(x) // block
    if not n:
        return None
    p = (x[:n * block].reshape(n, block) ** 2).mean(axis=1)
    keep = p[p > 1e-7]
    if not len(keep):
        return None
    keep = keep[keep > keep.mean() / 10]
    return 10 * np.log10(keep.mean())


def loudness_gain(stems):
    level = speaker_db(sum(stems.values()))
    return 1.0 if level is None else 10 ** ((TARGET_DB - level) / 20)


def light_gain(stems, want, ceiling=None, rate=MIX_RATE):
    def light(g):
        _, share, deepest = limit_envelope({k: v * g for k, v in stems.items()}, ceiling, rate)
        return share <= LIGHT_SHARE and deepest <= LIGHT_DB

    if light(want):
        return want
    lo, hi = 0.0, want
    for _ in range(12):
        mid = (lo + hi) / 2
        if light(mid):
            lo = mid
        else:
            hi = mid
    return lo


@adx.njit(cache=True)
def _envelope(peak, ceil, look, rel):
    n = peak.shape[0]
    env = np.ones(n, np.float32)
    a = 1.0
    for i in range(n - 1, -1, -1):
        need = ceil / peak[i] if peak[i] > ceil else 1.0
        a = min(need, a + 1.0 / look)
        env[i] = a
    cur = 1.0
    for i in range(n):
        cur = env[i] if env[i] < cur else cur + (env[i] - cur) * rel
        env[i] = cur
    return env


def limit_envelope(stems, ceiling=None, rate=MIX_RATE):
    vals = [np.asarray(v, np.float32) for v in stems.values()]
    peak = np.abs(sum(vals))
    for v in vals:
        peak = np.maximum(peak, np.abs(v))
    look = max(1, int(LIMIT_LOOKAHEAD * rate))
    rel = 1 - np.exp(-1 / (LIMIT_RELEASE * rate))
    ceil = LIMIT_CEILING if ceiling is None else ceiling
    env = _envelope(peak.astype(np.float32), np.float32(ceil), float(look), float(rel))
    low = env < 0.999
    deepest = -20 * np.log10(max(float(env.min()), 1e-6)) if len(env) else 0.0
    return env, float(low.mean()) if len(env) else 0.0, deepest


def encode_stems(stems, quality='original', log=print):
    rates = QUALITY[quality]
    out = {}
    for k, x in stems.items():
        r = rates[k]
        y = resample(x[:, None], MIX_RATE, r)[:, 0]
        log(f'  encoding {k} stem ({r} Hz)')
        out[k] = adx.encode(y, r)
    return out


def make_preview(stems, start_ms=None, length_ms=None):
    mix = sum(stems.values())
    total = len(mix)
    n = int(PREVIEW_SECONDS * MIX_RATE)
    if start_ms is None or start_ms < 0:
        s = int(total * 0.35)
    else:
        s = int(start_ms * MIX_RATE / 1000)
    s = max(0, min(s, max(0, total - n)))
    clip = mix[s:s + n].copy()
    clip = np.pad(clip, (0, n - len(clip)))
    fade = int(1.5 * MIX_RATE)
    clip[:fade] *= np.linspace(0, 1, fade)
    clip[-fade * 2:] *= np.linspace(1, 0, fade * 2)
    peak = float(np.max(np.abs(clip))) or 1.0
    clip = clip * min(1.0, 0.95 / peak)
    st = np.stack([clip, clip], 1)
    return adx.encode(resample(st, MIX_RATE, PREVIEW_RATE), PREVIEW_RATE)
