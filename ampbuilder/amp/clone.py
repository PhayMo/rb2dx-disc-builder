import hashlib
import os
import shutil
import struct
import tempfile

from . import bins, midi, proc

MIN_BYTES = 200 * 1024

DIVISION = 480
LANES = (114, 116, 118)
FRETS = {96: 0, 97: 0, 98: 1, 99: 2, 100: 2}
DRUMS = {96: 0, 97: 1, 98: 2}
PERC = {99: 0, 100: 2}

STEMS = (
    ("drums", ("drums.ogg", "drums_1.ogg")),
    ("bass", ("rhythm.ogg", "bass.ogg")),
    ("guitar", ("guitar.ogg",)),
    ("keys", ("keys.ogg",)),
    ("vocals", ("vocals.ogg",)),
)
PARTS = ("PART DRUMS", "PART BASS", "PART GUITAR", "PART KEYS", "PART VOCALS")


def is_chart(folder):
    return os.path.isfile(os.path.join(folder, "notes.mid"))


def read_ini(folder):
    found = {}
    path = os.path.join(folder, "song.ini")
    if not os.path.isfile(path):
        return found
    for line in open(path, encoding="latin-1"):
        if "=" in line:
            key, value = line.split("=", 1)
            found[key.strip()] = value.strip()
    return found


def _find(folder, names):
    for name in names:
        if os.path.isfile(os.path.join(folder, name)):
            return name
    return None


def _chosen(folder):
    if not os.path.isfile(os.path.join(folder, "notes.mid")):
        raise ValueError("%s has no notes.mid" % folder)
    if not os.path.isfile(os.path.join(folder, "song.ini")):
        raise ValueError(
            "%s has no song.ini, so there is no title or artist to put on "
            "the song-select screen" % folder)
    chosen, missing = [], []
    for role, names in STEMS:
        found = _find(folder, names)
        if found:
            chosen.append((role, found))
        else:
            missing.append("%s (%s)" % (role, " or ".join(names)))
    if missing:
        raise ValueError(
            "%s is not a stemmed chart. It needs a separate recording for "
            "%s." % (os.path.basename(folder.rstrip("\\/")),
                     ", ".join(missing)))
    return chosen


def inputs(folder):
    names = ["notes.mid", "song.ini"]
    for _role, name in _chosen(folder):
        if name not in names:
            names.append(name)
    return names


