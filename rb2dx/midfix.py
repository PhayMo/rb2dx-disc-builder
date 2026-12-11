import re
import struct

INSTRUMENT_TRACKS = ("PART DRUMS", "PART GUITAR", "PART BASS", "PART VOCALS")
PART_FOR_TRACK = {"PART DRUMS": "drum", "PART GUITAR": "guitar",
                  "PART BASS": "bass", "PART RHYTHM": "bass",
                  "PART VOCALS": "vocals", "HARM1": "vocals",
                  "HARM2": "vocals", "HARM3": "vocals"}
RETAIL_ORDER = ("PART DRUMS", "PART GUITAR", "PART BASS", "PART VOCALS",
                "VENUE", "EVENTS", "BEAT")
LIGHTING_FALLBACK = b"[lighting (loop_warm)]"

DRUM_MODE_FOR_WIDTH = {2: 0, 4: 3}
MIX_EVENT = re.compile(rb"\[mix (\d+) drums(\d+)[a-z]*\]")


def read_varlen(data, i):
    val = 0
    while True:
        b = data[i]
        i += 1
        val = (val << 7) | (b & 0x7F)
        if not b & 0x80:
            return val, i


def write_varlen(val):
    out = bytearray([val & 0x7F])
    val >>= 7
    while val:
        out.insert(0, 0x80 | (val & 0x7F))
        val >>= 7
    return bytes(out)


def parse_track(body):
    events = []
    tick = 0
    i = 0
    running = None
    while i < len(body):
        delta, i = read_varlen(body, i)
        tick += delta
        if i >= len(body):
            break
        status = body[i]
        if status == 0xFF:
            start = i
            i += 2
            length, i = read_varlen(body, i)
            i += length
            events.append((tick, body[start:i]))
            continue
        if status in (0xF0, 0xF7):
            start = i
            i += 1
            length, i = read_varlen(body, i)
            i += length
            events.append((tick, body[start:i]))
            continue
        if status & 0x80:
            running = status
            i += 1
        elif running is None:
            break
        nbytes = 1 if (running & 0xF0) in (0xC0, 0xD0) else 2
        events.append((tick, bytes([running]) + body[i:i + nbytes]))
        i += nbytes
    return events


def build_track(events):
    out = bytearray()
    prev = 0
    for tick, ev in events:
        out += write_varlen(tick - prev)
        out += ev
        prev = tick
    return bytes(out)


def read_mid(path):
    with open(path, "rb") as fp:
        data = fp.read()
    hlen = struct.unpack_from(">I", data, 4)[0]
    fmt, _, div = struct.unpack_from(">HHH", data, 8)
    i = 8 + hlen
    tracks = []
    while i < len(data) - 8 and data[i:i + 4] == b"MTrk":
        tlen = struct.unpack_from(">I", data, i + 4)[0]
        tracks.append(parse_track(data[i + 8:i + 8 + tlen]))
        i += 8 + tlen
    return fmt, div, tracks


def tempo_changes(tracks):
    out = []
    for events in tracks:
        for tick, ev in events:
            if ev[0] == 0xFF and ev[1] == 0x51:
                length, j = read_varlen(ev, 2)
                out.append((tick, int.from_bytes(ev[j:j + length], "big")))
    out.sort()
    if not out or out[0][0]:
        out.insert(0, (0, 500000))
    return out


def seconds_at(tempos, div, tick):
    total = 0.0
    last_tick, last_usec = 0, tempos[0][1]
    for at_tick, usec in tempos:
        if at_tick >= tick:
            break
        total += (at_tick - last_tick) * last_usec / 1e6 / div
        last_tick, last_usec = at_tick, usec
    return total + (tick - last_tick) * last_usec / 1e6 / div


def first_note_seconds(path):
    _, div, tracks = read_mid(path)
    ticks = [tick for events in tracks
             if track_name(events) in INSTRUMENT_TRACKS
             for tick, ev in events if note_on(ev)]
    if not ticks:
        return None
    return seconds_at(tempo_changes(tracks), div, min(ticks))


def instrument_parts(path):
    _, _, tracks = read_mid(path)
    out = set()
    for events in tracks:
        part = PART_FOR_TRACK.get(track_name(events).upper())
        if part and any(note_on(ev) for _, ev in events):
            out.add(part)
    return out


