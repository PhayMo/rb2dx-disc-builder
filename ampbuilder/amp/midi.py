import struct

META = 0xFF
NOTE_ON = 0x90
NOTE_OFF = 0x80
CONTROL = 0xB0
PROGRAM = 0xC0
BANK_SELECT = 0
TEMPO = 0x51
TRACK_NAME = 0x03
TEXT = 0x01


def read_varlen(data, at):
    value = 0
    while True:
        byte = data[at]
        at += 1
        value = (value << 7) | (byte & 0x7F)
        if not byte & 0x80:
            return value, at


def write_varlen(value):
    out = bytearray([value & 0x7F])
    value >>= 7
    while value:
        out.insert(0, 0x80 | (value & 0x7F))
        value >>= 7
    return bytes(out)


def read_track(body):
    events, at, tick, status = [], 0, 0, 0
    while at < len(body):
        delta, at = read_varlen(body, at)
        if at >= len(body):
            break
        tick += delta
        if body[at] & 0x80:
            status = body[at]
            at += 1
        if status == META:
            size, end = read_varlen(body, at + 1)
            events.append((tick, bytes(body[at - 1:end + size])))
            at = end + size
            status = 0
        elif status in (0xF0, 0xF7):
            size, end = read_varlen(body, at)
            events.append((tick, bytes([status]) + body[at:end + size]))
            at = end + size
            status = 0
        else:
            need = 1 if status & 0xF0 in (PROGRAM, 0xD0) else 2
            events.append((tick, bytes([status]) + body[at:at + need]))
            at += need
    return events


def write_track(events):
    out = bytearray()
    tick = 0
    for at, event in events:
        out += write_varlen(at - tick) + bytes(event)
        tick = at
    if not events or events[-1][1][:3] != b"\xff\x2f\x00":
        out += write_varlen(0) + b"\xff\x2f\x00"
    return bytes(out)


class Chart(object):

    def __init__(self, division=480, tracks=None):
        self.division = division
        self.tracks = tracks if tracks is not None else []

    @classmethod
    def read(cls, path):
        with open(path, "rb") as fp:
            return cls.load(fp.read())

    @classmethod
    def load(cls, raw):
        size, = struct.unpack_from(">I", raw, 4)
        _, _, division = struct.unpack_from(">HHH", raw, 8)
        at = 8 + size
        tracks = []
        while at < len(raw) - 8 and raw[at:at + 4] == b"MTrk":
            length, = struct.unpack_from(">I", raw, at + 4)
            tracks.append(read_track(raw[at + 8:at + 8 + length]))
            at += 8 + length
        return cls(division, tracks)

    def write(self, path):
        bodies = [write_track(events) for events in self.tracks]
        out = bytearray(b"MThd" + struct.pack(">IHHH", 6, 1, len(bodies),
                                              self.division))
        for body in bodies:
            out += b"MTrk" + struct.pack(">I", len(body)) + body
        with open(path, "wb") as fp:
            fp.write(bytes(out))
        return len(out)

    def named(self, name):
        for events in self.tracks:
            if track_name(events) == name:
                return events
        return None


def track_name(events):
    for _, event in events:
        if event[0] == META and event[1] == TRACK_NAME:
            size, at = read_varlen(event, 2)
            return event[at:at + size].decode("latin-1")
    return ""


def meta_text(event):
    if event[0] != META or event[1] not in (TEXT, TRACK_NAME, 0x05, 0x06, 0x07):
        return None
    size, at = read_varlen(event, 2)
    return event[at:at + size].decode("latin-1")


def notes(events):
    out = []
    for at, event in events:
        if event[0] & 0xF0 == NOTE_ON and len(event) > 2 and event[2]:
            out.append((at, event[0] & 0x0F, event[1], event[2]))
    return out


def name_event(name):
    text = name.encode("latin-1")
    return bytes([META, TRACK_NAME]) + write_varlen(len(text)) + text


def text_event(words):
    text = words.encode("latin-1")
    return bytes([META, TEXT]) + write_varlen(len(text)) + text


def tempo_event(bpm):
    micros = int(round(60000000.0 / bpm))
    return bytes([META, TEMPO, 3]) + struct.pack(">I", micros)[1:]


def note_on(channel, pitch, velocity=127):
    return bytes([NOTE_ON | channel, pitch, velocity])


def note_off(channel, pitch):
    return bytes([NOTE_OFF | channel, pitch, 0])


def bank_select(channel, bank):
    return bytes([CONTROL | channel, BANK_SELECT, bank])


def program(channel, number):
    return bytes([PROGRAM | channel, number])
