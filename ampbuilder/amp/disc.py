import os
import re
import shutil
import time

import pycdlib

from . import ark

ARCHIVE = "/GEN/MAIN.ARK"

NAME_LIMIT = 8

IDENT = dict(
    interchange_level=3,
    sys_ident="PLAYSTATION",
    app_ident_str="PLAYSTATION",
    udf="2.60",
)


CONFIGS = ("gen/freq2_config.txt.bin", "gen/english_songs.txt.bin")


def retail_files(base, song, into, log=None):
    say = log or (lambda line: None)
    folder = os.path.join(into, "songs", song)
    if os.path.isdir(folder) and os.listdir(folder) \
            and all(os.path.exists(os.path.join(into, *p.split("/")))
                    for p in CONFIGS):
        return folder

    archive = os.path.join(base, *ARCHIVE.strip("/").split("/"))
    want = [e for e in ark.read(archive)
            if e.path.startswith("songs/%s/" % song)
            or e.path == "audio/%s.str" % song
            or e.path in CONFIGS]
    if not want:
        raise ValueError("%s holds no song called %s" % (archive, song))
    with open(archive, "rb") as fp:
        for entry in want:
            where = os.path.join(into, *entry.path.split("/"))
            os.makedirs(os.path.dirname(where), exist_ok=True)
            fp.seek(entry.offset)
            with open(where, "wb") as out:
                out.write(fp.read(entry.size))
    say("   kept %d retail files for %s, %.1f MB"
        % (len(want), song, sum(e.size for e in want) / 1048576.0))
    return folder


def stage(unpacked, built, song, log=None):
    say = log or (lambda line: None)
    folder = os.path.join(unpacked, "songs", song)
    if not os.path.isdir(folder):
        raise ValueError("%s has no song called %s in it" % (unpacked, song))

    old = re.compile(r"^%s_\d+_s_\d+\.(bnk|nse)$" % re.escape(song))
    gone = [f for f in os.listdir(folder) if old.match(f)]
    for found in gone:
        os.remove(os.path.join(folder, found))

    put = 0
    kept = set()
    for found in sorted(os.listdir(built)):
        if old.match(found) or found in ("%s_g.mid" % song,
                                         "%s_metaclip.str" % song,
                                         "%s_p.bnk" % song,
                                         "%s_p.nse" % song):
            shutil.copyfile(os.path.join(built, found),
                            os.path.join(folder, found))
            kept.add(found)
            put += 1
    game = os.path.join(folder, "%s_g.mid" % song)
    if os.path.exists(game):
        shutil.copyfile(game, os.path.join(folder, "%s_r.mid" % song))
    persistent = {"%s_p.%s" % (song, ext) for ext in ("bnk", "nse")}
    persistent |= {"%s_scratch_p.%s" % (song, ext) for ext in ("bnk", "nse")}
    stray = [name for name in os.listdir(folder)
             if name.lower().endswith((".bnk", ".nse"))
             and name not in kept and name not in persistent]
    for name in stray:
        os.remove(os.path.join(folder, name))
    gen = os.path.join(folder, "gen")
    for suffix in ("_band.bmp.gz", "_band_sm.bmp.gz"):
        name = song + suffix
        shot = os.path.join(built, name)
        if os.path.isfile(shot):
            os.makedirs(gen, exist_ok=True)
            shutil.copyfile(shot, os.path.join(gen, name))
            put += 1
    say("   songs/%s: %d retail files out, %d new ones in"
        % (song, len(gone) + len(stray), put))

    preview = os.path.join(built, "%s_preview.str" % song)
    if os.path.exists(preview):
        into = os.path.join(unpacked, "audio", "%s.str" % song)
        shutil.copyfile(preview, into)
        say("   audio/%s.str: %d bytes" % (song, os.path.getsize(into)))
    return put


def pack(folder, into, retail=None, log=None):
    say = log or (lambda line: None)
    os.makedirs(into, exist_ok=True)
    path = os.path.join(into, os.path.basename(ARCHIVE))
    if os.path.exists(path):
        os.remove(path)
    order = [e.path for e in ark.read(retail)] if retail else None
    return ark.pack(folder, path, order=order, log=say)


def laid_out(base, swaps):
    items = []
    for root, folders, files in os.walk(base):
        folders.sort()
        where = os.path.relpath(root, base).replace("\\", "/")
        where = "" if where == "." else "/" + where.upper()
        for found in sorted(files):
            iso = "%s/%s" % (where, found.upper())
            items.append((swaps.get(iso, os.path.join(root, found)), iso))
    first = ("/SYSTEM.CNF", "/SCUS_972.58")
    items.sort(key=lambda pair: (first.index(pair[1])
                                 if pair[1] in first else len(first), pair[1]))
    return items


def folders_of(items):
    out = set()
    for _, iso in items:
        parts = iso.strip("/").split("/")[:-1]
        for n in range(len(parts)):
            out.add("/" + "/".join(parts[:n + 1]))
    return sorted(out, key=lambda path: (path.count("/"), path))


def image(base, swaps, out, log=None):
    say = log or (lambda line: None)
    items = laid_out(base, swaps)
    total = sum(os.path.getsize(path) for path, _ in items)
    say("   %d files, %.2f GB" % (len(items), total / 1073741824.0))

    iso = pycdlib.PyCdlib()
    iso.new(**IDENT)
    for folder in folders_of(items):
        iso.add_directory(folder, udf_path=folder)

    handles = []
    for path, where in items:
        fp = open(path, "rb")
        handles.append(fp)
        iso.add_fp(fp, os.path.getsize(path), where + ";1", udf_path=where)

    state = {"pct": -1, "since": time.time()}

    def along(done, size, _):
        pct = int(done * 100 / size) if size else 0
        if pct != state["pct"] and pct % 20 == 0:
            say("   %3d%%  %.0f / %.0f MB  (%.0f s)"
                % (pct, done / 1048576.0, size / 1048576.0,
                   time.time() - state["since"]))
            state["pct"] = pct

    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    iso.write(out, progress_cb=along)
    iso.close()
    for fp in handles:
        fp.close()
    say("   %s: %.2f GB" % (os.path.basename(out),
                            os.path.getsize(out) / 1073741824.0))
    return out


def assemble(base, folder, songs, out, work, log=None):
    say = log or (lambda line: None)
    say("putting the songs into the archive ...")
    for song, built in songs:
        stage(folder, built, song, say)
    say("packing the archive ...")
    retail = os.path.join(base, *ARCHIVE.strip("/").split("/"))
    archive = pack(folder, os.path.join(work, "gen"), retail, say)

    swaps = {ARCHIVE: archive}
    for song, built in songs:
        name = "%s.STR" % song[:NAME_LIMIT].upper()
        stream = os.path.join(built, name)
        if os.path.exists(stream):
            swaps["/AUDIO/%s" % name] = stream
            say("   /AUDIO/%s: %.1f MB"
                % (name, os.path.getsize(stream) / 1048576.0))
    say("writing the disc ...")
    return image(base, swaps, out, say)


def build(base, folder, built, song, out, work, log=None):
    return assemble(base, folder, [(song, built)], out, work, log)
