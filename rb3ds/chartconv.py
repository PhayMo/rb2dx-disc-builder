import bisect
import collections
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .xbd import (BeatMap, Events, Gems, Note, Solo, Track, TRACKS, SOLO_CODE, DIFFS,
                  FLAG_OD, FLAG_OD_END)


class TempoMap:
    def __init__(self, resolution, tempos, timesigs):
        self.res = resolution
        tempos = sorted(tempos) or [(0, 500000)]
        if tempos[0][0] != 0:
            tempos.insert(0, (0, 500000))
        self.tempos = tempos
        self._ms = [0.0]
        for i in range(1, len(tempos)):
            t0, us = tempos[i - 1]
            self._ms.append(self._ms[-1] + (tempos[i][0] - t0) * us / 1000.0 / resolution)
        timesigs = sorted(timesigs) or [(0, 4, 4)]
        if timesigs[0][0] != 0:
            timesigs.insert(0, (0, 4, 4))
        self.timesigs = timesigs
        self._ticks = [t for t, _ in tempos]

    def ms(self, tick):
        i = bisect.bisect_right(self._ticks, tick) - 1
        t0, us = self.tempos[i]
        return self._ms[i] + (tick - t0) * us / 1000.0 / self.res

    def beats(self, end_tick):
        out = []
        for k, (t0, num, den) in enumerate(self.timesigs):
            t1 = self.timesigs[k + 1][0] if k + 1 < len(self.timesigs) else end_tick + self.res * 8
            step = self.res * 4 // den
            if den == 8 and num % 3 == 0 and num > 3:
                step = self.res * 3 // 2
                per_measure = num // 3
            else:
                per_measure = num
            tick = t0
            i = 0
            while tick < t1 and tick <= end_tick + self.res * 4:
                out.append((tick, i % per_measure == 0))
                tick += step
                i += 1
        return out


@dataclass
class RawNote:
    tick: int
    end: int
    frets: frozenset


@dataclass
class RawPart:
    diffs: Dict[str, List[RawNote]] = field(default_factory=dict)
    od: List[tuple] = field(default_factory=list)
    solos: List[tuple] = field(default_factory=list)
    phrases: List[tuple] = field(default_factory=list)
    lanes: bool = False


@dataclass
class RawSong:
    tempo: TempoMap
    parts: Dict[str, RawPart]
    beat_ticks: Optional[List[tuple]] = None
    end_tick: Optional[int] = None
    meta: dict = field(default_factory=dict)


MIDI_DIFF_BASE = {'easy': 60, 'normal': 72, 'hard': 84, 'expert': 96}
MIDI_PARTS = {
    'PART GUITAR': 'guitar', 'T1 GEMS': 'guitar', 'PART BASS': 'bass', 'PART DRUMS': 'drums',
    'PART VOCALS': 'vocals', 'PART KEYS': 'keys', 'PART RHYTHM': 'rhythm', 'PART GUITAR COOP': 'coop',
}


def parse_midi(path):
    import mido
    mid = mido.MidiFile(path, clip=True)
    res = mid.ticks_per_beat
    tempos, sigs = [], []
    parts = {}
    beat_ticks = None
    end_tick = None
    prokeys = {}
    for ti, track in enumerate(mid.tracks):
        name = None
        abs_t = 0
        events = []
        for msg in track:
            abs_t += msg.time
            if msg.type == 'track_name':
                name = msg.name.strip().upper()
            elif msg.type == 'set_tempo':
                tempos.append((abs_t, msg.tempo))
            elif msg.type == 'time_signature':
                sigs.append((abs_t, msg.numerator, msg.denominator))
            events.append((abs_t, msg))
        if name in ('BEAT',):
            bt = []
            for t, m in events:
                if m.type == 'note_on' and m.velocity > 0 and m.note in (12, 13):
                    bt.append((t, m.note == 12))
            beat_ticks = sorted(set(bt)) or None
        elif name == 'EVENTS':
            for t, m in events:
                if m.type in ('text', 'lyrics', 'marker') and m.text.strip() in ('[end]', 'end'):
                    end_tick = t
        elif name in MIDI_PARTS:
            parts[MIDI_PARTS[name]] = _midi_part(MIDI_PARTS[name], events)
        elif name in PRO_KEYS_TRACKS:
            prokeys[PRO_KEYS_TRACKS[name]] = events
    if prokeys:
        parts['prokeys'] = _pro_keys_part(prokeys)
    tm = TempoMap(res, tempos, [(t, n, d) for t, n, d in sigs])
    return RawSong(tm, parts, beat_ticks, end_tick)


