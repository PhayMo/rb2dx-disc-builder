import hashlib
import json
import os
import random
import re
import shutil
import struct
import subprocess

from . import proc
from .errors import BuildError
from .library import read_ini
from .settings import (STILL_EXT, STILL_KBPS, VIDEO_EXT, own_still, own_video,
                       videos_in)

WIDTH, HEIGHT = 400, 304
WIDE_WIDTH = 540
FLAT_WIDTH = 406
FPS = "30000/1001"
TRIM_LIMIT = 24
TRIM_SPOTS = (0.08, 0.28, 0.5, 0.72, 0.9)
TRIM_SECS = 2.0
TRIM_AGREE = 0.75
TRIM_LEAST = 0.98
TRIM_MOST = 0.5
FILL_SLACK = 0.08
FIT = 2
VBV_BITS = 40 * 16384
GOP, B_FRAMES = 18, 2
STEADY = ("-trellis", "2", "-mpv_flags", "+mv0")
LEAD_IN = 3.0
WATCH_SECS = 25.0
LEVEL = "loudnorm=I=-18:TP=-2:dual_mono=true"
TAIL_SLACK = 2.0

SAMPLES_PER_BLOCK = 28
ADPCM_BLOCK = 16

_trims = {}

SHAPE = 2


STILL_SHARE = 0.35
STILL_SAMPLE = 10.0
STILL_SIZE = (100, 76)
SOFTEN = "gblur=sigma=0.5"
STILL_QMIN = 3


def vgs_info(path):
    with open(path, "rb") as fp:
        head = fp.read(0x80)
    if head[:4] != b"VgS!":
        raise BuildError("%s is not a VGS file. Delete it and encode this "
                         "song's audio again." % path)
    version = struct.unpack_from("<I", head, 4)[0]
    chans = []
    for i in range(15):
        rate, blocks = struct.unpack_from("<II", head, 8 + i * 8)
        if rate == 0:
            break
        chans.append((rate, blocks))
    rate, blocks = chans[0]
    return {
        "version": version,
        "channels": len(chans),
        "rate": rate,
        "seconds": blocks * SAMPLES_PER_BLOCK / float(rate),
    }


def data_rate(rate, channels):
    return int(ADPCM_BLOCK * rate / SAMPLES_PER_BLOCK) * channels + 100


def is_still(path):
    return bool(path) and os.path.splitext(path)[1].lower() in STILL_EXT


def song_video(source_dir):
    if not source_dir or not os.path.isdir(source_dir):
        return ""
    files = os.listdir(source_dir)
    name = own_video(files) or own_still(files)
    return os.path.join(source_dir, name) if name else ""


def pick_venue(sid, venue_dir):
    vids = videos_in(venue_dir)
    if not vids:
        raise BuildError(
            "There are no background videos to play behind the songs. Point the "
            "venue folder at some video files (%s), or set the background to "
            "black." % ", ".join(VIDEO_EXT))
    seed = int(hashlib.md5(sid.encode()).hexdigest()[:8], 16)
    return os.path.join(venue_dir, random.Random(seed).choice(vids))


def choose_video(sid, venue_dir, source_dir=""):
    own = song_video(source_dir)
    if own:
        return own, True
    return pick_venue(sid, venue_dir), False


def shift_for(settings, source_dir):
    nudge = settings.nudge(source_dir)
    if nudge:
        return nudge, "nudged"
    ini = os.path.join(source_dir or "", "song.ini")
    if not os.path.exists(ini):
        return 0.0, ""
    try:
        raw = float(read_ini(ini).get("video_start_time", 0) or 0) / 1000.0
    except ValueError:
        return 0.0, ""
    return raw, "song.ini" if raw else ""


def clip_seconds(settings, path):
    out = proc.run(
        [settings.tool("ffprobe"), "-v", "error", "-show_entries",
         "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", path],
        capture_output=True, text=True).stdout.strip()
    try:
        return float(out)
    except ValueError:
        return 0.0


def offsets(settings, src, shift, seconds):
    if not shift or not src:
        return 0.0, 0.0
    length = clip_seconds(settings, src)
    if length and length < seconds:
        return shift % length, 0.0
    return (shift, 0.0) if shift > 0 else (0.0, -shift)


