import json
import locale
import math
import os
import re
import shutil
import subprocess

from . import midfix, proc
from .errors import BuildError

CONSOLE_ENCODING = locale.getpreferredencoding(False)

SKIP_FOR_IMPORT = (".mp4", ".webm", ".mkv", ".avi", ".mov", ".m4v", ".mpg",
                   ".mpeg", ".ogv")

DRUM_MODE_CHANNELS = {0: 2, 3: 4}

EVENT = re.compile(rb"\[mix (\d+) drums(\d+)([a-z]*)\]")


def run(cmd, timeout=None):
    try:
        r = proc.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return -1, "timed out after %s seconds" % timeout
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def magma_errors(out, limit=4):
    seen = []
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("ERROR"):
            continue
        line = re.sub(r"^MIDI Compiler:\s*", "",
                      line[len("ERROR"):].lstrip(":! "))
        line = re.sub(r"^.*?\.mid\s*", "", line)
        if line and line not in seen:
            seen.append(line)
    if not seen:
        return ""
    said = "; ".join(seen[:limit])
    if len(seen) > limit:
        said += " (and %d more)" % (len(seen) - limit)
    return said


def nameable(path):
    try:
        path.encode(CONSOLE_ENCODING)
        return True
    except UnicodeEncodeError:
        return False


def stage_for_import(source_dir, dest):
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest)
    for name in sorted(os.listdir(source_dir)):
        src = os.path.join(source_dir, name)
        if not os.path.isfile(src):
            continue
        if os.path.splitext(name)[1].lower() in SKIP_FOR_IMPORT:
            continue
        target = os.path.join(dest, name)
        try:
            os.link(src, target)
        except OSError:
            shutil.copy2(src, target)
    return dest


def fix_track_number(yml_path):
    with open(yml_path, encoding="utf-8") as fp:
        text = fp.read()
    found = re.search(r"^(?P<indent>[ \t]+)track-number:[ \t]*(?P<value>\S*)",
                      text, re.M)
    if found:
        try:
            if int(found.group("value")) >= 1:
                return ""
        except ValueError:
            pass
        was = found.group("value") or "unset"
        text = (text[:found.start()] + found.group("indent")
                + "track-number: 1" + text[found.end():])
    else:
        head = re.search(r"^metadata:[ \t]*$", text, re.M)
        if not head:
            return ""
        was = "unset"
        text = text[:head.end()] + "\n  track-number: 1" + text[head.end():]
    with open(yml_path, "w", encoding="utf-8") as fp:
        fp.write(text)
    return ("track number was %s, which Magma will not build; it is now 1"
            % was)


def add_rb2_target(yml_path):
    with open(yml_path, "r", encoding="utf-8") as fp:
        text = fp.read()
    if re.search(r"^  rb2:", text, re.M):
        return
    if "targets:" not in text:
        text = text.rstrip() + "\ntargets:\n"
    text = text.rstrip() + "\n  rb2:\n    game: rb2\n"
    with open(yml_path, "w", encoding="utf-8") as fp:
        fp.write(text)


def outputs(settings, sid):
    song_stage = os.path.join(settings.stage, sid)
    return (os.path.join(song_stage, sid + ".mid"),
            os.path.join(song_stage, sid + ".pan"))


def is_done(settings, sid):
    mid, pan = outputs(settings, sid)
    if not (os.path.exists(mid) and os.path.getsize(mid) > 0
            and os.path.exists(pan)):
        return False
    return recorded_lead(settings, sid) is not None


def _layout(settings, sid):
    layout = os.path.join(settings.stage, sid, "layout.json")
    try:
        with open(layout, encoding="utf-8") as fp:
            info = json.load(fp)
        return (len(info["tracks"].get("drum", [])),
                set(info["parts"]))
    except (OSError, ValueError, KeyError):
        raise BuildError(
            "%s has no usable audio layout yet, so its chart cannot be lined "
            "up with the mix. Build this song's audio first." % sid)


