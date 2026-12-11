import os
import re
import struct

from . import bins, proc

PLAIN_MOGG = 10

TRACKS = 6


def parse(text):
    text = re.sub(r";[^\n]*", "", text)
    tokens = re.findall(r"\(|\)|\"[^\"]*\"|'[^']*'|[^\s()]+", text)
    stack, out = [], []
    for token in tokens:
        if token == "(":
            stack.append(out)
            out = []
        elif token == ")":
            done, out = out, stack.pop()
            out.append(done)
        elif token[:1] in "\"'":
            out.append(token[1:-1])
        else:
            try:
                out.append(int(token))
            except ValueError:
                try:
                    out.append(float(token))
                except ValueError:
                    out.append(token)
    return out


def find(tree, key):
    for item in tree:
        if isinstance(item, list) and item and item[0] == key:
            return item[1:]
    return None


class Source(object):

    def __init__(self, folder):
        self.folder = folder
        songs = [f for f in os.listdir(folder) if f.endswith(".moggsong")]
        if not songs:
            raise ValueError("%s has no .moggsong in it" % folder)
        self.name = os.path.splitext(songs[0])[0]
        self.tree = parse(open(os.path.join(folder, songs[0]),
                               encoding="latin-1").read())

        self.mogg = self._beside(self.one("mogg_path"), ".mogg")
        self.mid = self._beside(self.one("midi_path"), ".mid")

        self.title = self.one("title") or self.name
        self.artist = self.one("artist_short") or self.one("artist") or ""
        self.writer = self.one("artist") or self.artist
        self.about = self.one("desc") or ""
        self.charter = self.one("charter") or ""
        self.bpm = float(self.one("bpm") or 120)
        self.arena = self.one("arena_path") or "ConstructoP2"
        self.preview_at = int(self.one("preview_start_ms") or 0)
        self.preview_for = int(self.one("preview_length_ms") or 15000)
        self.sections = [int(n) for n in (find(self.tree, "section_start_bars") or [])]
        self.goals = [[int(n) for n in row]
                      for row in (find(self.tree, "score_goal") or [])
                      if isinstance(row, list)]

        self.channels = self.layout()
        self.volumes = [float(v) for v in (find(self.tree, "vols") or [[]])[0]]
        self.pans = [float(v) for v in (find(self.tree, "pans") or [[]])[0]]

    def _beside(self, named, ext):
        if named:
            path = named if os.path.isabs(named) else os.path.join(
                self.folder, named)
            if os.path.isfile(path):
                return path
        same = os.path.join(self.folder, self.name + ext)
        if os.path.isfile(same):
            return same
        found = [name for name in os.listdir(self.folder)
                 if name.lower().endswith(ext)]
        if len(found) == 1:
            return os.path.join(self.folder, found[0])
        return os.path.join(self.folder, named or (self.name + ext))

    def one(self, key):
        got = find(self.tree, key)
        return got[0] if got else None

    def layout(self):
        tracks = find(self.tree, "tracks")
        rows = tracks[0] if tracks and isinstance(tracks[0], list) else []
        out = []
        for row in rows:
            if not isinstance(row, list) or len(row) < 2:
                continue
            role, channels = row[0], row[1]
            if not isinstance(channels, list):
                channels = [channels]
            out.append((role, [int(c) for c in channels]))
        return out

    @property
    def playable(self):
        return [(role, channels) for role, channels in self.channels
                if role not in ("freestyle", "bg_click")][:TRACKS]

    def gain(self, channel):
        if channel >= len(self.volumes):
            return 1.0
        return 10.0 ** (self.volumes[channel] / 20.0)

    def ogg(self, into):
        with open(self.mogg, "rb") as fp:
            version, start = struct.unpack("<II", fp.read(8))
            if version != PLAIN_MOGG:
                raise ValueError(
                    "%s is a version %d mogg, which means its audio is "
                    "encrypted; only plain version %d can be read here."
                    % (os.path.basename(self.mogg), version, PLAIN_MOGG))
            fp.seek(start)
            body = fp.read()
        path = os.path.join(into, self.name + ".ogg")
        with open(path, "wb") as fp:
            fp.write(body)
        return path

    def decode(self, path, rate):
        import numpy as np
        out = proc.run(
            [bins.ffmpeg, "-v", "error", "-i", path, "-f", "s16le",
             "-acodec", "pcm_s16le", "-ar", str(rate), "-"],
            capture_output=True, check=True).stdout
        wide = sum(len(c) for _, c in self.channels)
        pcm = np.frombuffer(out, "<i2")
        return pcm[:(len(pcm) // wide) * wide].reshape(-1, wide).T