def track_name(events):
    for _, ev in events:
        if ev[0] == 0xFF and ev[1] == 0x03:
            length, j = read_varlen(ev, 2)
            return ev[j:j + length].decode("latin-1", "replace")
    return ""


def is_note(ev):
    return (ev[0] & 0xF0) in (0x80, 0x90)


def is_end_of_track(ev):
    return ev[0] == 0xFF and ev[1] == 0x2F


def event_text(ev):
    if ev[0] == 0xFF and ev[1] in (0x01, 0x05):
        length, j = read_varlen(ev, 2)
        return ev[j:j + length]
    return None


def text_event(text):
    return b"\xFF\x01" + write_varlen(len(text)) + text


GALAXY = (b"\xc2\xa7", b"\xa7")

DIFF_BASES = {"easy": 60, "medium": 72, "hard": 84, "expert": 96}
REDUCED_TRACKS = ("PART GUITAR", "PART BASS")


def note_on(ev):
    return (ev[0] & 0xF0) == 0x90 and ev[2] > 0


def lanes_used(events, base):
    return {e[1] - base for _, e in events
            if note_on(e) and base <= e[1] <= base + 4}


def fix_reductions(path):
    with open(path, "rb") as fp:
        data = fp.read()
    hlen = struct.unpack_from(">I", data, 4)[0]
    fmt, _, div = struct.unpack_from(">HHH", data, 8)
    i = 8 + hlen

    tracks = []
    while i < len(data) - 8 and data[i:i + 4] == b"MTrk":
        tlen = struct.unpack_from(">I", data, i + 4)[0]
        tracks.append(parse_track(data[i + 8:i + 8 + tlen]))
        i += 8 + tlen

    report = []
    for idx, events in enumerate(tracks):
        if track_name(events) not in REDUCED_TRACKS:
            continue
        allowed = lanes_used(events, DIFF_BASES["expert"])
        if not allowed:
            continue

        moves = {}
        for diff, base in DIFF_BASES.items():
            if diff == "expert":
                continue
            for lane in sorted(lanes_used(events, base) - allowed):
                near = min(allowed, key=lambda a: (abs(a - lane), a))
                moves[base + lane] = base + near
        if not moves:
            continue

        taken = {(t, e[1]) for t, e in events if note_on(e)}
        state = {}
        out = []
        moved = dropped = 0
        for tick, e in events:
            pitch = e[1] if is_note(e) else None
            if note_on(e) and pitch in moves:
                target = moves[pitch]
                if (tick, target) in taken:
                    state[pitch] = None
                    dropped += 1
                    continue
                taken.add((tick, target))
                state[pitch] = target
                moved += 1
                e = bytes([e[0], target, e[2]])
            elif is_note(e) and pitch in moves:
                target = state.pop(pitch, None)
                if target is None:
                    continue
                e = bytes([e[0], target, e[2]])
            out.append((tick, e))
        tracks[idx] = out
        report.append("%s: moved %d gems into Expert's lanes, dropped %d that "
                      "collided" % (track_name(out), moved, dropped))

    if not report:
        return report

    out = bytearray(b"MThd" + struct.pack(">IHHH", 6, fmt, len(tracks), div))
    for events in tracks:
        body = build_track(events)
        out += b"MTrk" + struct.pack(">I", len(body)) + body
    with open(path, "wb") as fp:
        fp.write(bytes(out))
    return report


LYRIC_MARKS = b"-=#^*%$/_ \t"


def _nothing_to_sing(text):
    return text.strip() != b"+" and text.strip(LYRIC_MARKS) == b""


def _carries_on(spans, sung, tick):
    for start, end in spans:
        if start <= tick <= end:
            return any(start <= at < tick for at in sung)
    return False