def build(settings, sid, source_dir, log=None):
    onyx = settings.tool("onyx")
    drum_width, parts = _layout(settings, sid)

    song_stage = os.path.join(settings.stage, sid)
    work = os.path.join(settings.chart_scratch, sid)
    proj = os.path.join(work, "proj")
    con = os.path.join(work, "rb2con")
    xdir = os.path.join(work, "extract")
    for d in (proj, xdir):
        shutil.rmtree(d, ignore_errors=True)
    os.makedirs(work, exist_ok=True)

    from_dir = source_dir
    if not nameable(source_dir):
        from_dir = stage_for_import(source_dir, os.path.join(work, "src"))
        _say(log, "this folder's name has characters Onyx cannot print, so its "
                  "files are imported from %s instead" % from_dir)

    code, out = run([onyx, "import", from_dir, "--to", proj])
    if not os.path.exists(os.path.join(proj, "song.yml")):
        return False, "import failed: %s" % out.strip()[-200:]

    add_rb2_target(os.path.join(proj, "song.yml"))
    note = fix_track_number(os.path.join(proj, "song.yml"))
    if note:
        _say(log, note)
    notes = os.path.join(proj, "notes.mid")
    for line in midfix.keep_only_parts(notes, parts):
        _say(log, line)
    for line in midfix.fix_lyrics(notes):
        _say(log, line)
    for line in midfix.fix_vocal_phrases(notes):
        _say(log, line)
    for line in midfix.fix_vocal_notes(notes):
        _say(log, line)
    for line in midfix.fix_wide_chords(notes):
        _say(log, line)
    for line in midfix.fix_reductions(notes):
        _say(log, line)
    for line in midfix.fix_coda_overrun(notes):
        _say(log, line)
    for line in midfix.fix_big_rock_ending(notes):
        _say(log, line)
    for line in midfix.fix_shared_phrases(notes):
        _say(log, line)
    for line in midfix.fix_notes_in_phrases(notes):
        _say(log, line)
    for line in midfix.fix_end_marker(notes):
        _say(log, line)

    if os.path.exists(con):
        os.remove(con)
    code, out = run([onyx, "build", os.path.join(proj, "song.yml"),
                     "--target", "rb2", "--to", con])
    log_path = os.path.join(work, "build.log")
    with open(log_path, "w", encoding="utf-8") as fp:
        fp.write(out)
    if not os.path.exists(con):
        return False, "%s (the whole log is in %s)" % (
            magma_errors(out) or out.strip()[-300:], log_path)

    code, out = run([onyx, "extract", con, "--to", xdir])
    songs_root = os.path.join(xdir, "songs")
    if not os.path.isdir(songs_root):
        return False, "extract failed: %s" % out.strip()[-200:]

    inner = [d for d in os.listdir(songs_root)
             if os.path.isdir(os.path.join(songs_root, d))]
    if not inner:
        return False, "no song folder inside CON"
    con_id = inner[0]
    con_song = os.path.join(songs_root, con_id)

    gen_out = os.path.join(song_stage, "gen")
    os.makedirs(gen_out, exist_ok=True)

    mid_src = os.path.join(con_song, con_id + ".mid")
    if not os.path.exists(mid_src):
        return False, "no .mid produced"
    raw = os.path.join(song_stage, sid + "_onyx.mid")
    shutil.copyfile(mid_src, raw)
    shipped = os.path.join(song_stage, sid + ".mid")
    fixes = midfix.conform(raw, shipped,
                           do_events=True, do_lighting=True, do_order=True,
                           rename=sid, drum_width=drum_width, keep_parts=parts)
    for line in fixes:
        _say(log, line)

    missing = parts - midfix.instrument_parts(shipped)
    if missing:
        return False, ("the built chart has nothing on %s, which the song "
                       "offers to play" % ", ".join(sorted(missing)))

    lead = record_lead(settings, sid,
                       measure_pad(os.path.join(proj, "notes.mid"), raw,
                                   os.path.join(source_dir, "notes.mid"),
                                   chart_delay(source_dir)))
    _say(log, "the chart sits %.3f s further in than its own delay asks for, so "
              "the audio gets that much silence in front of it" % (lead / 1000.0))

    w_src = os.path.join(con_song, "gen", con_id + "_weights.bin")
    if os.path.exists(w_src):
        shutil.copyfile(w_src, os.path.join(gen_out, sid + "_weights.bin"))

    open(os.path.join(song_stage, sid + ".pan"), "wb").close()

    dta_src = os.path.join(songs_root, "songs.dta")
    if os.path.exists(dta_src):
        shutil.copyfile(dta_src, os.path.join(song_stage, "onyx_songs.dta"))

    mid_kb = os.path.getsize(os.path.join(song_stage, sid + ".mid")) / 1024.0
    return True, "mid=%.0f KB weights=%s dta=%s conformed=%d" % (
        mid_kb,
        "yes" if os.path.exists(os.path.join(gen_out, sid + "_weights.bin")) else "NO",
        "yes" if os.path.exists(os.path.join(song_stage, "onyx_songs.dta")) else "NO",
        len(fixes))


