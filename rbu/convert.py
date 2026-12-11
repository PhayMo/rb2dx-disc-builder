import json
import os
import re
import shutil
import struct
import subprocess
import unicodedata

BUNDLED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pocketencore")
RATE = 44100
BASS_CUT = 150.0
CEILING = 10 ** (-0.5 / 20)
ATM_TRACKS = ("drums", "bass_guitar", "lead_guitar", "vocals", "fill")
RB_TRACKS = ("PART DRUMS", "PART BASS", "PART GUITAR", "PART VOCALS", "BEAT")
GENRES = ("ALTERNATIVE", "BLUES", "CLASSIC ROCK", "COUNTRY", "EMO", "FUSION",
          "GLAM", "GRUNGE", "INDIE ROCK", "JAZZ", "METAL", "NOVELTY", "NU-METAL",
          "POP-ROCK", "PROG", "PUNK", "ROCK", "SOUTHERN ROCK", "URBAN")
SETTING_KEYS = ("music", "iso", "python", "at3tool", "mid2rbu")
AUDIO_EXT = (".ogg", ".opus", ".mp3", ".wav", ".flac", ".m4a", ".aac")
STEM_FILES = {
    "drums": ("drums", "drums_1", "drums_2", "drums_3", "drums_4"),
    "bass": ("bass",),
    "guitar": ("guitar",),
    "vocals": ("vocals", "vocals_1", "vocals_2", "harmonies"),
}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ConvertError(Exception):
    pass


def songs_dir(library):
    return os.path.join(library, "songs")


def out_dir(library):
    return os.path.join(library, "out", "MUSIC")


def prepare_tools(library):
    os.makedirs(library, exist_ok=True)
    shutil.copytree(os.path.join(BUNDLED, "scripts"),
                    os.path.join(library, "scripts"), dirs_exist_ok=True)
    os.makedirs(os.path.join(library, "pocketencore"), exist_ok=True)
    shutil.copy2(os.path.join(BUNDLED, "pocketencore", "version.json"),
                 os.path.join(library, "pocketencore", "version.json"))
    shutil.copy2(os.path.join(BUNDLED, "LICENSE"),
                 os.path.join(library, "LICENSE"))


def write_settings(library, cfg):
    path = os.path.join(library, "settings.json")
    data = {k: cfg[k].strip() for k in SETTING_KEYS
            if isinstance(cfg.get(k), str) and cfg[k].strip()}
    with open(path, "w", encoding="utf-8") as fp:
        json.dump(data, fp, indent=2)
    return path


def _env(library):
    env = dict(os.environ)
    env["PE_SETTINGS"] = os.path.join(library, "settings.json")
    return env


def check(library, cfg, node):
    if not node or not os.path.exists(node):
        raise ConvertError("Node.js was not found. Install it from "
                           "https://nodejs.org/en/download or set its path.")
    prepare_tools(library)
    write_settings(library, cfg)
    script = ("const c=require('./scripts/settings.js').check();"
              "console.log('PECHECK '+JSON.stringify(c.checks))")
    r = subprocess.run([node, "-e", script], cwd=library, env=_env(library),
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=NO_WINDOW, timeout=120)
    line = next((l for l in r.stdout.splitlines() if l.startswith("PECHECK ")), None)
    if line is None:
        raise ConvertError("Pocket Encore's check did not run: "
                           + (r.stderr or r.stdout).strip()[-400:])
    return {k: (bool(v.get("ok")), v.get("detail", ""))
            for k, v in json.loads(line[8:]).items()}


def read_ini(path):
    out = {}
    if not os.path.isfile(path):
        return out
    with open(path, "rb") as fp:
        text = fp.read().decode("utf-8-sig", errors="replace")
    for line in text.splitlines():
        line = line.strip()
        if "=" in line and not line.startswith(("[", ";", "#")):
            key, value = line.split("=", 1)
            out[key.strip().lower()] = value.strip()
    return out


def genre_of(text):
    key = re.sub("[^A-Z]", "", str(text or "").upper())
    for genre in GENRES:
        if re.sub("[^A-Z]", "", genre) == key:
            return genre
    return "ROCK"


def year_of(text):
    m = re.search(r"\d{4}", str(text or ""))
    return int(m.group()) if m else None


def tier_of(text):
    try:
        return max(0, min(6, int(float(text))))
    except (TypeError, ValueError):
        return 2


GREEN = (60, 72, 84, 96)