def fix_lyrics(path):
    with open(path, "rb") as fp:
        data = fp.read()
    hlen = struct.unpack_from(">I", data, 4)[0]
    fmt, _, div = struct.unpack_from(">HHH", data, 8)
    i = 8 + hlen

    tracks = []
    while i < len(data) - 8 and data[i:i + 4] == b"MTrk":
        tlen = struct.unpack_from(">I", data, i + 4)[0]
        tracks.append(parse_track(data[i + 8:i + 8 + tlen]))
        i += 8 + tlen

    fixed = []
    for idx, events in enumerate(tracks):
        name = track_name(events).upper()
        if "VOCALS" not in name and not name.startswith("HARM"):
            continue
        spans = [(span[1], span[3]) for pitch in PHRASE_PITCHES
                 for span in _phrase_spans(events, pitch)]
        sung = sorted(tick for tick, ev in events
                      if note_on(ev) and ev[1] in SUNG_PITCHES)
        out = []
        for t, e in events:
            if e[0] == 0xFF and e[1] in (0x01, 0x05):
                length, j = read_varlen(e, 2)
                text = e[j:j + length]
                if b"+" in text and text != b"+":
                    fixed.append("%s: %r -> '+'" % (name, text))
                    e = bytes(e[:2]) + write_varlen(1) + b"+"
                elif any(mark in text for mark in GALAXY):
                    now = text
                    for mark in GALAXY:
                        now = now.replace(mark, b" ")
                    fixed.append("%s: %r -> %r, two words sung on one note"
                                 % (name, text, now))
                    e = bytes(e[:2]) + write_varlen(len(now)) + now
                elif _nothing_to_sing(text):
                    if _carries_on(spans, sung, t):
                        fixed.append("%s: %r -> '+', nothing in it to sing, so "
                                     "the note holds the syllable before it"
                                     % (name, text))
                        e = bytes(e[:2]) + write_varlen(1) + b"+"
                    else:
                        fixed.append("%s: dropped %r, nothing in it to sing and "
                                     "no syllable before it to hold"
                                     % (name, text))
                        continue
            out.append((t, e))
        tracks[idx] = out

    if not fixed:
        return fixed

    out = bytearray(b"MThd" + struct.pack(">IHHH", 6, fmt, len(tracks), div))
    for events in tracks:
        body = build_track(events)
        out += b"MTrk" + struct.pack(">I", len(body)) + body
    with open(path, "wb") as fp:
        fp.write(bytes(out))
    return fixed


def keep_only_parts(path, keep):
    fmt, div, tracks = read_mid(path)

    dropped = []
    kept = []
    for events in tracks:
        name = track_name(events)
        part = PART_FOR_TRACK.get(name.upper())
        if part and part not in keep:
            dropped.append((name, part))
            continue
        kept.append(events)
    if not dropped:
        return []

    out = bytearray(b"MThd" + struct.pack(">IHHH", 6, fmt, len(kept), div))
    for events in kept:
        body = build_track(events)
        out += b"MTrk" + struct.pack(">I", len(body)) + body
    with open(path, "wb") as fp:
        fp.write(bytes(out))
    return ["dropped %s before the chart is built: this song offers no %s"
            % (", ".join(name for name, _ in dropped),
               ", ".join(sorted({part for _, part in dropped})))]


PHRASE_PITCHES = (105, 106)


def fix_vocal_phrases(path):
    fmt, div, tracks = read_mid(path)

    fixed = []
    for idx, events in enumerate(tracks):
        name = track_name(events).upper()
        if "VOCALS" not in name and not name.startswith("HARM"):
            continue

        depth = dict.fromkeys(PHRASE_PITCHES, 0)
        out = []
        merged = 0
        for tick, ev in events:
            pitch = ev[1] if is_note(ev) else None
            if pitch in depth:
                if note_on(ev):
                    depth[pitch] += 1
                    if depth[pitch] > 1:
                        merged += 1
                        continue
                else:
                    depth[pitch] = max(0, depth[pitch] - 1)
                    if depth[pitch] > 0:
                        continue
            out.append((tick, ev))
        if merged:
            tracks[idx] = out
            fixed.append("%s: folded %d phrase%s into the one it was nested in"
                         % (name, merged, "" if merged == 1 else "s"))

    if not fixed:
        return fixed

    out = bytearray(b"MThd" + struct.pack(">IHHH", 6, fmt, len(tracks), div))
    for events in tracks:
        body = build_track(events)
        out += b"MTrk" + struct.pack(">I", len(body)) + body
    with open(path, "wb") as fp:
        fp.write(bytes(out))
    return fixed


MAX_CHORD = 3
CHORD_TRACKS = ("PART GUITAR", "PART BASS", "PART RHYTHM")


