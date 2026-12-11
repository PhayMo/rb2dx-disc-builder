import io
import os
import struct

from . import lz2

GAFTX_HEAD = {
    'small': bytes.fromhex('4000400040004000010001000000040000100000000200004c00000000010000380000004c02000000100000'
                           '0010000000000000000000000100000000000000000000004000400003000300'),
    'large': bytes.fromhex('6000600060006000010001000000040000240000000200007c00000000010000380000007c02000000240000'
                           '0024000000000000000000000400000000000000000000004000400003000300001000000000400040002000'
                           '030002000018000040000000200040000200030000200000400040002000200002000200'),
}
DAT = {
    'small': bytes.fromhex('4040000000000000000001000200000002000100000040400000000000000030'),
    'large': bytes.fromhex('606000000000000000000100020000000200040000006060000000000000002020000070000008b020000830'),
}
SIZE = {'small': 64, 'large': 96}
TRANSPARENT = 0x7C1F

COVER_NAMES = ('album', 'cover', 'folder', 'front', 'albumart', 'album_art', 'art')
IMAGE_EXT = ('.png', '.jpg', '.jpeg', '.bmp', '.gif', '.webp')


def find_cover(folder):
    try:
        files = os.listdir(folder)
    except OSError:
        return None
    imgs = [f for f in files if f.lower().endswith(IMAGE_EXT)]
    for name in COVER_NAMES:
        for f in imgs:
            if os.path.splitext(f)[0].lower() == name:
                return os.path.join(folder, f)
    for f in imgs:
        low = f.lower()
        if 'album' in low or 'cover' in low:
            return os.path.join(folder, f)
    return None


def _rgb565(c):
    r, g, b = (c >> 11) & 31, (c >> 5) & 63, c & 31
    return (r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2)


def _dxt_block_colors(c0, c1, dxt1):
    a, b = _rgb565(c0), _rgb565(c1)
    if c0 > c1 or not dxt1:
        return [a, b, tuple((2 * x + y) // 3 for x, y in zip(a, b)), tuple((x + 2 * y) // 3 for x, y in zip(a, b))]
    return [a, b, tuple((x + y) // 2 for x, y in zip(a, b)), (0, 0, 0)]


def decode_png_xbox(data):
    from PIL import Image
    bpp = data[1]
    w, h = struct.unpack_from('<HH', data, 7)
    if not (8 <= w <= 2048 and 8 <= h <= 2048) or bpp not in (4, 8):
        raise ValueError('unsupported png_xbox texture')
    body = bytearray(data[32:])
    body = body[:len(body) & ~1]
    body[0::2], body[1::2] = body[1::2], body[0::2]
    block = 8 if bpp == 4 else 16
    img = Image.new('RGB', (w, h))
    px = img.load()
    off = 0
    for by in range(0, h, 4):
        for bx in range(0, w, 4):
            if bpp == 8:
                off += 8
            c0, c1, bits = struct.unpack_from('<HHI', body, off)
            off += 8
            cols = _dxt_block_colors(c0, c1, bpp == 4)
            for i in range(16):
                x, y = bx + (i & 3), by + (i >> 2)
                if x < w and y < h:
                    px[x, y] = cols[(bits >> (2 * i)) & 3]
    return img


def con_cover(con_song):
    base = con_song.base
    folder, name = base.rsplit('/', 1)
    for p in (f'{folder}/gen/{name}_keep.png_xbox', f'{folder}/gen/{con_song.shortname}_keep.png_xbox'):
        try:
            if con_song.source.exists(p):
                return decode_png_xbox(con_song.source.read(p))
        except Exception:
            pass
    return None


def _quantize(img, size):
    from PIL import Image
    img = img.convert('RGB')
    w, h = img.size
    s = min(w, h)
    img = img.crop(((w - s) // 2, (h - s) // 2, (w - s) // 2 + s, (h - s) // 2 + s))
    img = img.resize((size, size), Image.LANCZOS)
    q = img.quantize(colors=255, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.FLOYDSTEINBERG)
    pal = q.getpalette()[:255 * 3]
    idx = list(q.get_flattened_data() if hasattr(q, "get_flattened_data") else q.getdata())
    counts = [0] * 256
    for i in idx:
        counts[i] += 1
    order = sorted(range(255), key=lambda i: counts[i])
    remap = {old: new + 1 for new, old in enumerate(order)}
    pixels = [remap.get(i, 1) for i in idx]
    colors = [TRANSPARENT] + [0] * 255
    for old, new in remap.items():
        r, g, b = pal[3 * old:3 * old + 3] if 3 * old + 3 <= len(pal) else (0, 0, 0)
        c = (r >> 3) | ((g >> 3) << 5) | ((b >> 3) << 10)
        colors[new] = c if c != TRANSPARENT else c ^ 1
    return [pixels[y * size:(y + 1) * size] for y in range(size)], struct.pack('<256H', *colors)


def _tiles(img, x0, y0, w, h):
    out = bytearray()
    for ty in range(h // 8):
        for tx in range(w // 8):
            for y in range(8):
                out += bytes(img[y0 + ty * 8 + y][x0 + tx * 8:x0 + tx * 8 + 8])
    return bytes(out)


def build_art(image):
    from PIL import Image
    if isinstance(image, (str, bytes, os.PathLike)) and not isinstance(image, bytes):
        image = Image.open(image)
    elif isinstance(image, bytes):
        image = Image.open(io.BytesIO(image))
    out = {}
    for kind, size in SIZE.items():
        img, pal = _quantize(image, size)
        if kind == 'small':
            linear = b''.join(bytes(r) for r in img)
            tiles = _tiles(img, 0, 0, 64, 64)
        else:
            linear = b''.join(bytes(r[:64]) for r in img) + b''.join(bytes(r[64:]) for r in img)
            tiles = _tiles(img, 0, 0, 32, 32) + _tiles(img, 32, 0, 64, 32) + \
                _tiles(img, 0, 32, 32, 64) + _tiles(img, 32, 32, 64, 64)
        out[kind + '_gaftx'] = GAFTX_HEAD[kind] + pal + linear
        out[kind + '_2lz'] = lz2.compress(tiles)
        out[kind + '_dat'] = DAT[kind]
        out[kind + '_pal'] = pal
    return out


def preview(art, kind='large'):
    from PIL import Image
    d = art[kind + '_gaftx']
    size = SIZE[kind]
    head = len(GAFTX_HEAD[kind])
    pal = struct.unpack_from('<256H', d, head)
    rgb = [((c & 31) << 3, ((c >> 5) & 31) << 3, ((c >> 10) & 31) << 3) for c in pal]
    px = d[head + 512:]
    img = Image.new('RGB', (size, size))
    if kind == 'small':
        img.putdata([rgb[p] for p in px[:size * size]])
    else:
        data = []
        for y in range(96):
            data += [rgb[p] for p in px[y * 64:(y + 1) * 64]] + [rgb[p] for p in px[6144 + y * 32:6144 + (y + 1) * 32]]
        img.putdata(data)
    return img
