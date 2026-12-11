import os
import struct

VERSION = 2
HEAD = struct.calcsize("<II")
ROW = "<IIIII"
ROW_SIZE = struct.calcsize(ROW)
NOT_COMPRESSED = 0

GZIP = ".gz"
GZIP_TAIL = 4

NO_FOLDER = 0xFFFFFFFF

SPARE = 200
STEP = 0x7F
RESERVED = 1


def slot_of(name, slots):
    found = 0
    for byte in name.encode("latin-1"):
        found = (found * STEP + byte) % slots
    return found


class Entry(object):

    def __init__(self, offset, path, size, inflated=NOT_COMPRESSED):
        self.offset = offset
        self.path = path
        self.size = size
        self.inflated = inflated

    @property
    def folder(self):
        return self.path.rsplit("/", 1)[0] if "/" in self.path else ""

    @property
    def name(self):
        return self.path.rsplit("/", 1)[-1]

    def __repr__(self):
        return "<%s, %d bytes at %d>" % (self.path, self.size, self.offset)


def read(path):
    with open(path, "rb") as fp:
        version, count = struct.unpack("<II", fp.read(HEAD))
        if version != VERSION:
            raise ValueError("%s is a version %d archive, not %d"
                             % (os.path.basename(path), version, VERSION))
        rows = fp.read(ROW_SIZE * count)
        size, = struct.unpack("<I", fp.read(4))
        blob = fp.read(size)
        slots, = struct.unpack("<I", fp.read(4))
        offsets = struct.unpack("<%dI" % slots, fp.read(4 * slots))

    def word(which):
        if which == NO_FOLDER:
            return ""
        start = offsets[which]
        return blob[start:blob.index(b"\0", start)].decode("latin-1")

    out = []
    for i in range(count):
        offset, name, folder, length, inflated = struct.unpack_from(
            ROW, rows, ROW_SIZE * i)
        where = word(folder)
        where = "%s/%s" % (where, word(name)) if where else word(name)
        out.append(Entry(offset, where, length, inflated))
    return out


def extract(path, into, log=None):
    say = log or (lambda line: None)
    found = read(path)
    with open(path, "rb") as fp:
        for entry in found:
            where = os.path.join(into, *entry.path.split("/"))
            os.makedirs(os.path.dirname(where), exist_ok=True)
            fp.seek(entry.offset)
            with open(where, "wb") as out:
                out.write(fp.read(entry.size))
    say("   %d files out of %s" % (len(found), os.path.basename(path)))
    return found


def _blob(files):
    at = {"": 0}
    out = bytearray(b"\0")
    for path, _ in files:
        folder = path.rsplit("/", 1)[0] if "/" in path else ""
        for word in (folder, path.rsplit("/", 1)[-1]):
            if word not in at:
                at[word] = len(out)
                out += word.encode("latin-1") + b"\0"
    return at, bytes(out)


def _table(at, slots):
    held = [0] * slots
    where = {}
    for name, start in at.items():
        found = slot_of(name, slots)
        while held[found]:
            found += 1
            if found >= slots:
                found = RESERVED
        held[found] = start
        where[name] = found
    return held, where


def unpacked_size(path):
    if not path.lower().endswith(GZIP):
        return NOT_COMPRESSED
    with open(path, "rb") as fp:
        fp.seek(-GZIP_TAIL, os.SEEK_END)
        return struct.unpack("<I", fp.read(GZIP_TAIL))[0]


def header(files):
    at, blob = _blob([(path, size) for path, size, _ in files])
    slots = len(files) * 2 + SPARE
    held, where = _table(at, slots)

    index = (HEAD + ROW_SIZE * len(files)
             + 4 + len(blob) + 4 + 4 * slots)
    rows = bytearray()
    offset = index
    for path, size, inflated in files:
        folder = path.rsplit("/", 1)[0] if "/" in path else ""
        rows += struct.pack(ROW, offset, where[path.rsplit("/", 1)[-1]],
                            where[folder] if folder else NO_FOLDER,
                            size, inflated)
        offset += size

    out = bytearray(struct.pack("<II", VERSION, len(files)))
    out += rows
    out += struct.pack("<I", len(blob))
    out += blob
    out += struct.pack("<I", slots)
    out += struct.pack("<%dI" % slots, *held)
    if len(out) != index:
        raise AssertionError("the index came out %d bytes, not %d"
                             % (len(out), index))
    return bytes(out)


def write(path, files, log=None):
    say = log or (lambda line: None)
    sized = [(where, os.path.getsize(real), unpacked_size(real))
             for real, where in files]
    with open(path, "wb") as fp:
        fp.write(header(sized))
        for real, _ in files:
            with open(real, "rb") as source:
                while True:
                    lump = source.read(1 << 20)
                    if not lump:
                        break
                    fp.write(lump)
    say("   %s: %d files, %.1f MB"
        % (os.path.basename(path), len(files),
           os.path.getsize(path) / 1048576.0))
    return path


TOP = "(.)"


def pack(folder, path, order=None, log=None):
    found = []
    for root, folders, names in os.walk(folder):
        folders.sort()
        where = os.path.relpath(root, folder).replace("\\", "/")
        where = "" if where in (".", TOP) else where
        for name in sorted(names):
            found.append((os.path.join(root, name),
                          "%s/%s" % (where, name) if where else name))
    if order:
        rank = {path: n for n, path in enumerate(order)}
        found.sort(key=lambda pair: (rank.get(pair[1], len(rank)), pair[1]))
    return write(path, found, log)
