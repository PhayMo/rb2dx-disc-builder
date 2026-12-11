import configparser
import hashlib
import json
import os
import re
import shutil
import time

from . import audio, chartconv
from .xbd import DIFFS, TRACKS

FORMAT_VERSION = 1
CHART_FILES = ['beatmap.xbd', 'events.xbd'] + [d + '.xbd' for d in DIFFS]
AUDIO_FILES = ['drums.adx', 'bass.adx', 'guitar.adx', 'vocals.adx', 'preview.adx']


def read_song_ini(folder):
    meta = {}
    for f in os.listdir(folder):
        if f.lower() == 'song.ini':
            cp = configparser.ConfigParser(strict=False, interpolation=None)
            try:
                cp.read(os.path.join(folder, f), encoding='utf-8-sig')
            except configparser.Error:
                text = open(os.path.join(folder, f), encoding='utf-8-sig', errors='replace').read()
                cp.read_string('[song]\n' + text.split(']', 1)[-1] if ']' in text else '[song]\n' + text)
            for sec in cp.sections():
                for k, v in cp.items(sec):
                    meta[k.strip().lower()] = v.strip()
    return meta


def _int(v, default=0):
    try:
        return int(float(str(v).strip()))
    except (TypeError, ValueError):
        return default


def slug(text):
    s = re.sub(r'[^a-z0-9]+', '', text.lower())
    return s[:24] or 'song'


def strip_tags(s):
    return re.sub(r'<[^>]*>', '', s or '').strip()


class SongPackage:
    def __init__(self, path):
        self.path = path
        with open(os.path.join(path, 'song.json'), encoding='utf-8') as f:
            self.meta = json.load(f)
        self.song_id = self.meta['id']

    def read(self, name):
        with open(os.path.join(self.path, name), 'rb') as f:
            return f.read()

    def art_files(self):
        art = self.meta.get('art_files')
        if not art:
            return None
        return {slot: self.read(fn) for slot, fn in art.items()}

    def cover_path(self):
        p = os.path.join(self.path, self.meta.get('cover') or 'cover.png')
        return p if self.meta.get('cover') and os.path.exists(p) else None

    def set_cover(self, image, custom=True):
        write_cover(self.path, self.meta, image, custom)
        self.save_meta()

    def save_meta(self):
        with open(os.path.join(self.path, 'song.json'), 'w', encoding='utf-8') as f:
            json.dump(self.meta, f, indent=2, ensure_ascii=False)

    def size_bytes(self):
        return sum(os.path.getsize(os.path.join(self.path, f)) for f in AUDIO_FILES + CHART_FILES
                   if os.path.exists(os.path.join(self.path, f)))

    def __repr__(self):
        return f'<SongPackage {self.meta["artist"]} - {self.meta["title"]}>'


ART_PREFIX = 'art_'


def write_cover(dest, meta, image, custom=False):
    from . import art
    from PIL import Image
    for f in os.listdir(dest):
        if f.startswith(ART_PREFIX) or f == 'cover.png':
            os.remove(os.path.join(dest, f))
    meta.pop('art_files', None)
    meta.pop('cover', None)
    meta.pop('cover_custom', None)
    if image is None:
        return
    if not isinstance(image, Image.Image):
        image = Image.open(image)
    image = image.convert('RGB')
    if max(image.size) > 512:
        image.thumbnail((512, 512), Image.LANCZOS)
    image.save(os.path.join(dest, 'cover.png'))
    files = {}
    for slot, data in art.build_art(image).items():
        fn = ART_PREFIX + slot
        with open(os.path.join(dest, fn), 'wb') as f:
            f.write(data)
        files[slot] = fn
    meta['art_files'] = files
    meta['cover'] = 'cover.png'
    if custom:
        meta['cover_custom'] = True


def _find_cover_image(src, prep, overrides, log):
    from . import art
    from PIL import Image
    if overrides.get('cover_image') is not None:
        return overrides['cover_image']
    if prep.get('cover') is not None:
        return prep['cover']
    if 'audio' not in prep and os.path.isdir(src):
        p = art.find_cover(src)
        if p:
            try:
                img = Image.open(p)
                img.load()
                return img
            except OSError as e:
                log(f'  album art {os.path.basename(p)} could not be read: {e}')
    return None


def source_cover(meta, log=print):
    src = meta.get('source', '')
    if not os.path.exists(src):
        return None
    if meta.get('con_song'):
        from . import conpkg as con
        for s in con.read_songs(src):
            if s.shortname == meta['con_song']:
                return _con_cover(s, log)
        return None
    return _find_cover_image(src, {}, {}, log)


def tiers_from_stats(nps):
    ref = {'drums': (2.0, 0.7), 'bass': (1.4, 0.6), 'guitar': (1.8, 0.7), 'vocals': (1.2, 0.5)}
    t = []
    for k in TRACKS:
        lo, step = ref[k]
        t.append(int(max(0, min(6, round((nps[k] - lo) / step)))))
    band = int(round(sum(t) / 4))
    return t + [band], int(max(0, min(4, round(band * 4 / 6))))