def fix_wide_chords(path):
    fmt, div, tracks = read_mid(path)

    fixed = []
    for idx, events in enumerate(tracks):
        name = track_name(events).upper()
        if name not in CHORD_TRACKS:
            continue

        drop = set()
        for base in DIFF_BASES.values():
            chords = {}
            for tick, ev in events:
                if note_on(ev) and base <= ev[1] <= base + 4:
                    chords.setdefault(tick, []).append(ev[1])
            for tick, pitches in chords.items():
                for pitch in sorted(pitches)[MAX_CHORD:]:
                    drop.add((tick, pitch))
        if not drop:
            continue

        out = []
        dropping = set()
        for tick, ev in events:
            if note_on(ev) and (tick, ev[1]) in drop:
                dropping.add(ev[1])
                continue
            if is_note(ev) and not note_on(ev) and ev[1] in dropping:
                dropping.discard(ev[1])
                continue
            out.append((tick, ev))
        tracks[idx] = out
        count = len({tick for tick, _ in drop})
        fixed.append("%s: trimmed %d chord%s to the three gems RB2 can play"
                     % (name, count, "" if count == 1 else "s"))

    if not fixed:
        return fixed

    out = bytearray(b"MThd" + struct.pack(">IHHH", 6, fmt, len(tracks), div))
    for events in tracks:
        body = build_track(events)
        out += b"MTrk" + struct.pack(">I", len(body)) + body
    with open(path, "wb") as fp:
        fp.write(bytes(out))
    return fixed


def write_mid(path, fmt, div, tracks):
    out = bytearray(b"MThd" + struct.pack(">IHHH", 6, fmt, len(tracks), div))
    for events in tracks:
        body = build_track(events)
        out += b"MTrk" + struct.pack(">I", len(body)) + body
    with open(path, "wb") as fp:
        fp.write(bytes(out))


CODA_TEXT = b"[coda]"
SOLO_PITCH = 103
BRE_PITCHES = tuple(range(120, 125))
BRE_TRACKS = ("PART GUITAR", "PART BASS", "PART DRUMS")
PHRASE_PITCHES = (105, 106)
SUNG_PITCHES = tuple(range(36, 85))
VOCAL_TRACKS = ("PART VOCALS", "HARM1", "HARM2", "HARM3")


def coda_tick(tracks):
    for events in tracks:
        if track_name(events) != "EVENTS":
            continue
        for tick, ev in events:
            if (event_text(ev) or b"").strip() == CODA_TEXT:
                return tick
    return None


def fix_coda_overrun(path):
    fmt, div, tracks = read_mid(path)
    coda = coda_tick(tracks)
    if coda is None:
        return []

    report = []
    for idx, events in enumerate(tracks):
        name = track_name(events)
        vocal = name in VOCAL_TRACKS
        if not vocal and name not in BRE_TRACKS:
            continue
        marks = PHRASE_PITCHES if vocal else (SOLO_PITCH,)

        out, opened, orphan = [], {}, set()
        pulled = dropped = 0
        for tick, ev in events:
            if is_note(ev):
                pitch = ev[1]
                if note_on(ev):
                    if vocal and pitch in SUNG_PITCHES and tick >= coda:
                        orphan.add(pitch)
                        dropped += 1
                        while out and out[-1][0] == tick \
                                and (event_text(out[-1][1]) or b"[")[:1] != b"[":
                            out.pop()
                        continue
                    opened[pitch] = tick
                else:
                    if pitch in orphan:
                        orphan.discard(pitch)
                        continue
                    began = opened.pop(pitch, None)
                    over = tick >= coda if pitch in marks else tick > coda
                    if over and began is not None and began < coda - 1 \
                            and (pitch in marks or pitch in SUNG_PITCHES):
                        tick = coda - 1
                        pulled += 1
            out.append((tick, ev))

        if not (pulled or dropped):
            continue
        tracks[idx] = sorted(out, key=lambda pair: pair[0])
        said = []
        if pulled:
            said.append("pulled %d %s back in front of the [coda]"
                        % (pulled, "solo" if not vocal else "phrase"
                           if pulled == 1 else "phrases"))
        if dropped:
            said.append("dropped %d syllable%s written past it"
                        % (dropped, "" if dropped == 1 else "s"))
        report.append("%s: %s" % (name, " and ".join(said)))

    if report:
        write_mid(path, fmt, div, tracks)
    return report


