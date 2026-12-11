import struct
import zlib

UNCOMPRESSED = 0xCABEDEAF
DEFLATED = 0xCBBEDEAF
GZIPPED = 0xCCBEDEAF
BLOCKED = 0xCDBEDEAF
MARKER = bytes.fromhex("addeadde")


def _blocks(data):
    magic, start, count, _biggest = struct.unpack_from("<4I", data, 0)
    if magic == UNCOMPRESSED:
        return data[start:], [len(data) - start]
    sizes = struct.unpack_from("<%dI" % count, data, 16)
    out = bytearray()
    grew = []
    at = start
    for size in sizes:
        block = data[at:at + size]
        at += size
        if magic == BLOCKED:
            block = block[4:]
        try:
            block = zlib.decompress(block, -15 if magic != GZIPPED else 47)
        except zlib.error:
            pass
        out += block
        grew.append(len(block))
    return bytes(out), grew


def _string(raw, at):
    size, = struct.unpack_from("<I", raw, at)
    at += 4
    return raw[at:at + size].decode("latin-1"), at + size


class Dir(object):

    def __init__(self, raw, at=0):
        self.raw = raw
        self.at = at
        self.version, = struct.unpack_from("<I", raw, at)
        self.kind, spot = _string(raw, at + 4)
        self.name, spot = _string(raw, spot)
        self.counts_at = spot
        self.counts = struct.unpack_from("<2I", raw, spot)
        self.total_at = spot + 8
        total, = struct.unpack_from("<I", raw, self.total_at)
        spot = self.total_at + 4

        if not 1 <= total <= 8192:
            raise ValueError("%d objects is not a directory" % total)
        self.entries = []
        self.after = {}
        for _ in range(total):
            kind, spot = _string(raw, spot)
            name, spot = _string(raw, spot)
            for text in (kind, name):
                if not text or not all(32 <= ord(c) < 127 for c in text):
                    raise ValueError("%r is not the name of an object" % text)
            self.entries.append((kind, name))
            self.after[name] = spot
        self.table_end = spot

        self.bodies = {}
        spot = raw.find(MARKER, spot) + len(MARKER)
        for _kind, name in self.entries:
            end = raw.find(MARKER, spot)
            if end < 0:
                break
            self.bodies[name] = (spot, end + len(MARKER))
            spot = end + len(MARKER)
        self.added = []

    def holds(self, name):
        return name in self.bodies

    def body(self, name):
        start, end = self.bodies[name]
        return self.raw[start:end - len(MARKER)]

    def insert(self, after, kind, name, body):
        self.added.append((after, kind, name, body))

    def changes(self):
        names = 0
        pairs = {}
        bodies = {}
        for after, kind, name, body in self.added:
            names += len(kind) + len(name) + 2
            pairs.setdefault(self.after[after], bytearray())
            pairs[self.after[after]] += (
                struct.pack("<I", len(kind)) + kind.encode("latin-1")
                + struct.pack("<I", len(name)) + name.encode("latin-1"))
            bodies.setdefault(self.bodies[after][1], bytearray())
            bodies[self.bodies[after][1]] += body + MARKER
        pokes = [(self.counts_at,
                  struct.pack("<2I", self.counts[0] + 2 * len(self.added),
                              self.counts[1] + names)),
                 (self.total_at,
                  struct.pack("<I", len(self.entries) + len(self.added)))]
        splices = [(at, bytes(text))
                   for at, text in list(pairs.items()) + list(bodies.items())]
        return pokes, splices


def dirs(raw, kind):
    tag = struct.pack("<I", len(kind)) + kind.encode("latin-1")
    out = []
    at = raw.find(tag)
    while at >= 0:
        if at >= 4 and struct.unpack_from("<I", raw, at - 4)[0] == 25:
            try:
                out.append(Dir(raw, at - 4))
            except (struct.error, UnicodeDecodeError, ValueError):
                pass
        at = raw.find(tag, at + 1)
    return out