def import_folder(src, library, quality='original', overrides=None, log=print, _prepared=None):
    t0 = time.time()
    overrides = overrides or {}
    prep = _prepared or {}
    ini = prep['ini'] if 'ini' in prep else read_song_ini(src)
    title = strip_tags(overrides.get('title') or ini.get('name') or os.path.basename(src.rstrip('/\\')))
    artist = strip_tags(overrides.get('artist') or ini.get('artist') or 'Unknown Artist')
    log(f'Importing "{artist} - {title}" from {prep.get("label", src)}')
    raw, chart_path = prep['chart'] if 'chart' in prep else chartconv.load_chart(src)
    if not title and raw.meta.get('Name'):
        title = raw.meta['Name']
    chart_offset = _int(ini.get('delay', 0))
    if raw.meta.get('Offset'):
        try:
            chart_offset += int(round(float(raw.meta['Offset']) * 1000))
        except ValueError:
            pass
    audio_offset = 0
    if chart_offset < 0:
        audio_offset = -chart_offset
        chart_offset = 0
    keys_mode = overrides.get('keys_mode') or 'auto'
    action, target = chartconv.keys_plan(raw, keys_mode)
    routes = {}
    if action:
        log(f'  keys: {action} -> {target} track ({chartconv.keys_source(raw)} chart)')
        if action == 'replace':
            routes['keys'] = target
            routes[target] = 'vocals'
        elif chartconv.keys_merge_measures(raw, target):
            routes['keys'] = target
        else:
            log(f'  ({target} plays all through the song: keys audio stays in the backing track)')
    elif chartconv.keys_source(raw) and keys_mode == 'off':
        log('  keys chart ignored (keys mode: off)')
    if chartconv._primary_source(raw, 'bass') == 'rhythm' and not (action and target == 'bass'):
        routes['rhythm'] = 'bass'
    if 'audio' in prep:
        stems, length_ms = audio.build_stems({}, audio_offset, log=log, routes=routes, raw=prep['audio'])
    else:
        stems, length_ms = audio.build_stems(audio.find_stems(src), audio_offset, log=log, routes=routes)
    log('  converting chart ' + os.path.basename(chart_path))
    conv = chartconv.convert(raw, length_ms, chart_offset, keys_mode=keys_mode)
    sid = overrides.get('song_id') or (slug(artist) + '_' + slug(title) + '_' +
                                       hashlib.md5((artist + title + src + prep.get('key', '')).encode())
                                       .hexdigest()[:6])
    dest = os.path.join(library, sid)
    if os.path.exists(dest):
        shutil.rmtree(dest)
    os.makedirs(dest)
    enc = audio.encode_stems(stems, quality, log=log)
    for k, data in enc.items():
        with open(os.path.join(dest, k + '.adx'), 'wb') as f:
            f.write(data)
    prev_ms = _int(ini.get('preview_start_time', -1), -1)
    if prev_ms >= 0:
        prev_ms += audio_offset
    with open(os.path.join(dest, 'preview.adx'), 'wb') as f:
        f.write(audio.make_preview(stems, prev_ms if prev_ms >= 0 else None))
    with open(os.path.join(dest, 'beatmap.xbd'), 'wb') as f:
        f.write(conv.beatmap.build())
    with open(os.path.join(dest, 'events.xbd'), 'wb') as f:
        f.write(conv.events.build())
    for d in DIFFS:
        with open(os.path.join(dest, d + '.xbd'), 'wb') as f:
            f.write(conv.gems[d].build())
    st = conv.stats
    dur = max(1.0, (st['last_note'] - st['first_note']) / 1000.0)
    nps = {k: st['tracks'][k]['expert'] / dur for k in TRACKS}
    tiers, band = tiers_from_stats(nps)
    if prep.get('tiers'):
        tiers = list(prep['tiers'])
        band = int(max(0, min(4, round(tiers[4] * 4 / 6))))
    meta = {
        'format': FORMAT_VERSION,
        'id': sid,
        'title': title,
        'artist': artist,
        'album': strip_tags(ini.get('album', '')),
        'genre': overrides.get('genre') or strip_tags(ini.get('genre', 'Rock')),
        'year': overrides.get('year') or _int(ini.get('year', 2000), 2000),
        'charter': strip_tags(ini.get('charter', ini.get('frets', ''))),
        'length_ms': length_ms,
        'quality': quality,
        'source': os.path.abspath(src),
        'chart_file': os.path.basename(chart_path),
        'notes': st['tracks'],
        'generated_parts': st['generated'],
        'chart_sources': st['sources'],
        'expert_notes_total': sum(st['tracks'][k]['expert'] for k in TRACKS),
        'tiers': tiers,
        'band_tier': band,
        'keys_mode': keys_mode,
        'keys': st['keys'],
        'has_keys': chartconv.keys_source(raw) is not None,
        'imported': time.strftime('%Y-%m-%d %H:%M'),
    }
    meta.update(prep.get('extra_meta', {}))
    cover = _find_cover_image(src, prep, overrides, log)
    if cover is not None:
        write_cover(dest, meta, cover, custom=overrides.get('cover_image') is not None)
        log('  album art: ' + ('custom image' if meta.get('cover_custom') else 'from the song'))
    else:
        log('  album art: none found (blank cover)')
    if overrides.get('band_tier_override') is not None:
        meta['band_tier_auto'] = band
        meta['band_tier_override'] = meta['band_tier'] = int(overrides['band_tier_override'])
    with open(os.path.join(dest, 'song.json'), 'w', encoding='utf-8') as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
    pkg = SongPackage(dest)
    log(f'  done in {time.time() - t0:.1f}s, {pkg.size_bytes() / 1048576:.1f} MB')
    if st['generated']:
        log('  note: no chart for ' + ', '.join(st['generated']) + ' - copied from another part')
    k = st['keys']
    if k['action'] == 'merge':
        log(f"  keys merged into {k['target']}: {k['measures']} measure(s) taken from the keys chart")
    return pkg


