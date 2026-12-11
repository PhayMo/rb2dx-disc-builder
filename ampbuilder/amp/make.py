import os
import re
import shutil
import struct

import numpy as np

from . import adpcm, bank, midi, stream
from .source import PLAIN_MOGG, Source

BEATS_A_BAR = 4
BARS_A_BANK = 4
INTRO_BARS = 4
RATES = (11025, 16000, 22050, 28000, 32000, 44100)

WANTED = {"vocals": 32000, "drums": 32000, "guitar": 28000, "fx": 22050,
          "synth": 22050, "keys": 22050, "bass": 11025}
SPARE_RATE = 22050
BG_RATE = 11025

BUDGET = 734 * 1024
FITS = int(BUDGET / 1.03)

LETTERS = {"drums": "D", "bass": "B", "vocals": "V", "guitar": "G",
           "synth": "S", "keys": "S", "fx": "F"}
BG_PROGRAM = 6


TIERS = (96, 102, 108, 114)
LANES = (114, 116, 118)


def fold(pcm, channels, source):
    out = np.zeros(pcm.shape[1], np.float64)
    for channel in channels:
        out += pcm[channel].astype(np.float64) * source.gain(channel)
    return out / max(1, len(channels))


def to_int16(signal):
    return np.clip(np.round(signal), -32768, 32767).astype(np.int16)


CEILING = 28000

LANE_CAP = 18.0
LANE_FLOOR = 800.0


def lane_gain(signal):
    mag = np.abs(signal)
    if mag.size == 0:
        return 1.0
    loud = float(np.percentile(mag, 99))
    if loud < LANE_FLOOR:
        return 1.0
    cap = 10.0 ** (LANE_CAP / 20.0)
    most = LIMIT_CEILING * 10.0 ** (MAX_CUT / 20.0) / float(mag.max())
    return min(CEILING / loud, cap, most)


LIMIT_CEILING = 0.97 * 32767
MAX_CUT = 3.0


