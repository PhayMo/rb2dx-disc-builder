import struct

_FMT = {0: '>B', 1: '>b', 2: '>H', 3: '>h', 4: '>I', 5: '>i', 6: '>Q', 7: '>q', 8: '>f'}
ZERO, CONST, PERROW = 0x10, 0x30, 0x50
STR, DATA = 0xA, 0xB


class UtfTable:
    def __init__(self, name, columns, rows):
        self.name = name
        self.columns = columns
        self.rows = rows

    @classmethod
    def parse(cls, data, off=0):
        assert data[off:off + 4] == b'@UTF', data[off:off + 4]
        size, _ver, rows_off, str_off, data_off, name_off, ncols, row_len, nrows = \
            struct.unpack_from('>IHHIIIHHI', data, off + 4)
        base = off + 8
        strings = bytes(data[base + str_off:base + data_off])
        dbase = base + data_off

        def s(o):
            return strings[o:strings.index(b'\0', o)].decode('utf-8')

        def val(p, typ):
            if typ in _FMT:
                v = struct.unpack_from(_FMT[typ], data, p)[0]
                return v, p + struct.calcsize(_FMT[typ])
            if typ == STR:
                return s(struct.unpack_from('>I', data, p)[0]), p + 4
            if typ == DATA:
                o, n = struct.unpack_from('>II', data, p)
                return bytes(data[dbase + o:dbase + o + n]), p + 8
            raise ValueError(typ)

        p = off + 32
        cols = []
        for _ in range(ncols):
            flags = data[p]
            nm = s(struct.unpack_from('>I', data, p + 1)[0])
            p += 5
            const = None
            if flags & 0xF0 == CONST:
                const, p = val(p, flags & 0x0F)
            cols.append((nm, flags & 0xF0, flags & 0x0F, const))
        rows = []
        for r in range(nrows):
            p = base + rows_off + r * row_len
            row = {}
            for nm, storage, typ, const in cols:
                if storage == PERROW:
                    row[nm], p = val(p, typ)
                elif storage == CONST:
                    row[nm] = const
                else:
                    row[nm] = None
            rows.append(row)
        return cls(s(name_off), cols, rows)

    def build(self):
        pool = bytearray(b'<NULL>\0')
        pool_idx = {'<NULL>': 0}

        def sid(text):
            if text not in pool_idx or text in [c[0] for c in self.columns] and False:
                pool_idx[text] = len(pool)
                pool.extend(text.encode('utf-8') + b'\0')
            return pool_idx[text]

        name_off = len(pool); pool.extend(self.name.encode() + b'\0')
        col_name_offs = []
        for c in self.columns:
            col_name_offs.append(len(pool)); pool.extend(c[0].encode() + b'\0')
        blobs = bytearray()

        def enc(typ, v):
            if typ in _FMT:
                return struct.pack(_FMT[typ], v)
            if typ == STR:
                if v not in pool_idx:
                    pool_idx[v] = len(pool)
                    pool.extend(v.encode('utf-8') + b'\0')
                return struct.pack('>I', pool_idx[v])
            if typ == DATA:
                o = len(blobs)
                blobs.extend(v)
                return struct.pack('>II', o, len(v))
            raise ValueError(typ)

        schema = bytearray()
        for (nm, storage, typ, const), noff in zip(self.columns, col_name_offs):
            schema.append(storage | typ)
            schema += struct.pack('>I', noff)
            if storage == CONST:
                schema += enc(typ, const)
        rowdata = bytearray()
        row_len = 0
        for row in self.rows:
            start = len(rowdata)
            for nm, storage, typ, const in self.columns:
                if storage == PERROW:
                    rowdata += enc(typ, row[nm])
            row_len = len(rowdata) - start
        rows_off = 24 + len(schema)
        str_off = rows_off + len(rowdata)
        data_off = str_off + len(pool)
        if blobs:
            pad = (-data_off) % 8
            pool.extend(b'\0' * pad)
            data_off += pad
        total = data_off + len(blobs)
        pad = (-total) % 8
        if not blobs:
            pool.extend(b'\0' * pad)
            data_off += pad
        else:
            blobs.extend(b'\0' * pad)
        total = data_off + len(blobs)
        hdr = b'@UTF' + struct.pack('>IHHIIIHHI', total, 0, rows_off, str_off, data_off, name_off,
                                     len(self.columns), row_len, len(self.rows))
        return hdr + bytes(schema) + bytes(rowdata) + bytes(pool) + bytes(blobs)


