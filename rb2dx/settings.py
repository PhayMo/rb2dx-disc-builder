import copy
import json
import os
import sys

from . import modifiers as modifiers_mod

APP_NAME = "rb2dxbuilder"

RETAIL_ISO_BYTES = 8186322386
DVD5_BYTES = 4700372992
DVD9_BYTES = 8543666176

DEMO_SONG_BYTES = 264000000

DEFAULTS = {
    "base_game": "",
    "libraries": [],
    "work": "",
    "tmp": "",
    "out_iso": "",
    "venue_dir": "",
    "video_kbps": 1500,
    "background": "venues",
    "screen": "4:3",
    "song_video": "whole",
    "title_text": "",
    "title_art": "",
    "menu_highlight": "",
    "modifiers": [],
    "prodrums": False,
    "ceiling_bytes": RETAIL_ISO_BYTES,
    "wide_mix": False,
    "jobs": 6,
    "drop_demos": True,
    "disc_folder": False,
    "disc_folder_path": "",
    "video_nudges": {},
    "tools": {},
    "amplitude": {
        "base": "",
        "work": "",
        "out_iso": "",
        "songs": {},
        "pictures": {},
        "speeds": {},
        "unlock_songs": False,
        "library": "",
    },
    "ds": {
        "base_rom": "",
        "out_rom": "",
        "library": "",
        "quality": "original",
        "keys_mode": "auto",
        "assign": {},
        "extras": [],
        "retail": [],
        "label": {},
    },
    "rbu": {
        "library": "",
        "music": "",
        "iso": "",
        "folders": [],
    },
}

RBU_TOOLS = ("python", "at3tool", "mid2rbu", "node")


VIDEO_EXT = (".mp4", ".webm", ".mkv", ".avi", ".mov", ".m4v", ".mpg", ".mpeg")

SONG_VIDEO_NAMES = ("video", "background")
SONG_VIDEO_EXTS = VIDEO_EXT + (".ogv",)

STILL_EXT = (".png", ".jpg", ".jpeg")

BACKGROUNDS = ("venues", "black")

SCREENS = ("4:3", "16:9")

SONG_VIDEO_FITS = ("whole", "fill")

BLACK_KBPS = 150

STILL_KBPS = 400


def _folder_key(path):
    return os.path.normcase(os.path.normpath(path or ""))


def videos_in(folder):
    if not folder or not os.path.isdir(folder):
        return []
    return sorted(f for f in os.listdir(folder)
                  if f.lower().endswith(VIDEO_EXT))


def own_video(files):
    for name in sorted(files):
        stem, ext = os.path.splitext(name)
        if stem.lower() in SONG_VIDEO_NAMES and ext.lower() in SONG_VIDEO_EXTS:
            return name
    return ""


def own_still(files):
    for name in sorted(files):
        stem, ext = os.path.splitext(name)
        if stem.lower() in SONG_VIDEO_NAMES and ext.lower() in STILL_EXT:
            return name
    return ""


def bundled_venues():
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [os.path.join(os.path.dirname(here), "venues"),
                  os.path.join(here, "venues")]
    if getattr(sys, "frozen", False):
        candidates.insert(0, os.path.join(
            os.path.dirname(os.path.abspath(sys.executable)), "venues"))
    for candidate in candidates:
        if videos_in(candidate):
            return candidate
    return ""


def settings_path():
    override = os.environ.get("RB2DX_SETTINGS")
    if override:
        return override
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, APP_NAME, "settings.json")


class Library:

    def __init__(self, path, name=None, enabled=True):
        self.path = path
        self.name = name or os.path.basename(os.path.normpath(path))
        self.enabled = enabled

    def as_dict(self):
        return {"path": self.path, "name": self.name, "enabled": self.enabled}

    @classmethod
    def from_dict(cls, d):
        return cls(d["path"], d.get("name"), d.get("enabled", True))