def repack(raw, splits, pokes=(), splices=()):
    out = bytearray(raw)
    for at, over in pokes:
        out[at:at + len(over)] = over

    sizes = list(splits)
    for at, added in sorted(splices, key=lambda s: -s[0]):
        out[at:at] = added
        edge = 0
        for i, size in enumerate(sizes):
            edge += size
            if at < edge or i == len(sizes) - 1:
                sizes[i] += len(added)
                break

    if sum(sizes) != len(out):
        raise ValueError("the scene does not fit the blocks it came in")
    body = bytearray()
    packed = []
    at = 0
    for size in sizes:
        fit = zlib.compressobj(9, zlib.DEFLATED, -15)
        block = fit.compress(bytes(out[at:at + size])) + fit.flush()
        packed.append(len(block))
        body += block
        at += size
    head = struct.pack("<4I", DEFLATED, 2064, len(sizes), max(sizes))
    head += struct.pack("<%dI" % len(packed), *packed)
    return head + b"\x00" * (2064 - len(head)) + bytes(body)


def inflate(path):
    with open(path, "rb") as fp:
        return _blocks(fp.read())


class Scene(object):

    def __init__(self, data):
        self.raw, self.splits = _blocks(data)
        at = 0
        self.version, = struct.unpack_from("<I", self.raw, at)
        at += 4
        self.kind, at = self._string(at)
        self.name, at = self._string(at)
        self.counts = struct.unpack_from("<2I", self.raw, at)
        at += 8
        total, = struct.unpack_from("<I", self.raw, at)
        at += 4
        self.entries = []
        for _ in range(total):
            kind, at = self._string(at)
            name, at = self._string(at)
            self.entries.append([kind, name, b""])
        self.body, at = self._body(at)
        for entry in self.entries:
            entry[2], at = self._body(at)
        self.tail = self.raw[at:]

    def _string(self, at):
        size, = struct.unpack_from("<I", self.raw, at)
        at += 4
        return self.raw[at:at + size].decode("latin-1"), at + size

    def _body(self, at):
        end = self.raw.find(MARKER, at)
        if end < 0:
            raise ValueError("an object body at %d never ends" % at)
        return self.raw[at:end], end + len(MARKER)

    def find(self, name):
        for entry in self.entries:
            if entry[1] == name:
                return entry
        return None

    def add(self, after, kind, name, body):
        for at, entry in enumerate(self.entries):
            if entry[1] == after:
                self.entries.insert(at + 1, [kind, name, body])
                self.counts = (self.counts[0] + 2,
                               self.counts[1] + len(kind) + len(name) + 2)
                return
        raise ValueError("%s is not in this scene" % after)

    def build(self):
        out = bytearray(struct.pack("<I", self.version))
        for text in (self.kind, self.name):
            out += struct.pack("<I", len(text)) + text.encode("latin-1")
        out += struct.pack("<2I", *self.counts)
        out += struct.pack("<I", len(self.entries))
        for kind, name, _body in self.entries:
            for text in (kind, name):
                out += struct.pack("<I", len(text)) + text.encode("latin-1")
        out += self.body + MARKER
        for _kind, _name, body in self.entries:
            out += body + MARKER
        return bytes(out) + self.tail

    def pack(self):
        inside = self.build()
        sizes = list(self.splits)
        sizes[0] += len(inside) - len(self.raw)
        if sizes[0] < 1 or sum(sizes) != len(inside):
            raise ValueError("the scene does not fit the blocks it came in")
        out = bytearray()
        at = 0
        packed = []
        for size in sizes:
            fit = zlib.compressobj(9, zlib.DEFLATED, -15)
            block = fit.compress(inside[at:at + size]) + fit.flush()
            packed.append(len(block))
            out += block
            at += size
        head = struct.pack("<4I", DEFLATED, 2064, len(sizes), max(sizes))
        head += struct.pack("<%dI" % len(packed), *packed)
        return head + b"\x00" * (2064 - len(head)) + bytes(out)


def read(path):
    with open(path, "rb") as fp:
        return Scene(fp.read())
