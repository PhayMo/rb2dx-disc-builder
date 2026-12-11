import struct
from dataclasses import dataclass, field
from typing import List

MAGIC_BEATMAP = 0x23B27427
MAGIC_GEMS = 0xDC06F989
MAGIC_EVENTS = 0x728AEDBD

TRACKS = ('drums', 'bass', 'guitar', 'vocals')
SOLO_CODE = {'bass': 0, 'drums': 1, 'vocals': 2, 'guitar': 3}
DIFFS = ('easy', 'normal', 'hard', 'expert')

FLAG_OD = 0x80
FLAG_OD_END = 0x04


def rd_ptr(d, f):
    hi, lo = struct.unpack_from('<hH', d, f)
    if hi == 0 and lo == 0:
        return None, 0
    return f + hi * 16 + (lo & 15), lo >> 4


def enc_ptr(field_addr, target, count):
    diff = target - field_addr
    hi = diff >> 4
    lo = (count << 4) | (diff & 15)
    if not (-32768 <= hi < 32768 and 0 <= count < 4096):
        raise ValueError(f'xbd pointer out of range (diff={diff}, count={count})')
    return struct.pack('<hH', hi, lo)


def _wrap(magic, body):
    total = 8 + len(body) + 4
    return struct.pack('<II', magic, total - 12) + body + struct.pack('<I', magic)


@dataclass
class BeatMap:
    beats: List[tuple]
    extra: int = 1

    @classmethod
    def parse(cls, d):
        t, c = rd_ptr(d, 8)
        extra = struct.unpack_from('<I', d, 12)[0]
        beats = [struct.unpack_from('<II', d, t + 8 * i) for i in range(c)]
        return cls([(a, b) for a, b in beats], extra)

    def build(self):
        body = bytearray(8)
        body[0:4] = enc_ptr(8, 0x10, len(self.beats))
        struct.pack_into('<I', body, 4, self.extra)
        for t, db in self.beats:
            body += struct.pack('<II', int(t), 1 if db else 0)
        return _wrap(MAGIC_BEATMAP, bytes(body))


@dataclass
class Events:
    events: List[tuple]

    @classmethod
    def parse(cls, d):
        t, c = rd_ptr(d, 8)
        ev = [struct.unpack_from('<IIBBH', d, t + 12 * i)[:4] for i in range(c)]
        return cls(ev)

    def build(self):
        body = bytearray(8)
        body[0:4] = enc_ptr(8, 0x10, len(self.events))
        for t, p, ty, arg in self.events:
            body += struct.pack('<IIBBH', int(t), p & 0xFFFFFFFF, ty, arg, 0)
        return _wrap(MAGIC_EVENTS, bytes(body))


@dataclass
class Note:
    time: int
    sustain: int = 0
    flags: int = 0
    downbeat: int = 0
    lanes: int = 1
    measure: int = 0

    def pack(self):
        return struct.pack('<IIBBBB', self.time, self.sustain, self.flags, self.downbeat,
                           self.lanes, self.measure & 0xFF)


@dataclass
class Track:
    notes: List[Note] = field(default_factory=list)
    measures: int = 0


@dataclass
class Solo:
    start: int
    end: int
    count: int
    m_start: int
    m_end: int
    instrument: int


@dataclass
class Gems:
    slot: int
    tracks: List[Track]
    solos: List[Solo] = field(default_factory=list)
    extra: List[tuple] = field(default_factory=lambda: [(0, 0, 0, 0, 0, 0)])

    @classmethod
    def parse(cls, d):
        slot = root = None
        for k in range(4):
            t, c = rd_ptr(d, 8 + 4 * k)
            if t is not None:
                slot, root = k, t
        tracks = []
        for ti in range(4):
            b = root + 16 * ti
            u0, u1, x = struct.unpack_from('<III', d, b)
            t, c = rd_ptr(d, b + 12)
            notes = [Note(*struct.unpack_from('<IIBBBB', d, t + 12 * i)) for i in range(c)] if t else []
            tracks.append(Track(notes, x))
        arrs = []
        for k in (64, 68):
            t, c = rd_ptr(d, root + k)
            arrs.append([struct.unpack_from('<IIHBBI', d, t + 16 * i) for i in range(c)] if t else [])
        return cls(slot, tracks, [Solo(*s) for s in arrs[1]], arrs[0])

    def build(self):
        body = bytearray(16)
        base = 8
        note_offs = []
        for tr in self.tracks:
            note_offs.append(base + len(body))
            for n in tr.notes:
                body += n.pack()
        extra_off = base + len(body)
        for e in self.extra:
            body += struct.pack('<IIHBBI', *e)
        solo_off = base + len(body)
        for s in self.solos:
            body += struct.pack('<IIHBBI', s.start, s.end, min(s.count, 0xFFFF), s.m_start & 0xFF,
                                s.m_end & 0xFF, s.instrument)
        root = base + len(body)
        for ti, tr in enumerate(self.tracks):
            f = root + 16 * ti
            body += struct.pack('<III', 0, 0, tr.measures)
            body += enc_ptr(f + 12, note_offs[ti], len(tr.notes)) if tr.notes else b'\0' * 4
        f = root + 64
        body += enc_ptr(f, extra_off, len(self.extra)) if self.extra else b'\0' * 4
        body += enc_ptr(f + 4, solo_off, len(self.solos)) if self.solos else b'\0' * 4
        slotf = 8 + 4 * self.slot
        body[slotf - base:slotf - base + 4] = enc_ptr(slotf, root, 1)
        return _wrap(MAGIC_GEMS, bytes(body))