def fix_big_rock_ending(path):
    fmt, div, tracks = read_mid(path)
    coda = coda_tick(tracks)
    if coda is None:
        return []

    found = {}
    for idx, events in enumerate(tracks):
        if track_name(events) not in BRE_TRACKS:
            continue
        opened = {}
        for at, (tick, ev) in enumerate(events):
            if not (is_note(ev) and ev[1] in BRE_PITCHES):
                continue
            if note_on(ev):
                opened[ev[1]] = (at, tick)
            elif ev[1] in opened:
                start_at, start_tick = opened.pop(ev[1])
                if tick > coda:
                    found.setdefault(idx, []).append(
                        (start_at, start_tick, at, tick))

    starts = {s for lanes in found.values() for _, s, _, _ in lanes}
    ends = {e for lanes in found.values() for _, _, _, e in lanes}
    if len(starts) <= 1 and len(ends) <= 1:
        return []

    start = coda if len(starts) > 1 else starts.pop()
    end = max(ends)

    report = []
    for idx, lanes in found.items():
        events = list(tracks[idx])
        gap = 0
        for start_at, start_tick, end_at, end_tick in lanes:
            events[start_at] = (start, events[start_at][1])
            events[end_at] = (end, events[end_at][1])
            gap = max(gap, end - end_tick, start_tick - start)
        if not gap:
            continue
        tracks[idx] = sorted(events, key=lambda pair: pair[0])
        report.append("%s: stretched its big rock ending %d tick%s so every "
                      "lane ends with the others"
                      % (track_name(events), gap, "" if gap == 1 else "s"))

    if report:
        write_mid(path, fmt, div, tracks)
    return report


def _phrase_spans(events, pitch):
    opened, out = [], []
    for at, (tick, ev) in enumerate(events):
        if not (is_note(ev) and ev[1] == pitch):
            continue
        if note_on(ev):
            opened.append((at, tick))
        elif opened:
            start_at, start_tick = opened.pop(0)
            out.append((start_at, start_tick, at, tick))
    return out


def fix_shared_phrases(path):
    fmt, div, tracks = read_mid(path)

    report = []
    for idx, events in enumerate(tracks):
        name = track_name(events)
        if name not in VOCAL_TRACKS:
            continue

        events = list(events)
        matched = 0
        for mine in _phrase_spans(events, 105):
            for theirs in _phrase_spans(events, 106):
                start = min(mine[1], theirs[1])
                end = max(mine[3], theirs[3])
                if mine[1] >= theirs[3] or theirs[1] >= mine[3]:
                    continue
                if mine[1] == theirs[1] and mine[3] == theirs[3]:
                    continue
                for start_at, _, end_at, _ in (mine, theirs):
                    events[start_at] = (start, events[start_at][1])
                    events[end_at] = (end, events[end_at][1])
                matched += 1
        if not matched:
            continue
        tracks[idx] = sorted(events, key=lambda pair: pair[0])
        report.append("%s: gave %s the same span, which Magma will not have "
                      "overlap"
                      % (name, "1 phrase and the second singer's copy of it"
                         if matched == 1 else
                         "%d phrases and the second singer's copies of them"
                         % matched))

    if report:
        write_mid(path, fmt, div, tracks)
    return report


def fix_notes_in_phrases(path):
    fmt, div, tracks = read_mid(path)

    report = []
    for idx, events in enumerate(tracks):
        name = track_name(events)
        if name not in VOCAL_TRACKS:
            continue

        opened, spans = {}, {105: [], 106: []}
        for tick, ev in events:
            if not is_note(ev):
                continue
            if note_on(ev):
                opened.setdefault(ev[1], []).append(tick)
                continue
            starts = opened.get(ev[1]) or []
            began = starts.pop(0) if starts else None
            if began is not None and ev[1] in spans:
                spans[ev[1]].append((began, tick))
        for seen in spans.values():
            seen.sort()

        def phrase_end(at):
            ends = [e for seen in spans.values() for s, e in seen
                    if s <= at < e]
            return min(ends) if ends else None

        out, began_at, trimmed = [], {}, 0
        for tick, ev in events:
            if is_note(ev) and ev[1] in SUNG_PITCHES:
                if note_on(ev):
                    began_at[ev[1]] = tick
                else:
                    began = began_at.pop(ev[1], None)
                    end = phrase_end(began) if began is not None else None
                    if end is not None and tick > end:
                        tick = end
                        trimmed += 1
            out.append((tick, ev))
        if not trimmed:
            continue
        tracks[idx] = sorted(out, key=lambda pair: pair[0])
        report.append("%s: ended %d note%s with the phrase holding it, which "
                      "Magma will not have one hang out of"
                      % (name, trimmed, "" if trimmed == 1 else "s"))

    if report:
        write_mid(path, fmt, div, tracks)
    return report


