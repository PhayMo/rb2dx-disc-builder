import struct

NAMES_INDEX = 764
NAME_LEN = 64


class Glob:
    def __init__(self, data):
        first = struct.unpack_from('<I', data, 0)[0]
        n = first // 4
        offs = struct.unpack_from(f'<{n}I', data, 0)
        self.files = [bytes(data[offs[i]:offs[i + 1]]) for i in range(n - 1)]
        self.names = self._parse_names(self.files[NAMES_INDEX])

    @staticmethod
    def _parse_names(blob):
        return [blob[k:k + NAME_LEN].decode('ascii').strip() for k in range(0, len(blob), NAME_LEN)]

    def _names_blob(self):
        out = bytearray()
        for nm in self.names:
            line = nm.encode('ascii')[:NAME_LEN - 1]
            out += line + b' ' * (NAME_LEN - 1 - len(line)) + b'\n'
        return bytes(out)

    def index_of(self, name):
        return self.names.index(name)

    def add(self, name, data):
        self.files.append(bytes(data))
        self.names.append(name)
        return len(self.files) - 1

    def build(self):
        self.files[NAMES_INDEX] = self._names_blob()
        n = len(self.files) + 1
        offs = []
        pos = n * 4
        for f in self.files:
            offs.append(pos)
            pos += len(f)
        offs.append(pos)
        return struct.pack(f'<{n}I', *offs) + b''.join(self.files)