def _say(log, text):
    if log:
        log(text)


MAX_PAD_SECONDS = 5.0


def chart_delay(source_dir):
    from . import library

    try:
        ini = library.read_ini(os.path.join(source_dir, "song.ini"))
    except OSError:
        return 0.0
    try:
        return float(ini.get("delay") or 0)
    except (TypeError, ValueError):
        return 0.0


def measure_pad(source_mid, built_mid, rip_mid="", delay_ms=0.0):
    before = midfix.first_note_seconds(source_mid)
    after = midfix.first_note_seconds(built_mid)
    if before is None or after is None:
        raise BuildError("chart has no playable notes on any instrument")
    pad = after - before

    delay = (delay_ms or 0.0) / 1000.0
    held = None
    if rip_mid and os.path.exists(rip_mid):
        was = midfix.first_note_seconds(rip_mid)
        if was is not None:
            held = before - was
    if held is None:
        held = math.ceil(delay) if delay > 0 else 0.0
    pad += held - delay

    if not -0.001 <= pad <= MAX_PAD_SECONDS:
        raise BuildError(
            "Onyx moved this chart %.3f s against a delay of %.3f s, which is "
            "outside anything this has been proven against, so the audio cannot "
            "be lined up with it. Its first note went from %.3f s to %.3f s."
            % (after - before, delay, before, after))
    return max(pad, 0.0)


def recorded_lead(settings, sid):
    path = os.path.join(settings.stage, sid, "layout.json")
    try:
        with open(path, encoding="utf-8") as fp:
            return json.load(fp).get("extra_lead_ms")
    except (OSError, ValueError):
        return None


def record_lead(settings, sid, pad_seconds):
    path = os.path.join(settings.stage, sid, "layout.json")
    with open(path, encoding="utf-8") as fp:
        info = json.load(fp)
    info["extra_lead_ms"] = int(round(pad_seconds * 1000))
    with open(path, "w", encoding="utf-8") as fp:
        json.dump(info, fp, indent=2)
    return info["extra_lead_ms"]


def chart_modes(path):
    with open(path, "rb") as fp:
        data = fp.read()
    return sorted({int(m.group(2)) for m in EVENT.finditer(data)})


def check_mix(settings, sid):
    d = os.path.join(settings.stage, sid)
    mid = os.path.join(d, "%s.mid" % sid)
    layout = os.path.join(d, "layout.json")
    if not (os.path.exists(mid) and os.path.exists(layout)):
        return True, "no chart or layout yet, nothing to check"

    with open(layout, encoding="utf-8") as fp:
        info = json.load(fp)
    have = len(info.get("tracks", {}).get("drum", []))
    modes = chart_modes(mid)
    if not modes:
        return True, "chart has no drum mix events"

    worst = max(modes)
    need = DRUM_MODE_CHANNELS.get(worst)
    if need is None:
        return False, ("chart asks for drums%d, a mode of unverified width - "
                       "rebuild the chart so it is retargeted" % worst)
    if need > have:
        return False, ("chart asks for drums%d (%d drum channels) but the mix "
                       "has %d" % (worst, need, have))
    return True, ("drums%s over %d drum channels"
                  % ("/".join(str(m) for m in modes), have))