class Settings:
    def __init__(self, data=None):
        merged = dict(DEFAULTS)
        merged.update(data or {})
        self.base_game = merged["base_game"]
        self.libraries = [Library.from_dict(d) for d in merged["libraries"]]
        self.work = merged["work"]
        self.tmp = merged["tmp"]
        self.out_iso = merged["out_iso"]
        self._venue_dir = merged["venue_dir"]
        self.video_kbps = int(merged["video_kbps"])
        self.background = (merged["background"] if merged["background"]
                           in BACKGROUNDS else "venues")
        self.screen = merged["screen"] if merged["screen"] in SCREENS else "4:3"
        self.song_video = (merged["song_video"]
                           if merged["song_video"] in SONG_VIDEO_FITS else "whole")
        self.title_text = " ".join(str(merged["title_text"] or "").split())
        self.title_art = str(merged["title_art"] or "").strip().strip('"')
        self.menu_highlight = str(merged["menu_highlight"] or "").strip()
        self.modifiers = modifiers_mod.known(merged["modifiers"])
        self.prodrums = bool(merged["prodrums"])
        self.ceiling_bytes = int(merged["ceiling_bytes"])
        self.wide_mix = bool(merged["wide_mix"]
                             or merged.get("stereo_vocals", False))
        self.jobs = int(merged["jobs"])
        self.drop_demos = bool(merged["drop_demos"])
        self.disc_folder = bool(merged["disc_folder"])
        self.disc_folder_path = merged["disc_folder_path"]
        self.video_nudges = {}
        for folder, secs in (merged["video_nudges"] or {}).items():
            try:
                self.video_nudges[_folder_key(folder)] = float(secs)
            except (TypeError, ValueError):
                continue
        self.tools = dict(merged["tools"])
        amp = merged.get("amplitude") or {}
        if not isinstance(amp, dict):
            amp = {}
        self.amp_base = str(amp.get("base") or "")
        self.amp_work = str(amp.get("work") or "")
        self.amp_iso = str(amp.get("out_iso") or "")
        self.amp_songs = {}
        for slot, folder in (amp.get("songs") or {}).items():
            if isinstance(slot, str) and isinstance(folder, str) and folder:
                self.amp_songs[slot.lower()] = folder
        self.amp_pictures = {}
        for slot, path in (amp.get("pictures") or {}).items():
            if isinstance(slot, str) and isinstance(path, str) and path:
                self.amp_pictures[slot.lower()] = path
        self.amp_speeds = {}
        for slot, speed in (amp.get("speeds") or {}).items():
            try:
                value = float(speed)
            except (TypeError, ValueError):
                continue
            if isinstance(slot, str) and 0 < value <= 5:
                self.amp_speeds[slot.lower()] = value
        self.amp_unlock = bool(amp.get("unlock_songs"))
        self.amp_library = str(amp.get("library") or "")
        ds = copy.deepcopy(DEFAULTS["ds"])
        if isinstance(merged.get("ds"), dict):
            ds.update(copy.deepcopy(merged["ds"]))
        self.ds = ds
        rbu = copy.deepcopy(DEFAULTS["rbu"])
        if isinstance(merged.get("rbu"), dict):
            rbu.update(copy.deepcopy(merged["rbu"]))
        for key in RBU_TOOLS:
            path = rbu.pop(key, "")
            if path and not self.tools.get(key):
                self.tools[key] = path
        self.rbu = rbu


    @classmethod
    def load(cls, path=None):
        path = path or settings_path()
        if not os.path.exists(path):
            return cls()
        with open(path, encoding="utf-8") as fp:
            return cls(json.load(fp))

    def save(self, path=None):
        path = path or settings_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fp:
            json.dump({
                "base_game": self.base_game,
                "libraries": [lib.as_dict() for lib in self.libraries],
                "work": self.work,
                "tmp": self.tmp,
                "out_iso": self.out_iso,
                "venue_dir": self._venue_dir,
                "video_kbps": self.video_kbps,
                "background": self.background,
                "screen": self.screen,
                "song_video": self.song_video,
                "title_text": self.title_text,
                "title_art": self.title_art,
                "menu_highlight": self.menu_highlight,
                "modifiers": list(self.modifiers),
                "prodrums": self.prodrums,
                "ceiling_bytes": self.ceiling_bytes,
                "wide_mix": self.wide_mix,
                "jobs": self.jobs,
                "drop_demos": self.drop_demos,
                "disc_folder": self.disc_folder,
                "disc_folder_path": self.disc_folder_path,
                "video_nudges": self.video_nudges,
                "tools": self.tools,
                "amplitude": {
                    "base": self.amp_base,
                    "work": self.amp_work,
                    "out_iso": self.amp_iso,
                    "songs": self.amp_songs,
                    "pictures": self.amp_pictures,
                    "speeds": self.amp_speeds,
                    "unlock_songs": self.amp_unlock,
                    "library": self.amp_library,
                },
                "ds": self.ds,
                "rbu": self.rbu,
            }, fp, indent=2)
        return path


    @property
    def venue_dir(self):
        return self._venue_dir or bundled_venues()

    @venue_dir.setter
    def venue_dir(self, value):
        self._venue_dir = "" if value and value == bundled_venues() else value

    @property
    def black_background(self):
        return self.background == "black"

    @property
    def encode_kbps(self):
        return BLACK_KBPS if self.black_background else self.video_kbps

    @property
    def widescreen(self):
        return self.screen == "16:9"

    @property
    def fill_song_video(self):
        return self.song_video == "fill"


    def nudge(self, source_dir):
        return self.video_nudges.get(_folder_key(source_dir), 0.0)

    def set_nudge(self, source_dir, seconds):
        key = _folder_key(source_dir)
        if round(seconds or 0.0, 3):
            self.video_nudges[key] = round(float(seconds), 3)
        else:
            self.video_nudges.pop(key, None)

    def work_dir(self, *parts):
        if not self.work:
            raise SettingsError("No work folder is set yet.")
        path = os.path.join(self.work, *parts)
        os.makedirs(path, exist_ok=True)
        return path

    @property
    def stage(self):
        return self.work_dir("stage")

    @property
    def downloads(self):
        return self.work_dir("tools")

    @property
    def chart_scratch(self):
        return self.work_dir("charts")

    @property
    def ark_source(self):
        return self.work_dir("ark_base")

    @property
    def ark_build(self):
        return self.work_dir("ark_build")

    @property
    def ark_out(self):
        return self.work_dir("gen_out")

    @property
    def elf_out(self):
        return self.work_dir("elf")

    @property
    def dta_dir(self):
        return self.work_dir("dta")

    def tmp_dir(self, *parts):
        if not self.tmp:
            raise SettingsError("No short temp folder is set yet.")
        path = os.path.join(self.tmp, *parts)
        os.makedirs(path, exist_ok=True)
        return path

    def tool(self, name):
        path = self.tools.get(name)
        if not path or not os.path.exists(path):
            raise SettingsError(
                "%s has not been set up yet. Open the Tools page and either "
                "download it or point at your own copy." % name)
        return path


    def boot_elf(self):
        base = self.base_elf()
        patched = os.path.join(self.elf_out, os.path.basename(base))
        return patched if os.path.exists(patched) else base

    def base_elf(self):
        for name in sorted(os.listdir(self.base_game)):
            if name.upper().startswith("SLUS") or name.upper().startswith("SLES"):
                full = os.path.join(self.base_game, name)
                if os.path.isfile(full):
                    return full
        raise SettingsError(
            "No SLUS/SLES executable in %s - that folder should be the "
            "unpacked Rock Band 2 Deluxe PS2 release." % self.base_game)

    def base_ark(self):
        for dirpath, _, files in os.walk(self.base_game):
            for f in files:
                if f.upper() == "MAIN.HDR":
                    return os.path.join(dirpath, f)
        raise SettingsError("No MAIN.HDR under %s." % self.base_game)

    def base_ark_bytes(self):
        total = 0
        gen = os.path.dirname(self.base_ark())
        for f in os.listdir(gen):
            if f.upper().endswith((".HDR", ".ARK")):
                total += os.path.getsize(os.path.join(gen, f))
        if self.drop_demos:
            total -= DEMO_SONG_BYTES
        return total


    def problems(self):
        out = []
        if not self.base_game or not os.path.isdir(self.base_game):
            out.append("Point at your unpacked Rock Band 2 Deluxe PS2 folder "
                       "(the one holding SLUS_218.00 and gen/MAIN_0.ARK).")
        else:
            for check in (self.boot_elf, self.base_ark):
                try:
                    check()
                except SettingsError as exc:
                    out.append(str(exc))
            if self.prodrums:
                from . import prodrums
                unrewritable = prodrums.trouble(self)
                if unrewritable:
                    out.append(unrewritable)
        if not [lib for lib in self.libraries if lib.enabled]:
            out.append("Add at least one folder of songs to build from.")
        if not self.work:
            out.append("Choose a work folder with room for about twice the "
                       "size of the finished disc.")
        if not self.tmp:
            out.append("Choose a short temp folder such as C:\\rb2dxtmp; "
                       "ps2str cannot handle spaces or long paths.")
        elif " " in self.tmp:
            out.append("The temp folder must not contain spaces: ps2str will "
                       "fail on %s." % self.tmp)
        if not self.out_iso:
            out.append("Choose where to write the finished ISO.")
        if not self.black_background and not videos_in(self.venue_dir):
            out.append("Put background videos (%s) in the venues folder "
                       "beside the program, or choose another folder: one "
                       "plays behind every song. Or set the background to "
                       "black." % ", ".join(VIDEO_EXT))
        return out


class SettingsError(Exception):
    pass


def suggest(work_root=None):
    s = Settings()
    root = work_root or os.path.join(os.path.expanduser("~"), "rb2dx")
    s.work = os.path.join(root, "work")
    s.out_iso = os.path.join(root, "Rock Band 2 Deluxe Custom.iso")
    drive = os.path.splitdrive(os.path.abspath(s.work))[0] or "C:"
    s.tmp = drive + "\\rb2dxtmp"
    return s
