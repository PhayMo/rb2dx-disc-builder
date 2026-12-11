import struct

TABLES = ("SAMP", "BANK", "INST", "SDES")
NAMES = ("SANM", "SAFN", "BKNM", "INNM", "SDNM")
ORDER = ("SAMP", "SANM", "SAFN", "BANK", "BKNM", "INST", "INNM", "SDES", "SDNM")

HEAD = struct.calcsize("<II")
VERSIONS = {"SAMP": 1, "BANK": 1, "INST": 1, "SDES": 3}

CENTRE = 0x40
LEFT = 0x01
RIGHT = 0x7F
FULL = 0x7F


class Record(object):

    def __init__(self, version, payload):
        self.version = version
        self.payload = bytearray(payload)

    def __len__(self):
        return HEAD + len(self.payload)

    def pack(self):
        return struct.pack("<II", len(self.payload) + 4, self.version) \
            + bytes(self.payload)

    def u8(self, at, value=None):
        if value is not None:
            self.payload[at] = value
        return self.payload[at]

    def u16(self, at, value=None):
        if value is not None:
            struct.pack_into("<H", self.payload, at, value)
        return struct.unpack_from("<H", self.payload, at)[0]

    def u32(self, at, value=None):
        if value is not None:
            struct.pack_into("<I", self.payload, at, value)
        return struct.unpack_from("<I", self.payload, at)[0]


class Slice(Record):

    BLANK = b"\0" * 14

    rate = property(lambda self: self.u32(0), lambda self, v: self.u32(0, v))
    start = property(lambda self: self.u32(10), lambda self, v: self.u32(10, v))


class Setting(Record):

    BLANK = b"\0" * 5

    id = property(lambda self: self.u8(0), lambda self, v: self.u8(0, v))
    volume = property(lambda self: self.u8(2), lambda self, v: self.u8(2, v))
    instruments = property(lambda self: self.u8(3), lambda self, v: self.u8(3, v))


class Instrument(Record):

    BLANK = b"\0" * 8

    id = property(lambda self: self.u16(0), lambda self, v: self.u16(0, v))
    pan = property(lambda self: self.u8(2), lambda self, v: self.u8(2, v))
    volume = property(lambda self: self.u8(3), lambda self, v: self.u8(3, v))
    count = property(lambda self: self.u16(6), lambda self, v: self.u16(6, v))


class Descriptor(Record):

    BLANK = (b"\0" * 5 + b"\x01" + b"\0" * 5
             + b"\x0f\x01\x0f\x0f\x07" + b"\x7f\x40" + b"\0" * 7)

    note = property(lambda self: self.u8(0))
    volume = property(lambda self: self.u8(16), lambda self, v: self.u8(16, v))
    pan = property(lambda self: self.u8(17), lambda self, v: self.u8(17, v))
    slice = property(lambda self: self.u16(18), lambda self, v: self.u16(18, v))

    def set_note(self, value):
        for at in (0, 1, 2):
            self.u8(at, value)


KINDS = {"SAMP": Slice, "BANK": Setting, "INST": Instrument, "SDES": Descriptor}


class Bank(object):

    def __init__(self):
        self.chunks = []


    def rows(self, tag):
        for found, value in self.chunks:
            if found == tag:
                return value
        return []

    def names(self, tag):
        return self.rows(tag)

    slices = property(lambda self: self.rows("SAMP"))
    instruments = property(lambda self: self.rows("INST"))
    descriptors = property(lambda self: self.rows("SDES"))
    setting = property(lambda self: self.rows("BANK")[0])
    id = property(lambda self: self.setting.id)

    def instrument_of(self, descriptor_index):
        at = 0
        for i, inst in enumerate(self.instruments):
            if descriptor_index < at + inst.count:
                return i
            at += inst.count
        return None

    def sound_for(self, instrument, note):
        at = sum(i.count for i in self.instruments[:instrument])
        for d in self.descriptors[at:at + self.instruments[instrument].count]:
            if d.note == note:
                return d
        return None


    @classmethod
    def read(cls, path):
        with open(path, "rb") as fp:
            return cls.load(fp.read(), path)

    @classmethod
    def load(cls, raw, path="a bank"):
        bank = cls()
        at = 0
        while at < len(raw):
            tag = raw[at:at + 4].decode("latin-1")
            size, = struct.unpack_from("<I", raw, at + 4)
            body = raw[at + 8:at + 8 + size]
            if tag in TABLES:
                bank.chunks.append((tag, read_table(tag, body)))
            elif tag in NAMES:
                bank.chunks.append((tag, read_names(body)))
            else:
                raise ValueError("%s: unknown chunk %r at %d" % (path, tag, at))
            at += 8 + size
        return bank

    def write(self, path):
        out = bytearray()
        for tag, value in self.chunks:
            body = write_table(value) if tag in TABLES else write_names(value)
            out += tag.encode("latin-1") + struct.pack("<I", len(body)) + body
        with open(path, "wb") as fp:
            fp.write(bytes(out))
        return len(out)


