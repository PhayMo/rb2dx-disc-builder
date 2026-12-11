import os
import shutil
import time

import pycdlib

from .errors import BuildError

IDENT = dict(
    interchange_level=1,
    sys_ident="PLAYSTATION",
    vol_ident="BAND_S",
    pub_ident_str="ELECTRONIC ARTS",
    preparer_ident_str="PI STUDIOS",
    app_ident_str="PLAYSTATION",
)

UDF_VERSION = "2.60"


def collect(settings):
    items = []
    for path in (settings.boot_elf(),
                 os.path.join(settings.base_game, "SYSTEM.CNF")):
        if not os.path.exists(path):
            raise BuildError("Missing boot file: %s. Check that your base game "
                             "folder is the unpacked PS2 release." % path)
        items.append((path, "/%s;1" % os.path.basename(path).upper()))

    gen = settings.ark_out
    if not os.path.isdir(gen):
        raise BuildError("Missing the repacked archive folder: %s." % gen)
    gen_files = sorted(os.listdir(gen))
    if not any(f.upper().endswith(".HDR") for f in gen_files):
        raise BuildError("No MAIN.HDR in %s - the archive was not packed." % gen)
    for f in gen_files:
        items.append((os.path.join(gen, f), "/GEN/%s;1" % f.upper()))

    iop = os.path.join(settings.base_game, "IOP")
    if not os.path.isdir(iop):
        raise BuildError("No IOP folder in %s - the disc needs the base game's "
                         "IOP modules to boot." % settings.base_game)
    for f in sorted(os.listdir(iop)):
        items.append((os.path.join(iop, f), "/IOP/%s;1" % f.upper()))
    return items


def check_ceiling(settings, nbytes):
    if nbytes > settings.ceiling_bytes:
        over = nbytes - settings.ceiling_bytes
        raise BuildError(
            "The disc would come out %.2f GB, which is %.0f MB over your %.2f "
            "GB limit. Drop some songs from the list and build again."
            % (nbytes / 1073741824.0, over / 1048576.0,
               settings.ceiling_bytes / 1073741824.0))


def folder_beside(iso_path):
    return os.path.splitext(iso_path)[0] + " disc" if iso_path else ""


def folder_for(settings):
    return settings.disc_folder_path or folder_beside(settings.out_iso)


def export_folder(settings, log=None):
    if not settings.out_iso:
        raise BuildError("Choose where to write the finished ISO first; the "
                         "disc folder goes beside it.")
    items = collect(settings)
    dest = folder_for(settings)
    if os.path.isdir(dest):
        shutil.rmtree(dest)

    linked = copied = 0
    for src, iso_path in items:
        parts = iso_path.strip("/").split("/")
        parts[-1] = parts[-1].rsplit(";", 1)[0]
        target = os.path.join(dest, *parts)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        try:
            os.link(src, target)
            linked += 1
        except OSError:
            shutil.copy2(src, target)
            copied += 1

    if log:
        log("Disc folder: %s" % dest)
        log("  %d files linked, %d copied" % (linked, copied))
        log("  Build the image from this folder with ImgBurn: Build mode, "
            "ISO9660 + UDF 1.02, everything at the root.")
    return dest


def build(settings, log=None):
    items = collect(settings)
    out = settings.out_iso
    if not out:
        raise BuildError("Choose where to write the finished ISO first.")

    total = sum(os.path.getsize(src) for src, _ in items)
    check_ceiling(settings, total)

    iso = pycdlib.PyCdlib()
    kwargs = dict(IDENT)
    kwargs["udf"] = UDF_VERSION
    try:
        iso.new(copyright_file="HARMONIX MUSIC SYSTEMS", **kwargs)
    except Exception:
        iso = pycdlib.PyCdlib()
        iso.new(**kwargs)
    if log:
        log("  filesystem: ISO9660 + UDF %s" % UDF_VERSION)

    def udf_of(iso_path):
        return iso_path.rsplit(";", 1)[0]

    for d in ("/GEN", "/IOP"):
        iso.add_directory(d, udf_path=udf_of(d))

    handles = []
    for src, iso_path in items:
        size = os.path.getsize(src)
        fp = open(src, "rb")
        handles.append(fp)
        iso.add_fp(fp, size, iso_path, udf_path=udf_of(iso_path))
        if log:
            log("  %-40s %13d -> %s" % (os.path.basename(src), size, iso_path))

    if log:
        log("%d files, %.2f GB payload" % (len(items), total / 1073741824.0))
        log("writing %s ..." % out)

    parent = os.path.dirname(out)
    if parent:
        os.makedirs(parent, exist_ok=True)

    state = {"pct": -1, "start": time.time()}

    def progress(done, outsize, _opaque):
        pct = int(done * 100 / outsize) if outsize else 0
        if pct != state["pct"] and pct % 10 == 0:
            if log:
                log("  %3d%%  %8.1f / %.1f MiB  (%.0fs)"
                    % (pct, done / 1048576.0, outsize / 1048576.0,
                       time.time() - state["start"]))
            state["pct"] = pct

    iso.write(out, progress_cb=progress)
    iso.close()
    for fp in handles:
        fp.close()

    size = os.path.getsize(out)
    check_ceiling(settings, size)
    if log:
        log("Done: %s" % out)
        log("  %d bytes (%.2f GB)" % (size, size / 1073741824.0))
        if size > 4700372992:
            log("  NOTE: exceeds DVD-5; needs DVD-9 media, or split for "
                "FAT32/OPL USB.")
    return out
