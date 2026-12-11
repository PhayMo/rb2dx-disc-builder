import json
import os
import shutil
import time

from . import charts, proc
from .errors import BuildError

SIZE_LIMIT = 4073741823

PREVIEW_DIR = "0previews"

DEMO_SONGS = ("afterlife", "entersandman", "paranoid", "runtothehills")

STAMP = ".unpacked.json"


def fresh_dir(path, tries=12):
    for _ in range(tries):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.exists(path):
            return
        time.sleep(0.5)
    raise BuildError("Could not clear %s. Something else has files in there "
                     "open - close any Explorer window on it and try again."
                     % path)


def drop_demo_songs(settings, ark_build, log=None):
    from . import dta

    songs_root = os.path.join(ark_build, "songs")
    gen = os.path.join(songs_root, "gen")
    freed = 0
    gone = []
    for name in DEMO_SONGS:
        folder = os.path.join(songs_root, name)
        if os.path.isdir(folder):
            freed += sum(os.path.getsize(os.path.join(d, f))
                         for d, _, fs in os.walk(folder) for f in fs)
            shutil.rmtree(folder, ignore_errors=True)
            gone.append(name)
        if os.path.isdir(gen):
            for f in os.listdir(gen):
                if f.lower().startswith(name):
                    path = os.path.join(gen, f)
                    freed += os.path.getsize(path)
                    os.remove(path)
    if not gone:
        return 0
    if log:
        log("removed the base game's %s, freeing %.0f MB"
            % (", ".join(gone), freed / 1e6))
    dta.strip_from_dtb(settings, os.path.join(gen, "songs.dtb"), gone, log=log)
    return freed


def prepare(settings, log=None):
    hdr = settings.base_ark()
    root = settings.ark_source
    st = os.stat(hdr)
    stamp = os.path.join(root, STAMP)
    signature = {"hdr": hdr, "size": st.st_size, "mtime": int(st.st_mtime)}

    if os.path.exists(stamp):
        try:
            with open(stamp, encoding="utf-8") as fp:
                if json.load(fp) == signature and os.path.isdir(
                        os.path.join(root, "songs")):
                    return root
        except ValueError:
            pass

    if log:
        log("unpacking the base game's archive (a few minutes, once) ...")
    shutil.rmtree(root, ignore_errors=True)
    os.makedirs(root, exist_ok=True)
    r = proc.run([settings.tool("arkhelper"), "ark2dir", hdr, root,
                  "-a", "-l", "error"], capture_output=True, text=True)
    if not os.path.isdir(os.path.join(root, "songs")):
        raise BuildError("Could not unpack %s. Check that folder really is an "
                         "unpacked Rock Band 2 Deluxe PS2 release.\n%s"
                         % (hdr, (r.stderr or r.stdout)[-400:]))
    with open(stamp, "w", encoding="utf-8") as fp:
        json.dump(signature, fp)
    if log:
        log("  unpacked to %s" % root)
    return root


def required_files(sid):
    return {
        "%s.mid" % sid: "",
        "%s.pan" % sid: "",
        "%s.pss" % sid: "",
        "prev_%s.vgs" % sid: "",
        "%s_keep.png_ps2" % sid: "gen",
        "%s_nomip_keep.bmp_ps2" % sid: "gen",
        "%s_weights.bin" % sid: "gen",
    }


def check(settings, sids):
    ready = []
    problems = {}
    for sid in sids:
        d = os.path.join(settings.stage, sid)
        missing = []
        for fname, sub in required_files(sid).items():
            if not os.path.exists(os.path.join(d, sub, fname) if sub
                                  else os.path.join(d, fname)):
                missing.append(os.path.join(sub, fname) if sub else fname)
        if missing:
            problems[sid] = missing
            continue
        ok, why = charts.check_mix(settings, sid)
        if not ok:
            problems[sid] = [why]
            continue
        ready.append(sid)
    return ready, problems


def song_bytes(settings, sid):
    d = os.path.join(settings.stage, sid)
    total = 0
    for fname, sub in required_files(sid).items():
        path = os.path.join(d, sub, fname) if sub else os.path.join(d, fname)
        if os.path.exists(path):
            total += os.path.getsize(path)
    clip = os.path.join(d, "prev_%s.vgs" % sid)
    if os.path.exists(clip):
        total += os.path.getsize(clip)
    return total


