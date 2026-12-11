import json
import os

from . import library, video
from .settings import STILL_KBPS

ADPCM_BYTES_PER_SEC_PER_CH = 22050 * 16 / 28.0
PREVIEW_SECONDS = 30

MARGIN_BYTES = 0.35e9

PROBLEMS_NAME = "problems.json"


def channels(settings, song):
    return library.channels_for(song.stems, song.parts, settings.wide_mix)


def kbps_for(settings, song):
    if settings.black_background:
        return settings.encode_kbps
    return STILL_KBPS if video.is_still(getattr(song, "video", "")) \
        else settings.encode_kbps


def estimate(settings, song):
    audio = (song.seconds * channels(settings, song) + PREVIEW_SECONDS * 2) \
        * ADPCM_BYTES_PER_SEC_PER_CH
    picture = song.seconds * kbps_for(settings, song) * 1000 / 8.0
    return audio + picture


def built_at(settings, sid):
    stamp = os.path.join(settings.work, "stamps", "%s.json" % sid)
    try:
        with open(stamp, encoding="utf-8") as fp:
            return json.load(fp).get("video_kbps")
    except (OSError, ValueError):
        return None


def measured(settings):
    from . import ark

    out = {}
    stage = settings.stage
    if not os.path.isdir(stage):
        return out
    for sid in os.listdir(stage):
        layout = os.path.join(stage, sid, "layout.json")
        if not os.path.exists(layout):
            continue
        was = built_at(settings, sid)
        if was is not None and was != settings.encode_kbps:
            continue
        try:
            with open(layout, encoding="utf-8") as fp:
                info = json.load(fp)
            source, built_channels = info["source"], info["channels"]
        except (ValueError, KeyError):
            continue
        total = 0
        for name in ark.required_files(sid):
            found = [p for p in (os.path.join(stage, sid, name),
                                 os.path.join(stage, sid, "gen", name))
                     if os.path.exists(p)]
            if not found:
                total = 0
                break
            total += os.path.getsize(found[0])
        if total:
            out[source] = (total, built_channels)
    return out


def price(settings, songs):
    built = measured(settings)
    for song in songs:
        was = built.get(song.path)
        if was and was[1] == channels(settings, song):
            song.bytes, song.priced_from_build = was[0], True
        else:
            song.bytes, song.priced_from_build = estimate(settings, song), False
    return songs


def budget(settings):
    try:
        base = settings.base_ark_bytes()
    except Exception:
        base = 0.82e9
    return max(0, settings.ceiling_bytes - base - MARGIN_BYTES)


def disc_bytes(settings, songs):
    try:
        base = settings.base_ark_bytes()
    except Exception:
        base = 0.82e9
    return sum(getattr(s, "bytes", 0) for s in songs) + base


def room_left(settings, songs):
    price(settings, songs)
    return budget(settings) - sum(s.bytes for s in songs)


def problems_path(settings):
    return os.path.join(settings.work_dir(), PROBLEMS_NAME)


def load_problems(settings):
    path = problems_path(settings)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fp:
            return json.load(fp)
    except ValueError:
        return {}


def record_problem(settings, song_path, stage, reason):
    data = load_problems(settings)
    data[song_path] = {"stage": stage, "reason": reason}
    with open(problems_path(settings), "w", encoding="utf-8") as fp:
        json.dump(data, fp, indent=1)


def forget_problems(settings, song_paths=None):
    if song_paths is None:
        data = {}
    else:
        data = load_problems(settings)
        for path in song_paths:
            data.pop(path, None)
    with open(problems_path(settings), "w", encoding="utf-8") as fp:
        json.dump(data, fp, indent=1)


def usable(settings, songs):
    bad = load_problems(settings)
    return ([s for s in songs if s.path not in bad],
            [(s, bad[s.path]) for s in songs if s.path in bad])
