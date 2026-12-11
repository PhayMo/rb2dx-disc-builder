import collections
import struct


class _Bits:
    def __init__(self, data, pos):
        self.data, self.pos = data, pos
        self.cur = 0
        self.left = 0

    def read(self, n):
        v = 0
        for _ in range(n):
            if self.left == 0:
                self.cur = struct.unpack_from('<I', self.data, self.pos)[0]
                self.pos += 4
                self.left = 32
            v = (v << 1) | ((self.cur >> 31) & 1)
            self.cur = (self.cur << 1) & 0xFFFFFFFF
            self.left -= 1
        return v


def _gamma_after_ones(br, n):
    while n < 7 and br.read(1):
        n += 1
    return (1 << n) | br.read(n)


def decompress(data):
    if data[0] != 0x60:
        raise ValueError('not a 2lz file')
    size = struct.unpack_from('<I', data, 0)[0] >> 8
    tlen, esc, xbits, pbits = data[4:8]
    table = data[8:8 + tlen]
    br = _Bits(data, 8 + tlen)
    lbits = 8 - pbits
    out = bytearray()

    def copy(dist, length):
        src = len(out) - dist
        for _ in range(length):
            out.append(out[src])
            src += 1

    while True:
        p = br.read(pbits) if pbits else 0
        if p != esc:
            out.append((p << lbits) | br.read(lbits))
            continue
        if br.read(1):
            length = _gamma_after_ones(br, 1) + 1
            h = _gamma_after_ones(br, 0)
            if h == 0xFF:
                break
            off = h - 1
            if xbits:
                off = (off << xbits) | br.read(xbits)
            off = (off << 8) | br.read(8)
            copy(off + 1, length)
            continue
        if br.read(1) == 0:
            d = br.read(8)
            copy(d + 1, 2)
            continue
        if br.read(1) == 0:
            new_esc = br.read(pbits) if pbits else 0
            out.append((esc << lbits) | br.read(lbits))
            esc = new_esc
            continue
        v = _gamma_after_ones(br, 0)
        if v >= 0x80:
            v = (((v - 0x80) << 1) | br.read(1)) | ((_gamma_after_ones(br, 0) - 1) << 8)
        b = _gamma_after_ones(br, 0)
        byte = table[b - 1] if b < 0x20 else (((b - 0x20) << 3) | br.read(3))
        out += bytes([byte & 0xFF]) * (v + 1)
    if len(out) != size:
        raise ValueError(f'2lz size mismatch ({len(out)} != {size})')
    return bytes(out)


class _Writer:
    def __init__(self):
        self.bits = []

    def put(self, v, n):
        for i in range(n - 1, -1, -1):
            self.bits.append((v >> i) & 1)

    def gamma(self, v):
        assert 1 <= v <= 255, v
        n = v.bit_length() - 1
        self.put((1 << n) - 1, n)
        if n < 7:
            self.put(0, 1)
        self.put(v & ((1 << n) - 1), n)

    @staticmethod
    def gamma_len(v):
        n = v.bit_length() - 1
        return 2 * n + (1 if n < 7 else 0)

    def data(self):
        b = self.bits + [0] * (-len(self.bits) % 32)
        out = bytearray()
        for i in range(0, len(b), 32):
            w = 0
            for x in b[i:i + 32]:
                w = (w << 1) | x
            out += struct.pack('<I', w)
        return bytes(out)


def compress(raw, pbits=None):
    if pbits is None:
        return min((_compress(raw, p) for p in (1, 2, 3)), key=len)
    return _compress(raw, pbits)


def _compress(raw, pbits):
    raw = bytes(raw)
    n = len(raw)
    lbits = 8 - pbits
    tops = collections.Counter(b >> lbits for b in raw)
    esc = min(range(1 << pbits), key=lambda p: tops[p])
    runs = collections.Counter()
    i = 0
    while i < n:
        j = i
        while j < n and raw[j] == raw[i]:
            j += 1
        if j - i >= 2:
            runs[raw[i]] += 1
        i = j
    table = [b for b, _ in runs.most_common(31)]
    tindex = {b: k for k, b in enumerate(table)}
    table += [0] * (-len(table) % 4)
    if not table:
        table = [0, 0, 0, 0]
    w = _Writer()

    def lit_cost(b):
        return pbits + (3 + pbits if (b >> lbits) == esc else 0) + lbits

    def put_lit(b):
        if (b >> lbits) == esc:
            w.put(esc, pbits)
            w.put(0b010, 3)
            w.put(esc, pbits)
        else:
            w.put(b >> lbits, pbits)
        w.put(b & ((1 << lbits) - 1), lbits)

    def byte_code_len(b):
        return _Writer.gamma_len(tindex[b] + 1) if b in tindex else _Writer.gamma_len(0x20 + (b >> 3)) + 3

    pos_by_key = collections.defaultdict(list)
    i = 0
    while i < n:
        b = raw[i]
        j = i
        while j < n and raw[j] == b and j - i < 128:
            j += 1
        run = j - i
        best = (0, 0, 0)
        if run >= 2:
            cost = pbits + 3 + _Writer.gamma_len(run - 1) + byte_code_len(b)
            lits = sum(lit_cost(raw[k]) for k in range(i, j))
            best = (lits - cost, run, 0)
        if i + 3 <= n:
            for p in reversed(pos_by_key.get(raw[i:i + 3], [])[-64:]):
                d = i - p
                if d < 3:
                    continue
                L = 0
                while i + L < n and L < 128 and raw[p + L] == raw[i + L] and p + L < i - 1:
                    L += 1
                if L < 3:
                    continue
                off = d - 1
                cost = pbits + _Writer.gamma_len(L - 1) + _Writer.gamma_len((off >> 8) + 1) + 8
                lits = sum(lit_cost(raw[k]) for k in range(i, i + L))
                if lits - cost > best[0]:
                    best = (lits - cost, L, d)
        if best[0] <= 0 and i + 2 <= n:
            for d in range(3, min(256, i) + 1):
                if raw[i - d:i - d + 2] == raw[i:i + 2]:
                    if lit_cost(raw[i]) + lit_cost(raw[i + 1]) - (pbits + 2 + 8) > 0:
                        best = (1, 2, d)
                    break
        saving, L, d = best
        if saving > 0 and L == run and d == 0:
            w.put(esc, pbits)
            w.put(0b011, 3)
            w.gamma(run - 1)
            if b in tindex:
                w.gamma(tindex[b] + 1)
            else:
                w.gamma(0x20 + (b >> 3))
                w.put(b & 7, 3)
            step = run
        elif saving > 0 and L == 2 and d <= 256:
            w.put(esc, pbits)
            w.put(0b00, 2)
            w.put(d - 1, 8)
            step = 2
        elif saving > 0:
            off = d - 1
            w.put(esc, pbits)
            w.gamma(L - 1)
            w.gamma((off >> 8) + 1)
            w.put(off & 0xFF, 8)
            step = L
        else:
            put_lit(b)
            step = 1
        for k in range(i, min(i + step, n - 2)):
            pos_by_key[raw[k:k + 3]].append(k)
        i += step
    w.put(esc, pbits)
    w.gamma(2)
    w.gamma(0xFF)
    head = struct.pack('<IBBBB', 0x60 | (n << 8), len(table), esc, 0, pbits)
    return head + bytes(table) + w.data()