def _fold_track(track, tempo):
    import mido
    from rb3ds.chartconv import fold_frets
    opens = any(m.type == "text" and m.text.strip() == "[ENHANCED_OPENS]" for m in track)
    lo = -1 if opens else 0
    events, absolute, held = [], 0, {}
    notes = {base: [] for base in GREEN}
    for msg in track:
        absolute += msg.time
        n = getattr(msg, "note", None)
        base = next((b for b in GREEN if n is not None and b + lo <= n <= b + 4), None)
        if msg.type in ("note_on", "note_off") and base is not None:
            if msg.type == "note_on" and msg.velocity:
                held[n] = absolute
            elif n in held:
                notes[base].append((held.pop(n), absolute, max(n - base, 0)))
        elif msg.type not in ("sysex", "end_of_track"):
            events.append((absolute, 1, msg))
    out = []
    for base, sel in notes.items():
        chords = {}
        for s, e, f in sel:
            end, frets = chords.get(s, (s, set()))
            chords[s] = (max(end, e), frets | {f})
        ticks = sorted(chords)
        lanes = fold_frets([(tempo.ms(t), chords[t][1]) for t in ticks])
        nxt = {}
        for t, ls in reversed(list(zip(ticks, lanes))):
            for lane in ls:
                end = max(t + 1, min(chords[t][0], nxt.get(lane, chords[t][0])))
                out.append((t, 2, mido.Message("note_on", note=base + lane, velocity=100)))
                out.append((end, 0, mido.Message("note_off", note=base + lane, velocity=0)))
                nxt[lane] = t
    rebuilt, last = [], 0
    for tick, _, msg in sorted(events + out, key=lambda e: (e[0], e[1])):
        rebuilt.append(msg.copy(time=tick - last))
        last = tick
    rebuilt.append(mido.MetaMessage("end_of_track", time=max(0, absolute - last)))
    track[:] = rebuilt


def fold_lanes(path):
    import mido
    from rb3ds.chartconv import TempoMap
    mid = mido.MidiFile(path, clip=True)
    tempos, absolute = [], 0
    for msg in mid.tracks[0]:
        absolute += msg.time
        if msg.type == "set_tempo":
            tempos.append((absolute, msg.tempo))
    tempo = TempoMap(mid.ticks_per_beat, tempos, [])
    for track in mid.tracks:
        if track.name.strip().upper() in ("PART GUITAR", "PART BASS"):
            _fold_track(track, tempo)
    mid.save(path)


