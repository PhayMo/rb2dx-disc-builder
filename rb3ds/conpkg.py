import hashlib
import math
import os
import re
import struct
import subprocess
import tempfile

import numpy as np

STFS_MAGICS = (b'CON ', b'LIVE', b'PIRS')
NO_BLOCK = 0xFFFFFF


def is_con_file(path):
    try:
        with open(path, 'rb') as f:
            return f.read(4) in STFS_MAGICS
    except OSError:
        return False


class StfsError(Exception):
    pass


class Stfs:

    def __init__(self, path):
        self.path = path
        with open(path, 'rb') as f:
            self.data = f.read()
        d = self.data
        if d[:4] not in STFS_MAGICS:
            raise StfsError('Not a CON/LIVE package')
        header_size = struct.unpack_from('>I', d, 0x340)[0]
        sep = d[0x37B]
        self.shift = 0 if sep & 1 else 1
        self.step0, self.step1 = (0xAB, 0x718F) if self.shift == 0 else (0xAC, 0x723A)
        self.first_table = (header_size + 0xFFF) & 0xFFFFF000
        ft_count = struct.unpack_from('<H', d, 0x37C)[0]
        ft_block = int.from_bytes(d[0x37E:0x381], 'little')
        self.total_blocks = struct.unpack_from('>I', d, 0x395)[0]
        self.entries = []
        block = ft_block
        for _ in range(ft_count):
            raw = self.block(block)
            for i in range(0x40):
                e = raw[i * 0x40:(i + 1) * 0x40]
                if e[0] == 0:
                    continue
                flags = e[0x28]
                name = e[:flags & 0x3F].decode('latin-1')
                self.entries.append({
                    'name': name, 'dir': bool(flags & 0x80), 'consecutive': bool(flags & 0x40),
                    'blocks': int.from_bytes(e[0x29:0x2C], 'little'),
                    'start': int.from_bytes(e[0x2F:0x32], 'little'),
                    'parent': struct.unpack_from('>h', e, 0x32)[0],
                    'size': struct.unpack_from('>I', e, 0x34)[0],
                })
            block = self.next_block(block)
            if block == NO_BLOCK:
                break
        for e in self.entries:
            parts, p, guard = [e['name']], e['parent'], 0
            while p >= 0 and p < len(self.entries) and guard < 64:
                parts.insert(0, self.entries[p]['name'])
                p = self.entries[p]['parent']
                guard += 1
            e['path'] = '/'.join(parts)
        self.files = {e['path'].lower(): e for e in self.entries if not e['dir']}

    def _backing_data(self, n):
        r = (((n + 0xAA) // 0xAA) << self.shift) + n
        if n < 0xAA:
            return r
        if n < 0x70E4:
            return r + (((n + 0x70E4) // 0x70E4) << self.shift)
        return (1 << self.shift) + r + (((n + 0x70E4) // 0x70E4) << self.shift)

    def _level0_backing(self, n):
        if n < 0xAA:
            return 0
        num = (n // 0xAA) * self.step0 + (((n // 0x70E4) + 1) << self.shift)
        if n // 0x70E4 == 0:
            return num
        return num + (1 << self.shift)

    def block_offset(self, n):
        return self.first_table + (self._backing_data(n) << 12)

    def block(self, n):
        o = self.block_offset(n)
        if o >= len(self.data):
            raise StfsError(f'Block {n} is outside the file (truncated package?)')
        return self.data[o:o + 0x1000]

    def next_block(self, n):
        base = self.first_table + (self._level0_backing(n) << 12) + (n % 0xAA) * 0x18
        cands = [base] + ([base + 0x1000] if self.shift else [])
        blk = self.block(n)
        digest = hashlib.sha1(blk.ljust(0x1000, b'\0')).digest()
        best = None
        for c in cands:
            ent = self.data[c:c + 0x18]
            if len(ent) < 0x18:
                continue
            nxt = int.from_bytes(ent[0x15:0x18], 'big')
            if ent[:20] == digest:
                return nxt
            if best is None:
                best = nxt
        return NO_BLOCK if best is None else best

    def read(self, path):
        e = self.files.get(path.lower().replace('\\', '/'))
        if e is None:
            raise KeyError(path)
        out = bytearray()
        n = e['start']
        for i in range(e['blocks']):
            out += self.block(n)
            if len(out) >= e['size']:
                break
            n = n + 1 if e['consecutive'] else self.next_block(n)
            if n == NO_BLOCK:
                break
        if len(out) < e['size']:
            raise StfsError(f'{path}: package is truncated or damaged')
        return bytes(out[:e['size']])

    def exists(self, path):
        return path.lower().replace('\\', '/') in self.files

    def title(self):
        return self.data[0x411:0x411 + 0x80].decode('utf-16be', 'replace').split('\0')[0]


class FolderSource:

    def __init__(self, root):
        self.path = root
        self.files = {}
        for dp, _, fs in os.walk(root):
            for f in fs:
                full = os.path.join(dp, f)
                self.files[os.path.relpath(full, root).replace('\\', '/').lower()] = full

    def read(self, path):
        with open(self.files[path.lower().replace('\\', '/')], 'rb') as f:
            return f.read()

    def exists(self, path):
        return path.lower().replace('\\', '/') in self.files


def open_source(path):
    if os.path.isdir(path):
        src = FolderSource(path)
        if not src.exists('songs/songs.dta'):
            raise FileNotFoundError('No songs/songs.dta in ' + path)
        return src
    return Stfs(path)


def is_extracted_con(folder):
    return os.path.isfile(os.path.join(folder, 'songs', 'songs.dta'))


_TOKEN = re.compile(r'''\s+|;[^\n]*|"((?:[^"\\]|\\.)*)"|'([^']*)'|([()\[\]{}])|([^\s()\[\]{}"';]+)''', re.S)


def parse_dta(text):
    stack = [[]]
    for m in _TOKEN.finditer(text):
        s, sym, br, atom = m.group(1), m.group(2), m.group(3), m.group(4)
        if br:
            if br in '([{':
                stack.append([])
            elif len(stack) > 1:
                done = stack.pop()
                stack[-1].append(done)
        elif s is not None:
            stack[-1].append(Str(s.replace('\\"', '"').replace('\\q', '"')))
        elif sym is not None:
            stack[-1].append(sym)
        elif atom is not None:
            try:
                v = float(atom) if ('.' in atom or 'e' in atom.lower()) and re.match(r'^-?[\d.]+(e-?\d+)?$', atom, re.I) \
                    else int(atom)
            except ValueError:
                v = atom
            stack[-1].append(v)
    while len(stack) > 1:
        done = stack.pop()
        stack[-1].append(done)
    return stack[0]


class Str(str):
    pass


def find(node, key):
    for c in node:
        if isinstance(c, list) and c and c[0] == key:
            return c
    return None


def value(node, key, default=None):
    c = find(node, key)
    return c[1] if c and len(c) > 1 else default


def _ints(x):
    if isinstance(x, list):
        out = []
        for y in x:
            out += _ints(y)
        return out
    return [x] if isinstance(x, (int, float)) else []


GENRES = {
    'alternative': 'Alternative', 'blues': 'Blues', 'classical': 'Classical', 'classicrock': 'Classic Rock',
    'country': 'Country', 'emo': 'Emo', 'fusion': 'Fusion', 'glam': 'Glam', 'grunge': 'Grunge',
    'hiphoprap': 'Hip-Hop/Rap', 'indierock': 'Indie Rock', 'inspirational': 'Inspirational', 'jazz': 'Jazz',
    'jrock': 'J-Rock', 'latin': 'Latin', 'metal': 'Metal', 'newwave': 'New Wave', 'novelty': 'Novelty',
    'numetal': 'Nu-Metal', 'other': 'Other', 'popdanceelectronic': 'Pop/Dance/Electronic', 'poprock': 'Pop-Rock',
    'prog': 'Prog', 'punk': 'Punk', 'rbsoulfunk': 'R&B/Soul/Funk', 'reggaeska': 'Reggae/Ska', 'rock': 'Rock',
    'southernrock': 'Southern Rock', 'urban': 'Urban', 'world': 'World',
}

RANK_TIERS = {
    'guitar': (1, 139, 176, 221, 267, 333, 409), 'bass': (1, 135, 181, 228, 293, 364, 436),
    'drum': (1, 124, 151, 178, 242, 345, 448), 'vocals': (1, 132, 175, 218, 279, 353, 427),
    'keys': (1, 153, 211, 269, 327, 385, 443), 'band': (1, 163, 215, 243, 267, 292, 345),
}


def rank_to_tier(kind, rank):
    if not rank:
        return 0
    t = sum(1 for th in RANK_TIERS[kind] if rank >= th)
    return max(0, min(6, t - 1))


class ConSong:
    def __init__(self, source, node, container):
        self.source = source
        self.container = container
        self.node = node
        self.shortname = str(node[0])
        song = find(node, 'song') or []
        self.base = str(value(song, 'name', f'songs/{self.shortname}/{self.shortname}'))
        self.title = str(value(node, 'name', self.shortname))
        self.artist = str(value(node, 'artist', 'Unknown Artist'))
        self.album = str(value(node, 'album_name', ''))
        g = str(value(node, 'genre', 'rock'))
        self.genre = GENRES.get(g, g.title())
        self.year = int(value(node, 'year_released', 2000) or 2000)
        pv = find(node, 'preview')
        self.preview_ms = int(pv[1]) if pv and len(pv) > 1 else -1
        self.tracks = {}
        tr = find(song, 'tracks')
        if tr:
            for item in (tr[1] if len(tr) == 2 and isinstance(tr[1], list) and tr[1] and isinstance(tr[1][0], list)
                         else tr[1:]):
                if isinstance(item, list) and item:
                    chans = _ints(item[1:])
                    if chans:
                        self.tracks[str(item[0])] = chans
        self.pans = [float(x) for x in _ints(find(song, 'pans') or [])]
        self.vols = [float(x) for x in _ints(find(song, 'vols') or [])]
        self.crowd = set(_ints(find(song, 'crowd_channels') or []))
        ranks = find(node, 'rank') or []
        self.ranks = {str(r[0]): int(r[1]) for r in ranks[1:] if isinstance(r, list) and len(r) > 1}
        self.encrypted = None

    @property
    def mid_path(self):
        return self.base + '.mid'

    @property
    def mogg_path(self):
        return self.base + '.mogg'

    def tiers(self):
        if not self.ranks:
            return None
        t = [rank_to_tier('drum', self.ranks.get('drum')), rank_to_tier('bass', self.ranks.get('bass')),
             rank_to_tier('guitar', self.ranks.get('guitar')), rank_to_tier('vocals', self.ranks.get('vocals')),
             rank_to_tier('band', self.ranks.get('band'))]
        return t

    def midi_bytes(self):
        return self.source.read(self.mid_path)

    def ogg_bytes(self):
        m = self.source.read(self.mogg_path)
        ver, off = struct.unpack_from('<II', m, 0)
        if ver != 0x0A:
            raise ValueError(f'"{self.title}": the audio (mogg) is encrypted (version {ver:#x}). Only custom songs '
                             'with unencrypted audio can be imported.')
        if m[off:off + 4] != b'OggS':
            raise ValueError(f'"{self.title}": unrecognised mogg audio')
        return m[off:]

    def __repr__(self):
        return f'<ConSong {self.shortname}: {self.artist} - {self.title}>'


def read_songs(path):
    src = open_source(path)
    raw = src.read('songs/songs.dta')
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        text = raw.decode('latin-1')
    songs = []
    for node in parse_dta(text):
        if isinstance(node, list) and node and isinstance(node[0], str) and find(node, 'song') is not None:
            songs.append(ConSong(src, node, path))
    if not songs:
        raise ValueError('songs.dta contains no songs')
    return songs


def _vorbis_channels(ogg):
    i = ogg.find(b'\x01vorbis', 0, 4096)
    if i < 0:
        raise ValueError('Not a Vorbis stream')
    return ogg[i + 11]


DTA_STEMS = {'drum': 'drums', 'bass': 'bass', 'guitar': 'guitar', 'vocals': 'vocals', 'keys': 'keys'}


def stem_weights(song, n_channels):
    weights = {}
    assigned = set()
    for inst, chans in song.tracks.items():
        stem = DTA_STEMS.get(inst, 'backing')
        for c in chans:
            if c < n_channels:
                weights.setdefault(stem, [0.0] * n_channels)
                assigned.add(c)
                weights[stem][c] = 1.0
    for c in range(n_channels):
        if c not in assigned and c not in song.crowd:
            weights.setdefault('backing', [0.0] * n_channels)[c] = 1.0
    for stem, w in weights.items():
        for c in range(n_channels):
            if w[c]:
                vol = song.vols[c] if c < len(song.vols) else 0.0
                pan = song.pans[c] if c < len(song.pans) else 0.0
                th = (max(-1.0, min(1.0, pan)) + 1) * math.pi / 4
                w[c] = 10 ** (vol / 20) * 0.5 * (math.cos(th) + math.sin(th))
    return weights


def decode_stems(song, rate, log=print):
    from . import audio
    ogg = song.ogg_bytes()
    n_ch = _vorbis_channels(ogg)
    weights = stem_weights(song, n_ch)
    log(f'  mogg: {n_ch} channels -> ' + ', '.join(f'{k} ({sum(1 for x in w if x)})' for k, w in weights.items()))
    fd, tmp = tempfile.mkstemp(suffix='.ogg')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(ogg)
        out = {}
        ff = audio.ffmpeg_path()
        if ff:
            for stem, w in weights.items():
                expr = '+'.join(f'{g:.6f}*c{c}' for c, g in enumerate(w) if g)
                cmd = [ff, '-v', 'error', '-nostdin', '-i', tmp, '-vn', '-af', f'pan=mono|c0={expr}',
                       '-ar', str(rate), '-f', 'f32le', '-']
                r = subprocess.run(cmd, capture_output=True,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                if r.returncode != 0:
                    raise RuntimeError('ffmpeg failed on the mogg: ' + r.stderr.decode(errors='replace')[:300])
                out[stem] = np.frombuffer(r.stdout, np.float32).copy()
        else:
            import soundfile as sf
            data, sr = sf.read(tmp, dtype='float32', always_2d=True)
            for stem, w in weights.items():
                x = data @ np.asarray(w[:data.shape[1]], np.float32)
                out[stem] = audio.resample(x[:, None], sr, rate)[:, 0]
        return out
    finally:
        os.remove(tmp)
