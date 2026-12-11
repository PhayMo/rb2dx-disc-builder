import tkinter as tk
from tkinter import ttk

from .. import iso, menus, settings as settings_mod
from .common import PAD, PathRow, ScrollFrame, Section

DISC_PRESETS = [
    ("Match the stock Deluxe disc (7.62 GiB)", settings_mod.RETAIL_ISO_BYTES),
    ("Fill a DVD-9 (7.96 GiB)", settings_mod.DVD9_BYTES),
    ("Fit a DVD-5 (4.38 GiB)", settings_mod.DVD5_BYTES),
]

VIDEO_PRESETS = [
    ("Good, 1500 kbps - about 11 MB a minute", 1500),
    ("Better, 2500 kbps - stock", 2500),
    ("Best, 3000 kbps - about 22 MB a minute", 3000),
    ("Smaller, 900 kbps", 900),
]

BACKGROUND_PRESETS = [
    ("Venue videos", "venues"),
    ("Black - fits about two and a half times as many songs", "black"),
]

SCREEN_PRESETS = [
    ("4:3, as the console plays it", "4:3"),
    ("16:9, for the game's widescreen setting", "16:9"),
]

SONG_VIDEO_PRESETS = [
    ("Keep all of it, with black where it does not reach", "whole"),
    ("Fill the screen, cropping what will not fit", "fill"),
]

PICTURE_TYPES = [("Pictures", "*.png *.tga *.bmp *.jpg *.jpeg"),
                 ("All files", "*.*")]


class SetupTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=PAD)
        self.app = app
        self.suggested_folder = ""
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        scroll = ScrollFrame(self)
        scroll.grid(row=0, column=0, sticky="nsew")
        page = scroll.body
        page.columnconfigure(0, weight=1)

        files = Section(page, "Files")
        files.grid(row=0, column=0, sticky="ew")
        self.base = PathRow(
            files, "Rock Band 2 Deluxe", hint="The extracted RB2DX folder "
            "(has SLUS_218.00 and gen\\MAIN_0.ARK).",
            on_change=self.push)
        self.venue = PathRow(
            files, "Background videos", hint="Clips that loop behind songs. "
            "Uses the bundled ones unless you pick your own. Songs with their "
            "own video play that instead.", on_change=self.push)
        self.work = PathRow(
            files, "Work folder", hint="Needs about twice the disc size free.",
            on_change=self.push)
        self.tmp = PathRow(
            files, "Short temp folder", hint="Like C:\\rb2dxtmp. No spaces, "
            "one of the tools can't handle them.",
            on_change=self.push)
        self.iso = PathRow(files, "Save the ISO as", kind="file",
                           on_change=self.push)
        self.folder_var = tk.BooleanVar(value=False)
        files.add_row("For emulators", ttk.Checkbutton(
            files, text="Also save the disc's files in a folder",
            variable=self.folder_var),
            hint="PCSX2 won't boot the ISO this makes (a real PS2 will). Tick "
                 "this and build the ISO from the folder in ImgBurn: Build "
                 "mode, ISO9660 + UDF 1.02.")
        self.folder = PathRow(files, "Save the folder as", on_change=self.push)

        disc = Section(page, "Disc")
        disc.grid(row=1, column=0, sticky="ew", pady=(PAD, 0))
        self.disc_var = tk.StringVar()
        disc.add_row("Size limit", ttk.Combobox(
            disc, textvariable=self.disc_var, state="readonly",
            values=[name for name, _ in DISC_PRESETS]),
            hint="Stock size is the safest on a real PS2.")
        self.bg_var = tk.StringVar()
        disc.add_row("Background", ttk.Combobox(
            disc, textvariable=self.bg_var, state="readonly",
            values=[name for name, _ in BACKGROUND_PRESETS]),
            hint="Videos take up about two thirds of each song's space. Black "
                 "fits a lot more songs.")
        self.video_var = tk.StringVar()
        self.video_box = disc.add_row("Video quality", ttk.Combobox(
            disc, textvariable=self.video_var, state="readonly",
            values=[name for name, _ in VIDEO_PRESETS]),
            hint="Lower fits more songs but looks worse.")
        self.screen_var = tk.StringVar()
        self.screen_box = disc.add_row("Picture", ttk.Combobox(
            disc, textvariable=self.screen_var, state="readonly",
            values=[name for name, _ in SCREEN_PRESETS]),
            hint="Only pick 16:9 if you play with the game's Widescreen setting "
                 "on (most emulator users do). It looks squished on a 4:3 "
                 "screen.")
        self.fit_var = tk.StringVar()
        self.fit_box = disc.add_row("A song's own video", ttk.Combobox(
            disc, textvariable=self.fit_var, state="readonly",
            values=[name for name, _ in SONG_VIDEO_PRESETS]),
            hint="Only for a song's own video, not the background clips. For "
                 "videos shaped differently from the screen, like a widescreen "
                 "movie.")
        self.wide_var = tk.BooleanVar(value=False)
        disc.add_row("Stereo mix", ttk.Checkbutton(
            disc, text="Keep the vocal and the backing in stereo",
            variable=self.wide_var),
            hint="They're mono by default like the real songs. This keeps them "
                 "stereo but takes more space.")
        self.jobs_var = tk.IntVar(value=6)
        disc.add_row("Songs at once", ttk.Spinbox(
            disc, from_=1, to=32, textvariable=self.jobs_var, width=6))
        self.demos_var = tk.BooleanVar(value=True)
        disc.add_row("Bundled songs", ttk.Checkbutton(
            disc, text="Leave out the four songs the base game came with",
            variable=self.demos_var),
            hint="Frees about 264 MB, room for around six more songs. Three of "
                 "them don't even show up in the setlist; the fourth is "
                 "Afterlife.")
        self.disc_var.trace_add("write", lambda *_: self.push())
        self.bg_var.trace_add("write", lambda *_: self.push())
        self.video_var.trace_add("write", lambda *_: self.push())
        self.screen_var.trace_add("write", lambda *_: self.push())
        self.fit_var.trace_add("write", lambda *_: self.push())
        self.wide_var.trace_add("write", lambda *_: self.push())
        self.jobs_var.trace_add("write", lambda *_: self.push())
        self.demos_var.trace_add("write", lambda *_: self.push())
        self.folder_var.trace_add("write", lambda *_: self.push())

        drums = Section(page, "Experimental pro drums")
        drums.grid(row=2, column=0, sticky="ew", pady=(PAD, 0))
        self.cymbals_var = tk.BooleanVar(value=False)
        drums.add_row("Cymbal notes", ttk.Checkbutton(
            drums, text="Draw them as cymbals rather than pads",
            variable=self.cymbals_var))
        self.cymbals_var.trace_add("write", lambda *_: self.push())

        menus_box = Section(page, "Title screen")
        menus_box.grid(row=3, column=0, sticky="ew", pady=(PAD, 0))
        self.art = PathRow(
            menus_box, "Logo", kind="open", filetypes=PICTURE_TYPES,
            others=[("Use deluxe logo", menus.logo_art)],
            hint="Leave empty for the default logo.", on_change=self.push)
        self.title_var = tk.StringVar()
        menus_box.add_row("Subtitle", ttk.Entry(
            menus_box, textvariable=self.title_var),
            hint="Max %d characters." % menus.LIMIT)
        self.title_var.trace_add("write", lambda *_: self.keep_title())

        self.load()


    def load(self):
        s = self.app.settings
        self._loading = True
        self.base.set(s.base_game)
        self.venue.set(s.venue_dir)
        self.work.set(s.work)
        self.tmp.set(s.tmp)
        self.iso.set(s.out_iso)
        self.jobs_var.set(s.jobs)
        self.wide_var.set(s.wide_mix)
        self.cymbals_var.set(s.prodrums)
        self.title_var.set(s.title_text)
        self.art.set(s.title_art)
        self.demos_var.set(s.drop_demos)
        self.folder_var.set(s.disc_folder)
        self.suggested_folder = iso.folder_beside(s.out_iso)
        self.folder.set(s.disc_folder_path or self.suggested_folder)
        self.folder.enable(s.disc_folder)
        self.disc_var.set(_closest(DISC_PRESETS, s.ceiling_bytes))
        self.bg_var.set(_closest(BACKGROUND_PRESETS, s.background))
        self.video_var.set(_closest(VIDEO_PRESETS, s.video_kbps))
        self.screen_var.set(_closest(SCREEN_PRESETS, s.screen))
        self.fit_var.set(_closest(SONG_VIDEO_PRESETS, s.song_video))
        self.show_background(s.black_background)
        self._loading = False

    def push(self):
        if getattr(self, "_loading", False):
            return
        s = self.app.settings
        s.base_game = self.base.get()
        s.venue_dir = self.venue.get()
        s.work = self.work.get()
        s.tmp = self.tmp.get()
        s.out_iso = self.iso.get()
        try:
            s.jobs = max(1, int(self.jobs_var.get()))
        except (tk.TclError, ValueError):
            pass
        s.wide_mix = bool(self.wide_var.get())
        s.prodrums = bool(self.cymbals_var.get())
        s.title_text = menus.tidy(self.title_var.get())
        s.title_art = self.art.get()
        s.drop_demos = bool(self.demos_var.get())
        s.disc_folder = bool(self.folder_var.get())
        self.folder.enable(s.disc_folder)
        suggested = iso.folder_beside(self.iso.get())
        typed = self.folder.get()
        if typed != suggested and (not typed or typed == self.suggested_folder):
            self.folder.set(suggested)
            typed = suggested
        self.suggested_folder = suggested
        s.disc_folder_path = "" if typed == suggested else typed
        for name, value in DISC_PRESETS:
            if name == self.disc_var.get():
                s.ceiling_bytes = value
        for name, value in BACKGROUND_PRESETS:
            if name == self.bg_var.get():
                s.background = value
        for name, value in VIDEO_PRESETS:
            if name == self.video_var.get():
                s.video_kbps = value
        for name, value in SCREEN_PRESETS:
            if name == self.screen_var.get():
                s.screen = value
        for name, value in SONG_VIDEO_PRESETS:
            if name == self.fit_var.get():
                s.song_video = value
        self.show_background(s.black_background)
        s.save()
        self.app.settings_changed()

    def keep_title(self):
        text = self.title_var.get()
        if len(text) > menus.LIMIT:
            self.title_var.set(text[:menus.LIMIT])
            return
        self.push()

    def show_background(self, black):
        for box in (self.video_box, self.screen_box, self.fit_box):
            box.state(["disabled"] if black else ["!disabled", "readonly"])
        self.venue.enable(not black)

def _closest(presets, value):
    for name, preset in presets:
        if preset == value:
            return name
    return presets[0][0]