END_TEXT = b"[end]"
END_ROOM_BEATS = 1


def fix_end_marker(path):
    fmt, div, tracks = read_mid(path)

    def marker(ev):
        return (event_text(ev) or b"").strip() == END_TEXT

    ends = [tick for events in tracks for tick, ev in events if marker(ev)]
    if not ends:
        return []
    last = max((tick for events in tracks for tick, ev in events
                if not is_end_of_track(ev) and not marker(ev)), default=0)
    target = last + div * END_ROOM_BEATS
    if len(ends) == 1 and ends[0] >= target:
        return []

    home = next(idx for idx, events in enumerate(tracks)
                if any(marker(ev) for _, ev in events))
    for idx, events in enumerate(tracks):
        out = [(tick, ev) for tick, ev in events
               if not marker(ev) and not is_end_of_track(ev)]
        if idx == home:
            out.append((target, text_event(END_TEXT)))
        out.sort(key=lambda pair: pair[0])
        stop = max([target if idx == home else 0]
                   + [tick for tick, _ in out])
        out.append((stop, b"\xFF\x2F\x00"))
        tracks[idx] = out

    write_mid(path, fmt, div, tracks)
    if len(ends) > 1:
        return ["kept one [end] marker of %d and moved it past the last event, "
                "which Magma insists nothing follows" % len(ends)]
    return ["moved [end] a beat later, to %.1f beats past the last event, which "
            "Magma insists nothing follows" % ((target - last) / float(div))]


VOCAL_LOW, VOCAL_HIGH = 36, 84
LYRIC_SNAP_BEAT = 4


def _vocal_notes(events):
    notes, open_at = [], {}
    for idx, (tick, ev) in enumerate(events):
        if not is_note(ev) or not VOCAL_LOW <= ev[1] <= VOCAL_HIGH:
            continue
        if note_on(ev):
            open_at.setdefault(ev[1], []).append((tick, idx))
        elif open_at.get(ev[1]):
            start, start_idx = open_at[ev[1]].pop(0)
            notes.append([start, tick, start_idx, idx])
    notes.sort()
    return notes


