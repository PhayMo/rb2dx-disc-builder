import argparse
import json
import os
import shutil
import sys
import time

from amp import ark, clone, config, disc, make, midi, picture, slots
from amp.source import Source

STAGED = 5

WORK = r"D:\rock band 2\amplitude\work"


def _signature(folder):
    folder = os.path.normcase(os.path.abspath(folder))
    if clone.is_chart(folder):
        names = clone.inputs(folder)
    else:
        names = sorted(name for name in os.listdir(folder)
                       if name.endswith((".moggsong", ".mogg", ".mid")))
    files = []
    for name in names:
        st = os.stat(os.path.join(folder, name))
        files.append([name, st.st_size, int(st.st_mtime)])
    return {"source": folder, "files": files, "format": STAGED}


def _stamp_path(work, slot):
    return os.path.join(work, "stamps", slot + ".json")


def _load_stamp(work, slot):
    try:
        with open(_stamp_path(work, slot), encoding="utf-8") as fp:
            return json.load(fp)
    except (OSError, ValueError):
        return None


def _format(built):
    try:
        with open(os.path.join(built, "staged.txt"), encoding="ascii") as fp:
            return int(fp.read().strip())
    except (OSError, ValueError):
        return None


def _remember(work, slot, folder):
    path = _stamp_path(work, slot)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fp:
        json.dump(_signature(folder), fp, indent=1)
        fp.write("\n")
    with open(os.path.join(work, slot, "staged.txt"), "w", encoding="ascii") as fp:
        fp.write("%d\n" % STAGED)


def _ready(built, slot):
    if not os.path.isdir(built):
        return False
    short = slot[:disc.NAME_LIMIT]
    need = (
        "%s_g.mid" % slot,
        "%s_metaclip.str" % slot,
        "%s_preview.str" % short.lower(),
        "%s.STR" % short.upper(),
    )
    for name in need:
        path = os.path.join(built, name)
        if not os.path.isfile(path) or os.path.getsize(path) <= 0:
            return False
    return any(
        name.startswith(slot + "_") and name.endswith(".bnk")
        and os.path.getsize(os.path.join(built, name)) > 0
        and os.path.isfile(os.path.join(built, name[:-4] + ".nse"))
        and os.path.getsize(os.path.join(built, name[:-4] + ".nse")) > 0
        for name in os.listdir(built))


def _stems_current(folder, mogg):
    try:
        limit = os.stat(mogg).st_mtime + 2
    except OSError:
        return False
    try:
        names = [name for _role, name in clone._chosen(folder)]
    except (OSError, ValueError):
        return False
    for name in names:
        try:
            if os.stat(os.path.join(folder, name)).st_mtime > limit:
                return False
        except OSError:
            return False
    return True


def unchanged(folder, slot, work):
    built = os.path.join(work, slot)
    if not _ready(built, slot):
        return False
    try:
        want = _signature(folder)
    except (OSError, ValueError):
        return False
    stamp = _load_stamp(work, slot)
    if stamp is not None:
        if stamp != want:
            return False
        if not clone.is_chart(folder):
            return True
        imported = os.path.join(work, "import", slot)
        return all(os.path.isfile(os.path.join(imported, name))
                   for name in ("song.mid", "song.moggsong", "song.mogg"))
    if _format(built) not in (None, STAGED):
        return False
    if not clone.is_chart(folder):
        return False
    imported = os.path.join(work, "import", slot)
    mogg = os.path.join(imported, "song.mogg")
    if not os.path.isfile(mogg) or os.path.getsize(mogg) <= 0:
        return False
    game = os.path.join(built, "%s_g.mid" % slot)
    if os.stat(game).st_mtime + 2 < os.stat(mogg).st_mtime:
        return False
    if not _stems_current(folder, mogg):
        return False
    if not clone.same_song(folder, imported):
        return False
    _remember(work, slot, folder)
    return True


def place(folder, slot, base, work, log):
    say = log or (lambda line: None)
    into = os.path.join(work, slot)
    imported = os.path.join(work, "import", slot)
    song = imported if clone.is_chart(folder) else folder
    if unchanged(folder, slot, work):
        say("   already staged, leaving its stems")
        disc.retail_files(base, slot, os.path.join(work, "retail"), say)
    else:
        song = prepare(folder, imported, say)
        retail = disc.retail_files(
            base, slot, os.path.join(work, "retail"), say)
        make.build(song, into, song=slot, retail=retail, log=say)
        _remember(work, slot, folder)
    source = Source(song)
    plan = make.choose_plan(source, midi.Chart.read(source.mid))
    return source, plan


def prepare(folder, into, log):
    if clone.is_chart(folder):
        log("reading the chart ...")
        return clone.convert(folder, into, log)
    if os.path.isdir(folder) and any(
            name.endswith(".moggsong") for name in os.listdir(folder)):
        return folder
    raise ValueError(
        "%s is not a song this builder can take. Give it a Clone Hero chart "
        "with separate drums, rhythm, guitar, keys and vocal stems, or a "
        "2016 song folder." % folder)


