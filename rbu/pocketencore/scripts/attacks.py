import json, sys
import numpy as np
import stemchart as sc

BANDS = {"drums": ((30, 16000), 0.3), "bass": ((40, 1000), 0.2), "guitar": ((200, 4000), 0.3), "vocals": ((100, 4000), 0.3)}


def attacks(path, band, rel):
    x = sc.read_wav(path)
    S, f = sc.stft(x)
    fl = sc.flux(S, f, *band)
    p95 = float(np.percentile(fl, 95)) or 1.0
    out = []
    for i in range(1, len(fl) - 1):
        v = fl[i]
        if v >= rel * p95 and v == fl[max(0, i - 5):i + 6].max():
            a, b, c = fl[i - 1], v, fl[i + 1]
            d = a - 2 * b + c
            off = 0.5 * (a - c) / d if d < 0 else 0.0
            out.append([round((i + max(-.5, min(.5, off))) / sc.FPS, 4), round(v / p95, 2)])
    return out


def main():
    out, parts = sys.argv[1], {}
    for arg in sys.argv[2:]:
        part, path = arg.split("=", 1)
        if part not in BANDS: raise SystemExit(f"unknown part {part}")
        try:
            parts[part] = attacks(path, *BANDS[part])
            print(f"{part}: {len(parts[part])} attacks", flush=True)
        except (SystemExit, Exception) as e:
            print(f"{part}: skipped ({e})", flush=True)
    with open(out, "w") as fh:
        json.dump({"version": 1, "parts": parts}, fh, separators=(",", ":"))


if __name__ == "__main__":
    main()