PRO_KEYS_TRACKS = {'PART REAL_KEYS_X': 'expert', 'PART REAL_KEYS_H': 'hard',
                   'PART REAL_KEYS_M': 'normal', 'PART REAL_KEYS_E': 'easy'}


def _pro_keys_part(tracks):
    part = RawPart()
    for diff, events in tracks.items():
        notes = _midi_notes(events)
        keys = sorted((s, e, p) for p, s, e in notes if 48 <= p <= 72)
        if diff == 'expert' or not part.od:
            part.od = sorted((s, e) for p, s, e in notes if p == 116)
            part.solos = sorted((s, e) for p, s, e in notes if p == 115 or p == 103)
        if not keys:
            continue
        starts = [s for s, _, _ in keys]
        out = []
        win = 12
        for i, (s, e, p) in enumerate(keys):
            lo_i, hi_i = max(0, i - win), min(len(keys), i + win + 1)
            ps = [q for _, _, q in keys[lo_i:hi_i]]
            lo, hi = min(ps), max(ps)
            if hi - lo < 5:
                mid = (hi + lo) / 2
                lo, hi = mid - 2.5, mid + 2.5
            lane = int(min(4, max(0, (p - lo) * 5 / (hi - lo + 1))))
            out.append((s, e, lane))
        part.diffs[diff] = _group(out)
    return part


def _midi_notes(events):
    open_ = {}
    out = []
    for t, m in events:
        if m.type == 'note_on' and m.velocity > 0:
            if m.note in open_:
                out.append((m.note, open_[m.note], t))
            open_[m.note] = t
        elif m.type in ('note_off', 'note_on'):
            if m.note in open_:
                out.append((m.note, open_.pop(m.note), t))
    for n, s in open_.items():
        out.append((n, s, s))
    return out


def _group(notes):
    by = {}
    for tick, end, fret in notes:
        if tick in by:
            e, fs = by[tick]
            by[tick] = (max(e, end), fs | {fret})
        else:
            by[tick] = (end, {fret})
    return [RawNote(t, by[t][0], frozenset(by[t][1])) for t in sorted(by)]


def _midi_part(kind, events):
    part = RawPart()
    notes = _midi_notes(events)
    if kind == 'vocals':
        vn = [(s, e, p) for p, s, e in notes if 36 <= p <= 84]
        part.diffs['expert'] = [RawNote(s, e, frozenset([p])) for s, e, p in sorted(vn)]
        part.phrases = sorted((s, e) for p, s, e in notes if p in (105, 106))
        part.od = sorted((s, e) for p, s, e in notes if p == 116)
        return part
    for diff, base in MIDI_DIFF_BASE.items():
        sel = [(s, e, p - base) for p, s, e in notes if base <= p <= base + 4]
        if sel:
            part.diffs[diff] = _group(sel)
    part.od = sorted((s, e) for p, s, e in notes if p == 116)
    part.solos = sorted((s, e) for p, s, e in notes if p == 103)
    return part


CHART_INSTR = {'Single': 'guitar', 'DoubleBass': 'bass', 'Drums': 'drums', 'DoubleRhythm': 'rhythm',
               'Keyboard': 'keys', 'DoubleGuitar': 'coop'}
CHART_DIFF = {'Easy': 'easy', 'Medium': 'normal', 'Hard': 'hard', 'Expert': 'expert'}