def _beat_track(mid):
    import mido
    tpb = mid.ticks_per_beat
    end = max(sum(m.time for m in t) for t in mid.tracks)
    sigs, absolute = [(0, 4, tpb)], 0
    for msg in mid.tracks[0]:
        absolute += msg.time
        if msg.type == "time_signature":
            step = tpb * 4 // msg.denominator
            if sigs[-1][0] == absolute:
                sigs.pop()
            sigs.append((absolute, msg.numerator, step))
    beat = mido.MidiTrack([mido.MetaMessage("track_name", name="BEAT", time=0)])
    tick, last, at = 0, 0, 0
    while tick <= end + tpb:
        while at + 1 < len(sigs) and sigs[at + 1][0] <= tick:
            at += 1
        start, numerator, step = sigs[at]
        note = 12 if ((tick - start) // step) % numerator == 0 else 13
        beat.append(mido.Message("note_on", note=note, velocity=100, time=tick - last))
        beat.append(mido.Message("note_off", note=note, velocity=0, time=1))
        last = tick + 1
        tick += step
    beat.append(mido.MetaMessage("end_of_track", time=0))
    return beat


LEAD_MIN = 3.0
LEAD_SHORTEST = 0.8


def first_sound(parts):
    import numpy as np
    hop, first = RATE // 100, float("inf")
    for x in parts.values():
        frames = len(x) // hop
        if not frames:
            continue
        energy = np.mean(np.square(np.asarray(x[:frames * hop], dtype=np.float64)).reshape(frames, hop), axis=1)
        level = 10 * np.log10(energy + 1e-12)
        loud = np.sort(level)[int(frames * 0.99)]
        if loud <= -80:
            continue
        hits = np.nonzero(level > loud - 30)[0]
        if len(hits):
            first = min(first, hits[0] / 100.0)
    return first


def lead_in(parts):
    import math
    need = math.ceil((LEAD_MIN - first_sound(parts)) * 100) / 100
    return 0.0 if need <= 0 else max(need, LEAD_SHORTEST)


def shift_midi(path, seconds):
    import mido
    mid = mido.MidiFile(path, clip=True)
    tpb = mid.ticks_per_beat
    bar = 4 * tpb
    for index, track in enumerate(mid.tracks):
        events, absolute = [], 0
        for msg in track:
            absolute += msg.time
            events.append([absolute, msg])
        head = []
        while events and events[0][0] == 0 and events[0][1].type == "track_name":
            head.append(events.pop(0))
        for event in events:
            event[0] += bar
        if index == 0:
            head += [[0, mido.MetaMessage("time_signature", numerator=4, denominator=4)],
                     [0, mido.MetaMessage("set_tempo", tempo=int(round(seconds * 1e6 / 4)))]]
        if track.name.strip().upper() == "BEAT":
            for beat in range(4):
                note = 12 if beat == 0 else 13
                head += [[beat * tpb, mido.Message("note_on", note=note, velocity=100)],
                         [beat * tpb + tpb // 8, mido.Message("note_off", note=note, velocity=0)]]
        last, rebuilt = 0, []
        for absolute, msg in head + events:
            rebuilt.append(msg.copy(time=absolute - last))
            last = absolute
        track[:] = rebuilt
    mid.save(path)


def fix_midi(src, dst):
    import mido
    try:
        mid = mido.MidiFile(src, clip=True)
    except Exception as exc:
        raise ConvertError("the chart could not be read (%s)" % exc)
    names = {t.name.strip().upper() for t in mid.tracks}
    if "BEAT" not in names:
        mid.tracks.append(_beat_track(mid))
    mid.save(dst)


def chart_to_midi(chart_dir, onyx, dst, scratch):
    if not onyx or not os.path.isfile(onyx):
        raise ConvertError("notes.chart needs Onyx; set it up on the Tools page")
    shutil.rmtree(scratch, ignore_errors=True)
    src = os.path.join(scratch, "src")
    os.makedirs(src)
    for f in ("notes.chart", "song.ini"):
        if os.path.isfile(os.path.join(chart_dir, f)):
            shutil.copy2(os.path.join(chart_dir, f), src)
    proj = os.path.join(scratch, "onyx")
    r = subprocess.run([onyx, "import", src, "--to", proj], capture_output=True,
                       text=True, encoding="utf-8", errors="replace",
                       creationflags=NO_WINDOW, timeout=600)
    mid = os.path.join(proj, "notes.mid")
    if not os.path.isfile(mid):
        raise ConvertError("Onyx could not read notes.chart: "
                           + ((r.stdout or "") + (r.stderr or "")).strip()[-300:])
    fix_midi(mid, dst)
    shutil.rmtree(scratch, ignore_errors=True)


def check_midi(path):
    import mido
    try:
        names = {t.name.strip().upper() for t in mido.MidiFile(path).tracks}
    except Exception as exc:
        raise ConvertError("notes.mid could not be read (%s)" % exc)
    missing = [t for t in RB_TRACKS if t not in names]
    if missing:
        raise ConvertError("notes.mid has no %s track; mid2rbu needs %s"
                           % (", ".join(missing), ", ".join(RB_TRACKS)))


def folder_song(folder):
    midi = os.path.join(folder, "notes.mid")
    chart = os.path.join(folder, "notes.chart")
    if not os.path.isfile(midi):
        midi = None
        if not os.path.isfile(chart):
            raise ConvertError("no notes.mid or notes.chart")
    files = {}
    for name in os.listdir(folder):
        base, ext = os.path.splitext(name)
        if ext.lower() in AUDIO_EXT and not base.lower().startswith("preview"):
            files[base.lower()] = os.path.join(folder, name)
    stems = {k: [] for k in ("drums", "bass", "guitar", "vocals", "fill")}
    used = set()
    for part, names in STEM_FILES.items():
        for n in names:
            if n in files:
                stems[part].append(files[n])
                used.add(n)
    if not stems["bass"] and "rhythm" in files:
        stems["bass"].append(files["rhythm"])
        used.add("rhythm")
    for n, path in sorted(files.items()):
        if n not in used:
            stems["fill"].append(path)
    if not any(stems.values()):
        raise ConvertError("no audio")
    ini = read_ini(os.path.join(folder, "song.ini"))
    title, artist = ini.get("name", ""), ini.get("artist", "")
    if not title:
        guess = os.path.basename(os.path.normpath(folder))
        artist, _, title = guess.partition(" - ") if " - " in guess else ("", "", guess)
    preview = None
    try:
        ms = int(float(ini.get("preview_start_time", "")))
        preview = ms / 1000.0 if ms > 0 else None
    except ValueError:
        pass
    return {
        "source": os.path.normpath(folder),
        "title": title.strip(), "artist": (artist or "Unknown Artist").strip(),
        "album": ini.get("album", ""), "year": year_of(ini.get("year")),
        "genre": genre_of(ini.get("genre")),
        "tiers": {"drums": tier_of(ini.get("diff_drums")),
                  "guitar": tier_of(ini.get("diff_guitar")),
                  "bass": tier_of(ini.get("diff_bass")),
                  "vocals": tier_of(ini.get("diff_vocals")),
                  "band": tier_of(ini.get("diff_band"))},
        "vocals": 1, "preview": preview, "midi": midi,
        "chart": None if midi else os.path.normpath(folder),
        "stems": {k: v for k, v in stems.items() if v},
    }


def con_songs(path):
    from rb3ds import conpkg
    out = []
    for song in conpkg.read_songs(path):
        tiers = song.tiers() or [2, 2, 2, 2, 2]
        gender = str(conpkg.value(song.node, "vocal_gender", "male")).lower()
        out.append({
            "source": "%s|%s" % (os.path.normpath(path), song.shortname),
            "title": song.title, "artist": song.artist, "album": song.album,
            "year": song.year, "genre": genre_of(song.genre),
            "tiers": dict(zip(("drums", "bass", "guitar", "vocals", "band"), tiers)),
            "vocals": 2 if gender == "female" else 1,
            "preview": song.preview_ms / 1000.0 if song.preview_ms > 0 else None,
            "con": song,
        })
    return out


def write_wav(path, x):
    import numpy as np
    data = np.clip(np.round(np.asarray(x) * 32767), -32768, 32767).astype("<i2").tobytes()
    head = b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE"
    head += b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, RATE, RATE * 2, 2, 16)
    head += b"data" + struct.pack("<I", len(data))
    with open(path, "wb") as fp:
        fp.write(head)
        fp.write(data)


def _mix(paths):
    import numpy as np
    from rb3ds import audio
    acc = None
    for p in paths:
        x = audio.load(p, RATE, 1)[:, 0]
        if acc is None:
            acc = x
        else:
            n = max(len(acc), len(x))
            acc = np.pad(acc, (0, n - len(acc))) + np.pad(x, (0, n - len(x)))
    return acc


def decode(song, log):
    return spread(_decode(song, log), log)


def spread(parts, log):
    import numpy as np
    from rb3ds import audio
    if not all(audio.is_silent(parts.get(k, ())) for k in ("drums", "bass", "guitar")):
        return parts
    heard = [x for k, x in parts.items() if k in ("vocals", "fill") and not audio.is_silent(x)]
    if not heard:
        return parts
    n = max(len(x) for x in heard)
    share = sum(np.pad(x, (0, n - len(x))) for x in heard) / 4
    log("  no separate instrument audio: song audio shared across drums, bass, "
        "guitar and vocals")
    return {k: share.copy() for k in ("drums", "bass", "guitar", "vocals")}


def _decode(song, log):
    import numpy as np
    if "con" in song:
        from rb3ds import conpkg
        raw = conpkg.decode_stems(song["con"], RATE, log=log)
        parts = {k: raw[k] for k in ("drums", "bass", "guitar", "vocals") if k in raw}
        fill = [raw[k] for k in ("keys", "backing") if k in raw]
        if fill:
            n = max(len(x) for x in fill)
            parts["fill"] = sum(np.pad(x, (0, n - len(x))) for x in fill)
        if not any(k in parts for k in STEM_FILES):
            raise ConvertError("the audio has no separate drums, bass, guitar or "
                               "vocals channels")
        return parts
    return {k: _mix(v) for k, v in song["stems"].items()}


def folder_name(library, song):
    root = songs_dir(library)
    if os.path.isdir(root):
        for name in os.listdir(root):
            for f in ("song.json", "song.json.failed"):
                try:
                    with open(os.path.join(root, name, f), encoding="utf-8") as fp:
                        if json.load(fp).get("source") == song["source"]:
                            return name
                except (OSError, ValueError):
                    continue
    plain = unicodedata.normalize("NFKD", song["title"]).encode("ascii", "ignore")
    base = "Z" + (re.sub("[^A-Z0-9]", "", plain.decode().upper())[:20] or "SONG")
    name, n = base, 2
    while os.path.exists(os.path.join(root, name)):
        name, n = "%s%d" % (base[:21], n), n + 1
    return name


def lay_out(library, song, log, onyx=None, full_density=False):
    import numpy as np
    folder = folder_name(library, song)
    target = os.path.join(songs_dir(library), folder)
    os.makedirs(os.path.join(target, "stems"), exist_ok=True)
    midi = os.path.join(target, "notes.mid")
    if "con" in song:
        with open(midi, "wb") as fp:
            fp.write(song["con"].midi_bytes())
    elif song.get("chart"):
        chart_to_midi(song["chart"], onyx, midi, os.path.join(target, "chart-import"))
        log("  notes.chart converted with Onyx; BEAT track added")
    else:
        shutil.copy2(song["midi"], midi)
    check_midi(midi)
    fold_lanes(midi)
    parts = decode(song, log)
    from rb3ds import audio
    parts = {k: audio.highpass(x, BASS_CUT, rate=RATE) for k, x in parts.items()}
    peak = max(float(np.max(np.abs(x))) for x in parts.values() if len(x))
    scale = min(1.0, 0.98 / peak) if peak else 1.0
    stems = {}
    for part, x in parts.items():
        write_wav(os.path.join(target, "stems", part + ".wav"), x * scale)
        stems[part] = "stems/%s.wav" % part
    lead = lead_in(parts)
    if lead:
        shift_midi(midi, lead)
        log("  %.2f s of silence before the audio; the chart moved later by the same" % lead)
    data = {"folder": folder, "title": song["title"], "artist": song["artist"],
            "album": song["album"], "genre": song["genre"], "tiers": song["tiers"],
            "vocals": song["vocals"], "stems": stems, "midi": "notes.mid",
            "source": song["source"], "leadIn": lead}
    if full_density:
        data["mid2rbu"] = {"EnablePruning": "False"}
        log("  original note density kept (no notes removed)")
    if song.get("year"):
        data["year"] = song["year"]
    if song.get("preview") is not None:
        data["preview"] = {"start": round(song["preview"], 3)}
    path = os.path.join(target, "song.json")
    with open(path, "w", encoding="utf-8") as fp:
        json.dump(data, fp, indent=1, ensure_ascii=False)
    failed = path + ".failed"
    if os.path.exists(failed):
        os.remove(failed)
    return path


def _mksong(library, node, song_json, log, start="audio"):
    cmd = [node, os.path.join(library, "scripts", "mksong.js"), song_json, "--from", start]
    proc = subprocess.Popen(cmd, cwd=library, env=_env(library),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace",
                            creationflags=NO_WINDOW)
    last_error, in_band, band_full = "", False, False
    for line in proc.stdout:
        line = line.rstrip()
        if line:
            log(line)
            if line.lstrip().startswith("$ "):
                in_band = "band.js" in line
            elif in_band and re.search(r"no free space for \d+ bytes$", line):
                band_full = True
            if line.startswith("ERROR:"):
                last_error = line[6:].strip()
    return proc.wait(), last_error, band_full


def build(library, node, song_json, log):
    code, last_error, band_full = _mksong(library, node, song_json, log)
    if code and band_full:
        with open(song_json, encoding="utf-8") as f:
            data = json.load(f)
        data["bandAnimations"] = False
        with open(song_json, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        log("  band animations do not fit in this song's chart; building it again without "
            "them (the band keeps the official song's moves)", "warn")
        code, last_error, _ = _mksong(library, node, song_json, log, "chart")
    if code:
        os.replace(song_json, song_json + ".failed")
        raise ConvertError(last_error or "mksong.js stopped (exit %d)" % code)


def built_kind(folder):
    name = os.path.basename(os.path.normpath(folder)).upper()
    if not re.match(r"^Z[A-Z0-9]{1,46}$", name) or name == "ZZCUSTOMDB":
        return None
    have = {f.upper() for f in os.listdir(folder)} if os.path.isdir(folder) else set()
    if name + ".ATM" not in have:
        return None
    if "PESONG.JSON" in have and "BEATMATCH.STR.EDAT" in have:
        return "pocket encore"
    if name + ".RBU" in have:
        return "rbu"
    return None


def _file(folder, name):
    for f in os.listdir(folder):
        if f.upper() == name.upper():
            return os.path.join(folder, f)
    return None


def built_info(folder):
    name = os.path.basename(os.path.normpath(folder)).upper()
    if built_kind(folder) == "pocket encore":
        with open(_file(folder, "PESONG.JSON"), encoding="utf-8") as fp:
            stamp = json.load(fp)
        info = {k: stamp[k] for k in ("title", "artist", "album", "year", "genre", "era",
                                      "difficulty", "tiers", "vocals") if k in stamp}
    else:
        with open(_file(folder, name + ".RBU"), "rb") as fp:
            head = fp.read(244)
        _, title, artist, _, genre, era, _, packed = struct.unpack("<I48s48sIIIII124x", head)
        tier = lambda shift: max(0, min(6, (packed >> shift) & 0xF))
        info = {"title": title.split(b"\0")[0].decode("ascii", "replace"),
                "artist": artist.split(b"\0")[0].decode("ascii", "replace"),
                "genre": GENRES[genre] if genre < len(GENRES) else "ROCK",
                "era": min(era, 4),
                "tiers": {"drums": tier(0), "guitar": tier(4), "bass": tier(8),
                          "vocals": tier(12), "band": tier(16)}}
    info["folder"] = name
    if not info.get("title") or not info.get("artist") or not info.get("tiers"):
        raise ConvertError("no title, artist or difficulties in this folder")
    return info


def _game_donor(library, node):
    script = ("const s=require('./scripts/settings.js').load();"
              "const r=require('./scripts/game.js').resolve(s.music,s.iso);"
              "console.log('PEGAME '+JSON.stringify({donor:r.donor,label:r.label}))")
    r = subprocess.run([node, "-e", script], cwd=library, env=_env(library),
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=NO_WINDOW, timeout=300)
    line = next((l for l in r.stdout.splitlines() if l.startswith("PEGAME ")), None)
    if line is None:
        raise ConvertError("no official chart to build into: "
                           + (r.stderr or r.stdout).strip()[-300:])
    return json.loads(line[7:])


def _atm_seconds(library, node, atm):
    out = subprocess.run([node, os.path.join(library, "scripts", "atmtool.js"), "-i", atm],
                         capture_output=True, text=True, encoding="utf-8", errors="replace",
                         creationflags=NO_WINDOW, timeout=60).stdout
    m = re.search(r"bytes (\d+)", out)
    if not m:
        raise ConvertError("the .ATM audio could not be read")
    return int(m.group(1)) // 192 * 1024 / RATE


def _run(cmd, what, cwd=None):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=NO_WINDOW, timeout=600)
    if r.returncode:
        raise ConvertError("%s failed: %s" % (what, (r.stderr or r.stdout).strip()[-300:]))
    return r.stdout


def _read_wav(path):
    import wave
    import numpy as np
    with wave.open(path, "rb") as w:
        if w.getsampwidth() != 2:
            raise ConvertError("%s is not 16-bit" % os.path.basename(path))
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768.0
        return x.reshape(-1, w.getnchannels()).mean(axis=1)


def louder_atm(library, node, at3tool, atm, log):
    import numpy as np
    from rb3ds import audio
    work = os.path.join(os.path.dirname(atm), "louder")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    try:
        _run([node, os.path.join(library, "scripts", "atmtool.js"), "-d", atm, work], "atmtool")
        tracks = []
        for t in ATM_TRACKS:
            wav = os.path.join(work, t + ".wav")
            _run([at3tool, "-d", "-repeat", "1", os.path.join(work, t + ".at3"), wav], "at3tool")
            tracks.append(_read_wav(wav))
        n = max(len(x) for x in tracks)
        stems = {t: audio.highpass(np.pad(x, (0, n - len(x))), BASS_CUT, rate=RATE)
                 for t, x in zip(ATM_TRACKS, tracks)}
        gain = audio.light_gain(stems, 10 ** (12 / 20.0), CEILING, RATE)
        stems = {t: x * gain for t, x in stems.items()}
        env, limited, deepest = audio.limit_envelope(stems, CEILING, RATE)
        for t, x in stems.items():
            os.remove(os.path.join(work, t + ".at3"))
            write_wav(os.path.join(work, t + ".wav"), x * env)
            _run([at3tool, "-e", "-br", "66", "-wholeloop", t + ".wav", t + ".at3"], "at3tool", cwd=work)
        _run([node, os.path.join(library, "scripts", "atmtool.js"), "-e", work, atm], "atmtool")
        log("  audio made louder: bass trimmed, gain %+.1f dB, limiter on %.1f%% of the song, "
            "at most %.1f dB" % (20 * np.log10(max(gain, 1e-6)), 100 * limited, deepest))
    finally:
        shutil.rmtree(work, ignore_errors=True)


_SET_ATM_HASH = r"""
const fs = require("fs"), { sections } = require("./scripts/beatmatch.js");
const [bmPath, oldHash, newHash] = process.argv.slice(1);
const bm = fs.readFileSync(bmPath);
for (const s of sections(bm)) {
  const at = s.start + 0x324, cur = bm.readUInt32LE(at);
  if (cur !== parseInt(oldHash, 16)) throw new Error(`chart's ATM hash ${cur.toString(16)} is not the old audio's ${oldHash}`);
  bm.writeUInt32LE(parseInt(newHash, 16), at);
}
fs.writeFileSync(bmPath, bm);
"""


def _atm_hash(atm):
    import zlib
    with open(atm, "rb") as fp:
        return "%08x" % zlib.crc32(fp.read(0x400))


def import_built(library, node, folder, log, at3tool=None):
    kind, info = built_kind(folder), built_info(folder)
    name = info["folder"]
    target = os.path.join(songs_dir(library), name)
    if os.path.isdir(target):
        log("  replaces the %s already in the song library" % name)
        shutil.rmtree(target)
    imp = os.path.join(target, "import")
    os.makedirs(imp)
    atm = os.path.join(imp, name + ".ATM")
    shutil.copy2(_file(folder, name + ".ATM"), atm)
    old_hash = _atm_hash(atm)
    if at3tool:
        louder_atm(library, node, at3tool, atm, log)
    preview = _file(folder, name + "_PREVIEW.AT3")
    if preview:
        shutil.copy2(preview, os.path.join(imp, name + "_PREVIEW.AT3"))
    bm = os.path.join(imp, "BEATMATCH.STR.EDAT")
    if kind == "pocket encore":
        shutil.copy2(_file(folder, "BEATMATCH.STR.EDAT"), bm)
        if at3tool:
            r = subprocess.run([node, "-e", _SET_ATM_HASH, bm, old_hash, _atm_hash(atm)],
                               cwd=library, env=_env(library), capture_output=True, text=True,
                               encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
            if r.returncode:
                lines = (r.stderr or r.stdout).strip().splitlines()
                raise ConvertError("the chart could not be matched to the new audio: "
                                   + (lines[-1] if lines else "node stopped"))
            log("  built by Pocket Encore: chart used as it is, pointed at the new audio")
        else:
            log("  built by Pocket Encore: chart and audio used as they are")
    else:
        game = _game_donor(library, node)
        r = subprocess.run([node, os.path.join(library, "scripts", "beatmatch.js"), "build",
                            game["donor"], _file(folder, name + ".RBU"), bm,
                            "--audio-seconds", "%.3f" % _atm_seconds(library, node, atm),
                            "--atm", atm], cwd=library, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        if r.returncode or "matches the .rbu exactly" not in r.stdout:
            raise ConvertError("the chart could not be rebuilt from %s.RBU: %s"
                               % (name, (r.stderr or r.stdout).strip()[-300:]))
        log("  chart rebuilt from %s.RBU into %s's chart file (%s)"
            % (name, game.get("label", "the game"), os.path.basename(game["donor"])))
    data = dict(info, imported=True, source=folder)
    path = os.path.join(target, "song.json")
    with open(path, "w", encoding="utf-8") as fp:
        json.dump(data, fp, indent=1, ensure_ascii=False)
    return path


def find_sources(path):
    from rb3ds import conpkg
    if os.path.isfile(path):
        return [path] if conpkg.is_con_file(path) else []
    if built_kind(path):
        return [path]
    charts = ("notes.mid", "notes.chart")
    if any(os.path.isfile(os.path.join(path, c)) for c in charts) or conpkg.is_extracted_con(path):
        return [path]
    found = []
    for root, dirs, files in os.walk(path):
        dirs.sort()
        if built_kind(root):
            found.append(root)
            dirs[:] = []
            continue
        if any(c in files for c in charts) or conpkg.is_extracted_con(root):
            found.append(root)
            dirs[:] = []
            continue
        for f in sorted(files):
            p = os.path.join(root, f)
            if "." not in f and conpkg.is_con_file(p):
                found.append(p)
    return found


def convert(library, cfg, node, sources, log, full_density=()):
    if not node or not os.path.exists(node):
        raise ConvertError("Node.js was not found. Install it from "
                           "https://nodejs.org/en/download or set its path on Setup.")
    at3tool = (cfg.get("at3tool") or "").strip()
    if not at3tool or not os.path.isfile(at3tool):
        raise ConvertError("at3tool.exe is not set on Setup (or is not at %s). "
                           "No song can be converted without it." % (at3tool or "any path"))
    from rb3ds import conpkg
    prepare_tools(library)
    write_settings(library, cfg)
    built, failed = [], []
    for source in sources:
        if built_kind(source):
            name = os.path.basename(os.path.normpath(source))
            log("== %s (finished folder)" % name, "step")
            try:
                build(library, node, import_built(library, node, source, log, at3tool), log)
            except Exception as exc:
                failed.append((name, str(exc)))
                log("FAILED %s: %s" % (name, exc), "bad")
                continue
            built.append(name)
            log("Imported %s (%d done, %d failed so far)" % (name, len(built), len(failed)), "good")
            continue
        try:
            songs = (con_songs(source) if os.path.isfile(source)
                     or conpkg.is_extracted_con(source) else [folder_song(source)])
        except Exception as exc:
            name = os.path.basename(os.path.normpath(source))
            failed.append((name, str(exc)))
            log("FAILED %s: %s" % (name, exc), "bad")
            continue
        for song in songs:
            name = "%s - %s" % (song["artist"], song["title"])
            log("== %s" % name, "step")
            try:
                build(library, node, lay_out(library, song, log, cfg.get("onyx"),
                                             source in full_density), log)
            except Exception as exc:
                failed.append((name, str(exc)))
                log("FAILED %s: %s" % (name, exc), "bad")
                log("%d converted, %d failed so far" % (len(built), len(failed)))
                continue
            built.append(name)
            log("Converted %s (%d converted, %d failed so far)"
                % (name, len(built), len(failed)), "good")
    return built, failed


def converted_sources(library):
    out = {}
    for song in library_songs(library):
        out[song["source"]] = song["status"]
    return out


def describe(source, done):
    from rb3ds import conpkg
    row = {"source": source, "label": os.path.basename(os.path.normpath(source)),
           "chart": "", "audio": "", "ok": True, "reason": "", "state": ""}
    try:
        kind = built_kind(source)
        if kind:
            info = built_info(source)
            row["label"] = "%s - %s" % (info["artist"], info["title"])
            row["chart"] = ("finished, Pocket Encore" if kind == "pocket encore"
                            else "finished, .RBU (chart file rebuilt)")
            row["audio"] = "rebuilt louder from %s.ATM" % info["folder"]
            row["folder"] = info["folder"]
            keys = [source]
        elif os.path.isfile(source) or conpkg.is_extracted_con(source):
            songs = con_songs(source)
            if not songs:
                raise ConvertError("no songs in this CON")
            row["label"] = "; ".join("%s - %s" % (s["artist"], s["title"]) for s in songs)
            row["chart"] = "CON, %d song%s" % (len(songs), "" if len(songs) == 1 else "s")
            row["audio"] = "from the CON"
            keys = [s["source"] for s in songs]
        else:
            song = folder_song(source)
            row["label"] = "%s - %s" % (song["artist"], song["title"])
            if song["midi"]:
                check_midi(song["midi"])
                row["chart"] = "notes.mid"
            else:
                row["chart"] = "notes.chart (via Onyx)"
            parts = [k for k in ("drums", "bass", "guitar", "vocals") if k in song["stems"]]
            row["audio"] = ("separate: " + ", ".join(parts)) if parts else "full mix, shared"
            keys = [song["source"]]
    except Exception as exc:
        row["ok"], row["reason"] = False, str(exc)
        return row
    states = [done[k] for k in keys if k in done]
    if states:
        row["state"] = ("failed" if "failed" in states else
                        "not built" if "not built" in states else "converted")
    return row


def scan(folders, library):
    done = converted_sources(library) if library else {}
    rows, seen = [], {}
    for folder in folders:
        if not os.path.isdir(folder):
            rows.append({"source": folder, "label": folder, "chart": "", "audio": "",
                         "ok": False, "reason": "folder not found", "state": ""})
            continue
        for source in find_sources(folder):
            row = describe(source, done)
            name = row.get("folder")
            if name and name in seen:
                row["duplicate_of"] = seen[name]
            elif name:
                seen[name] = source
            if library and name and not row["state"] and os.path.isdir(os.path.join(songs_dir(library), name)):
                row["replaces"] = name
            rows.append(row)
    return rows


_STAGE_DB = r"""
const fs = require("fs"), path = require("path");
const stick = require("./scripts/stick.js"), game = require("./scripts/game.js");
const s = require("./scripts/settings.js").load();
const folders = JSON.parse(process.argv[1]);
const songs = path.resolve("songs"), tmp = path.join(songs, ".db"), out = path.resolve("out", "MUSIC", stick.DB_FOLDER);
fs.mkdirSync(tmp, { recursive: true });
const jsons = folders.map(f => {
  const p = path.join(songs, f, "song.json"), j = JSON.parse(fs.readFileSync(p, "utf8"));
  const atm = j.atm ? path.resolve(path.dirname(p), j.atm) : path.join(path.dirname(p), "build", `${j.folder}.ATM`);
  if (!fs.existsSync(atm)) throw new Error(`${f}: no ATM at ${atm} (convert it first)`);
  const q = path.join(tmp, `${j.folder}.json`);
  fs.writeFileSync(q, JSON.stringify({ ...j, atm }));
  return q;
}).sort();
const number = stick.nextDbNumber(s.music).number;
fs.rmSync(out, { recursive: true, force: true });
const r = require("child_process").spawnSync(process.execPath, [path.resolve("scripts", "mkjukebox.js"),
  "--base", game.resolve(s.music, s.iso).base, "--out", out, "--number", String(number), ...jsons], { encoding: "utf8" });
process.stdout.write(r.stdout || "");
if (r.status !== 0) throw new Error((r.stderr || r.stdout || "mkjukebox.js stopped").trim().split(/\r?\n/).pop());
stick.writeDbStamp(out, { kind: "library", songs: jsons.map(j => path.basename(j, ".json")) });
stick.recordDb(path.join(out, `JB${String(number).padStart(6, "0")}.STR.EDAT`));
console.log(`song list JB${String(number).padStart(6, "0")}: ${jsons.length} custom song(s)`);
"""


def stage_db(library, node, folders, log):
    r = subprocess.run([node, "-e", _STAGE_DB, json.dumps(list(folders))], cwd=library,
                       env=_env(library), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=NO_WINDOW, timeout=600)
    for line in r.stdout.splitlines():
        if line.strip():
            log("  " + line.strip())
    if r.returncode:
        lines = (r.stderr or r.stdout).strip().splitlines()
        why = next((l for l in lines if l.startswith("Error:")), lines[-1] if lines else "")
        raise ConvertError("the song list could not be made: " + why.replace("Error:", "").strip())


def install(library, node, music, folders, log):
    if not folders:
        raise ConvertError("no converted songs to install")
    cmd = [node, os.path.join(library, "scripts", "install.js"), "--from",
           os.path.join(library, "out", "MUSIC"), "--to", music, "--db"] + list(folders)
    proc = subprocess.Popen(cmd, cwd=library, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            errors="replace", creationflags=NO_WINDOW)
    last = ""
    for line in proc.stdout:
        line = line.rstrip()
        if line:
            log(line)
            last = line
    if proc.wait() != 0:
        raise ConvertError(last.replace("ERROR:", "").strip() or "install.js stopped")


def library_songs(library):
    root = songs_dir(library)
    out = []
    if not os.path.isdir(root):
        return out
    for name in sorted(os.listdir(root)):
        for f, status in (("song.json", "converted"), ("song.json.failed", "failed")):
            path = os.path.join(root, name, f)
            if not os.path.isfile(path):
                continue
            try:
                with open(path, encoding="utf-8") as fp:
                    data = json.load(fp)
            except (OSError, ValueError):
                continue
            if status == "converted" and not os.path.isdir(os.path.join(out_dir(library), name)):
                status = "not built"
            out.append({"folder": name, "title": data.get("title", ""),
                        "artist": data.get("artist", ""), "status": status,
                        "source": data.get("source", "")})
            break
    return out
