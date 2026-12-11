import concurrent.futures
import json
import os
import threading
import time
import traceback

from . import (art, ark, charts, dta, iso, menus, modifiers, plan, prodrums, verify,
               video, vgs)
from . import audio as audio_stage
from .errors import BuildError, Cancelled

SONG_STAGES = [
    ("audio", "mixing audio"),
    ("charts", "converting chart"),
    ("art", "converting album art"),
    ("vgs", "encoding PS2 audio"),
    ("video", "encoding video"),
]

ALL_STAGES = frozenset(name for name, _ in SONG_STAGES)

VIDEO_KEYS = ("video_kbps", "background", "video", "nudge", "frame", "picture",
              "screen")

AUDIO_KEYS = ("mix", "wide", "vocals")
AUDIO_STAGES = frozenset(["audio", "vgs", "video"])

CHART_KEYS = ("chart",)
CHART_STAGES = frozenset(["charts"])

PREVIEW_KEYS = ("preview",)
PREVIEW_STAGES = frozenset(["audio", "vgs"])

PREVIEW = 2

CHART = 2

MIX = 2

_MUX_LOCK = threading.Lock()

FORMAT = 4


class Result:
    def __init__(self):
        self.shipped = []
        self.problems = []
        self.iso = ""
        self.iso_bytes = 0
        self.folder = ""
        self.report = []
        self.seconds = 0.0
        self.cancelled = False