def parse_chart(path):
    text = open(path, 'r', encoding='utf-8-sig', errors='replace').read()
    sections = {}
    for m in re.finditer(r'\[([^\]]+)\]\s*\{(.*?)\}', text, re.S):
        sections[m.group(1).strip()] = [ln.strip() for ln in m.group(2).splitlines() if ln.strip()]
    meta = {}
    for ln in sections.get('Song', []):
        if '=' in ln:
            k, v = ln.split('=', 1)
            meta[k.strip()] = v.strip().strip('"')
    res = int(float(meta.get('Resolution', 192)))
    tempos, sigs = [], []
    for ln in sections.get('SyncTrack', []):
        m = re.match(r'(\d+)\s*=\s*(\w+)\s+(\d+)(?:\s+(\d+))?', ln)
        if not m:
            continue
        tick, kind, a, b = int(m.group(1)), m.group(2), int(m.group(3)), m.group(4)
        if kind == 'B' and a > 0:
            tempos.append((tick, int(round(60_000_000_000 / a))))
        elif kind == 'TS':
            sigs.append((tick, a, 2 ** int(b) if b else 4))
    parts = {}
    end_tick = None
    for ln in sections.get('Events', []):
        m = re.match(r'(\d+)\s*=\s*E\s+"?([^"]*)"?', ln)
        if m and m.group(2).strip() == 'end':
            end_tick = int(m.group(1))
    for sec, lines in sections.items():
        for dname, diff in CHART_DIFF.items():
            if sec.startswith(dname) and sec[len(dname):] in CHART_INSTR:
                kind = CHART_INSTR[sec[len(dname):]]
                part = parts.setdefault(kind, RawPart())
                notes = []
                od = []
                solo_start = None
                for ln in lines:
                    m = re.match(r'(\d+)\s*=\s*(\w)\s+(\S+)(?:\s+(\d+))?', ln)
                    if not m:
                        continue
                    tick, typ, a, ln_ = int(m.group(1)), m.group(2), m.group(3), int(m.group(4) or 0)
                    if typ == 'N':
                        fret = int(a)
                        if kind == 'drums':
                            if fret <= 4:
                                notes.append((tick, tick + ln_, fret))
                        elif fret <= 4:
                            notes.append((tick, tick + ln_, fret))
                        elif fret == 7:
                            notes.append((tick, tick + ln_, 0))
                    elif typ == 'S' and a == '2':
                        od.append((tick, tick + ln_))
                    elif typ == 'E':
                        if a == 'solo':
                            solo_start = tick
                        elif a == 'soloend' and solo_start is not None:
                            part.solos.append((solo_start, tick))
                            solo_start = None
                if notes:
                    part.diffs[diff] = _group(notes)
                if od and not part.od:
                    part.od = od
    tm = TempoMap(res, tempos, sigs)
    song = RawSong(tm, parts, None, end_tick, meta)
    return song


def guitar_lanes(frets):
    f = set(frets)
    if 4 in f:
        if 0 not in f:
            f = {x - 1 for x in f}
        else:
            f.discard(4)
            f.add(3)
    m = 0
    for x in f:
        m |= 1 << min(max(x, 0), 3)
    return m or 1


LEFT, RIGHT = 0b0011, 0b1100
MIN_GAP_MS = {'easy': 400, 'normal': 200, 'hard': 110, 'expert': 100}
FAST_MS = 180
SEGMENT_GAP_MS = 700
SEGMENT_MAX = 24


def _side(mask):
    return (LEFT if mask & LEFT else 0) | (RIGHT if mask & RIGHT else 0)


def _fold_maps():
    maps = {}
    for k in range(4):
        maps[k] = [f if f <= k else f - 1 for f in range(5)]
    maps['shift'] = [0, 0, 1, 2, 3]
    maps['plain'] = [0, 1, 2, 3, 3]
    return maps


_FOLD = _fold_maps()


def fold_frets(items):
    out = [None] * len(items)
    segs, start = [], 0
    for i in range(1, len(items) + 1):
        if i == len(items) or items[i][0] - items[i - 1][0] >= SEGMENT_GAP_MS or i - start >= SEGMENT_MAX:
            segs.append((start, i))
            start = i
    for a, b in segs:
        used = set()
        for _, fr in items[a:b]:
            used |= set(fr)
        if 4 not in used:
            fmap = _FOLD['plain']
        elif 0 not in used:
            fmap = _FOLD['shift']
        else:
            moves = collections.Counter()
            for (_, f1), (_, f2) in zip(items[a:b], items[a + 1:b]):
                for x in f1:
                    for y in f2:
                        if abs(x - y) == 1:
                            moves[min(x, y)] += 1
            counts = collections.Counter(x for _, fr in items[a:b] for x in fr)
            k = min(range(4), key=lambda k: (moves[k], counts[k] + counts[k + 1], -k))
            fmap = _FOLD[k]
        for i in range(a, b):
            out[i] = {fmap[min(max(f, 0), 4)] for f in items[i][1]}
    return out


