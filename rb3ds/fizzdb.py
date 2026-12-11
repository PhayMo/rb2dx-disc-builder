import struct

HEADERS_INDEX = 713
RECORDS_INDEX = 714


class Table:
    def __init__(self, type_code, records, idx_type, index):
        self.type_code = type_code
        self.records = records
        self.idx_type = idx_type
        self.index = index

    @property
    def record_size(self):
        return (self.type_code >> 6) * 4

    def get(self, i, field):
        return struct.unpack_from('<I', self.records[i], field * 4)[0]

    def set(self, i, field, value):
        struct.pack_into('<I', self.records[i], field * 4, value & 0xFFFFFFFF)

    def find(self, key_hash):
        for h, i in self.index:
            if h == key_hash:
                return i
        return None

    def append(self, record):
        assert len(record) == self.record_size
        self.records.append(bytearray(record))
        h = struct.unpack_from('<I', record, 0)[0]
        self.index.append((h, len(self.records) - 1))
        self.index.sort(key=lambda x: x[0])
        return len(self.records) - 1


class FizzDb:
    def __init__(self, headers, records):
        self.tables = []
        for k in range(len(headers) // 16):
            t, c, o, t2, c2, o2 = struct.unpack_from('<HHIHHI', headers, k * 16)
            rs = (t >> 6) * 4
            recs = [bytearray(records[o + i * rs:o + (i + 1) * rs]) for i in range(c)]
            idx = [struct.unpack_from('<II', records, o2 + 8 * i) for i in range(c2)]
            self.tables.append(Table(t, recs, t2, idx))
        self._orig_sorted = all(
            [h for h, _ in tb.index] == sorted(h for h, _ in tb.index) for tb in self.tables)

    def build(self):
        hdr = bytearray()
        rec = bytearray()
        for tb in self.tables:
            o = len(rec)
            for r in tb.records:
                rec += r
            o2 = len(rec)
            for h, i in tb.index:
                rec += struct.pack('<II', h, i)
            hdr += struct.pack('<HHIHHI', tb.type_code, len(tb.records), o, tb.idx_type, len(tb.index), o2)
        return bytes(hdr), bytes(rec)