def reconvert(pkg, library, keys_mode=None, quality=None, log=print):
    m = pkg.meta
    if not os.path.exists(m.get('source', '')):
        raise FileNotFoundError(f'Original song not found: {m.get("source")}')
    ov = {k: m[k] for k in ('title', 'artist', 'genre', 'year', 'band_tier_override') if m.get(k) is not None}
    ov['song_id'] = pkg.song_id
    if m.get('cover_custom') and pkg.cover_path():
        from PIL import Image
        img = Image.open(pkg.cover_path())
        img.load()
        ov['cover_image'] = img
    ov['keys_mode'] = keys_mode or m.get('keys_mode', 'auto')
    q = quality or m.get('quality', 'original')
    if m.get('con_song'):
        return import_con(m['source'], library, q, ov, log, only=m['con_song'])[0]
    if m.get('source_type') == 'unplugged':
        from .unplugged import import_unplugged
        return import_unplugged(m['source'], library, q, ov, log)
    return import_folder(m['source'], library, q, ov, log)


def _con_cover(song, log):
    from . import art
    try:
        return art.con_cover(song)
    except Exception as e:
        log(f'  album art could not be decoded: {e}')
        return None


def import_con(path, library, quality='original', overrides=None, log=print, only=None):
    from . import conpkg as con
    from .chartconv import parse_midi
    songs = con.read_songs(path)
    if only:
        songs = [s for s in songs if s.shortname == only]
        if not songs:
            raise KeyError(f'Song {only} not found in {path}')
    log(f'{os.path.basename(path)}: {len(songs)} song(s)')
    out, errors = [], []
    for s in songs:
        try:
            import tempfile
            fd, tmp = tempfile.mkstemp(suffix='.mid')
            try:
                with os.fdopen(fd, 'wb') as f:
                    f.write(s.midi_bytes())
                chart = parse_midi(tmp)
            finally:
                os.remove(tmp)
            log(f'  [{s.shortname}] {s.artist} - {s.title}')
            stems = con.decode_stems(s, audio.MIX_RATE, log=log)
            ini = {'name': s.title, 'artist': s.artist, 'album': s.album, 'genre': s.genre,
                   'year': str(s.year), 'preview_start_time': str(s.preview_ms)}
            prep = {'ini': ini, 'chart': (chart, os.path.basename(s.mid_path)), 'audio': stems,
                    'label': f'{os.path.basename(path)} [{s.shortname}]', 'key': s.shortname,
                    'tiers': s.tiers(), 'cover': _con_cover(s, log), 'extra_meta': {'con_song': s.shortname, 'source_type': 'con'}}
            out.append(import_folder(os.path.abspath(path), library, quality, dict(overrides or {}), log, prep))
        except Exception as e:
            if only:
                raise
            errors.append(f'{s.shortname}: {e}')
            log(f'  FAILED {s.shortname}: {e}')
    if not out and errors:
        raise RuntimeError('; '.join(errors))
    return out


def import_any(path, library, quality='original', overrides=None, log=print):
    from . import conpkg as con
    from . import unplugged
    if os.path.isfile(path) and con.is_con_file(path):
        return import_con(path, library, quality, overrides, log)
    if os.path.isdir(path) and con.is_extracted_con(path):
        return import_con(path, library, quality, overrides, log)
    if unplugged.kind(path):
        return [unplugged.import_unplugged(path, library, quality, overrides, log)]
    return [import_folder(path, library, quality, overrides, log)]


def list_library(library):
    out = []
    if not os.path.isdir(library):
        return out
    for d in sorted(os.listdir(library)):
        p = os.path.join(library, d)
        if os.path.exists(os.path.join(p, 'song.json')):
            try:
                out.append(SongPackage(p))
            except (OSError, ValueError, KeyError):
                pass
    return out