def fix_vocal_notes(path):
    fmt, div, tracks = read_mid(path)
    snap = max(1, div // LYRIC_SNAP_BEAT)

    fixed = []
    for idx, events in enumerate(tracks):
        name = track_name(events).upper()
        if "VOCALS" not in name and not name.startswith("HARM"):
            continue

        notes = _vocal_notes(events)
        if not notes:
            continue
        lyrics = [(tick, i) for i, (tick, ev) in enumerate(events)
                  if (event_text(ev) or b"[").lstrip()[:1] != b"["]
        starts = {n[0] for n in notes}
        taken = starts & {tick for tick, _ in lyrics}

        moved = {}
        for tick, i in lyrics:
            if tick in starts:
                continue
            near = [n[0] for n in notes
                    if abs(n[0] - tick) <= snap and n[0] not in taken]
            if not near:
                continue
            to = min(near, key=lambda start: (abs(start - tick), start))
            moved[i] = to
            taken.add(to)
        sung = {tick for tick, i in lyrics} | set(moved.values())

        drop = set()
        for note in notes:
            if note[0] not in sung:
                drop.add(note[2])
                drop.add(note[3])
        kept = [n for n in notes if n[2] not in drop]

        shortened = {}
        for note, after in zip(kept, kept[1:]):
            if note[1] > after[0]:
                shortened[note[3]] = after[0]

        if not (moved or drop or shortened):
            continue

        out = []
        for i, (tick, ev) in enumerate(events):
            if i in drop:
                continue
            out.append((moved.get(i, shortened.get(i, tick)), ev))
        out.sort(key=lambda pair: (pair[0], _vocal_order(pair[1])))
        tracks[idx] = out

        said = []
        if moved:
            said.append("moved %d lyric%s onto the note it belongs to"
                        % (len(moved), "" if len(moved) == 1 else "s"))
        if drop:
            said.append("dropped %d note%s with nothing to sing on it"
                        % (len(drop) // 2, "" if len(drop) == 2 else "s"))
        if shortened:
            said.append("shortened %d note%s that ran into the next"
                        % (len(shortened), "" if len(shortened) == 1 else "s"))
        fixed.append("%s: %s" % (name, ", ".join(said)))

    if fixed:
        write_mid(path, fmt, div, tracks)
    return fixed


def _vocal_order(ev):
    if is_note(ev) and not note_on(ev):
        return 0
    if is_end_of_track(ev):
        return 3
    return 1 if not note_on(ev) else 2


def conform(src, dst, do_events=False, do_lighting=False,
            do_order=False, one_tempo=False, rename=None, drum_width=None,
            keep_parts=None):
    fmt, div, tracks = read_mid(src)

    report = []
    for idx, events in enumerate(tracks):
        name = track_name(events)

        if do_events and name == "EVENTS":
            before = len(events)
            events = [(t, e) for t, e in events if not is_note(e)]
            report.append("EVENTS: dropped %d note events" % (before - len(events)))

        if do_lighting and name == "VENUE":
            fixed = 0
            out = []
            for t, e in events:
                if e[0] == 0xFF and e[1] == 0x01:
                    length, j = read_varlen(e, 2)
                    text = e[j:j + length]
                    if text.strip() == b"[lighting ()]":
                        e = b"\xFF\x01" + write_varlen(len(LIGHTING_FALLBACK)) \
                            + LIGHTING_FALLBACK
                        fixed += 1
                out.append((t, e))
            events = out
            if fixed:
                report.append("VENUE: replaced %d empty [lighting ()] events"
                              % fixed)

        if drum_width and name == "PART DRUMS":
            mode = DRUM_MODE_FOR_WIDTH.get(drum_width)
            if mode is None:
                report.append("PART DRUMS: no known mix mode for %d drum "
                              "channels, left alone" % drum_width)
            else:
                want = b"drums%d]" % mode
                changed = 0
                out = []
                for t, e in events:
                    if e[0] == 0xFF and e[1] == 0x01:
                        length, j = read_varlen(e, 2)
                        text = e[j:j + length]
                        m = MIX_EVENT.fullmatch(text.strip())
                        if m and not text.strip().endswith(want):
                            fixed = b"[mix %s drums%d]" % (m.group(1), mode)
                            e = b"\xFF\x01" + write_varlen(len(fixed)) + fixed
                            changed += 1
                    out.append((t, e))
                events = out
                if changed:
                    report.append("PART DRUMS: retargeted %d drum mix events to "
                                  "drums%d for a %d-channel submix"
                                  % (changed, mode, drum_width))

        if one_tempo and idx == 0:
            seen = False
            out = []
            for t, e in events:
                if e[0] == 0xFF and e[1] == 0x51:
                    if seen:
                        continue
                    seen = True
                out.append((t, e))
            if len(out) != len(events):
                report.append("tempo track: kept only the first tempo (%d dropped)"
                              % (len(events) - len(out)))
            events = out

        if rename and idx == 0:
            payload = rename.encode("latin-1")
            out = [(t, e) for t, e in events
                   if not (e[0] == 0xFF and e[1] == 0x03)]
            out.insert(0, (0, b"\xFF\x03" + write_varlen(len(payload)) + payload))
            events = out
            report.append("tempo track: renamed to %r" % rename)

        tracks[idx] = events

    if keep_parts is not None:
        dropped, kept = [], []
        for events in tracks:
            name = track_name(events)
            part = PART_FOR_TRACK.get(name.upper())
            if part and part not in keep_parts:
                dropped.append((name, part))
                continue
            kept.append(events)
        tracks = kept
        if dropped:
            report.append(
                "dropped %s: the song does not offer %s"
                % (", ".join(name for name, _ in dropped),
                   ", ".join(sorted({part for _, part in dropped}))))

    if do_order:
        first = tracks[0]
        rest = tracks[1:]
        by_name = {track_name(t): t for t in rest}
        ordered = [by_name.pop(n) for n in RETAIL_ORDER if n in by_name]
        ordered += list(by_name.values())
        if [track_name(t) for t in rest] != [track_name(t) for t in ordered]:
            report.append("reordered tracks to retail order")
        tracks = [first] + ordered

    out = bytearray(b"MThd" + struct.pack(">IHHH", 6, fmt, len(tracks), div))
    for events in tracks:
        body = build_track(events)
        out += b"MTrk" + struct.pack(">I", len(body)) + body

    with open(dst, "wb") as fp:
        fp.write(bytes(out))
    return report