class Cpk:

    def __init__(self, data):
        data = memoryview(data)
        assert bytes(data[:4]) == b'CPK '
        self.header = UtfTable.parse(data, 16)
        h = self.header.rows[0]
        hdr_len = 16 + struct.unpack_from('<Q', data, 8)[0]
        self.hdr_trailer = bytes(data[hdr_len:hdr_len + 16])
        io = h['ItocOffset']
        assert bytes(data[io:io + 4]) == b'ITOC'
        self.itoc = UtfTable.parse(data, io + 16)
        self.itoc_sub = {}
        entries = {}
        for key in ('DataL', 'DataH'):
            blob = self.itoc.rows[0][key]
            if blob:
                t = UtfTable.parse(blob, 0)
                self.itoc_sub[key] = t
                for r in t.rows:
                    entries[r['ID']] = r
        self.align = h['Align']
        self.content_offset = h['ContentOffset']
        off = self.content_offset
        self.files = []
        assert sorted(entries) == list(range(len(entries)))
        for i in range(len(entries)):
            sz = entries[i]['FileSize']
            assert entries[i]['ExtractSize'] == sz, 'compressed CPK entries not supported'
            self.files.append(bytes(data[off:off + sz]))
            off = (off + sz + self.align - 1) // self.align * self.align

    @classmethod
    def load(cls, path):
        with open(path, 'rb') as f:
            return cls(f.read())

    def build(self):
        small = [(i, f) for i, f in enumerate(self.files) if len(f) < 0x10000]
        large = [(i, f) for i, f in enumerate(self.files) if len(f) >= 0x10000]
        L = self.itoc_sub['DataL']
        H = self.itoc_sub['DataH']
        L.rows = [{'ID': i, 'FileSize': len(f), 'ExtractSize': len(f)} for i, f in small]
        H.rows = [{'ID': i, 'FileSize': len(f), 'ExtractSize': len(f)} for i, f in large]
        it = self.itoc.rows[0]
        it['DataL'] = L.build()
        it['DataH'] = H.build()
        if 'FilesL' in it and it['FilesL'] is not None:
            it['FilesL'] = len(small)
        if 'FilesH' in it and it['FilesH'] is not None:
            it['FilesH'] = len(large)
        itoc_utf = self.itoc.build()
        itoc_off = self.header.rows[0]['ItocOffset']
        itoc_end = itoc_off + 16 + len(itoc_utf)
        content_off = max(self.content_offset, (itoc_end + 0x30 + self.align - 1) // self.align * self.align)
        body = bytearray()
        for f in self.files:
            body += f
            body += b'\0' * ((-len(body)) % self.align)
        if self.files:
            last_pad = (-len(self.files[-1])) % self.align
            body = body[:len(body) - last_pad] if last_pad else body
        h = self.header.rows[0]
        h['ContentOffset'] = content_off
        h['ContentSize'] = len(body) + (content_off - content_off)
        h['ItocSize'] = 16 + len(itoc_utf)
        data_size = sum(len(f) for f in self.files)
        h['EnabledPackedSize'] = data_size
        h['EnabledDataSize'] = data_size
        h['Files'] = len(self.files)
        h['ContentSize'] = self._content_size(len(body))
        hdr_utf = self.header.build()
        out = bytearray()
        out += b'CPK ' + struct.pack('<IQ', 0xFF, len(hdr_utf)) + hdr_utf
        out += self.hdr_trailer
        out += b'\0' * (itoc_off - 6 - len(out)) + b'(c)CRI'
        out += b'ITOC' + struct.pack('<IQ', 0xFF, len(itoc_utf)) + itoc_utf
        out += b'\0' * (content_off - len(out))
        out += body
        return bytes(out)

    def _content_size(self, body_len):
        return (body_len + self.align - 1) // self.align * self.align