def limit_lane(signal, rate, block=32, release=0.1):
    count = -(-len(signal) // block)
    padded = np.zeros(count * block)
    padded[:len(signal)] = np.abs(signal)
    peaks = padded.reshape(count, block).max(axis=1)
    need = np.minimum(1.0, LIMIT_CEILING / np.maximum(peaks, 1e-9))
    need = np.minimum(need, np.concatenate([need[1:], [1.0]]))
    need = np.minimum(need, np.concatenate([[1.0], need[:-1]]))
    step = block / (release * rate)
    gain = np.empty(count)
    held = 1.0
    for i in range(count):
        held = min(need[i], held + step * (1.0 - held) + 1e-6)
        gain[i] = held
    curve = np.interp(np.arange(count * block),
                      np.arange(count) * block + block / 2.0, gain)
    curve = np.minimum(curve, need.repeat(block))
    return signal * curve[:len(signal)]


class Plan(object):

    def __init__(self, source, chart, bars_a_bank=BARS_A_BANK):
        self.source = source
        self.bars_a_bank = bars_a_bank
        self.division = chart.division
        self.ticks_a_bar = chart.division * BEATS_A_BAR
        self.ticks_a_beat = chart.division
        self.seconds_a_beat = 60.0 / source.bpm

        last = 0
        for events in chart.tracks:
            for at, _ in events:
                last = max(last, at)
        self.bars = int(last // self.ticks_a_bar) + 2
        self.banks = -(-self.bars // bars_a_bank)
        self.beats_a_bank = bars_a_bank * BEATS_A_BAR

    def bank_of(self, beat):
        return beat // self.beats_a_bank

    def note_of(self, beat):
        return beat % self.beats_a_bank

    @property
    def beats(self):
        return self.banks * self.beats_a_bank

    @property
    def intro_beats(self):
        return INTRO_BARS * BEATS_A_BAR

    @property
    def song_bars(self):
        return self.beats // BEATS_A_BAR - INTRO_BARS


SLICE_NOTES = 96


def cut(signal, beat, rate, plan):
    step = plan.seconds_a_beat * rate
    start = int(round(beat * step))
    stop = int(round((beat + 1) * step)) + adpcm.BLOCK_SAMPLES
    if start >= len(signal):
        return np.zeros(0, np.int16)
    return signal[start:min(stop, len(signal))]


def cut_span(signal, start_tick, stop_tick, rate, plan):
    step = plan.seconds_a_beat * rate / float(plan.ticks_a_beat)
    start = int(round(start_tick * step))
    stop = int(round(stop_tick * step)) + adpcm.BLOCK_SAMPLES
    if start >= len(signal):
        return np.zeros(0, np.int16)
    return signal[start:min(stop, len(signal))]


def slice_points(gems, plan, bank_index):
    origin = bank_index * plan.beats_a_bank * plan.ticks_a_beat
    span = plan.beats_a_bank * plan.ticks_a_beat
    beats = [origin + beat * plan.ticks_a_beat
             for beat in range(plan.beats_a_bank)]
    hits = set(at for at in gems if origin <= at < origin + span)
    points = sorted(set(beats) | hits)
    while len(points) > SLICE_NOTES:
        spare = [i for i, at in enumerate(points) if at not in hits and i]
        if spare:
            points.pop(min(spare, key=lambda i: points[i] - points[i - 1]))
        else:
            gaps = [(points[i] - points[i - 1], i)
                    for i in range(1, len(points))]
            points.pop(min(gaps)[1])
    return points


def slice_bytes(rate, plan):
    return adpcm.length(int(round(plan.seconds_a_beat * rate))
                        + adpcm.BLOCK_SAMPLES)


def bank_bytes(rates, plan):
    return plan.beats_a_bank * (sum(slice_bytes(r, plan) for r in rates)
                                + slice_bytes(BG_RATE, plan))


def wanted_rates(source):
    return [WANTED.get(role, SPARE_RATE) for role, _ in source.playable]


RANK = {"bass": 0, "fx": 1, "synth": 1, "keys": 1, "guitar": 2,
        "drums": 3, "vocals": 4}

MAX_BANKS = 49


def rates_for(source, plan):
    roles = [role for role, _ in source.playable]
    want = wanted_rates(source)
    while bank_bytes(want, plan) > FITS and max(want or [0]) > RATES[0]:
        live = [i for i, rate in enumerate(want) if rate > RATES[0]]
        if not live:
            break
        pick = min(live, key=lambda i: (RANK.get(roles[i], 2), -want[i]))
        want[pick] = RATES[RATES.index(want[pick]) - 1]
    return want


def choose_plan(source, chart):
    full = wanted_rates(source)
    for bars in (BARS_A_BANK, 3, 2):
        plan = Plan(source, chart, bars)
        if plan.banks <= MAX_BANKS and bank_bytes(full, plan) <= FITS:
            return plan
    for bars in (2, 3, BARS_A_BANK, 5, 6, 8):
        plan = Plan(source, chart, bars)
        if 1 <= plan.banks <= MAX_BANKS:
            return plan
    return Plan(source, chart, BARS_A_BANK)


def build_banks(source, plan, stems, background, song, into, gems,
                log=None):
    made = []
    for index in range(plan.banks):
        name = "%s_%02d_s_1" % (song, index + 1)
        builder = bank.Builder("%s section %d" % (source.title, index + 1),
                               id=index + 1)
        end = (index + 1) * plan.beats_a_bank * plan.ticks_a_beat
        for track, (role, _) in enumerate(source.playable):
            rate, signal = stems[track]
            builder.instrument(track, "%s %d" % (role, track + 1))
            points = slice_points(gems[track], plan, index)
            for note, at in enumerate(points):
                nxt = points[note + 1] if note + 1 < len(points) else end
                piece = cut_span(signal, at, nxt, rate, plan)
                builder.add(note, adpcm.encode(piece), rate,
                            "%s n%03d" % (role, note))
        finished = builder.finish()
        finished.write(os.path.join(into, name + ".bnk"))
        with open(os.path.join(into, name + ".nse"), "wb") as fp:
            fp.write(bytes(builder.audio))
        made.append(name)
        if log and (index == 0 or index == plan.banks - 1):
            log("   %s: %d slices, %d KB of audio"
                % (name, len(builder.slices), len(builder.audio) // 1024))
    return made


def playable_tracks(source_chart, count=None):
    named = {}
    loose = []
    for events in source_chart.tracks:
        order = re.match(r"\s*T(\d+)\b", midi.track_name(events) or "")
        if order:
            number = int(order.group(1))
            if 1 <= number <= 6:
                named[number] = events
            continue
        if any(pitch in LANES
               for _, _, pitch, loud in midi.notes(events) if loud):
            loose.append(events)
    width = count or (max(named) if named else len(loose))
    if named:
        return [named.get(number, []) for number in range(1, width + 1)]
    while count and len(loose) < count:
        loose.append([])
    return loose[:width] if width else loose


def gems_for(tracks, track):
    found = tracks[track]
    out = []
    for at, channel, pitch, velocity in midi.notes(found):
        if pitch in LANES:
            out.append((at, LANES.index(pitch)))
    return sorted(out)


def track_gems(playable, plan, track):
    intro_ends = plan.intro_beats * plan.ticks_a_beat
    return [(at, lane) for at, lane in gems_for(playable, track)
            if at >= intro_ends]


def catch_track(source, playable, plan, track, banks):
    role = source.playable[track][0]
    letter = LETTERS.get(role, "S")
    name = "T%d CATCH:%s:%s" % (track + 1, letter, role.upper())
    events = [(0, midi.name_event(name))]

    for index in range(1, plan.banks):
        at = index * plan.beats_a_bank * plan.ticks_a_beat
        events.append((at, midi.bank_select(track, index + 1)))
        events.append((at, midi.program(track, track)))

    gems = track_gems(playable, plan, track)
    after = {}
    for index, (at, lane) in enumerate(gems):
        for then, lane_again in gems[index + 1:]:
            if lane_again == lane:
                after[at, lane] = then
                break
    for at, lane in gems:
        held = min(plan.ticks_a_beat // 8,
                   after.get((at, lane), at + plan.ticks_a_beat) - at - 1)
        for base in TIERS:
            pitch = base + lane * 2
            events.append((at, midi.note_on(track, pitch)))
            events.append((at + held, midi.note_on(track, pitch, 0)))

    hits = [at for at, _ in gems]
    intro_ends = plan.intro_beats * plan.ticks_a_beat
    for index in range(plan.banks):
        points = slice_points(hits, plan, index)
        end = (index + 1) * plan.beats_a_bank * plan.ticks_a_beat
        for note, at in enumerate(points):
            if at < intro_ends:
                continue
            nxt = points[note + 1] if note + 1 < len(points) else end
            events.append((at, midi.note_on(track, note)))
            events.append((max(at + 1, nxt - 1), midi.note_on(track, note, 0)))

    events.sort(key=lambda pair: pair[0])
    return events


CLICK_RATE = 22050


def click_sound(pitch, level, rate=CLICK_RATE):
    t = np.arange(int(0.06 * rate)) / float(rate)
    return to_int16(level * np.sin(2 * np.pi * pitch * t) * np.exp(-t / 0.012))


def click_bank(retail_bank, into, song):
    found = bank.Bank.read(retail_bank)
    with open(retail_bank[:-4] + ".nse", "rb") as fp:
        audio = bytearray(fp.read())
    program = len(found.instruments)
    rows = dict(found.chunks)
    for note, (pitch, level, title) in enumerate(
            ((1500, 22000, "click accent"), (1000, 14000, "click"))):
        rows["SAMP"].append(bank.made(bank.Slice, "SAMP", rate=CLICK_RATE,
                                      start=len(audio)))
        audio += adpcm.encode(click_sound(pitch, level))
        rows["SDES"].append(bank.made(bank.Descriptor, "SDES", note=note,
                                      slice=len(rows["SAMP"]) - 1,
                                      pan=bank.CENTRE, volume=bank.FULL))
        for tag in ("SANM", "SAFN", "SDNM"):
            rows[tag].append(title)
    rows["INST"].append(bank.made(bank.Instrument, "INST", id=program,
                                  volume=bank.FULL, pan=bank.CENTRE, count=2))
    rows["INNM"].append("click")
    found.setting.instruments = len(rows["INST"])
    name = os.path.basename(retail_bank)
    found.write(os.path.join(into, name))
    with open(os.path.join(into, name[:-4] + ".nse"), "wb") as fp:
        fp.write(bytes(audio))
    return program


def background_track(plan, click=None):
    channel = len(LANES) + 4
    events = [(0, midi.name_event("BG_CLICK"))]
    if click is None:
        return events
    events += [(0, midi.bank_select(channel, 0)),
               (0, midi.program(channel, click))]
    for beat in range(plan.beats):
        at = beat * plan.ticks_a_beat
        note = 0 if beat % BEATS_A_BAR == 0 else 1
        events.append((at, midi.note_on(channel, note)))
        events.append((at + plan.ticks_a_beat // 4,
                       midi.note_on(channel, note, 0)))
    events.sort(key=lambda pair: pair[0])
    return events


def intro_tracks(source, plan):
    out = []
    for track in range(len(source.playable)):
        channel = track
        events = [(0, midi.name_event("INTRO")),
                  (0, midi.bank_select(channel, 1)),
                  (0, midi.program(channel, track))]
        chosen = 1
        for beat in range(plan.intro_beats):
            at = beat * plan.ticks_a_beat
            bank_id = plan.bank_of(beat) + 1
            if bank_id != chosen:
                events.append((at, midi.bank_select(channel, bank_id)))
                events.append((at, midi.program(channel, track)))
                chosen = bank_id
            note = plan.note_of(beat)
            events.append((at, midi.note_on(channel, note)))
            events.append((at + plan.ticks_a_beat - 1,
                           midi.note_on(channel, note, 0)))
        out.append(events)
    return out


def bank_track(plan, names, persistent=None, extras=()):
    events = [(0, midi.name_event("BANK"))]
    for index, name in enumerate(names):
        at = index * plan.beats_a_bank * plan.ticks_a_beat
        events.append((at, midi.text_event(name + ".bnk")))
    for name in (persistent,) + tuple(extras):
        if name:
            events.append((0, midi.text_event(name)))
    events.sort(key=lambda pair: pair[0])
    return events


def master_track(source, plan, song):
    return [(0, midi.name_event("%s_g" % song)),
            (0, midi.tempo_event(source.bpm)),
            (0, b"\xff\x58\x04\x04\x02\x18\x08")]


def build_chart(source, playable, plan, names, taken, into, song,
                persistent=None, extras=(), click=None):
    chart = midi.Chart(plan.division)
    chart.tracks.append(master_track(source, plan, song))
    for track in range(len(source.playable)):
        chart.tracks.append(catch_track(source, playable, plan, track, names))
    for _, events in taken:
        if "WORLD" not in midi.track_name(events):
            chart.tracks.append(events)
    chart.tracks.append(background_track(plan, click))
    for _, events in taken:
        if "WORLD" in midi.track_name(events):
            chart.tracks.append(events)
    chart.tracks.append(bank_track(plan, names, persistent, extras))
    chart.tracks.extend(intro_tracks(source, plan))

    path = os.path.join(into, "%s_g.mid" % song)
    chart.write(path)
    return path


def stretched(found, plan, division):
    over = plan.division / float(division)
    found = [(int(round(at * over)), event) for at, event in found
             if event[:3] != b"\xff\x2f\x00"]
    if not found:
        return None
    end = plan.beats * plan.ticks_a_beat
    run = -(-(found[-1][0] + 1) // plan.ticks_a_bar) * plan.ticks_a_bar
    kept = []
    for again in range(-(-end // run) if run else 1):
        for at, event in found:
            if at + again * run <= end:
                kept.append((at + again * run, event))

    held = []
    for at, event in kept:
        if event[0] & 0xF0 == midi.NOTE_ON and event[2]:
            held.append(event[:2])
        elif event[0] & 0xF0 in (0x80, midi.NOTE_ON) and event[:2] in held:
            held.remove(event[:2])
    kept.extend((end, bytes(event) + b"\0") for event in held)
    return kept


BORROWED = ("WORLD", "AXE_", "SCRATCH")


def borrow(path, plan):
    if not os.path.exists(path):
        return []
    out = []
    chart = midi.Chart.read(path)
    for events in chart.tracks:
        name = midi.track_name(events)
        if not any(head in name for head in BORROWED):
            continue
        kept = stretched(events, plan, chart.division)
        if kept:
            out.append((name, kept))
    return out


def build(song_folder, into, song="komputer", retail=None, log=None):
    say = log or (lambda line: None)
    source = Source(song_folder)
    source_chart = midi.Chart.read(source.mid)
    plan = choose_plan(source, source_chart)

    os.makedirs(into, exist_ok=True)
    for name in os.listdir(into):
        found = os.path.join(into, name)
        shutil.rmtree(found) if os.path.isdir(found) else os.remove(found)

    say("%s by %s: %.0f bpm, %d bars, %d banks of %d bars"
        % (source.title, source.artist, source.bpm, plan.bars, plan.banks,
           plan.bars_a_bank))

    playable = playable_tracks(source_chart, len(source.playable))
    if len(playable) != len(source.playable):
        raise ValueError(
            "%s names %d tracks in its mix but only %d tracks of its chart "
            "carry gems, so there is no telling which gems belong to which "
            "audio." % (source.name, len(source.playable), len(playable)))
    if not any(playable):
        raise ValueError(
            "%s has no catch tracks, so there is nothing for the lanes to play."
            % source.name)

    ogg = source.ogg(into)
    say("reading the stems ...")
    rates = rates_for(source, plan)
    at = {}
    for rate in sorted(set(rates) | {BG_RATE}):
        at[rate] = source.decode(ogg, rate)
    found = [c for role, c in source.channels if role == "bg_click"]
    heard = max(set(rates) | {BG_RATE})
    pieces = [fold(at[heard], channels, source)
              for _, channels in source.playable]
    gains = [lane_gain(piece) for piece in pieces]
    if any(gain > 1.05 for gain in gains):
        say("   a quiet lane was raised so it plays at a normal level")
    backing = (fold(at[heard], found[0], source) if found
               else np.zeros(at[heard].shape[1]))
    bed = 1.0
    bed_peak = float(np.abs(backing).max() or 1.0)
    if bed_peak > CEILING:
        bed = CEILING / bed_peak
    stems = [(rate, to_int16(limit_lane(fold(at[rate], channels, source) * gain,
                                        rate)))
             for gain, rate, (_, channels) in zip(gains, rates, source.playable)]
    background = to_int16((fold(at[BG_RATE], found[0], source) if found
                           else np.zeros(at[BG_RATE].shape[1])) * bed)
    for (role, _), (rate, signal) in zip(source.playable, stems):
        say("   %-8s %5d Hz, %.1f s" % (role, rate, len(signal) / float(rate)))
    say("   %-8s %5d Hz, %.1f s, banks come to %d KB of the %d allowed"
        % ("backing", BG_RATE, len(background) / float(BG_RATE),
           bank_bytes(rates, plan) // 1024, BUDGET // 1024))

    say("cutting slices and writing banks ...")
    gem_times = [[at for at, _ in track_gems(playable, plan, track)]
                 for track in range(len(source.playable))]
    names = build_banks(source, plan, stems, background, song, into,
                        gem_times, say)
    say("   %d banks, %.1f MB of audio in all"
        % (len(names),
           sum(os.path.getsize(os.path.join(into, n + ".nse"))
               for n in names) / 1048576.0))

    taken = borrow(os.path.join(retail or "", "%s_g.mid" % song), plan) \
        if retail else []
    persistent = "%s_p.bnk" % song
    if not retail or not os.path.exists(os.path.join(retail, persistent)):
        persistent = None
    extras = []
    scratch = "%s_scratch_p.bnk" % song
    if retail and os.path.exists(os.path.join(retail, scratch)):
        extras.append(scratch)
    click = None
    if persistent:
        click = click_bank(os.path.join(retail, persistent), into, song)
        say("   %s: click added as instrument %d" % (persistent, click))
    chart = build_chart(source, playable, plan, names, taken, into, song,
                        persistent, extras, click)
    say("chart: %s, %d tracks%s"
        % (os.path.basename(chart), len(midi.Chart.read(chart).tracks),
           (", borrowed from retail: %s"
            % ", ".join(name for name, _ in taken)) if taken else ""))
    for track, (role, _) in enumerate(source.playable):
        say("   %-8s %4d gems" % (role, len(track_gems(playable, plan, track))))

    say("writing the streams ...")
    report = stream.build_all(source, ogg, into, song, retail, say)

    os.remove(ogg)
    return {"plan": plan, "banks": names, "chart": chart, "streams": report}


def problem(folder):
    try:
        source = Source(folder)
    except (OSError, ValueError) as err:
        return str(err)
    if not os.path.isfile(source.mogg) or not os.path.isfile(source.mid):
        return "the audio or the chart it names is missing"
    try:
        with open(source.mogg, "rb") as fp:
            head = fp.read(32)
    except OSError as err:
        return str(err)
    if head.startswith(b"version https://git-lfs") or os.path.getsize(source.mogg) < 1000:
        return "the audio is a download placeholder, not the recording"
    if len(head) < 4 or struct.unpack_from("<I", head)[0] != PLAIN_MOGG:
        return "the audio is encrypted"
    try:
        chart = midi.Chart.read(source.mid)
        tracks = playable_tracks(chart, len(source.playable))
    except (OSError, ValueError) as err:
        return str(err)
    if not any(tracks):
        return "the chart has no catch tracks"
    return None


def find_songs(root):
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        raise ValueError("%s is not a folder" % root)
    found = []
    for dirpath, dirnames, filenames in os.walk(root, onerror=lambda err: None):
        if not any(name.lower().endswith(".moggsong") for name in filenames):
            continue
        dirnames[:] = []
        if problem(dirpath) is None:
            found.append(os.path.normpath(dirpath))
    found.sort(key=str.lower)
    return found