def read_table(tag, body):
    kind = KINDS.get(tag, Record)
    rows, at = [], 0
    while at < len(body):
        size, version = struct.unpack_from("<II", body, at)
        rows.append(kind(version, body[at + HEAD:at + 4 + size]))
        at += 4 + size
    return rows


def write_table(rows):
    out = bytearray()
    for row in rows:
        out += row.pack()
    return bytes(out)


def read_names(body):
    version, = struct.unpack_from("<I", body, 0)
    out, at = [], 4
    while at < len(body):
        size, = struct.unpack_from("<I", body, at)
        out.append(body[at + 4:at + 4 + size].decode("latin-1"))
        at += 4 + size
    return Names(version, out)


def write_names(names):
    out = bytearray(struct.pack("<I", names.version))
    for name in names:
        text = name.encode("latin-1")
        out += struct.pack("<I", len(text)) + text
    return bytes(out)


class Names(list):

    def __init__(self, version, items):
        list.__init__(self, items)
        self.version = version


def made(kind, tag, **fields):
    row = kind(VERSIONS[tag], kind.BLANK)
    for name, value in fields.items():
        if name == "note":
            row.set_note(value)
        else:
            setattr(row, name, value)
    return row


class Builder(object):

    def __init__(self, name, id, volume=FULL):
        self.name = name
        self.id = id
        self.volume = volume
        self.audio = bytearray()
        self.slices = []
        self.instruments = []
        self.descriptors = []
        self.owned = []

    def instrument(self, program, title, volume=FULL, pan=CENTRE):
        self.instruments.append((program, title, volume, pan))
        self.owned.append(0)

    def add(self, note, audio, rate, title, pan=CENTRE, volume=FULL):
        if not self.instruments:
            raise ValueError("a slice needs an instrument to belong to")
        if note >= 96:
            raise ValueError("note %d is one the gems use, so it cannot fire "
                             "a slice" % note)
        self.slices.append((rate, len(self.audio), title))
        self.audio += audio
        self.descriptors.append((note, len(self.slices) - 1, pan, volume))
        self.owned[-1] += 1

    def finish(self):
        bank = Bank()
        bank.chunks = [
            ("SAMP", [made(Slice, "SAMP", rate=rate, start=start)
                      for rate, start, _ in self.slices]),
            ("SANM", Names(1, [title for _, _, title in self.slices])),
            ("SAFN", Names(1, [title for _, _, title in self.slices])),
            ("BANK", [made(Setting, "BANK", id=self.id, volume=self.volume,
                           instruments=len(self.instruments))]),
            ("BKNM", Names(1, [self.name])),
            ("INST", [made(Instrument, "INST", id=program, volume=volume,
                           pan=pan, count=count)
                      for (program, _, volume, pan), count
                      in zip(self.instruments, self.owned)]),
            ("INNM", Names(1, [title for _, title, _, _ in self.instruments])),
            ("SDES", [made(Descriptor, "SDES", note=note, slice=index,
                           pan=pan, volume=volume)
                      for note, index, pan, volume in self.descriptors]),
            ("SDNM", Names(1, [self.slices[index][2]
                               for _, index, _, _ in self.descriptors])),
        ]
        return bank