def still_share(settings, src, start=0.0):
    if is_still(src):
        return 1.0
    cmd = [settings.tool("ffmpeg"), "-hide_banner", "-loglevel", "error"]
    if start:
        cmd += ["-ss", "%.3f" % start]
    cmd += ["-t", "%.1f" % STILL_SAMPLE, "-i", src,
            "-vf", "scale=%d:%d,fps=%s,signalstats,metadata=print:file=-"
            % (STILL_SIZE[0], STILL_SIZE[1], FPS),
            "-f", "null", os.devnull]
    r = proc.run(cmd, capture_output=True, text=True)
    seen = re.findall(r"lavfi\.signalstats\.YDIF=([\d.]+)", r.stdout or "")
    if not seen:
        return 0.0
    return len([v for v in seen if float(v) == 0.0]) / float(len(seen))


def _agreed(borders):
    if not borders:
        return 0
    borders = sorted(borders)
    return borders[min(int((1.0 - TRIM_AGREE) * len(borders)),
                       len(borders) - 1)]


def content_box(settings, src):
    if not src or not os.path.exists(src):
        return None
    if is_still(src):
        return None
    try:
        st = os.stat(src)
        key = (os.path.abspath(src), st.st_size, int(st.st_mtime))
    except OSError:
        key = None
    if key in _trims:
        return _trims[key]

    got = probe_video(settings, src)
    if len(got) < 2 or not got[0].isdigit() or not got[1].isdigit():
        return None
    w, h = int(got[0]), int(got[1])
    length = clip_seconds(settings, src)
    spots = [length * f for f in TRIM_SPOTS] if length > TRIM_SECS else [0.0]

    sides = {"left": [], "right": [], "top": [], "bottom": []}
    for at in spots:
        r = proc.run([settings.tool("ffmpeg"), "-hide_banner", "-loglevel",
                      "info", "-ss", "%.3f" % at, "-t", "%.1f" % TRIM_SECS,
                      "-i", src, "-vf",
                      "cropdetect=limit=%d:round=2:reset=1" % TRIM_LIMIT,
                      "-f", "null", os.devnull],
                     capture_output=True, text=True)
        found = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)",
                           (r.stderr or "") + (r.stdout or ""))
        for cw, ch, cx, cy in found:
            cw, ch, cx, cy = int(cw), int(ch), int(cx), int(cy)
            if cw <= 0 or ch <= 0:
                continue
            sides["left"].append(cx)
            sides["right"].append(max(w - (cx + cw), 0))
            sides["top"].append(cy)
            sides["bottom"].append(max(h - (cy + ch), 0))

    left, right = _agreed(sides["left"]), _agreed(sides["right"])
    top, bottom = _agreed(sides["top"]), _agreed(sides["bottom"])
    box = None
    keep_w, keep_h = w - left - right, h - top - bottom
    believable = keep_w >= w * TRIM_MOST and keep_h >= h * TRIM_MOST
    worth_it = keep_w < w * TRIM_LEAST or keep_h < h * TRIM_LEAST
    if keep_w > 0 and keep_h > 0 and believable and worth_it:
        left, top = left - left % 2, top - top % 2
        box = (keep_w - keep_w % 2, keep_h - keep_h % 2, left, top)
    if key:
        _trims[key] = box
    return box


def framing(settings, src):
    trim = content_box(settings, src)
    if settings.fill_song_video:
        return False, trim
    got = probe_video(settings, src)
    if len(got) < 2 or not got[0].isdigit() or not got[1].isdigit():
        return True, trim
    if trim:
        shape = trim[0] / float(trim[1] or 1)
    else:
        shape = int(got[0]) / float(int(got[1]) or 1)
    across = WIDE_WIDTH if settings.widescreen else FLAT_WIDTH
    frame = across / float(HEIGHT)
    lost = 1.0 - min(shape, frame) / max(shape, frame)
    return lost > FILL_SLACK, trim