def disc_bytes(settings, sids):
    return settings.base_ark_bytes() + sum(song_bytes(settings, s) for s in sids)


def assemble(settings, sids, log=None):
    custom_dtb = os.path.join(settings.dta_dir, "songs_customs.dtb")
    if not os.path.exists(custom_dtb):
        raise BuildError("The song list has not been compiled yet: %s is "
                         "missing." % custom_dtb)

    shipped, problems = check(settings, sids)
    if problems and log:
        log("skipping %d song(s) that are not ready:" % len(problems))
        for sid, missing in problems.items():
            log("  %s" % sid)
            for m in missing:
                log("      %s" % m)
        vgs = [m for ms in problems.values() for m in ms if m.endswith(".vgs")]
        if vgs:
            log("%d song(s) have no encoded audio yet, so their audio stage "
                "did not finish." % len(vgs))
    if not shipped:
        raise BuildError("None of the chosen songs are finished, so there is "
                         "nothing to put on the disc.")
    if log:
        log("shipping %d song(s): %s" % (len(shipped), ", ".join(shipped)))

    if not os.listdir(settings.ark_source):
        raise BuildError("The base game's archive has not been unpacked yet, so "
                         "there is nothing to inject the songs into.")

    ark_build = settings.ark_build
    if log:
        log("copying CE tree -> %s ..." % ark_build)
    fresh_dir(ark_build)
    shutil.copytree(settings.ark_source, ark_build)
    if settings.drop_demos:
        drop_demo_songs(settings, ark_build, log=log)

    songs_root = os.path.join(ark_build, "songs")
    os.makedirs(songs_root, exist_ok=True)
    clips_root = os.path.join(songs_root, PREVIEW_DIR)
    os.makedirs(clips_root, exist_ok=True)

    total = 0
    for sid in shipped:
        src = os.path.join(settings.stage, sid)
        dst = os.path.join(songs_root, sid)
        shutil.rmtree(dst, ignore_errors=True)
        os.makedirs(os.path.join(dst, "gen"), exist_ok=True)
        for fname, sub in required_files(sid).items():
            s = os.path.join(src, sub, fname) if sub else os.path.join(src, fname)
            d = os.path.join(dst, sub, fname) if sub else os.path.join(dst, fname)
            shutil.copyfile(s, d)
            total += os.path.getsize(s)

        clip = "prev_%s.vgs" % sid
        shutil.copyfile(os.path.join(src, clip),
                        os.path.join(clips_root, clip))
        total += os.path.getsize(os.path.join(src, clip))
        if log:
            log("  injected songs/%s" % sid)

    dtb_dst = os.path.join(songs_root, "gen", "songs_customs.dtb")
    os.makedirs(os.path.dirname(dtb_dst), exist_ok=True)
    shutil.copyfile(custom_dtb, dtb_dst)
    if log:
        log("  replaced songs/gen/songs_customs.dtb (%d bytes)"
            % os.path.getsize(dtb_dst))
        log("  %d songs, %.1f MB of song data added"
            % (len(shipped), total / 1048576.0))
    return shipped, problems


def pack(settings, log=None):
    ark_out = settings.ark_out
    if log:
        log("repacking ark ...")
    shutil.rmtree(ark_out, ignore_errors=True)
    os.makedirs(ark_out, exist_ok=True)
    r = proc.run([settings.tool("arkhelper"), "dir2ark",
                  settings.ark_build, ark_out,
                  "-n", "MAIN", "-e", "-v", "4", "-s", str(SIZE_LIMIT),
                  "-l", "error"], capture_output=True, text=True)
    parts = sorted(os.listdir(ark_out)) if os.path.isdir(ark_out) else []
    if not any(p.upper().endswith(".HDR") for p in parts):
        raise BuildError("The archive could not be packed: %s"
                         % (r.stderr or r.stdout)[-400:])

    if log:
        for p in parts:
            log("  %-14s %13d" % (p, os.path.getsize(os.path.join(ark_out, p))))
    return ark_out