def make_playable(times, lane_sets, pitches, diff):
    min_gap = MIN_GAP_MS[diff]
    out = []
    last_t = None
    prev_mask = prev_pitch = None
    for i, (t, lanes, p) in enumerate(zip(times, lane_sets, pitches)):
        if last_t is not None and t - last_t < min_gap:
            continue
        lanes = sorted(lanes)
        if diff == 'easy':
            lanes = lanes[:1] if len(lanes) == 1 else [lanes[-1]]
        if len(lanes) >= 2:
            lo, hi = lanes[0], lanes[-1]
            if hi <= 1:
                hi = 2
            elif lo >= 2:
                lo = 1
            mask = (1 << lo) | (1 << hi)
        else:
            lane = lanes[0]
            mask = 1 << lane
            if prev_mask is not None and t - last_t < FAST_MS and _side(prev_mask) == _side(mask) \
                    and bin(prev_mask).count('1') == 1:
                prev_lane = prev_mask.bit_length() - 1
                up = p > prev_pitch
                down = p < prev_pitch
                if _side(prev_mask) == LEFT:
                    lane = 3 if up and p - prev_pitch >= 2 else 2 if up else (prev_lane ^ 2)
                else:
                    lane = 0 if down and prev_pitch - p >= 2 else 1 if down else (prev_lane ^ 2)
                mask = 1 << lane
        out.append((i, mask))
        last_t, prev_mask, prev_pitch = t, mask, p
    return out


HAND_REST_MS = {'easy': 400, 'normal': 250, 'hard': 180, 'expert': 180}
_OTHER_HAND = {0: 3, 1: 2, 2: 1, 3: 0}


def drum_playable(times, lane_sets, diff):
    min_gap = MIN_GAP_MS[diff]
    rest = HAND_REST_MS[diff]
    last_hand = [-10 ** 9, -10 ** 9]
    last_t = None
    out = []
    for i, (t, lanes) in enumerate(zip(times, lane_sets)):
        if last_t is not None and t - last_t < min_gap:
            continue
        comps = sorted(lanes)
        if diff == 'easy' or len(comps) == 1:
            lane = comps[-1] if diff == 'easy' else comps[0]
            h = lane >> 1
            if t - last_hand[h] < rest and last_hand[1 - h] < last_hand[h]:
                lane = _OTHER_HAND[lane]
            mask = 1 << lane
        else:
            a, b = comps[0], comps[-1]
            if (a >> 1) == (b >> 1):
                if a < 2:
                    b = _OTHER_HAND[b]
                else:
                    a = _OTHER_HAND[a]
            mask = (1 << a) | (1 << b)
        for h in (0, 1):
            if mask & (0b11 << 2 * h):
                last_hand[h] = t
        out.append((i, mask))
        last_t = t
    return out


def drum_lanes(frets):
    bits = set()
    for x in frets:
        bits.add({0: 0, 1: 1, 2: 2, 3: 3, 4: 3}.get(x, 3))
    if len(bits) > 2:
        hand = [b for b in (1, 3, 2) if b in bits]
        bits = ({0} if 0 in bits else set()) | set(hand[:2 - (1 if 0 in bits else 0)])
    m = 0
    for b in bits:
        m |= 1 << b
    return m


def reduce_notes(notes, res, min_gap_beats, max_chord):
    out = []
    last = None
    gap = int(res * min_gap_beats)
    for n in notes:
        if last is not None and n.tick - last < gap:
            continue
        frets = sorted(n.frets)
        if len(frets) > max_chord:
            frets = [frets[0], frets[-1]][:max_chord] if max_chord > 1 else [frets[0]]
        out.append(RawNote(n.tick, n.end, frozenset(frets)))
        last = n.tick
    return out


REDUCE = {'hard': (0.25, 2), 'normal': (0.5, 2), 'easy': (1.0, 1)}