def shape_filter(settings, whole=False, trim=None):
    frame = WIDE_WIDTH if settings.widescreen else WIDTH
    first = "crop=%d:%d:%d:%d," % trim if trim else ""
    if whole:
        frame = WIDE_WIDTH if settings.widescreen else FLAT_WIDTH
        vf = ("%sscale=%d:%d:force_original_aspect_ratio=decrease:"
              "force_divisible_by=2,pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=black,"
              "fps=%s" % (first, frame, HEIGHT, frame, HEIGHT, FPS))
    else:
        vf = ("%sscale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,"
              "fps=%s" % (first, frame, HEIGHT, frame, HEIGHT, FPS))
    if frame != WIDTH:
        vf += ",scale=%d:%d,setsar=1" % (WIDTH, HEIGHT)
    return vf


def extra_lead(settings, sid):
    try:
        with open(os.path.join(settings.stage, sid, "layout.json"),
                  encoding="utf-8") as fp:
            return (json.load(fp).get("extra_lead_ms") or 0) / 1000.0
    except (OSError, ValueError):
        return 0.0


def encode_video(settings, src, dst, seconds, start=0.0, delay=0.0,
                 steady=False, whole=False, trim=None, still=False, kbps=0):
    kbps = kbps or settings.encode_kbps
    cmd = [settings.tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y"]
    if src:
        vf = shape_filter(settings, whole, trim)
        if start and not still:
            vf += ",trim=start=%.3f,setpts=PTS-STARTPTS" % start
        if steady:
            vf += "," + SOFTEN
        if still:
            cmd += ["-loop", "1", "-framerate", FPS, "-i", src, "-vf", vf]
        else:
            vf += ",tpad=start_duration=%s:start_mode=add:color=black" % (
                LEAD_IN + delay)
            cmd += ["-stream_loop", "-1", "-i", src, "-vf", vf]
    else:
        cmd += ["-f", "lavfi", "-i", "color=c=black:s=%dx%d:r=%s"
                % (WIDTH, HEIGHT, FPS)]
    cmd += ["-an", "-t", "%.3f" % seconds,
            "-c:v", "mpeg2video",
            "-b:v", "%dk" % kbps,
            "-minrate", "%dk" % kbps,
            "-maxrate", "%dk" % kbps,
            "-bufsize", "%d" % VBV_BITS,
            "-g", str(GOP), "-bf", str(B_FRAMES), *STEADY,
            "-pix_fmt", "yuv420p"]
    if steady:
        cmd += ["-qmin", str(STILL_QMIN)]
    cmd += [dst]
    return proc.run(cmd, capture_output=True, text=True)


def still(settings, src, dst, at=0.0, wide=0, whole=True):
    trim = None
    if whole:
        whole, trim = framing(settings, src)
    vf = shape_filter(settings, whole, trim)
    if wide and wide < WIDTH:
        vf += ",scale=%d:%d" % (wide, round(wide * HEIGHT / float(WIDTH) / 2) * 2)
    r = proc.run([settings.tool("ffmpeg"), "-hide_banner", "-loglevel", "error",
                  "-y", "-ss", "%.3f" % max(at, 0.0), "-i", src,
                  "-vf", vf, "-frames:v", "1", dst],
                 capture_output=True, text=True)
    return r.returncode == 0 and os.path.exists(dst)


def black_still(settings, dst, wide=0):
    across = wide if 0 < wide < WIDTH else WIDTH
    down = round(across * HEIGHT / float(WIDTH) / 2) * 2
    r = proc.run([settings.tool("ffmpeg"), "-hide_banner", "-loglevel", "error",
                  "-y", "-f", "lavfi",
                  "-i", "color=c=black:s=%dx%d" % (across, down),
                  "-frames:v", "1", dst], capture_output=True, text=True)
    return r.returncode == 0 and os.path.exists(dst)


def watch(settings, clip, dst, clip_at, stems=(), song_at=0.0,
          seconds=WATCH_SECS, whole=True):
    heard = has_sound(settings, clip)
    cmd = [settings.tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y"]
    cmd += (["-loop", "1", "-framerate", FPS, "-i", clip] if is_still(clip)
            else ["-stream_loop", "-1", "-i", clip])
    for path in stems:
        cmd += ["-i", path]

    trim = None
    if whole:
        whole, trim = framing(settings, clip)
    chain = ["[0:v]%s,trim=start=%.3f,setpts=PTS-STARTPTS[v]"
             % (shape_filter(settings, whole, trim), clip_at)]
    ears = []
    if heard:
        chain.append("[0:a]atrim=start=%.3f,asetpts=PTS-STARTPTS,"
                     "pan=mono|c0=c0,%s[clip]" % (clip_at, LEVEL))
        ears.append("[clip]")
    if stems:
        song = "".join("[%d:a]" % (i + 1) for i in range(len(stems)))
        if len(stems) > 1:
            song += "amix=inputs=%d:normalize=0," % len(stems)
        chain.append("%satrim=start=%.3f,asetpts=PTS-STARTPTS,pan=mono|c0=c0,%s"
                     "[song]" % (song, song_at, LEVEL))
        ears.append("[song]")
    if len(ears) == 2:
        chain.append("%sjoin=inputs=2:channel_layout=stereo[a]"
                     % "".join(ears))
    elif ears:
        chain.append("%sanull[a]" % ears[0])

    cmd += ["-filter_complex", ";".join(chain), "-map", "[v]"]
    if ears:
        cmd += ["-map", "[a]", "-c:a", "aac", "-b:a", "160k"]
    cmd += ["-t", "%.3f" % seconds, "-c:v", "libx264", "-crf", "20",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", dst]
    r = proc.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(dst):
        raise BuildError("Could not put a preview together: %s"
                         % (r.stderr or r.stdout).strip()[:200])
    return heard


def has_sound(settings, path):
    out = proc.run(
        [settings.tool("ffprobe"), "-v", "error", "-select_streams", "a:0",
         "-show_entries", "stream=codec_type", "-of", "csv=p=0", path],
        capture_output=True, text=True).stdout
    return "audio" in (out or "")


def frame_note(settings, src, trim=None):
    got = probe_video(settings, src)
    if len(got) < 2 or not got[0].isdigit() or not got[1].isdigit():
        return ""
    if trim:
        shape = trim[0] / float(trim[1] or 1)
    else:
        shape = int(got[0]) / float(int(got[1]) or 1)
    frame = (16 / 9.0) if settings.widescreen else (4 / 3.0)
    if abs(shape - frame) < 0.03:
        return ""
    side = ("wider than the %s frame, so it keeps black above and below rather "
            "than losing its sides")
    tall = ("narrower than the %s frame, so it keeps black either side rather "
            "than losing its top and bottom")
    return (side if shape > frame else tall) % settings.screen


def probe_video(settings, path):
    out = proc.run(
        [settings.tool("ffprobe"), "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height,r_frame_rate,bit_rate",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        capture_output=True, text=True).stdout.split()
    return out


def mux(settings, video, vgs, out, rate):
    work = settings.tmp_dir("pss")
    v = os.path.join(work, "v.m2v")
    a = os.path.join(work, "a.vgs")
    shutil.copyfile(video, v)
    shutil.copyfile(vgs, a)

    job = os.path.join(work, "job.mux")
    with open(job, "w", newline="\n") as fp:
        fp.write("pss\nstream video:0\ninput v.m2v\nend\n"
                 "stream data:1\ninput a.vgs\nrate %d\nend\nend\n" % rate)

    tmp_out = os.path.join(work, "out.pss")
    if os.path.exists(tmp_out):
        os.remove(tmp_out)
    r = proc.run([settings.tool("ps2str"), "m", "-o", "job.mux", "out.pss"],
                 stdin=subprocess.DEVNULL, capture_output=True,
                 text=True, cwd=work)
    msg = (r.stdout + r.stderr).strip()
    if not os.path.exists(tmp_out) or os.path.getsize(tmp_out) == 0:
        raise BuildError(
            "ps2str could not build the song's audio stream. It cannot cope "
            "with spaces or long paths, so check the temp folder setting. It "
            "said: %s" % msg)
    shutil.move(tmp_out, out)
    for f in (v, a):
        os.remove(f)
    return msg


def outputs(settings, sid):
    d = os.path.join(settings.stage, sid)
    return (os.path.join(d, "%s.m2v" % sid),
            os.path.join(d, "%s.pss" % sid))


def encoded_from(m2v):
    try:
        with open(m2v + ".json", encoding="utf-8") as fp:
            return json.load(fp)
    except (OSError, ValueError):
        return {}


def is_done(settings, sid):
    m2v, pss = outputs(settings, sid)
    return (os.path.exists(m2v) and os.path.exists(pss)
            and os.path.getsize(pss) > 0)


def build(settings, sid, venue_dir, source_dir="", log=None):
    d = os.path.join(settings.stage, sid)
    vgs = os.path.join(d, "%s.vgs" % sid)
    if not os.path.exists(vgs):
        return False, "no %s.vgs yet (encode this song's audio first)" % sid

    info = vgs_info(vgs)
    rate = data_rate(info["rate"], info["channels"])
    vid_secs = max(1.0, info["seconds"] - TAIL_SLACK)
    if settings.black_background:
        venue, own = "", False
    else:
        venue, own = choose_video(sid, venue_dir, source_dir)
    still = is_still(venue)
    shift, told_by = shift_for(settings, source_dir) \
        if own and not still else (0.0, "")
    whole, trim = framing(settings, venue) if own else (False, None)
    start, delay = offsets(settings, venue, shift, vid_secs)
    waited = extra_lead(settings, sid)
    kbps = STILL_KBPS if still else settings.encode_kbps
    what = "black" if not venue else os.path.basename(venue)

    if log:
        log("audio: %d ch @ %d Hz, %.2fs (VGS v%d) -> %d bytes/sec"
            % (info["channels"], info["rate"], info["seconds"],
               info["version"], rate))
        moved = ""
        if start:
            moved = ", from %.2fs in (%s %+.2fs)" % (start, told_by, shift)
        elif delay:
            moved = ", %.2fs of black first (%s %+.2fs)" % (delay, told_by, shift)
        if waited:
            moved += ", waiting %.2fs for the music" % waited
        if trim:
            moved += (", %dx%d of it picture and the black around that cut off"
                      % (trim[0], trim[1]))
        if own:
            shaped = frame_note(settings, venue, trim) if whole else ""
            moved += ", " + (shaped or "filling the %s frame" % settings.screen)
        if own:
            whose = "the song's own picture" if still else "the song's own video"
        else:
            whose = "background"
        log("%s: %s%s" % (whose, what, moved))

    m2v, pss = outputs(settings, sid)
    want = {"clip": os.path.basename(venue), "kbps": kbps,
            "seconds": round(vid_secs, 2), "start": round(start, 3),
            "delay": round(delay + waited, 3), "shape": SHAPE,
            "screen": settings.screen}
    if own:
        want["whole"] = whole
        want["trim"] = "%d:%d:%d:%d" % trim if trim else ""
    note = ""
    if os.path.exists(m2v) and os.path.getsize(m2v) and encoded_from(m2v) == want:
        if log:
            log("video: keeping the clip already encoded for this song")
    else:
        share = still_share(settings, venue, start) if venue else 0.0
        steady = share >= STILL_SHARE
        if still:
            note = " (one picture, held for the whole song at %d kbit/s)" % kbps
            if log:
                log("video:%s" % note)
        elif steady:
            note = " (repeats %d%% of its frames, so it is held steady)" % (
                share * 100)
            if log:
                log("video:%s" % note)
        r = encode_video(settings, venue, m2v, vid_secs, start, delay + waited,
                         steady, whole=whole, trim=trim, still=still, kbps=kbps)
        if r.returncode != 0 or not os.path.exists(m2v) \
                or os.path.getsize(m2v) == 0:
            return False, "could not encode the background video: %s" % (
                (r.stderr or r.stdout).strip()[:160])
        with open(m2v + ".json", "w", encoding="utf-8") as fp:
            json.dump(want, fp, indent=1)
        if log:
            w, h, fps, br = (probe_video(settings, m2v) + ["?"] * 4)[:4]
            log("video: %sx%s @ %s, %s bit/s, %.2fs (%.1f MB)"
                % (w, h, fps, br, vid_secs, os.path.getsize(m2v) / 1048576.0))

    mux(settings, m2v, vgs, pss, rate)
    return True, ("%s%s, %d ch audio, %.1f MB pss"
                  % (what, note, info["channels"],
                     os.path.getsize(pss) / 1048576.0))
