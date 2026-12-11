import os
import re
import struct
import unicodedata

import ndspy.rom

from .cpk import Cpk
from .fizzdb import FizzDb, HEADERS_INDEX, RECORDS_INDEX
from .globbin import Glob
from .strings import StringTable, LANG_FILES
from .xbd import Gems, DIFFS

SONG_TABLE = 13
ARTIST_TABLE = 17
GENRE_TABLE = 15
DECADE_TABLE = 16
LETTER_TABLE = 18
BAND_TIER_TABLE = 14
GAME_ID = b'B5RE'

F_STEMS = slice(1, 5)
F_PREVIEW = 5
F_TITLE = 6
F_ARTIST = 7
F_GENRE_STR = 8
F_DECADE_STR = 9
F_SCORES = slice(12, 20)
F_BAND_TIER = 20
F_GENRE = 21
F_DECADE = 22
F_LETTER = 23
F_ARTIST_REC = 24
F_TIERS = slice(25, 30)
F_FILES = 30

FILE_SLOTS = ['easy0', 'easy', 'normal', 'hard', 'expert', 'beatmap', 'events', 'small_2lz', 'small_dat',
              'small_pal', 'large_2lz', 'large_dat', 'large_pal', 'small_gaftx', 'large_gaftx', 'flags']
ART_SLOTS = ['small_2lz', 'small_dat', 'small_pal', 'large_2lz', 'large_dat', 'large_pal', 'small_gaftx',
             'large_gaftx']
BLANK_ART = {'small_2lz': 'blank_album_small.2lz', 'small_dat': 'blank_album_small.dat',
             'small_pal': 'blank_album_small.pal', 'small_gaftx': 'blank_album_small.gaftx',
             'large_2lz': 'blank_album_Large.2lz', 'large_dat': 'blank_album_Large.dat',
             'large_pal': 'blank_album_Large.pal', 'large_gaftx': 'blank_album_Large.gaftx'}

SCORE_COEF = [358, 729, 628, 957, 1108, 1265, 1417, 1527]


def ascii_text(s, limit=None):
    s = unicodedata.normalize('NFKD', s)
    s = ''.join(c for c in s if ord(c) < 128 and (c.isprintable() or c == '\n'))
    s = s.strip()
    return s[:limit] if limit else s


def sort_key(name):
    n = name.strip()
    if n.lower().startswith('the '):
        n = n[4:]
    return n.lower()


def letter_index(title):
    n = sort_key(title)
    if not n:
        return 0
    c = n[0].upper()
    if 'A' <= c <= 'Z':
        return ord(c) - ord('A') + 1
    return 0


def _make_hash(name):
    h = 0x811C9DC5
    for c in name.encode():
        h = ((h ^ c) * 0x01000193) & 0xFFFFFFFF
    return h


