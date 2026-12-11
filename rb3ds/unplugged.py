import os
import shutil
import struct
import subprocess
import tempfile

from . import audio
from .chartconv import RawNote, RawPart, RawSong, TempoMap

NODE = None

RBU_HEADER = 244
CUSTOM_KEY = 0xDEADBEEF
ATM_TRACKS = {'drums': 'drums.at3', 'bass': 'bass_guitar.at3', 'guitar': 'lead_guitar.at3',
              'vocals': 'vocals.at3', 'backing': 'fill.at3'}
PARTS = ('drums', 'bass', 'guitar', 'vocals')
DIFFS = ('easy', 'normal', 'hard', 'expert')
OD = 1 << 25
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def kind(folder):
    try:
        from rbu.convert import built_kind
    except ImportError:
        return None
    return built_kind(folder) if os.path.isdir(folder) else None


def node_path():
    if NODE and os.path.exists(NODE):
        return NODE
    p = shutil.which('node')
    if p:
        return p
    raise RuntimeError('finished Unplugged folders need Node.js; set it on the Tools page')


def _script(name, *args):
    from rbu.convert import BUNDLED
    r = subprocess.run([node_path(), os.path.join(BUNDLED, 'scripts', name)] + list(args),
                       capture_output=True, text=True, encoding='utf-8', errors='replace',
                       creationflags=NO_WINDOW, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f'{name} failed: {(r.stderr or r.stdout).strip()[-300:]}')


def read_rbu(data):
    o = RBU_HEADER

    def u32():
        nonlocal o
        v = struct.unpack_from('<I', data, o)[0]
        o += 4
        return v

    def lst(elem):
        nonlocal o
        n = u32()
        b = data[o:o + n * elem]
        o += n * elem
        return n, b

    tn, tb = lst(12)
    bn, bb = lst(8)
    lst(16)
    tempos = [struct.unpack_from('<fII', tb, i * 12) for i in range(tn)]
    beats = [struct.unpack_from('<II', bb, i * 8) for i in range(bn)]
    diffs = []
    for _ in range(4):
        end = u32() + o
        parts = []
        for _ in range(4):
            n, b = lst(0x14)
            gems = []
            for i in range(n):
                ms, tick, ms_len, _, _, lane, _, flags = struct.unpack_from('<fIHHHBBI', b, i * 0x14)
                gems.append((ms, tick, ms_len, lane & 0xF, flags))
            parts.append(gems)
        o = end
        diffs.append(parts)
    return tempos, beats, diffs


def _resolution(tempos, diffs):
    for (ms0, t0, us), (ms1, t1, _) in zip(tempos, tempos[1:]):
        if ms1 > ms0:
            return int(round((t1 - t0) * us / 1000.0 / (ms1 - ms0)))
    us = tempos[0][2] if tempos else 500000
    for parts in diffs:
        for gems in parts:
            for ms, tick, *_ in gems:
                if ms > 0 and tick > 0:
                    return int(round(tick * us / 1000.0 / ms))
    return 480


def to_song(data):
    tempos, beats, diffs = read_rbu(data)
    res = _resolution(tempos, diffs)
    tm = TempoMap(res, [(t, us) for _, t, us in tempos], [])
    parts = {}
    for p, kind_ in enumerate(PARTS):
        part = RawPart(lanes=True)
        for d, diff in enumerate(DIFFS):
            notes = []
            for ms, tick, ms_len, lanes, _ in diffs[d][p]:
                if not lanes:
                    continue
                per_beat = max(1e-6, tm.ms(tick + res) - tm.ms(tick))
                end = tick + int(round(ms_len * res / per_beat))
                notes.append(RawNote(tick, end, frozenset(b for b in range(4) if lanes >> b & 1)))
            part.diffs[diff] = notes
        run = None
        for ms, tick, ms_len, lanes, flags in diffs[3][p]:
            if flags & OD:
                run = (run[0] if run else tick, tick + 1)
            elif run:
                part.od.append(run)
                run = None
        if run:
            part.od.append(run)
        if any(part.diffs.values()):
            parts[kind_] = part
    beat_ticks = [(t, typ == 1) for t, typ in beats]
    return RawSong(tm, parts, beat_ticks or None, beats[-1][0] if beats else None)


def check_audio(atm):
    with open(atm, 'rb') as f:
        h = f.read(0x38)
    keys = [struct.unpack_from('<I', h, o)[0] for o in (0, 8, 0x10, 0x34)]
    if any(k != CUSTOM_KEY for k in keys):
        raise RuntimeError('this song\'s audio is locked (an official song), so it cannot be converted')


def import_unplugged(folder, library, quality='original', overrides=None, log=print):
    from rbu.convert import built_info, _file
    from .package import import_folder
    k = kind(folder)
    if not k:
        raise ValueError(f'{folder} is not a finished Unplugged song folder')
    info = built_info(folder)
    name = info['folder']
    atm = _file(folder, name + '.ATM')
    check_audio(atm)
    tmp = tempfile.mkdtemp(prefix='rb3ds-unplugged-')
    try:
        log(f'  unpacking {name}.ATM')
        _script('atmtool.js', '-d', atm, tmp)
        stems = {s: audio.load(os.path.join(tmp, f))[:, 0] for s, f in ATM_TRACKS.items()}
        if k == 'rbu':
            chart_name = os.path.basename(_file(folder, name + '.RBU'))
            chart = _file(folder, name + '.RBU')
        else:
            chart_name = 'BEATMATCH.STR.EDAT'
            chart = os.path.join(tmp, 'chart.rbu')
            _script('beatmatch.js', 'extract', _file(folder, chart_name), chart)
        with open(chart, 'rb') as f:
            raw = to_song(f.read())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    t = info['tiers']
    ini = {'name': info['title'], 'artist': info['artist'], 'album': info.get('album', ''),
           'genre': str(info.get('genre') or 'Rock').title()}
    if info.get('year'):
        ini['year'] = str(info['year'])
    prep = {'ini': ini, 'chart': (raw, chart_name), 'audio': stems, 'label': folder, 'key': name,
            'tiers': [t['drums'], t['bass'], t['guitar'], t['vocals'], t['band']],
            'extra_meta': {'source_type': 'unplugged'}}
    return import_folder(os.path.abspath(folder), library, quality, dict(overrides or {}), log, prep)