def fill_difficulties(part, res, kind):
    order = ['expert', 'hard', 'normal', 'easy']
    src = None
    for d in order:
        if d in part.diffs and part.diffs[d]:
            src = d
            break
    if src is None:
        return False
    for i, d in enumerate(order):
        if d not in part.diffs or not part.diffs[d]:
            higher = next((h for h in order[:i][::-1] if h in part.diffs and part.diffs[h]), src)
            gap, chord = REDUCE[d]
            if kind == 'drums':
                chord = 2 if d != 'easy' else 1
            part.diffs[d] = reduce_notes(part.diffs[higher], res, gap, chord)
    return True


def vocal_lanes(part):
    notes = part.diffs.get('expert', [])
    if part.lanes:
        return [RawNote(n.tick, n.end, frozenset([min(n.frets)])) for n in notes]
    phrases = part.phrases or []
    out = []
    pi = 0
    for n in notes:
        while pi < len(phrases) and phrases[pi][1] < n.tick:
            pi += 1
        if pi < len(phrases) and phrases[pi][0] <= n.tick <= phrases[pi][1]:
            lo_t, hi_t = phrases[pi]
        else:
            lo_t, hi_t = n.tick - 1, n.tick + 1
        group = [x for x in notes if lo_t <= x.tick <= hi_t] or [n]
        ps = [next(iter(x.frets)) for x in group]
        lo, hi = min(ps), max(ps)
        p = next(iter(n.frets))
        lane = 0 if hi == lo else min(3, int((p - lo) * 4 / (hi - lo + 1)))
        out.append(RawNote(n.tick, n.end, frozenset([lane])))
    return out


KEYS_MODES = {
    'auto': 'Auto (merge into guitar)',
    'merge_guitar': 'Merge into guitar',
    'merge_bass': 'Merge into bass',
    'replace_guitar': 'Replace guitar',
    'replace_bass': 'Replace bass',
    'off': 'Ignore keys',
}


def _has_notes(part):
    return part is not None and any(part.diffs.values())


def keys_source(song):
    for k in ('keys', 'prokeys'):
        if _has_notes(song.parts.get(k)):
            return k
    return None


def keys_plan(song, mode='auto'):
    if mode == 'off' or keys_source(song) is None:
        return None, None
    if mode == 'auto':
        mode = 'merge_guitar'
    action, target = mode.split('_', 1)
    primary = _primary_source(song, target)
    if action == 'merge' and primary is None:
        action = 'replace'
    return action, target


def _primary_source(song, target):
    names = ('guitar', 'coop') if target == 'guitar' else ('bass', 'rhythm')
    return next((n for n in names if _has_notes(song.parts.get(n))), None)


def keys_merge_measures(song, target):
    ksrc, prim = keys_source(song), _primary_source(song, target)
    if not ksrc or not prim:
        return 0
    end = song.end_tick or max((lst[-1].end for p in song.parts.values() for lst in p.diffs.values() if lst),
                               default=0)
    return merge_parts(song.parts[prim], song.parts[ksrc], song.tempo, end)[1]


def merge_parts(primary, keys, tm, end_tick, min_gap=2):
    downs = [t for t, d in tm.beats(end_tick) if d] or [0]
    nm = len(downs)

    def meas(t):
        return max(0, bisect.bisect_right(downs, t) - 1)

    ref_d = next(d for d in ('expert', 'hard', 'normal', 'easy') if primary.diffs.get(d)) \
        if any(primary.diffs.values()) else None
    busy = [False] * (nm + 1)
    if ref_d:
        for n in primary.diffs[ref_d]:
            busy[meas(n.tick)] = True
    kref = next((d for d in ('expert', 'hard', 'normal', 'easy') if keys.diffs.get(d)), None)
    kbusy = [False] * (nm + 1)
    for n in keys.diffs.get(kref, []):
        kbusy[meas(n.tick)] = True
    zone = [False] * (nm + 1)
    m = 0
    while m <= nm:
        if busy[m]:
            m += 1
            continue
        a = m
        while m <= nm and not busy[m]:
            m += 1
        if (m - a >= min_gap or a == 0 or m > nm) and any(kbusy[a:m]):
            for k in range(a, m):
                zone[k] = True
    out = RawPart()
    for d in DIFFS:
        p_notes, k_notes = primary.diffs.get(d, []), keys.diffs.get(d, [])
        merged = []
        for n in p_notes:
            if zone[meas(n.tick)]:
                continue
            end = n.end
            em = meas(max(n.tick, end - 1))
            for k in range(meas(n.tick) + 1, min(em, nm) + 1):
                if zone[k]:
                    end = downs[k] if k < len(downs) else end
                    break
            merged.append(RawNote(n.tick, end, n.frets))
        merged += [n for n in k_notes if zone[meas(n.tick)]]
        merged.sort(key=lambda n: n.tick)
        if merged:
            out.diffs[d] = merged
    out.od = sorted([r for r in primary.od if not zone[meas(r[0])]] + [r for r in keys.od if zone[meas(r[0])]])
    out.solos = sorted([r for r in primary.solos if not zone[meas(r[0])]] +
                       [r for r in keys.solos if zone[meas(r[0])]])
    ranges = []
    for m in range(nm):
        if zone[m]:
            a = downs[m]
            b = downs[m + 1] if m + 1 < nm else 1 << 40
            if ranges and ranges[-1][1] == a:
                ranges[-1] = (ranges[-1][0], b)
            else:
                ranges.append((a, b))
    out.keys_ranges = ranges
    return out, sum(zone[:nm])


