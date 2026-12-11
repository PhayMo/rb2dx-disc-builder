import heapq
import itertools
import struct

LANG_FILES = {
    'American': 431, 'English': 642, 'French': 705, 'German': 760, 'Italian': 848, 'Spanish': 1248,
}
STRING_COUNT = 4531


class StringTable:
    def __init__(self, data, nstr=STRING_COUNT):
        self.nstr = nstr
        base = nstr * 4
        tsize = struct.unpack_from('<I', data, base)[0]
        pairs = [struct.unpack_from('<HH', data, p) for p in range(base + 4, base + tsize, 4)]
        offs = struct.unpack_from(f'<{nstr}I', data, base + tsize)
        self.strings = [self._decode(data, base + o, pairs) for o in offs]

    @staticmethod
    def _decode(d, p, pairs):
        cur = d[p]; p += 1; bit = 0
        out = bytearray()
        while True:
            n = 0x100
            while True:
                n = pairs[n - 0x100][(cur >> bit) & 1]
                bit += 1
                if bit == 8:
                    cur = d[p] if p < len(d) else 0
                    p += 1; bit = 0
                if n < 0x100:
                    break
            out.append(n)
            if len(out) % 2 == 0 and out[-1] == 0 and out[-2] == 0:
                return out[:-2].decode('utf-16-le', 'surrogatepass')

    def build(self):
        raw = [s.encode('utf-16-le', 'surrogatepass') + b'\0\0' for s in self.strings]
        freq = [0] * 256
        for r in raw:
            for b in r:
                freq[b] += 1
        codes, pairs = _build_tree(freq)
        streams = []
        for r in raw:
            acc = 0; nbits = 0; out = bytearray()
            for b in r:
                code, ln = codes[b]
                acc |= code << nbits
                nbits += ln
                while nbits >= 8:
                    out.append(acc & 0xFF); acc >>= 8; nbits -= 8
            if nbits:
                out.append(acc & 0xFF)
            streams.append(bytes(out))
        tree = bytearray(struct.pack('<I', 4 + 4 * len(pairs)))
        for a, b in pairs:
            tree += struct.pack('<HH', a, b)
        offs = []
        pos = len(tree) + 4 * self.nstr
        for s in streams:
            offs.append(pos)
            pos += len(s)
        body = bytes(tree) + struct.pack(f'<{self.nstr}I', *offs) + b''.join(streams)
        body += b'\0' * ((-len(body)) % 4)
        return b'\0' * (4 * self.nstr) + body


def _build_tree(freq):
    cnt = itertools.count()
    heap = [(f, next(cnt), ('leaf', s)) for s, f in enumerate(freq) if f]
    if len(heap) == 1:
        heap.append((0, next(cnt), ('leaf', 1 if heap[0][2][1] == 0 else 0)))
    heapq.heapify(heap)
    while len(heap) > 1:
        f1, _, a = heapq.heappop(heap)
        f2, _, b = heapq.heappop(heap)
        heapq.heappush(heap, (f1 + f2, next(cnt), ('node', a, b)))
    root = heap[0][2]
    pairs = []
    codes = {}
    queue = [(root, 0, 0)]
    ids = {}
    order = []
    q = [root]
    while q:
        nq = []
        for nd in q:
            if nd[0] == 'node':
                ids[id(nd)] = 0x100 + len(order)
                order.append(nd)
                nq += [nd[1], nd[2]]
        q = nq
    for nd in order:
        ch = []
        for c in (nd[1], nd[2]):
            ch.append(c[1] if c[0] == 'leaf' else ids[id(c)])
        pairs.append(tuple(ch))
    stack = [(root, 0, 0)]
    while stack:
        nd, code, ln = stack.pop()
        if nd[0] == 'leaf':
            codes[nd[1]] = (code, ln)
        else:
            stack.append((nd[1], code, ln + 1))
            stack.append((nd[2], code | (1 << ln), ln + 1))
    return codes, pairs