def require_stems(folder):
    chosen = _chosen(folder)
    hashes = {}
    for role, name in chosen:
        path = os.path.join(folder, name)
        size = os.path.getsize(path)
        if size < MIN_BYTES:
            raise ValueError(
                "%s is %d KB, too small to be a stem. Charts sometimes ship "
                "empty copies beside song.ogg, and those cannot be cut into "
                "tracks." % (name, size // 1024))
        digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
        hashes.setdefault(digest, []).append(name)
    copies = [names for names in hashes.values() if len(names) > 1]
    if copies:
        raise ValueError(
            "these are copies of one recording, not separate stems: %s"
            % ", ".join(copies[0]))
    return chosen


def find_charts(root):
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        raise ValueError("%s is not a folder" % root)
    found = []
    for dirpath, dirnames, filenames in os.walk(root, onerror=lambda err: None):
        if not any(name.lower() == "notes.mid" for name in filenames):
            continue
        dirnames[:] = []
        try:
            require_stems(dirpath)
        except (ValueError, OSError):
            continue
        found.append(os.path.normpath(dirpath))
    found.sort(key=str.lower)
    return found


def _tempos(events):
    found = []
    for at, event in events:
        if event[0] == midi.META and event[1] == midi.TEMPO and len(event) >= 6:
            micros = struct.unpack(">I", b"\x00" + event[3:6])[0]
            found.append((at, 60000000.0 / micros))
    return found or [(0, 120.0)]


def _seconds(tick, tempos, division):
    done = 0.0
    prev, bpm = 0, tempos[0][1]
    for at, nxt in tempos:
        if at >= tick:
            break
        done += (at - prev) / float(division) * 60.0 / bpm
        prev, bpm = at, nxt
    return done + (tick - prev) / float(division) * 60.0 / bpm


def _gems(events, mapping, tempos, division, bpm):
    seen, out = set(), []
    for at, _, pitch, _ in midi.notes(events):
        if pitch not in mapping:
            continue
        key = (int(round(_seconds(at, tempos, division) * bpm / 60.0 * DIVISION)),
               mapping[pitch])
        if key not in seen:
            seen.add(key)
            out.append(key)
    return sorted(out)


def _vocals(events, tempos, division, bpm, log):
    sung = [(at, pitch) for at, _, pitch, _ in midi.notes(events)
            if 36 <= pitch <= 90]
    if not sung:
        return []
    pitches = sorted(pitch for _, pitch in sung)
    low, high = pitches[len(pitches) // 3], pitches[2 * len(pitches) // 3]
    log("   vocals split at pitches %d and %d" % (low, high))
    seen, out = set(), []
    for at, pitch in sung:
        lane = 0 if pitch <= low else 1 if pitch <= high else 2
        key = (int(round(_seconds(at, tempos, division) * bpm / 60.0 * DIVISION)),
               lane)
        if key not in seen:
            seen.add(key)
            out.append(key)
    return sorted(out)


def _track(chart, name):
    for events in chart.tracks:
        if midi.track_name(events).strip() == name:
            return events
    raise ValueError("the chart has no %s track" % name)


def _densest(gems):
    worst, width = 0, 16 * DIVISION
    if not gems:
        return 0
    for index in range(gems[-1][0] // width + 1):
        start = index * width
        worst = max(worst, sum(start <= at < start + width for at, _ in gems))
    return worst


def _song_bars(last_tick):
    bars = last_tick // (DIVISION * 4) + 2
    banks = -(-bars // 4)
    return banks * 4 - 4


def _write_chart(into, tracks, end, bpm):
    chart = midi.Chart(DIVISION)
    chart.tracks.append([
        (0, midi.name_event("Master Track")),
        (0, midi.tempo_event(bpm)),
        (end, midi.text_event("end")),
    ])
    for index, (name, gems) in enumerate(tracks, 1):
        events = [(0, midi.name_event("T%d %s" % (index, name)))]
        for at, lane in gems:
            events.append((at, midi.note_on(0, LANES[lane], 100)))
        events.sort(key=lambda pair: pair[0])
        chart.tracks.append(events)
    path = os.path.join(into, "song.mid")
    chart.write(path)
    return path


def _write_song(into, roles, info, sections, bpm, repeated):
    pans = " ".join("-1.0 1.0" for _ in roles)
    vols = " ".join("0 0" for _ in roles)
    if repeated:
        vols = " ".join("0 0" for _ in roles[:-1]) + " -9 -9"
    rows = "\n".join("      (%s (%d %d) event:/SONG_BUS)"
                     % (role, left, left + 1) for role, left in roles)
    from .config import plain
    title = plain(info.get("name", "Untitled"))
    artist = plain(info.get("artist", ""))
    charter = plain(info.get("charter", ""))
    text = """(mogg_path song.mogg)
(midi_path song.mid)
(title "%s")
(artist "%s")
(artist_short "%s")
(desc "A Clone Hero chart cut into catch tracks.")
(charter "%s")
(bpm %d)
(arena_path ConstructoP1)
(preview_start_ms %d)
(preview_length_ms 30000)
(section_start_bars %s)
(pans (%s))
(vols (%s))
(tracks
   (
%s
   )
)
""" % (title, artist, artist,
       charter, bpm, int(info.get("preview_start_time", 0) or 0),
       " ".join(str(n) for n in sections), pans, vols, rows)
    path = os.path.join(into, "song.moggsong")
    with open(path, "w", encoding="latin-1", newline="\n") as fp:
        fp.write(text)
    return path


def _mux(folder, into, stems, log):
    import numpy as np
    parts = []
    for name in stems:
        raw = proc.run(
            [bins.ffmpeg, "-v", "error", "-i", os.path.join(folder, name),
             "-f", "s16le", "-acodec", "pcm_s16le", "-ar", "44100",
             "-ac", "2", "-"],
            capture_output=True, check=True).stdout
        parts.append(np.frombuffer(raw, "<i2").reshape(-1, 2))
    count = min(len(part) for part in parts)
    stacked = np.concatenate([part[:count] for part in parts], axis=1)
    ogg = os.path.join(into, "song.ogg")
    proc.run(
        [bins.ffmpeg, "-y", "-v", "error", "-f", "s16le", "-ar", "44100",
         "-ac", "12", "-i", "-", "-c:a", "libvorbis", "-q:a", "5", ogg],
        input=stacked.tobytes(), check=True)
    with open(ogg, "rb") as fp:
        body = fp.read()
    mogg = os.path.join(into, "song.mogg")
    with open(mogg, "wb") as fp:
        fp.write(struct.pack("<II", 10, 8) + body)
    os.remove(ogg)
    log("   %d samples, peak %d, %.1f MB"
        % (count, int(np.abs(stacked).max()), os.path.getsize(mogg) / 1048576.0))
    return mogg


def write_chart(folder, into, log=None):
    say = log or (lambda line: None)
    stems = _chosen(folder)
    by_role = dict(stems)
    info = read_ini(folder)
    chart = midi.Chart.read(os.path.join(folder, "notes.mid"))
    for name in PARTS:
        _track(chart, name)
    tempos = _tempos(chart.tracks[0])
    bpm = int(round(sorted(rate for _, rate in tempos)[len(tempos) // 2]))
    say("%s, tempo %.0f to %.0f, charted at %d"
        % (info.get("name", os.path.basename(folder)),
           min(rate for _, rate in tempos),
           max(rate for _, rate in tempos), bpm))

    drums = _gems(_track(chart, "PART DRUMS"), DRUMS, tempos, chart.division, bpm)
    perc = _gems(_track(chart, "PART DRUMS"), PERC, tempos, chart.division, bpm)
    bass = _gems(_track(chart, "PART BASS"), FRETS, tempos, chart.division, bpm)
    guitar = _gems(_track(chart, "PART GUITAR"), FRETS, tempos, chart.division, bpm)
    keys = _gems(_track(chart, "PART KEYS"), FRETS, tempos, chart.division, bpm)
    vocals = _vocals(_track(chart, "PART VOCALS"), tempos, chart.division, bpm, say)

    if len(perc) >= 80:
        sixth, sixth_role, sixth_file = perc, "drums", by_role["drums"]
        say("   sixth track is the blue and green drum pads, %d gems" % len(perc))
    else:
        sixth, sixth_role, sixth_file = guitar, "guitar", by_role["guitar"]
        say("   blue and green drums only have %d gems, so the sixth track "
            "copies the guitar" % len(perc))

    tracks = [
        ("DRUMS", drums), ("BASS", bass), ("GUITAR", guitar),
        ("KEYS", keys), ("VOCALS", vocals), ("EXTRA", sixth),
    ]
    end = 0
    for name, gems in tracks:
        end = max(end, gems[-1][0] if gems else 0)
        say("   %-8s %4d gems, %d in the busiest bank"
            % (name, len(gems), _densest(gems)))
    end += 8 * DIVISION
    playable = _song_bars(end)
    sections = [playable // 4, playable // 2, 3 * playable // 4]

    os.makedirs(into, exist_ok=True)
    _write_chart(into, tracks, end, bpm)
    roles = [("drums", 0), ("bass", 2), ("guitar", 4), ("keys", 6),
             ("vocals", 8), (sixth_role, 10)]
    repeated = sixth_file in (by_role["drums"], by_role["guitar"])
    _write_song(into, roles, info, sections, bpm, repeated)
    return [by_role["drums"], by_role["bass"], by_role["guitar"],
            by_role["keys"], by_role["vocals"], sixth_file]


def same_song(folder, into):
    if not os.path.isfile(os.path.join(into, "song.mid")):
        return False
    if not os.path.isfile(os.path.join(into, "song.moggsong")):
        return False
    tmp = tempfile.mkdtemp()
    try:
        write_chart(folder, tmp, lambda _line: None)
        for name in ("song.mid", "song.moggsong"):
            with open(os.path.join(into, name), "rb") as fp:
                have = fp.read()
            with open(os.path.join(tmp, name), "rb") as fp:
                if fp.read() != have:
                    return False
        return True
    except (OSError, ValueError):
        return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def convert(folder, into, log=None):
    say = log or (lambda line: None)
    require_stems(folder)
    order = write_chart(folder, into, say)
    say("   muxing %s" % ", ".join(order))
    _mux(folder, into, order, say)
    return into