class Pipeline:

    def __init__(self, settings, on_log=None, on_progress=None, on_song=None,
                 on_stage=None):
        self.settings = settings
        self.on_log = on_log or (lambda text: None)
        self.on_progress = on_progress or (lambda done, total: None)
        self.on_song = on_song or (lambda label, stage, ok, message: None)
        self.on_stage = on_stage or (lambda text: None)
        self.stop = threading.Event()
        self._lock = threading.Lock()
        self.venue_dir = ""


    def cancel(self):
        self.stop.set()

    def _check(self):
        if self.stop.is_set():
            raise Cancelled()

    def log(self, text):
        self.on_log(text)

    def _stamp_path(self, sid):
        return os.path.join(self.settings.work_dir("stamps"), "%s.json" % sid)

    def _signature(self, song):
        stems = []
        for name in sorted(song.stems):
            full = os.path.join(song.path, name)
            try:
                st = os.stat(full)
                stems.append([name, st.st_size, int(st.st_mtime)])
            except OSError:
                stems.append([name, 0, 0])
        sig = {"source": song.path, "stems": stems,
               "video_kbps": self.settings.encode_kbps,
               "picture": video.SHAPE, "mix": MIX, "chart": CHART,
               "preview": PREVIEW, "format": FORMAT}
        if self.settings.wide_mix:
            sig["wide"] = True
        if self.settings.black_background:
            sig["background"] = "black"
        elif self.settings.widescreen:
            sig["screen"] = "16:9"
        own = "" if self.settings.black_background else video.song_video(song.path)
        if own:
            try:
                st = os.stat(own)
                sig["video"] = [os.path.basename(own), st.st_size,
                                int(st.st_mtime)]
            except OSError:
                sig["video"] = [os.path.basename(own), 0, 0]
            shift = 0.0 if video.is_still(own) else \
                video.shift_for(self.settings, song.path)[0]
            if shift:
                sig["nudge"] = round(shift, 3)
            sig["frame"] = video.FIT
            if self.settings.fill_song_video:
                sig["fit"] = "fill"
        return sig

    def _stale(self, song):
        try:
            with open(self._stamp_path(song.sid), encoding="utf-8") as fp:
                built = json.load(fp)
        except (OSError, ValueError):
            return ALL_STAGES
        want = self._signature(song)
        if built == want:
            return frozenset()
        changed = {k for k in set(built) | set(want)
                   if built.get(k) != want.get(k)}
        known = (set(VIDEO_KEYS) | set(AUDIO_KEYS) | set(CHART_KEYS)
                 | set(PREVIEW_KEYS))
        if not changed <= known:
            return ALL_STAGES
        stages = set()
        if changed & set(VIDEO_KEYS):
            stages |= {"video"}
        if changed & set(AUDIO_KEYS):
            stages |= AUDIO_STAGES
        if changed & set(CHART_KEYS):
            stages |= CHART_STAGES
        if changed & set(PREVIEW_KEYS):
            stages |= PREVIEW_STAGES
        return frozenset(stages)

    def _write_stamp(self, song):
        with open(self._stamp_path(song.sid), "w", encoding="utf-8") as fp:
            json.dump(self._signature(song), fp, indent=1)


    def _run_stage(self, name, song, force):
        sid, source = song.sid, song.path
        module = {"audio": audio_stage, "charts": charts, "art": art,
                  "vgs": vgs, "video": video}[name]

        if not force and module.is_done(self.settings, sid):
            return True, "already built"

        if name == "audio":
            return module.stage(self.settings, sid, source)
        if name == "charts":
            return module.build(self.settings, sid, source)
        if name == "art":
            return module.build(self.settings, sid, source)
        if name == "vgs":
            return module.encode(self.settings, sid)
        with _MUX_LOCK:
            self._check()
            return module.build(self.settings, sid, self.venue_dir, source)

    def _build_song(self, song):
        self._check()
        stale = set(self._stale(song))
        lead_was = charts.recorded_lead(self.settings, song.sid)
        if stale == ALL_STAGES:
            self.log("%s: source changed, rebuilding" % song.label)
        elif stale == AUDIO_STAGES:
            self.log("%s: mixing its audio again" % song.label)
        elif stale == CHART_STAGES:
            self.log("%s: converting its chart again" % song.label)
        elif stale == PREVIEW_STAGES:
            self.log("%s: cutting its preview clip again" % song.label)
        elif stale:
            self.log("%s: encoding %s again"
                     % (song.label, " and ".join(sorted(stale))))

        for name, doing in SONG_STAGES:
            self._check()
            try:
                ok, message = self._run_stage(name, song, name in stale)
            except Cancelled:
                raise
            except BuildError as exc:
                return song, doing, str(exc)
            except Exception as exc:
                self.log("%s: %s while %s\n%s"
                         % (song.label, exc, doing, traceback.format_exc()))
                return song, doing, "%s: %s" % (type(exc).__name__, exc)
            self.on_song(song.label, doing, ok, message)
            if not ok:
                return song, doing, message

            if name == "charts" and lead_was is not None:
                lead = charts.recorded_lead(self.settings, song.sid)
                if lead != lead_was:
                    self.log("%s: its chart now starts %d ms in rather than %d, "
                             "so its console audio is encoded again to meet it"
                             % (song.label, lead, lead_was))
                    stale |= {"vgs", "video"}

        ok, why = charts.check_mix(self.settings, song.sid)
        if not ok:
            return song, "checking the chart against the audio", why

        self._write_stamp(song)
        return None


    def build(self, songs, venue_dir="", make_iso=True, do_verify=True):
        started = time.time()
        result = Result()
        self.venue_dir = venue_dir
        settings = self.settings

        problems = settings.problems()
        if problems:
            raise BuildError("Finish setting up first:\n  " +
                             "\n  ".join(problems))
        if not songs:
            raise BuildError("No songs are selected.")

        try:
            self.on_stage("Preparing the base game")
            ark.prepare(settings, log=self.log)

            self.on_stage("Building %d songs" % len(songs))
            done = 0
            failed = []
            with concurrent.futures.ThreadPoolExecutor(settings.jobs) as pool:
                jobs = [pool.submit(self._build_song, s) for s in songs]
                try:
                    for job in concurrent.futures.as_completed(jobs):
                        bad = job.result()
                        if bad:
                            failed.append(bad)
                            song, stage, reason = bad
                            plan.record_problem(settings, song.path, stage,
                                                reason)
                            self.log("%s: could not build - %s (%s)"
                                     % (song.label, reason, stage))
                        with self._lock:
                            done += 1
                        self.on_progress(done, len(songs))
                except Cancelled:
                    for job in jobs:
                        job.cancel()
                    raise

            result.problems = failed
            ready = [s for s in songs if s not in [b[0] for b in failed]]
            if not ready:
                raise BuildError("None of the selected songs could be built. "
                                 "See the log for what each one needed.")

            self._check()
            self.on_stage("Checking what is ready to ship")
            shipped, held = ark.check(settings, [s.sid for s in ready])
            by_sid = dict((s.sid, s) for s in ready)
            for sid, why in sorted(held.items()):
                reason = "; ".join(why)
                self.log("%s: left off the disc - %s" % (sid, reason))
                song = by_sid.get(sid)
                if song:
                    result.problems.append((song, "assembling the disc", reason))
            if not shipped:
                raise BuildError("No song finished every stage, so there is "
                                 "nothing to put on the disc.")

            self._check()
            self.on_stage("Writing the song list")
            dta.write(settings, shipped, log=self.log)
            dta.compile_dta(settings, shipped, log=self.log)

            self._check()
            self.on_stage("Building the game archive")
            ark.assemble(settings, shipped, log=self.log)
            if settings.title_text or settings.title_art or settings.menu_highlight:
                self._check()
                self.on_stage("Dressing the menus")
                menus.dress(settings, log=self.log)
            if settings.modifiers:
                self._check()
                self.on_stage("Switching the modifiers on")
                modifiers.apply(settings, log=self.log)
            prodrums.clear(settings)
            if settings.prodrums:
                self._check()
                self.on_stage("Drawing the cymbals")
                prodrums.apply(settings, log=self.log)
            ark.pack(settings, log=self.log)
            result.shipped = shipped

            if make_iso:
                self._check()
                self.on_stage("Writing the disc image")
                result.iso = iso.build(settings, log=self.log)
                result.iso_bytes = os.path.getsize(result.iso)

            if settings.disc_folder:
                self._check()
                self.on_stage("Writing the disc folder")
                result.folder = iso.export_folder(settings, log=self.log)

            if do_verify:
                self._check()
                self.on_stage("Checking the disc")
                ok, report = verify.run(settings, shipped, log=self.log)
                result.report = report
                if not ok:
                    self.log("The disc was built but did not pass every check.")

        except Cancelled:
            result.cancelled = True
            self.log("Build stopped.")
        result.seconds = time.time() - started
        return result


def song_state(settings, songs):
    out = {}
    for song in songs:
        stages = {}
        for name, _ in SONG_STAGES:
            module = {"audio": audio_stage, "charts": charts, "art": art,
                      "vgs": vgs, "video": video}[name]
            try:
                stages[name] = module.is_done(settings, song.sid)
            except Exception:
                stages[name] = False
        out[song.path] = stages
    return out