def main(argv=None):
    ask = argparse.ArgumentParser(description="Build a PlayStation 2 Amplitude disc with one custom song on it.")
    ask.add_argument("song", help="a stemmed Clone Hero chart, or a 2016 song folder")
    ask.add_argument("--slot", default="komputer",
                     help="which of the 25 base songs to replace (default: komputer)")
    ask.add_argument("--base", default=os.path.join(WORK, "base"),
                     help="the unpacked retail disc")
    ask.add_argument("--ark", default=os.path.join(WORK, "ark"),
                     help="the unpacked archive")
    ask.add_argument("--work", default=os.path.join(WORK, "ff"),
                     help="where to keep the built song and the packed archive")
    ask.add_argument("--out", default=os.path.join(WORK, "amplitude-custom.iso"),
                     help="the disc image to write")
    ask.add_argument("--genre", default=None,
                     help="what to call the song on the select screen")
    ask.add_argument("--no-disc", action="store_true",
                     help="build the song's files and stop short of the disc")
    ask.add_argument("--unlock-songs", action="store_true",
                     help="open every song and arena when a profile loads")
    args = ask.parse_args(argv)

    started = time.time()
    def say(line):
        print(line, flush=True)

    try:
        slot = slots.require(args.slot)
    except ValueError as err:
        raise SystemExit(str(err))
    genre = args.genre
    if genre is None and clone.is_chart(args.song):
        genre = clone.read_ini(args.song).get("genre")

    say("keeping the retail song aside ...")
    try:
        source, plan = place(args.song, slot, args.base, args.work, say)
    except ValueError as err:
        raise SystemExit(str(err))

    say("writing the config ...")
    retail = os.path.join(args.work, "retail", "songs", slot)
    built = os.path.join(args.work, slot)
    config.write(args.ark, slot.upper(), source, plan.song_bars,
                 os.path.join(args.work, "cfg"), genre=genre, log=say,
                 retail=os.path.dirname(os.path.dirname(retail)))
    say("   %s plays %d bars at %.0f bpm in the %s slot"
        % (source.title, plan.song_bars, source.bpm, slot.upper()))
    if args.unlock_songs:
        config.write_unlock(args.ark, os.path.join(args.work, "cfg"), say)

    if not args.no_disc:
        disc.build(args.base, args.ark, built, slot, args.out,
                   args.work, log=say)
    say("took %d s" % (time.time() - started))
    return 0


def build_disc(base, assignments, out, work, log=None, cancel=None,
               unlock=False, speeds=None):
    say = log or (lambda line: None)
    archive = os.path.join(base, "GEN", "MAIN.ARK")
    if not os.path.isfile(archive):
        raise ValueError(
            "%s has no GEN\\MAIN.ARK. Point this at the unpacked Amplitude "
            "disc, the folder that holds SYSTEM.CNF." % base)
    chosen = []
    for slot, folder in assignments:
        chosen.append((slots.require(slot), folder))
    if not chosen:
        raise ValueError("Assign at least one chart before building.")

    pristine = os.path.join(work, "pristine")
    ark_dir = os.path.join(work, "ark")
    if not os.path.isdir(os.path.join(pristine, "songs")):
        say("unpacking the retail archive, which happens once ...")
        if os.path.isdir(pristine):
            shutil.rmtree(pristine)
        ark.extract(archive, pristine, say)
    say("starting from the retail disc ...")
    if os.path.isdir(ark_dir):
        shutil.rmtree(ark_dir)
    shutil.copytree(pristine, ark_dir)

    built = []
    for index, (slot, folder) in enumerate(chosen, 1):
        if cancel and cancel():
            raise ValueError("Stopped.")
        title, artist = slots.RETAIL[slot]
        say("== %s, replacing %s by %s (%d/%d)"
            % (slot, title, artist, index, len(chosen)))
        genre = None
        if clone.is_chart(folder):
            genre = clone.read_ini(folder).get("genre") or None
        retail = os.path.join(work, "retail", "songs", slot)
        source, plan = place(folder, slot, base, work, say)
        picture.write(source.title, os.path.join(work, slot), slot, say)
        tunnel = (speeds or {}).get(slot)
        config.write(ark_dir, slot.upper(), source, plan.song_bars,
                     os.path.join(work, "cfg"), genre=genre, log=say,
                     retail=os.path.dirname(os.path.dirname(retail)),
                     tunnel=tunnel)
        say("   %s plays %d bars at %.0f bpm, track speed %s"
            % (source.title, plan.song_bars, source.bpm,
               tunnel if tunnel is not None else config.TUNNEL_SCALE))
        built.append((slot, os.path.join(work, slot)))

    if unlock:
        config.write_unlock(ark_dir, os.path.join(work, "cfg"), say)
    say("packing the disc ...")
    return disc.assemble(base, ark_dir, built, out, work, say)


if __name__ == "__main__":
    sys.exit(main())
