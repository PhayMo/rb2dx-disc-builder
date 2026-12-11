import numpy as np

BLOCK_BYTES = 16
BLOCK_SAMPLES = 28

PLAIN = 0
STOP = 1
TERMINATE = 7
TERMINATOR = b"\x00\x07" + b"\x77" * (BLOCK_BYTES - 2)
SILENCE = b"\0" * BLOCK_BYTES

FILTERS = np.array([[0, 0], [60, 0], [115, -52], [98, -55], [122, -60]],
                   dtype=np.int64)
MAX_SHIFT = 12
NIBBLE_MAX = 7


def decode(raw):
    out = []
    one = two = 0
    for at in range(0, len(raw) - BLOCK_BYTES + 1, BLOCK_BYTES):
        block = raw[at:at + BLOCK_BYTES]
        head, flags = block[0], block[1]
        if flags & TERMINATE == TERMINATE and block == TERMINATOR:
            break
        filt, shift = min(head >> 4, len(FILTERS) - 1), head & 0x0F
        f0, f1 = FILTERS[filt]
        for byte in block[2:]:
            for nibble in (byte & 0x0F, byte >> 4):
                value = nibble - 16 if nibble > 7 else nibble
                sample = (value << (MAX_SHIFT - shift)) + ((f0 * one + f1 * two) >> 6)
                sample = max(-32768, min(32767, sample))
                out.append(sample)
                two, one = one, sample
        if flags & STOP:
            break
    return np.array(out, np.int16)


def choose(samples):
    blocks = samples.reshape(-1, BLOCK_SAMPLES)
    before = np.zeros((len(blocks), 2), np.int64)
    flat = samples.reshape(-1)
    for i in range(1, len(blocks)):
        before[i] = flat[i * BLOCK_SAMPLES - 1], flat[i * BLOCK_SAMPLES - 2]

    one = np.concatenate([before[:, :1], blocks[:, :-1]], axis=1)
    two = np.concatenate([before[:, 1:2], before[:, :1], blocks[:, :-2]], axis=1)
    resid = blocks[None] - ((FILTERS[:, 0][:, None, None] * one[None]
                             + FILTERS[:, 1][:, None, None] * two[None]) >> 6)

    filt = (resid.astype(np.float64) ** 2).sum(axis=2).argmin(axis=0)
    peak = np.take_along_axis(np.abs(resid).max(axis=2), filt[None], axis=0)[0]

    need = np.maximum(-(-peak // NIBBLE_MAX) - 1, 0)
    bits = np.zeros_like(need)
    while need.any():
        bits += need > 0
        need >>= 1
    return filt, np.clip(MAX_SHIFT - bits, 0, MAX_SHIFT), blocks, before


def encode(samples):
    samples = np.asarray(samples, np.int64).reshape(-1)
    pad = (-len(samples)) % BLOCK_SAMPLES
    if pad:
        samples = np.concatenate([samples, np.zeros(pad, np.int64)])
    if not len(samples):
        return SILENCE + TERMINATOR

    filt, shift, blocks, before = choose(samples)
    f0, f1 = FILTERS[filt, 0], FILTERS[filt, 1]
    down = MAX_SHIFT - shift
    half = np.left_shift(1, down) >> 1

    nibbles = np.zeros(blocks.shape, np.int64)
    one, two = before[:, 0].copy(), before[:, 1].copy()
    for i in range(BLOCK_SAMPLES):
        pred = (f0 * one + f1 * two) >> 6
        code = np.clip((blocks[:, i] - pred + half) >> down,
                       -NIBBLE_MAX - 1, NIBBLE_MAX)
        recon = np.clip(pred + (code << down), -32768, 32767)
        nibbles[:, i] = code
        two, one = one, recon

    out = np.zeros((len(blocks), BLOCK_BYTES), np.uint8)
    out[:, 0] = ((filt << 4) | shift).astype(np.uint8)
    out[:, 1] = PLAIN
    out[-1, 1] = STOP
    low = nibbles[:, 0::2] & 0xF
    high = nibbles[:, 1::2] & 0xF
    out[:, 2:] = ((high << 4) | low).astype(np.uint8)
    return SILENCE + out.tobytes() + TERMINATOR


def length(sample_count):
    blocks = -(-sample_count // BLOCK_SAMPLES)
    return (blocks + 2) * BLOCK_BYTES