@dataclass
class Converted:
    beatmap: BeatMap
    gems: Dict[str, Gems]
    events: Events
    stats: dict


def convert(song: RawSong, audio_ms: int, offset_ms: int = 0, beatmap_extra: int = 1, keys_mode: str = 'auto'):
    tm = song.tempo
    res = tm.res

    def ms(tick):
        return int(round(tm.ms(tick) + offset_ms))

    parts = dict(song.parts)
    src = {
        'drums': 'drums',
        'bass': _primary_source(song, 'bass'),
        'guitar': _primary_source(song, 'guitar'),
        'vocals': 'vocals' if 'vocals' in parts else None,
    }
    for k in TRACKS:
        s = src[k]
        if s is None or not _has_notes(parts.get(s)):
            src[k] = None
            continue
        if k != 'vocals':
            fill_difficulties(parts[s], res, 'drums' if k == 'drums' else 'guitar')
    last_tick = 0
    for p in parts.values():
        for lst in p.diffs.values():
            if lst:
                last_tick = max(last_tick, lst[-1].end)
    end_tick = song.end_tick or last_tick

    keys_info = {'mode': keys_mode, 'action': None, 'target': None, 'source': None, 'measures': 0}
    keys_ranges_ms = []
    action, target = keys_plan(song, keys_mode)
    if action:
        ksrc = keys_source(song)
        fill_difficulties(parts[ksrc], res, 'guitar')
        keys_info.update(action=action, target=target, source=ksrc)
        if action == 'replace':
            src[target] = ksrc
            keys_ranges_tick = [(0, 1 << 40)]
        else:
            merged, n_meas = merge_parts(parts[src[target]], parts[ksrc], tm, end_tick)
            name = f'{src[target]}+{ksrc}'
            parts[name] = merged
            src[target] = name
            keys_info['measures'] = n_meas
            keys_ranges_tick = merged.keys_ranges
        if target == 'guitar':
            keys_ranges_ms = [(ms(a), ms(b) if b < 1 << 40 else 1 << 40) for a, b in keys_ranges_tick]

    if song.beat_ticks:
        bt = [(t, d) for t, d in song.beat_ticks]
        if bt[0][0] != 0:
            bt.insert(0, (0, True))
        bt[0] = (bt[0][0], True)
    else:
        bt = tm.beats(end_tick)
    beats = [(max(0, ms(t)), d) for t, d in bt]
    if beats and len(beats) > 1:
        step = beats[-1][0] - beats[-2][0] if beats[-1][0] > beats[-2][0] else 500
        downs_i = [i for i, (_, d) in enumerate(beats) if d]
        per = (downs_i[-1] - downs_i[-2]) if len(downs_i) > 1 else 4
        k = len(beats) - (downs_i[-1] if downs_i else 0)
        while beats[-1][0] + step < audio_ms + 2000 and step > 0:
            beats.append((beats[-1][0] + step, k % per == 0))
            k += 1
    beats[0] = (0, True)
    clean = []
    for t, d in beats:
        if clean and t <= clean[-1][0]:
            continue
        clean.append((t, d))
    beats = clean
    downs = [t for t, d in beats if d]
    bm = BeatMap(beats, beatmap_extra)

    def measure_of(t):
        return max(0, bisect.bisect_right(downs, t) - 1)

    def build_track(kind, raw_notes, od, threshold_ticks, diff='expert'):
        notes = []
        od_ms = [(ms(s), ms(e)) for s, e in od]
        if kind == 'drums':
            raw_notes = [rn for rn in raw_notes if drum_lanes(rn.frets)]
        if kind in ('guitar', 'bass', 'drums'):
            times = [ms(rn.tick) for rn in raw_notes]
            if kind == 'drums':
                folded = [{b for b in range(4) if drum_lanes(rn.frets) >> b & 1} for rn in raw_notes]
            else:
                folded = fold_frets([(t, rn.frets) for t, rn in zip(times, raw_notes)])
            pitches = [sum(rn.frets) / max(1, len(rn.frets)) for rn in raw_notes]
            if kind == 'drums':
                plan = drum_playable(times, folded, diff)
            else:
                plan = make_playable(times, folded, pitches, diff)
            raw_notes = [raw_notes[i] for i, _ in plan]
            masks = [m for _, m in plan]
        else:
            masks = [None] * len(raw_notes)
        for k, rn in enumerate(raw_notes):
            t = ms(rn.tick)
            if kind == 'drums':
                lanes = masks[k]
            elif kind == 'vocals':
                lanes = 1 << next(iter(rn.frets))
            else:
                lanes = masks[k]
            sus = 0
            if kind != 'drums' and rn.end - rn.tick >= threshold_ticks:
                sus = max(0, ms(rn.end) - t)
                if k + 1 < len(raw_notes):
                    sus = min(sus, max(0, ms(raw_notes[k + 1].tick) - t - 60))
                sus = min(sus, 0xFFFF)
                if kind == 'vocals' or bin(lanes).count('1') > 1:
                    sus = (sus << 16) | sus
                if sus and (sus & 0xFFFF) < 100:
                    sus = 0
            notes.append(Note(t, sus, 0, 0, lanes, measure_of(t)))
        for s, e in od_ms:
            inside = [n for n in notes if s <= n.time < max(e, s + 1)]
            for n in inside:
                n.flags = FLAG_OD
            if inside:
                inside[-1].flags = FLAG_OD | FLAG_OD_END
        seen = set()
        for n in notes:
            m = n.measure
            if m in seen:
                continue
            seen.add(m)
            mlen = (downs[m + 1] - downs[m]) if m + 1 < len(downs) else 2000
            if abs(n.time - downs[m]) <= mlen / 32 + 1:
                n.downbeat = 1
        return Track(notes, len(set(n.measure for n in notes)))

    gems = {}
    stats = {'tracks': {}, 'generated': []}
    vocal_raw = vocal_lanes(parts[src['vocals']]) if src['vocals'] else None
    for di, diff in enumerate(DIFFS):
        tracks = []
        solos = []
        for kind in TRACKS:
            s = src[kind]
            if kind == 'vocals':
                if vocal_raw is None:
                    tracks.append(None)
                    continue
                raw = vocal_raw
                if diff != 'expert':
                    raw = reduce_notes(raw, res, {'hard': 0.25, 'normal': 0.5, 'easy': 1.0}[diff], 1)
                tr = build_track('vocals', raw, parts[s].od, res // 2)
            elif s is None:
                tracks.append(None)
                continue
            else:
                part = parts[s]
                tr = build_track(kind, part.diffs.get(diff, []), part.od, res // 3, diff)
                for a, b in part.solos:
                    sa, sb = ms(a), ms(b)
                    cnt = sum(1 for n in tr.notes if sa <= n.time <= sb)
                    if cnt:
                        solos.append(Solo(sa, sb, cnt, measure_of(sa), measure_of(sb), SOLO_CODE[kind]))
            tracks.append(tr)
        avail = [t for t in tracks if t is not None and t.notes]
        for i, kind in enumerate(TRACKS):
            if tracks[i] is None or not tracks[i].notes:
                donor_order = {'drums': [2, 1, 3], 'bass': [2, 0, 3], 'guitar': [1, 0, 3], 'vocals': [2, 1, 0]}[kind]
                donor = next((tracks[j] for j in donor_order if tracks[j] is not None and tracks[j].notes), None)
                if donor is None:
                    raise ValueError('The chart has no playable notes')
                notes = []
                for n in donor.notes:
                    lanes = n.lanes if kind != 'drums' else (n.lanes & -n.lanes)
                    sus = 0 if kind == 'drums' else n.sustain & 0xFFFF
                    if sus and (kind == 'vocals' or bin(lanes).count('1') > 1):
                        sus = (sus << 16) | sus
                    notes.append(Note(n.time, sus, n.flags, n.downbeat, lanes, n.measure))
                tracks[i] = Track(notes, donor.measures)
                if diff == 'expert':
                    stats['generated'].append(kind)
        solos.sort(key=lambda s: s.start)
        gems[diff] = Gems(di, tracks, solos)
    for i, kind in enumerate(TRACKS):
        stats['tracks'][kind] = {d: len(gems[d].tracks[i].notes) for d in DIFFS}
    first_note = min(g.tracks[i].notes[0].time for g in gems.values() for i in range(4) if g.tracks[i].notes)
    last_note = max(n.time + (n.sustain & 0xFFFF)
                    for g in gems.values() for i in range(4) for n in g.tracks[i].notes[-1:])
    stats.update(first_note=first_note, last_note=last_note, measures=len(downs),
                 sources={k: src[k] for k in TRACKS}, keys=keys_info)
    ev = make_events(beats, downs, gems['expert'], first_note, last_note, audio_ms, keys_ranges_ms)
    stats['keys']['switches'] = sum(1 for e in ev.events if e[2] == 9 and e[3] == 1)
    return Converted(bm, gems, ev, stats)


CAMERA_PARAMS = [20, 25, 33, 23, 26, 28, 19, 17, 22, 36, 37, 38, 49]


def keys_switch_events(guitar_notes, keys_ranges_ms):
    def is_keys(t):
        return any(a <= t < b for a, b in keys_ranges_ms)
    ev, state = [], None
    for n in guitar_notes:
        k = 1 if is_keys(n.time) else 0
        if k != state:
            ev.append((0 if state is None else n.time, 0, 9, k))
            state = k
    return ev or [(0, 0, 9, 0)]


def make_events(beats, downs, expert, first_note, last_note, audio_ms, keys_ranges_ms=()):
    ev = keys_switch_events(expert.tracks[2].notes, keys_ranges_ms) + \
        [(0, CAMERA_PARAMS[0], 6, 20), (0, 0, 7, 2)]
    for ti in range(4):
        notes = expert.tracks[ti].notes
        active_m = sorted(set(n.measure for n in notes))
        state = None
        for m in range(len(downs)):
            on = any(abs(m - a) <= 1 for a in active_m[bisect.bisect_left(active_m, m - 1):][:3])
            st = 4 if on else 1
            if st != state:
                ev.append((downs[m], 0, ti, st))
                state = st
    for k, m in enumerate(range(0, len(downs), 2)):
        ev.append((downs[m], CAMERA_PARAMS[k % len(CAMERA_PARAMS)], 6, 20))
    lights = [2, 3, 5, 6, 7, 8, 18, 3]
    for k, m in enumerate(range(0, len(downs), 4)):
        ev.append((downs[m], 0, 7, lights[k % len(lights)]))
    ev.append((max(0, first_note - 1000), 0, 10, 0))
    ev.append((last_note, 0, 10, 1))
    ev.append((max(last_note + 1500, audio_ms), 0, 10, 3))
    ev = [e for e in ev if e[0] <= max(last_note + 1500, audio_ms)]
    ev.sort(key=lambda e: e[0])
    return Events(ev)


def load_chart(folder):
    for name in ('notes.mid', 'notes.midi'):
        p = os.path.join(folder, name)
        if os.path.exists(p):
            return parse_midi(p), p
    for f in os.listdir(folder):
        if f.lower().endswith(('.mid', '.midi')):
            return parse_midi(os.path.join(folder, f)), os.path.join(folder, f)
    for f in os.listdir(folder):
        if f.lower().endswith('.chart'):
            return parse_chart(os.path.join(folder, f)), os.path.join(folder, f)
    raise FileNotFoundError('No notes.mid or .chart file found in ' + folder)
