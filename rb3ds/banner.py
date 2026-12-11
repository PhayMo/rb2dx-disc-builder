import struct

from PIL import Image, ImageDraw

from .names import BADGE_COLORS

ICON_OFF, PAL_OFF, TITLE_OFF = 0x20, 0x220, 0x240
TITLE_CHARS = 128
LANGS = ('Japanese', 'English', 'French', 'German', 'Italian', 'Spanish', 'Chinese', 'Korean')
CRC_RANGES = {1: (0x20, 0x840), 2: (0x20, 0x940), 3: (0x20, 0xA40)}


def crc16(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def _bgr555(c):
    return (c & 31) * 255 // 31, (c >> 5 & 31) * 255 // 31, (c >> 10 & 31) * 255 // 31


def read_banner(path):
    with open(path, 'rb') as f:
        f.seek(0x68)
        off = struct.unpack('<I', f.read(4))[0]
        if not off:
            return None
        f.seek(off)
        version = struct.unpack('<H', f.read(2))[0]
        f.seek(off)
        return f.read({1: 0x840, 2: 0x940, 3: 0xA40}.get(version & 0xFF, 0x840))


class Banner:
    def __init__(self, data):
        self.data = bytearray(data)
        self.version = struct.unpack_from('<H', self.data, 0)[0]
        self.n_titles = {1: 6, 2: 7, 3: 8}.get(self.version & 0xFF, 6)

    def title(self, lang=1):
        o = TITLE_OFF + lang * 0x100
        return self.data[o:o + 0x100].decode('utf-16le').split('\0')[0]

    def set_title(self, text):
        lines = text.replace('\r', '').split('\n')[:3]
        text = '\n'.join(lines)[:TITLE_CHARS - 1]
        enc = text.encode('utf-16le').ljust(0x100, b'\0')
        for i in range(self.n_titles):
            o = TITLE_OFF + i * 0x100
            self.data[o:o + 0x100] = enc

    def icon(self):
        pal = [_bgr555(struct.unpack_from('<H', self.data, PAL_OFF + 2 * i)[0]) for i in range(16)]
        img = Image.new('RGBA', (32, 32))
        px = img.load()
        for ty in range(4):
            for tx in range(4):
                base = ICON_OFF + (ty * 4 + tx) * 32
                for y in range(8):
                    for x in range(8):
                        b = self.data[base + y * 4 + x // 2]
                        idx = b >> 4 if x & 1 else b & 15
                        px[tx * 8 + x, ty * 8 + y] = pal[idx] + ((0,) if idx == 0 else (255,))
        return img

    def set_icon(self, img):
        img = fit_icon(img)
        alpha = img.getchannel('A')
        rgb = Image.new('RGB', img.size, (0, 0, 0))
        rgb.paste(img.convert('RGB'), mask=alpha)
        q = rgb.quantize(15, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        qpal = q.getpalette()[:45]
        qpx, apx = q.load(), alpha.load()
        for i in range(16):
            r, g, b = (0, 0, 0) if i == 0 else tuple(qpal[(i - 1) * 3:(i - 1) * 3 + 3] or (0, 0, 0))
            struct.pack_into('<H', self.data, PAL_OFF + 2 * i, (r >> 3) | (g >> 3) << 5 | (b >> 3) << 10)
        for ty in range(4):
            for tx in range(4):
                base = ICON_OFF + (ty * 4 + tx) * 32
                for y in range(8):
                    for x in range(0, 8, 2):
                        v = []
                        for dx in (0, 1):
                            X, Y = tx * 8 + x + dx, ty * 8 + y
                            v.append(0 if apx[X, Y] < 128 else qpx[X, Y] + 1)
                        self.data[base + y * 4 + x // 2] = v[0] | v[1] << 4

    def build(self):
        for k, (a, b) in CRC_RANGES.items():
            if k <= max(1, self.version & 0xFF) and b <= len(self.data):
                struct.pack_into('<H', self.data, 2 * k, crc16(self.data[a:b]))
        return bytes(self.data)


def fit_icon(img):
    img = img.convert('RGBA')
    if img.size != (32, 32):
        w, h = img.size
        s = min(w, h)
        img = img.crop(((w - s) // 2, (h - s) // 2, (w - s) // 2 + s, (h - s) // 2 + s))
        img = img.resize((32, 32), Image.LANCZOS)
    return img


_FONT = {
    'A': '010101111101101', 'B': '110101110101110', 'C': '011100100100011', 'D': '110101101101110',
    'E': '111100110100111', 'F': '111100110100100', 'G': '011100101101011', 'H': '101101111101101',
    'I': '111010010010111', 'J': '001001001101010', 'K': '101101110101101', 'L': '100100100100111',
    'M': '101111111101101', 'N': '110101101101101', 'O': '010101101101010', 'P': '110101110100100',
    'Q': '010101101110011', 'R': '110101110101101', 'S': '011100010001110', 'T': '111010010010010',
    'U': '101101101101111', 'V': '101101101101010', 'W': '101101111111101', 'X': '101101010101101',
    'Y': '101101010010010', 'Z': '111001010100111', '0': '111101101101111', '1': '010110010010111',
    '2': '110001010100111', '3': '110001010001110', '4': '101101111001001', '5': '111100110001110',
    '6': '011100111101111', '7': '111001010010010', '8': '111101111101111', '9': '111101111001110',
    '+': '000010111010000', '-': '000000111000000', '!': '010010010000010', ' ': '000000000000000',
    '.': '000000000000010',
}
BADGE_MAX = 7
def add_badge(img, text='CUSTOM', color=(200, 30, 30)):
    img = fit_icon(img).copy()
    text = ''.join(c for c in text.upper() if c in _FONT)[:BADGE_MAX] or 'CUSTOM'
    d = ImageDraw.Draw(img)
    d.rectangle((0, 24, 31, 31), fill=color + (255,))
    w = len(text) * 4 - 1
    x0 = (32 - w) // 2
    for i, ch in enumerate(text):
        bits = _FONT[ch]
        for k, bit in enumerate(bits):
            if bit == '1':
                img.putpixel((x0 + i * 4 + k % 3, 26 + k // 3), (255, 255, 255, 255))
    return img