class SongInfo:
    def __init__(self, rom, idx):
        self.rom = rom
        self.idx = idx
        self.rec = rom.db.tables[SONG_TABLE].records[idx]

    def f(self, i):
        return struct.unpack_from('<I', self.rec, 4 * i)[0]

    def setf(self, i, v):
        struct.pack_into('<I', self.rec, 4 * i, v & 0xFFFFFFFF)

    @property
    def files(self):
        ids = []
        for k in range(8):
            w = self.f(F_FILES + k)
            ids += [w & 0xFFFF, w >> 16]
        return dict(zip(FILE_SLOTS, ids))

    def set_file(self, slot, gid):
        k = FILE_SLOTS.index(slot)
        w = self.f(F_FILES + k // 2)
        if k % 2 == 0:
            w = (w & 0xFFFF0000) | gid
        else:
            w = (w & 0xFFFF) | (gid << 16)
        self.setf(F_FILES + k // 2, w)

    @property
    def stems(self):
        return [self.f(i) for i in range(1, 5)]

    @property
    def preview(self):
        return self.f(F_PREVIEW)

    @property
    def title(self):
        return self.rom.string(self.f(F_TITLE))

    @property
    def artist(self):
        return self.rom.string(self.f(F_ARTIST))

    @property
    def genre(self):
        return self.rom.string(self.f(F_GENRE_STR))

    @property
    def decade(self):
        return self.rom.string(self.f(F_DECADE_STR))

    @property
    def shortname(self):
        name = self.rom.glob.names[self.files['beatmap']]
        return name.replace('_beatmap.xbd', '')

    @property
    def playable(self):
        return self.f(1) != 0xFFFFFFFF

    def __repr__(self):
        return f'<Song {self.idx}: {self.artist} - {self.title}>'


class RB3Rom:
    def __init__(self, path, log=print):
        self.path = path
        self.log = log
        log(f'Loading ROM {os.path.basename(path)} ...')
        self.nds = ndspy.rom.NintendoDSRom.fromFile(path)
        if bytes(self.nds.idCode) != GAME_ID:
            raise ValueError(f'Not Rock Band 3 (USA) [{bytes(self.nds.idCode).decode(errors="replace")}], '
                             f'expected B5RE')
        self.glob = Glob(self.nds.getFileByName('Glob.bin'))
        self.cpk = Cpk(self.nds.getFileByName('cri.awb'))
        self.db = FizzDb(self.glob.files[HEADERS_INDEX], self.glob.files[RECORDS_INDEX])
        self.langs = {k: StringTable(self.glob.files[i]) for k, i in LANG_FILES.items()}
        self.main_lang = 'American'
        self._dirty_strings = False

    def string(self, sid):
        st = self.langs[self.main_lang].strings
        return st[sid] if 0 <= sid < len(st) else ''

    def set_string(self, sid, text):
        for t in self.langs.values():
            t.strings[sid] = text
        self._dirty_strings = True

    def replace_mentions(self, old, new, skip=()):
        if not old or old == new:
            return 0
        pre = r'(?<![A-Za-z0-9])' if old[0].isalnum() else ''
        post = r'(?![A-Za-z0-9])' if old[-1].isalnum() else ''
        pat = re.compile(pre + re.escape(old) + post)
        n = 0
        for t in self.langs.values():
            for i, s in enumerate(t.strings):
                if i in skip or old not in s:
                    continue
                s2 = pat.sub(lambda m: new, s)
                if s2 != s:
                    t.strings[i] = s2
                    n += 1
        if n:
            self._dirty_strings = True
        return n

    def songs(self):
        tb = self.db.tables[SONG_TABLE]
        return [SongInfo(self, i) for i in range(len(tb.records)) if SongInfo(self, i).playable]

    def genres(self):
        tb = self.db.tables[GENRE_TABLE]
        return [(i, tb.get(i, 1), self.string(tb.get(i, 1))) for i in range(len(tb.records))]

    def decades(self):
        tb = self.db.tables[DECADE_TABLE]
        return [(i, tb.get(i, 1), self.string(tb.get(i, 1))) for i in range(len(tb.records))]

    def glob_id(self, name):
        return self.glob.index_of(name)

    def apply_package(self, slot, pkg, rename_mentions=True):
        s = SongInfo(self, slot)
        if not s.playable:
            raise ValueError('slot is not a playable song')
        meta = pkg.meta
        old_title, old_artist = s.title, s.artist
        self.log(f'Replacing "{old_artist} - {old_title}" with "{meta["artist"]} - {meta["title"]}"')
        for cid, stem in zip(s.stems, ('drums', 'bass', 'guitar', 'vocals')):
            self.cpk.files[cid] = pkg.read(stem + '.adx')
        self.cpk.files[s.preview] = pkg.read('preview.adx')
        files = s.files
        for d in DIFFS:
            self.glob.files[files[d]] = pkg.read(d + '.xbd')
        self.glob.files[files['easy0']] = pkg.read('easy.xbd')
        self.glob.files[files['beatmap']] = pkg.read('beatmap.xbd')
        self.glob.files[files['events']] = pkg.read('events.xbd')
        self._apply_art(s, pkg, files)
        self._apply_meta(s, meta)
        title, artist = ascii_text(meta['title'], 60), ascii_text(meta['artist'], 60)
        tid, aid = s.f(F_TITLE), s.f(F_ARTIST)
        if rename_mentions:
            self.replace_mentions(old_title, title, skip={tid, aid})
            self.replace_mentions(old_title.upper(), title.upper(), skip={tid, aid})
            for sep in (' - ', '\n'):
                self.replace_mentions(old_artist + sep, artist + sep, skip={tid, aid})
            self.replace_mentions('performed by ' + old_artist, 'performed by ' + artist, skip={tid, aid})
            self.replace_mentions('performed by ' + old_artist.lower(), 'performed by ' + artist, skip={tid, aid})
        self.set_string(tid, title)
        self.set_string(aid, artist)
        self._resort_artists()

    def _apply_art(self, s, pkg, files):
        art = pkg.art_files()
        if art:
            used = {}
            for i in range(len(self.db.tables[SONG_TABLE].records)):
                if i != s.idx:
                    for gid in SongInfo(self, i).files.values():
                        used[gid] = True
            for slot, data in art.items():
                gid = files[slot]
                if gid in used or gid in self._blank_ids():
                    gid = self.glob.add(f'custom{s.idx}_{slot}', data)
                    s.set_file(slot, gid)
                else:
                    self.glob.files[gid] = data
        else:
            for slot in ART_SLOTS:
                s.set_file(slot, self.glob_id(BLANK_ART[slot]))

    def _blank_ids(self):
        return {self.glob_id(n) for n in BLANK_ART.values()}

    def _apply_meta(self, s, meta):
        gtb = self.genres()
        gname = (meta.get('genre') or '').lower()
        gidx = next((i for i, sid, n in gtb if n.lower() == gname), None)
        if gidx is None:
            gidx = next((i for i, sid, n in gtb if n.lower() in gname or gname in n.lower() and gname), None)
        if gidx is None:
            gidx = next((i for i, sid, n in gtb if n.lower() == 'rock'), 0)
        s.setf(F_GENRE, gidx)
        s.setf(F_GENRE_STR, gtb[gidx][1])
        dec = self.decades()
        year = meta.get('year') or 2000
        try:
            year = int(str(year)[:4])
        except ValueError:
            year = 2000
        didx = min(max((year - 1960) // 10, 0), len(dec) - 1)
        s.setf(F_DECADE, didx)
        s.setf(F_DECADE_STR, dec[didx][1])
        s.setf(F_LETTER, letter_index(ascii_text(meta['title'])))
        total = int(meta.get('expert_notes_total', 1000))
        for k, c in enumerate(SCORE_COEF):
            s.setf(12 + k, int(round(total * c / 1000.0)) * 1000)
        tiers = meta.get('tiers') or [3, 3, 3, 3, 3]
        for k in range(5):
            s.setf(25 + k, int(tiers[k]))
        s.setf(F_BAND_TIER, int(meta.get('band_tier', 2)))

    def _resort_artists(self):
        tb = self.db.tables[ARTIST_TABLE]
        names = [(sort_key(self.string(tb.get(i, 1))), i) for i in range(len(tb.records))]
        for order, (_, i) in enumerate(sorted(names), 1):
            tb.set(i, 2, order)

    def free_string_ids(self):
        st = self.langs[self.main_lang].strings
        ids = [i for i, s in enumerate(st) if s.startswith('licensed courtesy')
               or s.startswith('as performed by') or s.startswith('under license')]
        used = set(self._used_custom_strings)
        return [i for i in ids if i not in used]

    _used_custom_strings = ()

    def add_package(self, pkg):
        meta = pkg.meta
        songs_tb = self.db.tables[SONG_TABLE]
        template = SongInfo(self, 0)
        rec = bytearray(template.rec)
        free = self.free_string_ids()
        if len(free) < 2:
            raise RuntimeError('No free string slots left for new songs')
        tid, aid = free[0], free[1]
        self._used_custom_strings = tuple(self._used_custom_strings) + (tid, aid)
        title, artist = ascii_text(meta['title'], 60), ascii_text(meta['artist'], 60)
        self.set_string(tid, title)
        self.set_string(aid, artist)
        key = 'custom_' + pkg.song_id
        struct.pack_into('<I', rec, 0, _make_hash(key))
        idx = songs_tb.append(bytes(rec))
        s = SongInfo(self, idx)
        ids = []
        for stem in ('drums', 'bass', 'guitar', 'vocals', 'preview'):
            self.cpk.files.append(pkg.read(stem + '.adx'))
            ids.append(len(self.cpk.files) - 1)
        for k in range(4):
            s.setf(1 + k, ids[k])
        s.setf(F_PREVIEW, ids[4])
        s.setf(F_TITLE, tid)
        s.setf(F_ARTIST, aid)
        gids = {}
        base = re.sub(r'[^a-z0-9]', '', key.lower())[:40]
        for d in DIFFS:
            gids[d] = self.glob.add(f'{base}_difficulty_{d}.xbd', pkg.read(d + '.xbd'))
        gids['easy0'] = gids['easy']
        gids['beatmap'] = self.glob.add(f'{base}_beatmap.xbd', pkg.read('beatmap.xbd'))
        gids['events'] = self.glob.add(f'{base}_events.xbd', pkg.read('events.xbd'))
        art = pkg.art_files()
        for slot in ART_SLOTS:
            if art and slot in art:
                gids[slot] = self.glob.add(f'{base}_{slot}', art[slot])
            else:
                gids[slot] = self.glob_id(BLANK_ART[slot])
        for slot, gid in gids.items():
            s.set_file(slot, gid)
        atb = self.db.tables[ARTIST_TABLE]
        arec = struct.pack('<III', _make_hash('artist_' + key), aid, 0)
        aidx = atb.append(arec)
        s.setf(F_ARTIST_REC, aidx)
        self._apply_meta(s, meta)
        self._resort_artists()
        self.log(f'Added new song #{idx}: {artist} - {title}')
        return idx

    GLOB_COUNT_LITERAL = 0x8BC0

    def _patch_glob_count(self, n):
        arm9 = bytearray(self.nds.arm9)
        cur = struct.unpack_from('<I', arm9, self.GLOB_COUNT_LITERAL)[0]
        if not 4164 <= cur <= 0xFFFF:
            raise RuntimeError(f'Unexpected arm9 layout (glob count literal = {cur})')
        if cur != n:
            struct.pack_into('<I', arm9, self.GLOB_COUNT_LITERAL, n)
            self.nds.arm9 = bytes(arm9)

    def banner(self):
        from .banner import Banner
        return Banner(self.nds.iconBanner)

    def set_label(self, title=None, icon=None, badge=None, badge_color=None):
        from PIL import Image
        from .banner import add_badge, BADGE_COLORS
        b = self.banner()
        if title:
            b.set_title(title)
        if icon is not None or badge:
            img = Image.open(icon) if isinstance(icon, str) else (icon if icon is not None else b.icon())
            if badge:
                img = add_badge(img, badge, BADGE_COLORS.get(badge_color, (200, 30, 30)))
            b.set_icon(img)
        self.nds.iconBanner = bytearray(b.build())
        self.log('ROM label: ' + b.title().replace('\n', ' / '))

    def save(self, out_path):
        self.log('Rebuilding string tables ...')
        if self._dirty_strings:
            for k, i in LANG_FILES.items():
                self.glob.files[i] = self.langs[k].build()
        h, r = self.db.build()
        self.glob.files[HEADERS_INDEX] = h
        self.glob.files[RECORDS_INDEX] = r
        self.glob.files = [f + b'\0' * ((-len(f)) % 4) for f in self.glob.files]
        self.log('Rebuilding Glob.bin and cri.awb ...')
        self._patch_glob_count(len(self.glob.files) + 1)
        self.nds.setFileByName('Glob.bin', self.glob.build())
        self.nds.setFileByName('cri.awb', self.cpk.build())
        self.log('Writing ROM ...')
        data = self.nds.save(updateDeviceCapacity=True)
        with open(out_path, 'wb') as f:
            f.write(data)
        self.log(f'Saved {out_path} ({len(data) / 1048576:.1f} MB)')
        return len(data)
